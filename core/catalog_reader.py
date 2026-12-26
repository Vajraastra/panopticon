"""
CatalogReader — Lector read-only del catalog.db de cherry-dl.

Responsabilidad única: dado el path de una carpeta de artista descargada
por cherry-dl, devolver la lista de imágenes que realmente existen en disco.

Reglas de oro:
  - NUNCA escribe en catalog.db ni en ningún archivo de cherry-dl.
  - El indexador usa read_image_files: errores y cancelación tienen estado
    explícito y jamás se confunden con un catálogo vacío válido.
  - La fuente de verdad es el filesystem, no la DB.
"""

import sqlite3
import logging
import os
import stat
from contextlib import closing
from pathlib import Path
from core.inventory import InventoryResult, InventoryStatus, directory_identity
from core.catalog_inventory_pages import pages as catalog_pages
from core.inventory_candidates import InventoryCancelled

log = logging.getLogger(__name__)

# Extensiones que Panopticon considera imágenes.
# Los demás archivos de cherry-dl (.psd, .zip, .mp4, etc.) se ignoran.
_IMAGE_EXTENSIONS = frozenset({'.png', '.jpg', '.jpeg', '.webp', '.avif'})

# Nombre canónico del catálogo de cherry-dl.
_CATALOG_FILENAME = 'catalog.db'

# Ruta del índice central de cherry-dl.
_INDEX_PATH = Path.home() / '.cherry-dl' / 'index.db'


def is_cherry_catalog(folder: str | Path) -> bool:
    """Devuelve True si la carpeta contiene un catalog.db de cherry-dl."""
    try:
        return stat.S_ISREG((Path(folder) / _CATALOG_FILENAME).stat().st_mode)
    except FileNotFoundError:
        return False


def get_image_files(folder: str | Path) -> list[dict]:
    """
    Lee catalog.db y devuelve solo las imágenes que existen en disco.

    Cada elemento de la lista tiene el mismo formato que espera
    IndexerWorker / DatabaseManager.register_files_minimal:
        {
            'path':     str   — path absoluto normalizado,
            'filename': str   — nombre de archivo,
            'size':     int   — tamaño en bytes,
            'created':  float — filesystem birthtime for a newly observed copy,
            'catalog_created': original catalog date_added (historical evidence),
            'catalog_size': original catalog file_size (historical evidence),
            'cherry_url':  str | None — URL de origen (informativo),
            'cherry_hash': str | None — SHA-256 de cherry-dl (informativo),
        }

    Los campos 'cherry_*' los ingesta el IndexerWorker (M2 de
    CHERRY_FUSION_DESIGN): cherry_hash → files.hash_original y
    cherry_url → files.origin_url en panopticon.db.
    """
    # Compatibilidad para consumidores de listas. Nunca usar para decidir purgas.
    return read_image_files(folder).files


class _Listings:
    """Metadatos por carpeta: una enumeración en vez de una búsqueda por archivo.

    En NTFS el listado ya trae tamaño y fechas, así que un disco mecánico lee
    bloques seguidos y no salta por cada nombre. Es una pista acotada: el tamaño
    listado puede ir retrasado (archivo abierto o con enlaces físicos) y quien
    vaya a registrar una fila debe volver a consultarla.
    """
    MAX_FOLDERS = 64

    def __init__(self):
        self._folders = {}

    def stat(self, path):
        parent, name = os.path.split(path)
        names = self._folders.get(parent)
        if names is None:
            names = {}
            try:
                with os.scandir(parent) as entries:
                    for entry in entries:
                        names[entry.name] = entry
            except OSError:
                names = {}  # Cada consulta directa informará del error real.
            if len(self._folders) >= self.MAX_FOLDERS:
                self._folders.pop(next(iter(self._folders)))
            self._folders[parent] = names
        entry = names.get(name)
        # Otra grafía o un archivo recién publicado: consulta directa.
        return os.stat(path) if entry is None else entry.stat()


def read_image_files(folder: str | Path, cancelled=None, *, on_file=None, checkpoint=None,
                     listed=False) -> InventoryResult:
    """Lee sólo en modo ro; conserva archivos válidos y marca inventarios parciales.

    listed=True toma tamaño y fecha del listado de cada carpeta (ver _Listings).
    """
    if on_file is not None and not callable(on_file):
        raise ValueError('invalid_inventory_sink')
    folder = Path(folder).absolute()
    catalog_path = folder / _CATALOG_FILENAME
    result = InventoryResult()
    cancelled = cancelled or (lambda: False)
    query = _Listings().stat if listed else os.stat
    try:
        result.root_identity = directory_identity(folder)
    except OSError as exc:
        result.fail(InventoryStatus.UNAVAILABLE, exc)
        return result

    try:
        uri = catalog_path.as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            for block in catalog_pages(conn, cancelled):
                if checkpoint is not None:
                    # The page has already released its SQLite read transaction.
                    checkpoint()
                for row in block:
                    if cancelled():
                        result.fail(InventoryStatus.CANCELLED)
                        break
                    if not row['_inventory_valid']:
                        result.fail(InventoryStatus.ERROR, 'catalog_inventory_record_requires_review')
                        continue
                    filename = row['filename']
                    if not filename or Path(filename).suffix.lower() not in _IMAGE_EXTENSIONS:
                        continue
                    relative = Path(filename)
                    if relative.is_absolute() or relative.drive or '..' in relative.parts:
                        result.fail(InventoryStatus.ERROR, f"Ruta fuera del catálogo: {filename}")
                        continue
                    full_path = folder / filename
                    try:
                        info = query(str(full_path))
                        if not stat.S_ISREG(info.st_mode):
                            continue
                        entry = {
                            'path': str(full_path), 'filename': filename,
                            'size': info.st_size,
                            'created': getattr(info, 'st_birthtime', info.st_ctime),
                            'catalog_size': row['file_size'],
                            'catalog_created': row['date_added'],
                            'cherry_url': row['url_source'], 'cherry_hash': row['hash'],
                        }
                    except FileNotFoundError:
                        continue
                    except (OSError, ValueError, TypeError) as exc:
                        result.fail(InventoryStatus.ERROR, exc)
                        continue
                    if on_file is None:
                        result.files.append(entry)
                    else:
                        on_file(entry)
    except InventoryCancelled:
        result.fail(InventoryStatus.CANCELLED)
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        result.fail(InventoryStatus.ERROR, exc)
        log.warning("[CatalogReader] No se pudo leer %s: %s", catalog_path, exc)

    if cancelled():
        result.fail(InventoryStatus.CANCELLED)
    elif result.complete:
        try:
            if directory_identity(folder) != result.root_identity:
                result.fail(InventoryStatus.UNAVAILABLE, "La raíz cambió durante el recorrido")
        except OSError as exc:
            result.fail(InventoryStatus.UNAVAILABLE, exc)
    return result


def get_artist_info(folder: str | Path) -> dict | None:
    """
    Busca en el index.db central de cherry-dl (~/.cherry-dl/index.db)
    el perfil de artista correspondiente a esta carpeta.

    Devuelve un dict con:
        {
            'display_name': str,
            'primary_site': str,
            'last_checked': str | None,
        }
    o None si no se encuentra o el índice no existe.
    """
    if not _INDEX_PATH.is_file():
        return None

    folder_norm = str(Path(folder).resolve())

    try:
        uri = _INDEX_PATH.as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT display_name, primary_site, last_checked "
                "FROM profiles WHERE folder_path = ?",
                (folder_norm,)
            ).fetchone()

        if row:
            return {
                'display_name': row['display_name'],
                'primary_site': row['primary_site'],
                'last_checked': row['last_checked'],
            }

    except (sqlite3.Error, OSError) as e:
        log.debug("[CatalogReader] index.db no accesible: %s", e)

    return None
