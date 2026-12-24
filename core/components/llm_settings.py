"""Shared settings for the local llama.cpp process."""
from pathlib import Path
from PySide6.QtCore import QThread, Qt, QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLineEdit, QComboBox,
    QLabel, QSpinBox, QPushButton, QFileDialog, QHBoxLayout)
from core.ai import local_llm as ll


class _Work(QThread):
    def __init__(self, parent, fn):
        super().__init__(parent)
        self.fn, self.error, self.value = fn, "", None

    def run(self):
        try:
            self.value = self.fn()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class ModelDialog(QDialog):
    def __init__(self, parent, tr):
        super().__init__(parent)
        self.t = lambda key: tr("llm." + key, key)
        self.setWindowTitle(self.t("title"))
        self.resize(650, 350)
        self.work = None
        self.cfg = ll.settings()
        layout = QVBoxLayout(self)
        self.info = QLabel(self.t("intro"))
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        form = QFormLayout()
        layout.addLayout(form)
        self.models = QComboBox()
        self.models.setMinimumContentsLength(32)
        self.models.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.models.setToolTip(self.t("models_tip"))
        form.addRow(self.t("models"), self.models)
        for name in ("model", "projector"):
            line = QHBoxLayout()
            field = QLineEdit(self.cfg[name])
            setattr(self, name, field)
            field.setToolTip(self.t(name + "_tip"))
            line.addWidget(field)
            browse = QPushButton(self.t("browse"))
            browse.setToolTip(self.t(name + "_tip"))
            browse.clicked.connect(lambda _, n=name: self.choose(n))
            line.addWidget(browse)
            form.addRow(self.t(name), line)
        self.device = QComboBox()
        for label, value in [(self.t("auto"),"auto"),("CUDA0","CUDA0"),("CUDA1","CUDA1"),("CPU","cpu")]:
            self.device.addItem(label,value)
        self.device.setCurrentIndex(max(0,self.device.findData(self.cfg["device"])))
        self.device.setToolTip(self.t("device_tip"))
        form.addRow(self.t("device"),self.device)
        for key, low, high, step in (("context",1024,65536,1024),("idle",1,120,1)):
            spin = QSpinBox()
            spin.setRange(low,high)
            spin.setSingleStep(step)
            spin.setValue(self.cfg[key])
            spin.setToolTip(self.t(key+"_tip"))
            setattr(self,key,spin)
            form.addRow(self.t(key),spin)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for key, action in (("off",self.disable),("test",self.test),("save",self.save)):
            button = QPushButton(self.t(key))
            button.setToolTip(self.t(key+"_tip"))
            button.clicked.connect(action)
            buttons.addWidget(button)
        self.model.textEdited.connect(lambda _: self.projector.clear())
        self.models.activated.connect(self.selected)
        self.start(ll.inventory,self.populate)

    def start(self, fn, done):
        if self.work:
            return
        self.status.setText(self.t("wait"))
        self.setEnabled(False)
        self.work = _Work(self, fn)
        self.work.finished.connect(lambda: self.complete(done), Qt.QueuedConnection)
        self.work.start()

    def complete(self, done):
        job = self.work
        if not job.wait(0):
            QTimer.singleShot(20, lambda: self.complete(done))
            return
        self.work = None
        self.setEnabled(True)
        job.deleteLater()
        self.status.clear()
        if job.error:
            self.status.setText(self.t("failure") + " " + job.error)
        else:
            done(job.value)

    def reject(self):
        if not self.work:
            super().reject()

    def closeEvent(self,event):
        if self.work:
            event.ignore()
        else:
            super().closeEvent(event)

    def populate(self, rows):
        self.models.addItem(self.t("manual"))
        for model, proj in rows:
            self.models.addItem(model.name + (" + mmproj" if proj else ""), (str(model),str(proj or "")))
            i = self.models.count()-1
            self.models.setItemData(i,str(model),Qt.ToolTipRole)
            if str(model) == self.cfg["model"]:
                self.models.setCurrentIndex(i)

    def selected(self, i):
        if i:
            model, proj = self.models.itemData(i)
            self.model.setText(model)
            self.projector.setText(proj)

    def choose(self, name):
        path, _ = QFileDialog.getOpenFileName(self,self.t(name),str(Path.home()/".lmstudio"/"models"),"GGUF (*.gguf)")
        if path:
            self.models.setCurrentIndex(0)
            getattr(self,name).setText(path)
            if name == "model":
                self.projector.clear()

    def values(self):
        return dict(model=self.model.text().strip(), projector=self.projector.text().strip(),
                    device=self.device.currentData(), context=self.context.value(), idle=self.idle.value())

    def save(self):
        cfg = self.values()
        if not cfg["model"]:
            self.status.setText(self.t("model_tip"))
            return
        self.start(lambda: ll.engine.save(cfg),lambda _: self.accept())

    def disable(self):
        self.start(lambda: ll.engine.save(ll.DEFAULT),lambda _: self.accept())

    def test(self):
        cfg = self.values()
        if not cfg["model"]:
            self.status.setText(self.t("model_tip"))
            return
        def run():
            ll.engine.save(cfg)
            return ll.engine.request()[0]
        self.start(run,lambda name: self.status.setText(self.t("ready")+" "+name))
