"""Desempaca los ZIP/RAR ya descargados y cataloga sólo las imágenes y archivos nuevos.

Sin `--apply` sólo lee índices y muestra una vista previa. Con `--apply`, por paquete:
extrae a una carpeta temporal del proyecto, compara SHA-256 con su catálogo y con toda la
biblioteca de Panopticon, borra la copia recién extraída de lo que ya consta (también lo que se
movió o descartó antes) e incorpora lo demás. `--restore` recupera lo que constaba en
Panopticon pero ya no tiene ningún archivo.

Nunca renombra ni borra archivos existentes, y conserva los paquetes. Los que contienen un
programa (juegos) no se desarman. Es la diferencia con `cherry_archive_batch.py`, cuyo
mantenimiento además renumera y por eso exige el servicio Native: aquí sólo hay altas, como
en una descarga, y Panopticon las registra en su siguiente arranque.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.path_identity import local_path
from modules.cherry.logic.counter_highwater import namespace_counter
from modules.cherry.logic.profile_scope import profile_scope
from third_party.cherry_dl import archives, catalog
from third_party.cherry_dl.file_routing import LAYOUT_VERSION, destination, route, routed_name

PACKAGES = {'.zip', '.rar', '.7z'}
PROGRAM = {'.exe', '.dll', '.so', '.dylib', '.pyc', '.rpyc', '.rpa', '.apk', '.jar', '.msi'}
JUNK = {'.ds_store', 'thumbs.db', 'desktop.ini'}
PREFIX = 'unpack-'
NUMBERED = re.compile(r'(?:(?:arc|pro|vid|aud|doc|otr)-(?P<typed>.+)-|(?P<visual>.+)_)\d{5,}')


class Skipped(ValueError):
    """El paquete queda intacto por una razón esperada."""


def junk(name, size=1):
    parts = PurePosixPath(name.replace('\\', '/')).parts
    return not size or not parts or '__MACOSX' in parts or parts[-1].startswith('._') \
        or parts[-1].lower() in JUNK


def refuse_programs(names):
    if any(PurePosixPath(name.replace('\\', '/')).suffix.lower() in PROGRAM for name in names):
        raise Skipped('contiene un programa o juego; se deja entero')


def receipt_path(folder, digest):
    return folder / archives.STATE_DIR / f'{digest}.unpack.json'


def load(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def finished(folder, digest, known, restore=False):
    """Un manifiesto previo sólo vale si cada miembro sigue constando en el catálogo."""
    current = load(receipt_path(folder, digest))
    if current.get('state') == 'unpacked':
        return not (restore and any(entry['result'] == 'retirado' for entry in current['entries']))
    old = load(folder / archives.STATE_DIR / f'{digest}.json')
    return (old.get('state') == 'completed' and bool(old.get('entries'))
            and all(entry['hash'] in known for entry in old['entries']))


def packages(folder):
    base = folder / 'Comprimidos'
    return sorted(path for path in base.iterdir()
                  if path.is_file() and path.suffix.lower() in PACKAGES) if base.is_dir() else []


class Library:
    """Lectura de panopticon.db: qué contenido ya pasó por la biblioteca."""

    def __init__(self, database):
        self.conn = (sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
                     if database.is_file() else None)

    def close(self):
        if self.conn is not None:
            self.conn.close()

    def inside(self, folder):
        """Rango sobre el índice de ruta; no recorre el resto de la biblioteca."""
        if self.conn is None:
            return []
        base = local_path(str(folder.resolve())).replace('\\', '/').rstrip('/')
        return self.conn.execute('SELECT path,file_size FROM files WHERE path>=? AND path<?',
                                 (base + '/', base + '0'))

    def status(self, digest):
        """None: nunca visto · 'repetido': tiene archivo · 'retirado': sólo queda la ficha."""
        rows = self.conn.execute('SELECT path FROM files WHERE hash_original=?',
                                 (digest,)).fetchall() if self.conn is not None else []
        if not rows:
            return None
        return 'repetido' if any(os.path.isfile(path) for (path,) in rows) else 'retirado'


async def used_name(folder):
    """Sin perfil, el nombre es el que ya llevan los archivos numerados del catálogo."""
    names = Counter()
    for row in await catalog.get_all_files(folder):
        stem = PurePosixPath(row['filename'].replace('\\', '/')).stem
        match = NUMBERED.fullmatch(stem)
        if match:
            names[match['typed'] or match['visual']] += 1
    return names.most_common(1)[0][0] if names else folder.name


async def preview(folder, library):
    rows = await catalog.get_all_files(folder)
    known = {row['hash'] for row in rows}
    by_name = {row['filename'].replace('\\', '/'): row for row in rows}
    sizes = {row['file_size'] for row in rows} | {size for _, size in library.inside(folder)}
    total, notes = Counter(), []
    for path in packages(folder):
        row = by_name.get(path.relative_to(folder).as_posix())
        if row and finished(folder, row['hash'], known):
            total['ya_procesados'] += 1
            continue
        try:
            if path.suffix.lower() == '.7z':
                raise Skipped('formato 7z no soportado')
            if path.suffix.lower() == '.zip':
                with zipfile.ZipFile(path) as package:
                    members = [item for item in package.infolist() if not item.is_dir()]
                refuse_programs(item.filename for item in members)
                if any(item.flag_bits & 1 for item in members):
                    raise Skipped('protegido con contraseña')
                members = [item for item in members if not junk(item.filename, item.file_size)]
                repeated = sum(item.file_size in sizes for item in members)
                total['posibles_repetidos'] += repeated
                total['nuevos_seguros'] += len(members) - repeated
                total['bytes_extraidos'] += sum(item.file_size for item in members)
            else:
                total['rar_sin_contar'] += 1
        except (Skipped, zipfile.BadZipFile, OSError) as exc:
            total['omitidos'] += 1
            notes.append(f'{path.name}: {exc}')
            continue
        total['paquetes'] += 1
        total['bytes_paquetes'] += path.stat().st_size
    return total, notes


def historical_minima(library, folder, artist, layout_v2):
    """Números ya usados en Panopticon: un nombre archivado no debe reutilizarse."""
    minima = {}
    for path, _ in library.inside(folder):
        parsed = namespace_counter(artist, path)
        if parsed:
            key = parsed[0] if layout_v2 else 'legacy'
            minima[key] = max(minima.get(key, 0), parsed[1])
    return minima


async def allocate(folder, artist, layout_v2, entries):
    """Fija todos los destinos y sube los contadores una vez, antes de mover nada."""
    used = {}
    for entry in entries:
        key = route(entry['name']).key if layout_v2 else 'legacy'
        if key not in used:
            meta = 'counter' if key == 'legacy' else 'counter:' + key
            used[key] = await catalog.get_meta_int(folder, meta) or 0
        while True:
            used[key] += 1
            name = (routed_name if layout_v2 else archives.build_filename)(
                artist, used[key], entry['name'])
            target_folder, relative = destination(folder, name)
            if not (target_folder / name).exists():
                break
        entry.update(target=relative, counter=used[key])
    if used:
        await catalog.ensure_counter_at_least(folder, used)


async def unpack(folder, artist, path, row, known, layout_v2, library, restore):
    if path.suffix.lower() == '.7z':
        raise Skipped('formato 7z no soportado')
    if path.stat().st_size != row['file_size']:
        raise ValueError('el tamaño no coincide con el catálogo; se conserva sin tocar')
    if path.suffix.lower() == '.zip':
        with zipfile.ZipFile(path) as package:
            refuse_programs(package.namelist())
    state = folder / archives.STATE_DIR
    state.mkdir(exist_ok=True)
    receipt = receipt_path(folder, row['hash'])
    planned = {entry['hash']: entry for entry in load(receipt).get('entries', [])
               if entry.get('target')}
    total = Counter()
    # Mismo volumen que el destino: incorporar es renombrar, sin copiar otra vez.
    with tempfile.TemporaryDirectory(prefix=PREFIX, dir=state) as temporary:
        stage = Path(temporary)
        entries = await archives._extract(path, stage)
        refuse_programs(entry['name'] for entry in entries)
        fresh, seen = [], set()
        for index, entry in enumerate(entries):
            entry['index'] = index
            if junk(entry['name'], entry['size']):
                entry['result'] = 'ignorado'
            elif entry['hash'] in known or entry['hash'] in seen:
                entry['result'] = 'repetido'
            else:
                status = library.status(entry['hash'])
                # Un corte pudo dejar el archivo en su sitio y aún sin catalogar.
                mine = planned.get(entry['hash'])
                if status and not (mine and (folder / mine['target']).is_file()) \
                        and not (restore and status == 'retirado'):
                    entry['result'] = status
                    total[status] += 1
                    continue
                entry['result'] = 'nuevo'
                seen.add(entry['hash'])
                fresh.append(entry)
            total[entry['result']] += 1
        # Tras una interrupción se reutiliza el destino ya anotado, si sigue siendo suyo.
        unplaced = []
        for entry in fresh:
            old = planned.get(entry['hash'])
            target = folder / old['target'] if old else None
            if old and (not target.exists() or await archives._hash(target) == entry['hash']):
                entry.update(target=old['target'], counter=old['counter'])
            else:
                unplaced.append(entry)
        await allocate(folder, artist, layout_v2, unplaced)
        saved = {'archive': row, 'state': 'planned', 'entries': entries}
        archives._write(receipt, saved)
        for entry in fresh:
            target = archives._inside(folder, entry['target'])
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                (stage / f"{entry['index']}.bin").rename(target)
        await catalog.add_archive_members(folder, row, fresh)
        known.update(entry['hash'] for entry in fresh)
        saved['state'] = 'unpacked'
        archives._write(receipt, saved)
    return total, [folder / entry['target'] for entry in fresh
                   if Path(entry['target']).suffix.lower() in PACKAGES]


async def process(folder, artist, library, limit=None, emit=print, restore=False):
    total, notes = Counter(), []
    with profile_scope(folder):
        for old in (folder / archives.STATE_DIR).glob(PREFIX + '*'):
            if old.is_dir() and all(item.suffix in {'.bin', '.json'} for item in old.iterdir()):
                shutil.rmtree(old)  # Restos de una extracción propia interrumpida.
        layout_v2 = (await catalog.get_meta_int(folder, 'layout_version') or 0) >= LAYOUT_VERSION
        rows = await catalog.get_all_files(folder)
        known = {row['hash'] for row in rows}
        by_name = {row['filename'].replace('\\', '/'): row for row in rows}
        by_hash = {row['hash']: row for row in rows}
        ready = False
        queue = packages(folder)
        while queue:
            path = queue.pop(0)
            relative = path.relative_to(folder).as_posix()
            row = by_name.get(relative)
            if row and finished(folder, row['hash'], known, restore):
                total['ya_procesados'] += 1
                continue
            if limit is not None and total['paquetes'] >= limit:
                break
            try:
                if row is None:  # Paquete puesto a mano o recién salido de otro paquete.
                    digest = await archives._hash(path)
                    size = path.stat().st_size
                    if digest not in known:
                        await catalog.add_file(folder, digest, relative, file_size=size)
                        known.add(digest)
                    row = dict(by_hash.get(digest) or {'hash': digest},
                               filename=relative, file_size=size)
                    if finished(folder, digest, known, restore):
                        total['ya_procesados'] += 1
                        continue
                if not ready:
                    minima = historical_minima(library, folder, artist, layout_v2)
                    if minima:
                        await catalog.ensure_counter_at_least(folder, minima)
                    ready = True
                emit(f'    {path.name}')
                result, nested = await unpack(folder, artist, path, row, known, layout_v2,
                                              library, restore)
            except (ValueError, OSError, zipfile.BadZipFile) as exc:
                kind = 'omitidos' if isinstance(exc, Skipped) else 'errores'
                total[kind] += 1
                notes.append(f'{path.name}: {exc}')
                continue
            total.update(result)
            total['paquetes'] += 1
            total['bytes_paquetes'] += path.stat().st_size
            for item in nested:
                fresh = next(r for r in await catalog.get_all_files(folder)
                             if r['filename'] == item.relative_to(folder).as_posix())
                by_name[fresh['filename']] = fresh
            queue.extend(nested)
    return total, notes


async def run(args):
    from third_party.cherry_dl.config import INDEX_DB
    from third_party.cherry_dl.index import list_profiles
    profiles = await list_profiles(INDEX_DB)
    # Un proyecto quitado de la lista conserva carpeta, catálogo y paquetes.
    listed = {os.path.normcase(os.path.abspath(p['folder_path'])) for p in profiles}
    for parent in sorted({Path(p['folder_path']).parent for p in profiles}):
        for folder in sorted(parent.iterdir()) if parent.is_dir() else []:
            if (os.path.normcase(os.path.abspath(folder)) not in listed
                    and (folder / catalog.CATALOG_NAME).is_file()):
                profiles.append({'id': 'sin perfil', 'folder_path': str(folder),
                                 'display_name': await used_name(folder)})
    if args.profile:
        wanted = {name.casefold() for name in args.profile}
        profiles = [p for p in profiles
                    if str(p['id']) in wanted or p['display_name'].casefold() in wanted]
        if not profiles:
            raise SystemExit('Ningún proyecto coincide.')
    report, whole = {'aplicado': args.apply, 'proyectos': []}, Counter()
    started = time.time()
    library = Library(args.database)
    for profile in profiles:
        folder, name = Path(profile['folder_path']), profile['display_name']
        if not (folder / catalog.CATALOG_NAME).is_file() or not packages(folder):
            continue
        try:
            if args.apply:
                print(name, flush=True)
                total, notes = await process(folder, name, library, args.limit,
                                             lambda text: print(text, flush=True), args.restore)
            else:
                total, notes = await preview(folder, library)
        except (ValueError, OSError, sqlite3.Error) as exc:
            total, notes = Counter(errores=1), [str(exc)]
        whole.update(total)
        report['proyectos'].append({'id': profile['id'], 'nombre': name, **total, 'avisos': notes})
        print(f'[{profile["id"]}] {name}: ' + ', '.join(f'{k}={v}' for k, v in total.items()),
              flush=True)
        for note in notes:
            print('    ! ' + note, flush=True)
        report['total'] = dict(whole)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        archives._write(args.report, report)
    library.close()
    print('TOTAL ' + ', '.join(f'{k}={v}' for k, v in whole.items()))
    print(f'Tiempo: {(time.time() - started) / 60:.1f} min. Informe: {args.report}')
    if not args.apply:
        print('Vista previa: no se modificó nada. Añade --apply para desempacar.')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--apply', action='store_true', help='desempaca; sin esto sólo revisa')
    parser.add_argument('--profile', action='append', help='nombre o id del proyecto (repetible)')
    parser.add_argument('--limit', type=int, help='máximo de paquetes por proyecto')
    parser.add_argument('--restore', action='store_true',
                        help='recupera también lo que Panopticon conocía y ya no tiene archivo')
    parser.add_argument('--database', type=Path, default=ROOT / 'panopticon.db')
    parser.add_argument('--report', type=Path, default=ROOT / '.work' / 'cherry-unpack.json')
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    try:
        asyncio.run(run(parser.parse_args()))
    except KeyboardInterrupt:
        raise SystemExit('Interrumpido. Vuelve a lanzarlo para continuar donde quedó.')


if __name__ == '__main__':
    main()
