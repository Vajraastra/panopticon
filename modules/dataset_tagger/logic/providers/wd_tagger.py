"""
Provider WD tagger: clasificador ONNX local (SmilingWolf) en vez de un VLM.

A diferencia del provider OpenAI-compatible, NO llama a ningún endpoint ni
inventa tags: corre un modelo ONNX en local y emite SOLO tags reales del
vocabulario de Danbooru con que fue entrenado, por encima de un umbral de
confianza. Resuelve la alucinación de tags del LLM e incluye el NSFW canónico
de fábrica (sin censura ni rechazos).

Preprocesado fiel a la referencia oficial del Space de SmilingWolf:
- pad a cuadrado con fondo BLANCO (255), centrado,
- resize a target_size (lo da el input shape del modelo, 448 en eva02) BICUBIC,
- float32 en rango 0-255 (SIN normalizar), RGB -> BGR, layout NHWC [1,H,W,3].

Reglas del framework respetadas:
- La carga del ONNX (pesada) es LAZY, dentro de caption(), y vive en un proceso
  aparte: ONNX Runtime retiene el GIL al cargar y congelaba la ventana aunque
  ocurriera en el QThread del worker. close() lo termina y libera su memoria.
- Sin dependencias nuevas: onnxruntime, numpy y Pillow ya están en el stack; el
  CSV se lee con el módulo `csv` de la stdlib (no se usa pandas).
"""
import csv
import logging

from core.ai.onnx_process import OnnxProcess
from core.wd_input import wd_input
from PIL import Image

from .base_provider import BaseProvider, ProviderError

log = logging.getLogger(__name__)

# Categorías del selected_tags.csv (convención SmilingWolf).
CAT_GENERAL = 0
CAT_CHARACTER = 4
CAT_RATING = 9


class WDTaggerProvider(BaseProvider):
    """Backend de captioning por clasificación ONNX (tags booru reales)."""
    name = "wd_tagger"

    def __init__(self, model_path, csv_path, general_threshold=0.35,
                 character_threshold=0.85, replace_underscore=True,
                 include_rating=False):
        super().__init__(base_url="", model=str(model_path))
        self.model_path = str(model_path)
        self.csv_path = str(csv_path)
        self.general_threshold = float(general_threshold)
        # floor de seguridad como en la referencia oficial
        self.character_threshold = max(0.15, float(character_threshold))
        self.replace_underscore = replace_underscore
        self.include_rating = include_rating

        self._engine = OnnxProcess(self.model_path)
        self._names = []        # nombre de tag por índice de salida
        self._cats = []         # categoría por índice de salida

    # -- carga perezosa -------------------------------------------------------
    def _ensure_loaded(self):
        try:
            self._engine.start()
        except Exception as e:  # noqa: BLE001
            raise ProviderError(f"No se pudo cargar el modelo ONNX: {e}") from e

        if not self._names:
            self._load_tags()

    def close(self):
        """Termina el proceso del modelo. El siguiente caption() lo vuelve a iniciar."""
        self._engine.close()

    def _load_tags(self):
        names, cats = [], []
        try:
            with open(self.csv_path, encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    names.append(row["name"])
                    cats.append(int(row.get("category", CAT_GENERAL)))
        except (OSError, KeyError, ValueError) as e:
            raise ProviderError(f"No se pudo leer el CSV de tags: {e}") from e
        self._names = names
        self._cats = cats

    # -- preprocesado ---------------------------------------------------------
    def _preprocess(self, image_path):
        with Image.open(image_path) as img:
            return wd_input(img, self._engine.size)

    # -- API de provider ------------------------------------------------------
    def list_models(self):
        return [self.model_path]

    def test_connection(self):
        try:
            self._ensure_loaded()
            return True, f"OK — {len(self._names)} tags, entrada {self._engine.size}px"
        except Exception as e:  # noqa: BLE001
            return False, str(e)

    def is_vision(self, model=None):
        return True

    def caption(self, image_path, prompt=None, model=None):
        """Devuelve 'tag1, tag2, ...' (character + general sobre umbral).

        `prompt` y `model` se ignoran: un clasificador no usa meta-prompt.
        """
        self._ensure_loaded()
        try:
            batch = self._preprocess(image_path)
        except Exception as e:  # noqa: BLE001
            raise ProviderError(f"No se pudo preparar la imagen: {e}") from e

        try:
            preds = self._engine.run(batch)
        except Exception as e:  # noqa: BLE001
            raise ProviderError(f"Fallo en la inferencia ONNX: {e}") from e

        if len(preds) != len(self._names):
            raise ProviderError(f"El modelo dio {len(preds)} valores y el CSV tiene {len(self._names)} tags")

        general, character = [], []
        for i, prob in enumerate(preds):
            cat = self._cats[i]
            if cat == CAT_GENERAL and prob > self.general_threshold:
                general.append((self._names[i], float(prob)))
            elif cat == CAT_CHARACTER and prob > self.character_threshold:
                character.append((self._names[i], float(prob)))

        # más confiable primero; personaje/copyright antes que generales
        character.sort(key=lambda x: x[1], reverse=True)
        general.sort(key=lambda x: x[1], reverse=True)
        tags = [name for name, _ in character] + [name for name, _ in general]

        if self.replace_underscore:
            tags = [t.replace("_", " ") if len(t) > 3 else t for t in tags]

        return ", ".join(tags)
