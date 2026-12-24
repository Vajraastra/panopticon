"""Headless tests. No personal model or network access required."""
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from core.ai import local_llm as ll
from core.components.llm_settings import ModelDialog
from core.visual_search import suggest_tags
from modules.dataset_tagger.logic.providers.openai_compat import OpenAICompatProvider


def wait(dialog):
    deadline = time.monotonic() + 10
    while dialog.work:
        app.processEvents()
        time.sleep(.01)
        assert time.monotonic() < deadline


if __name__ == "__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name in ("demo-00001-of-00002", "demo-00002-of-00002", "mmproj-demo",
                     "mtp-demo", "dflash-demo", "demo-lora"):
            (folder / (name + ".gguf")).touch()
        rows = ll.inventory(folder)
        assert len(rows) == 1 and rows[0][1].name == "mmproj-demo.gguf"
        with patch.object(ll,"CONFIG",folder/"settings.json"), patch.object(ll,"BINARY",Path(sys.executable)), patch.object(ll,"inventory",return_value=rows):
            dlg = ModelDialog(None,lambda k,d:k)
            wait(dlg)
            dlg.models.setCurrentIndex(1)
            dlg.selected(1)
            dlg.device.setCurrentIndex(dlg.device.findData("cpu"))
            dlg.save()
            wait(dlg)
            cfg = ll.settings()
            assert cfg["projector"] and "--no-mmproj-offload" in ll.arguments(cfg)
            provider = OpenAICompatProvider(ll.INTERNAL,model=rows[0][0].stem)
            with patch.object(ll.engine,"request",return_value='{"include":["red"],"exclude":[]}') as request:
                assert suggest_tags("red",{"red"}) == (["red"],[])
                assert "response_format" in request.call_args.args[0]
                provider.complete("hello")
                assert not request.call_args.kwargs["vision"]
                provider.caption(rows[0][0],"describe")
                assert request.call_args.kwargs["vision"]
            with patch.object(ll.engine,"request",side_effect=ll.EngineError("busy")), patch("core.visual_search.requests.Session") as external:
                try:
                    suggest_tags("red",{"red"})
                except ll.EngineError:
                    pass
                else:
                    raise AssertionError("expected busy")
                external.assert_not_called()
            dlg.disable()
            wait(dlg)
            assert not ll.settings()["model"]
    print("OK: GGUF, settings, Pickler, Tagger, no implicit fallback")
