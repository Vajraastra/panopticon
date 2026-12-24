"""Review variants of one illustration and stage explicit, reversible decisions."""
from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QIcon, QPixmap, QImage
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QListWidget, QListView, QComboBox, QCheckBox, QMenu, QSizePolicy, QProgressBar)

from core.components.ui_roles import danger, hint, primary
from core.image_preview import ImagePreview, load_preview
from core.metadata.bundle import MetadataBundle
from core.native_threads import start_worker, native_done
from ..logic.variants import find_sets, read_variant, unchanged
from .topics import Task, TopicTile, sampled_preview


EN = {
    "title": "Similar sets",
    "open_tip": "Group variants of the same illustration in the current set. Archives are excluded.",
    "strict": "Minor changes only",
    "strict_tip": "Enable stricter comparison and scan again if different illustrations are grouped together.",
    "scan": "Find sets",
    "scan_tip": "Analyze without moving files. After a rescan, earlier marks can be undone in Pickler.",
    "stop": "Stop",
    "stop_tip": "Stop the search without adding marks.",
    "help": "Click to preview and select. Click again to deselect. Right-click to choose one image, the selection or the whole set.",
    "back": "Previous",
    "back_tip": "Return to the previous set. Unconfirmed selections are cleared.",
    "next": "Next",
    "next_tip": "Leave this set unchanged and review the next one.",
    "picker_tip": "Jump to a set by its first image.",
    "undo": "Undo batch",
    "undo_tip": "Restore all files from the last decision in this scan.",
    "intro": "Find variations of a composition. Ungrouped files stay in Pickler. Only the first animation frame is compared.",
    "confirm": "Confirm marks",
    "confirm_tip": "Stage only highlighted variants for discard in Pickler.",
    "cancel": "Cancel",
    "cancel_tip": "Return to the set without staging marks.",
    "done": "Back to Pickler",
    "done_tip": "Review pending marks before applying or closing Pickler.",
    "selection": "Selected · {n} of {total}",
    "progress": "{n}/{total} · {skipped} skipped",
    "failed": "Operation incomplete. Scan again. {error}",
    "scanning": "Comparing composition, outlines and color…",
    "cancelled": "Search stopped. No new marks.",
    "summary": "Found {n} sets · {total} variants · {skipped} skipped",
    "group": "Set {n} · {size} images · {name}",
    "empty": "No sets left to review. Review pending marks in Pickler.",
    "loading": "Checking set thumbnails…",
    "review": "Marks are pending. Applying or closing Pickler moves files to discarded.",
    "failed_preview": "Large preview unavailable.",
    "one": "Mark only this image",
    "one_tip": "Prepare only the clicked image, ignoring other selections.",
    "some": "Mark selected ({n})",
    "some_tip": "Prepare only the selected variants.",
    "whole": "Mark entire set ({n})",
    "whole_tip": "Include every variant in this set, including those outside the viewport.",
    "question": "Mark {n} of {total} for discard? Applying or closing Pickler will move them to discarded.",
    "changed": "An image or caption changed. No files in this batch were marked. Scan again."
}


class Tiles(QListWidget):
    def mousePressEvent(self, event):
        if event.button() != Qt.RightButton:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.RightButton:
            super().mouseReleaseEvent(event)


def thumbnails(group, stop):
    images = []
    for item in group:
        if stop():
            return None
        picture = read_variant(item, 184)
        data = picture.tobytes()
        images.append(QImage(data, picture.width, picture.height, picture.width * 3,
                             QImage.Format_RGB888).copy())
    return images


class VariantDialog(QDialog):
    def __init__(self, parent, paths):
        super().__init__(parent)
        self.paths = list(paths)
        self.groups = []
        self.history = []
        self.job = self.ticket = None
        self.exiting = False
        self.pending = ()
        self.ready = False
        self.setWindowTitle(self.t("title"))
        self.resize(1170, 775)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.strict = QCheckBox(self.t("strict"))
        self.strict.setToolTip(self.t("strict_tip"))
        top.addWidget(self.strict)
        self.scan = self.button(top, "scan", self.search)
        primary(self.scan)
        self.bar = QProgressBar()
        self.bar.hide()
        top.addWidget(self.bar, 1)
        self.summary = QLabel()
        top.addWidget(self.summary, 1)
        self.stop = self.button(top, "stop", self.cancel)
        self.stop.hide()
        layout.addWidget(hint(self.t("help")))
        nav = QHBoxLayout()
        layout.addLayout(nav)
        self.back = self.button(nav, "back", lambda: self.change(-1))
        self.picker = QComboBox()
        self.picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.picker.setToolTip(self.t("picker_tip"))
        self.picker.currentIndexChanged.connect(self.load_group)
        nav.addWidget(self.picker, 1)
        self.forward = self.button(nav, "next", lambda: self.change(1))
        self.count = QLabel()
        nav.addWidget(self.count)
        self.undo = self.button(nav, "undo", self.restore)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        self.hits = Tiles()
        self.hits.setViewMode(QListView.IconMode)
        self.hits.setMovement(QListView.Static)
        self.hits.setResizeMode(QListView.Adjust)
        self.hits.setSelectionMode(QListWidget.MultiSelection)
        self.hits.setGridSize(QSize(188, 206))
        self.hits.setUniformItemSizes(True)
        self.hits.setItemDelegate(TopicTile(self))
        self.hits.setToolTip(self.t("help"))
        self.hits.setContextMenuPolicy(Qt.CustomContextMenu)
        self.hits.customContextMenuRequested.connect(self.context_menu)
        self.hits.currentRowChanged.connect(self.show_member)
        self.hits.itemSelectionChanged.connect(self.update_controls)
        body.addWidget(self.hits, 3)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        body.addWidget(self.image, 2)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.status = QLabel(self.t("intro"))
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        bottom.addWidget(self.status, 1)
        self.confirm = self.button(bottom, "confirm", self.commit_marks)
        danger(self.confirm)
        self.cancel_mark = self.button(bottom, "cancel", self.clear_pending)
        self.return_button = self.button(bottom, "done", self.reject)
        self.preview = ImagePreview(lambda _: MetadataBundle(), self,
            loader=lambda path,meta,event: sampled_preview(path,meta,event,load_preview,{}))
        self.preview.result.connect(self.preview_ready)
        self.update_controls()

    def t(self,key):
        return self.parent().tr("tool.pickler.sets."+key, EN[key])

    def button(self, layout, key, fn):
        button = QPushButton(self.t(key))
        button.setAutoDefault(False)
        button.setToolTip(self.t(key+"_tip"))
        button.clicked.connect(fn)
        layout.addWidget(button)
        return button

    def update_controls(self):
        idle = not self.job and not self.exiting and not self.pending
        i = self.picker.currentIndex()
        for w in (self.scan, self.strict):
            w.setEnabled(idle)
        self.picker.setEnabled(idle and bool(self.groups))
        self.back.setEnabled(idle and i > 0)
        self.forward.setEnabled(idle and 0 <= i < len(self.groups)-1)
        self.undo.setEnabled(idle and bool(self.history))
        self.hits.setEnabled(idle and self.ready)
        self.count.setText(self.t("selection").format(n=len(self.hits.selectedItems()), total=self.hits.count()))
        self.confirm.setVisible(bool(self.pending) and not self.job)
        self.cancel_mark.setVisible(bool(self.pending) and not self.job)
        self.return_button.setEnabled(not self.pending)

    def run(self, fn, callback, scanning=False):
        if self.job or self.exiting:
            return
        self.job = Task(fn)
        self.callback = callback
        self.job.progress.connect(self.progress)
        self.job.finished.connect(self.poll, Qt.QueuedConnection)
        self.stop.setVisible(scanning)
        self.bar.setVisible(scanning)
        self.update_controls()
        start_worker(self.job, self)

    def progress(self, i, total, valid, skipped):
        self.bar.setRange(0, total)
        self.bar.setValue(i)
        self.summary.setText(self.t("progress").format(n=i,total=total,skipped=skipped))

    def poll(self):
        if not native_done(self.job):
            QTimer.singleShot(25,self,self.poll)
            return
        task,self.job = self.job,None
        task.deleteLater()
        if self.exiting:
            return
        self.stop.hide()
        self.bar.hide()
        if task.error:
            self.pending = ()
            self.status.setText(self.t("failed").format(error=task.error))
        else:
            self.callback(task.value)
        self.update_controls()

    def cancel(self):
        if self.job:
            self.job.requestInterruption()

    def search(self):
        strict = self.strict.isChecked()
        paths = tuple(self.paths)
        self.history.clear()
        self.groups = []
        self.rebuild(0)
        self.summary.clear()
        self.bar.setRange(0,0)
        self.status.setText(self.t("scanning"))
        self.run(lambda job: find_sets(paths, strict, job.isInterruptionRequested,
            job.progress.emit), self.found, True)

    def found(self, value):
        if value is None:
            self.status.setText(self.t("cancelled"))
            return
        self.groups, skipped = value
        self.summary.setText(self.t("summary").format(n=len(self.groups),
            total=sum(map(len,self.groups)),skipped=len(skipped)))
        self.summary.setToolTip("\n".join(str(p) for p in skipped[:100]))
        self.rebuild(0)

    def rebuild(self, index):
        self.picker.blockSignals(True)
        self.picker.clear()
        for n, group in enumerate(self.groups,1):
            self.picker.addItem(self.t("group").format(n=n,size=len(group),name=group[0].path.name))
        self.picker.setCurrentIndex(min(index,len(self.groups)-1))
        self.picker.blockSignals(False)
        self.load_group()

    def change(self, step):
        self.picker.setCurrentIndex(self.picker.currentIndex()+step)

    def group(self):
        i = self.picker.currentIndex()
        return self.groups[i] if 0 <= i < len(self.groups) else []

    def load_group(self):
        self.ticket = None
        self.ready = False
        self.hits.clear()
        self.image.clear()
        self.image.setToolTip("")
        group = self.group()
        if not group:
            self.status.setText(self.t("empty"))
            self.update_controls()
            return
        self.status.setText(self.t("loading"))
        self.run(lambda job: thumbnails(group, job.isInterruptionRequested), self.loaded)

    def loaded(self, images):
        for i,(item,image) in enumerate(zip(self.group(),images)):
            self.hits.addItem(str(i+1))
            tile = self.hits.item(i)
            tile.setIcon(QIcon(QPixmap.fromImage(image)))
            tile.setToolTip(str(item.path))
        self.hits.clearSelection()
        self.ready = True
        self.status.setText(self.t("review"))
        self.show_member(0)

    def show_member(self, i):
        self.image.clear()
        self.ticket = None
        if self.ready and i >= 0:
            item = self.group()[i]
            self.image.setToolTip(str(item.path))
            self.ticket = self.preview.request(str(item.path))

    def preview_ready(self, ticket, value, error):
        if self.exiting or ticket != self.ticket:
            return
        if error or not value or value["image"].isNull():
            self.image.setText(self.t("failed_preview"))
            return
        self.image.setPixmap(QPixmap.fromImage(value["image"]).scaled(
            self.image.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))

    def context_menu(self,pos):
        tile = self.hits.itemAt(pos)
        if not tile or self.job or self.pending or not self.ready:
            return
        i = self.hits.row(tile)
        self.show_member(i)
        selected = sorted(self.hits.row(t) for t in self.hits.selectedItems())
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        def option(key, indices):
            action = menu.addAction(self.t(key).format(n=len(indices)))
            action.setToolTip(self.t(key+"_tip"))
            action.triggered.connect(lambda: self.request_marks(indices))
        option("one",[i])
        if selected and selected != [i]:
            option("some",selected)
        menu.addSeparator()
        option("whole",list(range(len(self.group()))))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.hits.viewport().mapToGlobal(pos))

    def request_marks(self, indices):
        if self.job or self.pending or not self.ready or self.exiting:
            return
        self.pending = tuple(self.group()[i] for i in indices)
        self.hits.blockSignals(True)
        self.hits.clearSelection()
        for i in indices:
            self.hits.item(i).setSelected(True)
        self.hits.blockSignals(False)
        self.status.setText(self.t("question").format(n=len(indices),total=len(self.group())))
        self.update_controls()

    def clear_pending(self):
        self.pending = ()
        self.status.setText(self.t("review"))
        self.update_controls()

    def commit_marks(self):
        pending = self.pending
        if pending:
            self.run(lambda job: all(not job.isInterruptionRequested() and unchanged(item)
                                     for item in pending), self.stage)

    def stage(self, valid):
        parent = self.parent()
        items, self.pending = self.pending, ()
        paths = {item.path for item in items}
        if (not valid or parent._closing or parent._worker or parent._apply_recovery
                or not paths.issubset(parent._images)):
            self.ready = False
            self.status.setText(self.t("changed"))
            return
        index = self.picker.currentIndex()
        group = self.group()
        start = len(parent._staged)
        for item in items:
            parent.stage_topic(item.path,dict(path=item.path,identity=item.identity,
                                              caption_identity=item.caption))
        self.history.append((index,group,tuple(parent._staged[start:])))
        self.paths = [p for p in self.paths if p not in paths]
        remaining = [v for v in group if v.path not in paths]
        if remaining:
            self.groups[index] = remaining
        else:
            self.groups.pop(index)
        self.rebuild(index)

    def restore(self):
        if not self.history or self.job or self.pending:
            return
        index, group, batch = self.history[-1]
        parent = self.parent()
        if tuple(parent._staged[-len(batch):]) != batch:
            self.history.clear()
            self.update_controls()
            return
        self.history.pop()
        for _ in batch:
            decision = parent._staged.pop()
            parent._pending_counts["discard"] -= 1
            parent._restore_mark(decision)
            self.paths.append(decision["path"])
        original = {item.path for item in group}
        if index < len(self.groups) and self.groups[index][0].path in original:
            self.groups[index] = group
        else:
            self.groups.insert(index,group)
        self.rebuild(index)

    def reject(self):
        if self.exiting:
            return
        self.exiting = True
        self.cancel()
        self.preview.close()
        self.finish_close()

    def finish_close(self):
        if self.job or not self.preview.shutdown_ready():
            QTimer.singleShot(30,self,self.finish_close)
        else:
            super().reject()

    def closeEvent(self,event):
        event.ignore()
        self.reject()
