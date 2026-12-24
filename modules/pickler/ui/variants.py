"""Review variants of one illustration and stage explicit, reversible decisions."""
from PySide6.QtCore import Qt, QSize, QTimer, QRect
from PySide6.QtGui import QIcon, QPixmap, QImage, QColor, QPainter, QPen
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QWidget, QButtonGroup, QSlider, QStyledItemDelegate, QStyle, QListWidget, QListView, QComboBox, QCheckBox, QMenu, QSizePolicy, QProgressBar)

from core.components.ui_roles import danger, hint, primary, section
from core.image_preview import ImagePreview, load_preview
from core.metadata.bundle import MetadataBundle
from core.native_threads import start_worker, native_done
from ..logic.variants import find_sets, read_variant, unchanged
from .topics import Task, sampled_preview


EN = {
    "title": "Similar sets",
    "open_tip": "Group variants of the same illustration in the current set. Archives are excluded.",
    "strict": "Minor changes only",
    "strict_tip": "Enable stricter comparison and scan again if different illustrations are grouped together.",
    "scan": "Find sets",
    "scan_tip": "Group by composition and color. Animations use the first frame. Rescanning keeps your checkboxes.",
    "stop": "Stop",
    "stop_tip": "Stop the search without adding marks.",
    "help": "Choose a mode and tick the boxes. Click an image to enlarge it. Right-click to act on the set.",
    "back": "Previous",
    "back_tip": "Return to the previous set. Each mode keeps its marks.",
    "next": "Next",
    "next_tip": "Go to the next set without losing your marks here.",
    "picker_tip": "Jump to a set by its first image.",
    "undo": "Undo batch",
    "undo_tip": "Undo the latest batch in this search. Back in the viewer, use Ctrl+Z to undo one mark at a time.",
    "intro": "Archives are excluded. Animations use the first frame.",
    "confirm": "Confirm marks",
    "confirm_tip": "Confirm only the displayed action and files.",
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
    "loading": "Loading and checking thumbnails…",
    "review": "Each mode remembers its checkboxes. Only confirmed actions run when you apply or close Pickler.",
    "failed_preview": "Large preview unavailable.",
    "one": "{mode} this image",
    "one_tip": "Prepare only the clicked image, ignoring other selections.",
    "some": "{mode} selection in this set ({n})",
    "some_tip": "Prepare only the selected variants.",
    "whole": "{mode} set · {n} available",
    "whole_tip": "Respect protections and marks in other modes, including offscreen images.",
    "question": "Mark {n} of {total} for discard? Applying or closing Pickler will move them to discarded.",
    "changed": "An image or caption changed. No files in this batch were marked. Scan again.",
    "protect": "Protect",
    "move": "Move",
    "discard": "Delete",
    "protect_tip": "Protect immediately in this loaded set. Click the green checkbox again to unlock.",
    "move_tip": "Yellow prepares a move. Confirm the batch to move it to Pickler's destination when applying or closing.",
    "discard_tip": "Red prepares a recoverable discard. Applying or closing Pickler moves confirmed files to discarded.",
    "size": "Thumbnails",
    "size_tip": "Resize thumbnails without cropping.",
    "preview": "Large preview",
    "preview_tip": "Hide the side preview to expand the grid.",
    "apply_mode": "{mode} marked ({n})…",
    "apply_mode_tip": "Prepare this mode's marks across all sets. Check the destination before confirming.",
    "clear_mode": "Clear marks…",
    "clear_mode_tip": "Clear only this mode across all sets. Confirmed decisions stay pending.",
    "clear_question": "Clear all {n} marks for “{mode}” across sets?",
    "protected": "Protected image. Unlock it in Similar sets before moving or discarding it.",
    "conflict": "Already marked for “{mode}”. Uncheck it there before changing modes.",
    "nothing": "These images have other marks. Nothing was changed.",
    "ready_marks": "{mode} · {n} images · Destination when applying or closing Pickler: {dest} Confirm?",
    "destination": "{name} folder beside each source",
    "protect_status": "Green protects immediately. Uncheck to unlock. Protection lasts until you load another set.",
    "marked_hint": "{name} · {mode}. To clear this mark, choose that mode and uncheck the box.",
    "start_title": "Find variations of the same illustration",
    "start_help": "Click Find sets to compare the loaded images. If different illustrations appear together, enable Minor changes only and search again.",
    "start_safe": "Searching does not move files. Images without variants remain in the viewer.",
    "tile_tip": "{name} · Click the image to preview it. Tick the box to mark it in the active mode.",
    "clear_confirm": "Yes, clear marks"
}


MODES = ("protect", "move", "discard")
ROLES = dict(zip(MODES, ("accent_success", "accent_warning", "accent_danger")))


class VariantTile(QStyledItemDelegate):
    def __init__(self, dialog):
        super().__init__(dialog.hits)
        self.dialog = dialog

    def sizeHint(self, option, index):
        return self.dialog.hits.gridSize()

    def paint(self, painter, option, index):
        d = self.dialog
        palette = option.palette
        color = d.parent()._color
        rect = option.rect.adjusted(5,5,-5,-5)
        mode = index.data(Qt.UserRole)
        checked = d.hits.item(index.row()).checkState() == Qt.Checked
        edge = d.mode_color(mode) if mode else QColor(color("border_strong",palette.mid().color().name()))
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(edge,4 if mode else 1))
        painter.setBrush(QColor(color("bg_panel",palette.base().color().name())))
        painter.drawRoundedRect(rect,8,8)
        area = rect.adjusted(8,8,-8,-42)
        icon = index.data(Qt.DecorationRole)
        if icon:
            icon.paint(painter,area,Qt.AlignCenter)
        box = QRect(rect.left()+12,rect.bottom()-33,24,24)
        painter.setPen(QPen(d.mode_color(mode or d.mode),2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(box,4,4)
        if checked:
            painter.setPen(QPen(edge,3))
            painter.drawLine(box.left()+5,box.top()+12,box.left()+10,box.top()+17)
            painter.drawLine(box.left()+10,box.top()+17,box.left()+20,box.top()+6)
        painter.setPen(QColor(color("text_primary",palette.text().color().name())))
        label = d.t(mode) if mode else ""
        if mode:
            painter.setPen(edge)
        painter.drawText(rect.adjusted(46,rect.height()-42,-10,-2),
                         Qt.AlignVCenter | Qt.AlignLeft, str(index.row()+1)+"   "+label)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        return False


class Tiles(QListWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.pressed_box = None

    def mousePressEvent(self, event):
        self.pressed_box = None
        if event.button() == Qt.RightButton:
            return
        item = self.itemAt(event.pos())
        if item and event.button() == Qt.LeftButton:
            r = self.visualItemRect(item)
            if event.pos().y() >= r.bottom()-46:
                self.pressed_box = item
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            return
        item,self.pressed_box = self.pressed_box,None
        if item:
            if item is self.itemAt(event.pos()) and event.pos().y() >= self.visualItemRect(item).bottom()-46:
                self.dialog.toggle(self.row(item))
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Space and self.currentRow()>=0:
            self.dialog.toggle(self.currentRow())
            return
        super().keyPressEvent(event)


def thumbnails(group, stop):
    images = []
    for item in group:
        if stop():
            return None
        picture = read_variant(item, 480)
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
        self.marks = parent._variant_marks
        self.mode = "protect"
        self.clearing = False
        self.preview_source = None
        screen = self.screen().availableGeometry()
        self.resize(min(1650,int(screen.width()*.94)), min(1050,int(screen.height()*.91)))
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
        self.save_session = QPushButton(parent.session_text("save"))
        self.save_session.setToolTip(parent.session_text("save_tip"))
        self.save_session.setAutoDefault(False)
        self.save_session.clicked.connect(self.save_review)
        top.addWidget(self.save_session)
        self.toolbar = QWidget()
        layout.addWidget(self.toolbar)
        tools = QHBoxLayout(self.toolbar)
        tools.setContentsMargins(0,0,0,0)
        self.buttons = {}
        self.modes = QButtonGroup(self)
        for key in MODES:
            button = self.button(tools,key,lambda checked=False,k=key: self.switch(k))
            button.setCheckable(True)
            self.modes.addButton(button)
            self.buttons[key] = button
            swatch = QPixmap(16,16)
            swatch.fill(self.mode_color(key))
            button.setIcon(QIcon(swatch))
        self.buttons[self.mode].setChecked(True)
        tools.addStretch()
        tools.addWidget(QLabel(self.t("size")))
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(240,480)
        self.zoom.setValue(max(260,min(340, int(self.width()*.71/3)-40)))
        self.zoom.setToolTip(self.t("size_tip"))
        self.zoom.setMaximumWidth(180)
        tools.addWidget(self.zoom)
        self.large = QCheckBox(self.t("preview"))
        self.large.setChecked(True)
        self.large.setToolTip(self.t("preview_tip"))
        tools.addWidget(self.large)
        self.tip = hint(self.t("help"))
        layout.addWidget(self.tip)
        self.navigation = QWidget()
        layout.addWidget(self.navigation)
        nav = QHBoxLayout(self.navigation)
        nav.setContentsMargins(0,0,0,0)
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
        self.welcome = QWidget()
        welcome = QVBoxLayout(self.welcome)
        welcome.addStretch()
        for key in ("start_title","start_help","start_safe"):
            label = section(self.t(key)) if key=="start_title" else QLabel(self.t(key))
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignCenter)
            label.setFixedWidth(480)
            label.setMinimumHeight(label.heightForWidth(480)+3)
            welcome.addWidget(label,0,Qt.AlignHCenter)
        welcome.addStretch()
        body.addWidget(self.welcome,1)
        self.hits = Tiles(self)
        self.hits.setViewMode(QListView.IconMode)
        self.hits.setMovement(QListView.Static)
        self.hits.setResizeMode(QListView.Adjust)
        self.hits.setSelectionMode(QListWidget.NoSelection)
        self.hits.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.hits.setUniformItemSizes(True)
        self.hits.setItemDelegate(VariantTile(self))
        self.zoom.valueChanged.connect(self.resize_tiles)
        self.resize_tiles(self.zoom.value())
        self.hits.setToolTip(self.t("help"))
        self.hits.setContextMenuPolicy(Qt.CustomContextMenu)
        self.hits.customContextMenuRequested.connect(self.context_menu)
        self.hits.currentRowChanged.connect(self.show_member)
        self.large.toggled.connect(self.toggle_preview)
        body.addWidget(self.hits, 5)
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
        self.clear_mode = self.button(bottom,"clear_mode",self.request_clear)
        self.prepare = self.button(bottom,"apply_mode",self.prepare_mode)
        self.confirm = self.button(bottom, "confirm", self.commit_marks)
        danger(self.confirm)
        self.cancel_mark = self.button(bottom, "cancel", self.clear_pending)
        self.return_button = self.button(bottom, "done", self.reject)
        self.preview = ImagePreview(lambda _: MetadataBundle(), self,
            loader=lambda path,meta,event: sampled_preview(path,meta,event,load_preview,{}))
        self.preview.result.connect(self.preview_ready)
        self.restore_member = None
        self.last_member = None
        self.update_controls()
        state = parent._variant_state
        if state:
            self.strict.setChecked(state["strict"])
            self.zoom.setValue(state["zoom"])
            self.large.setChecked(state["large"])
            self.switch(state["mode"])
            self.restore_member = state.get("member")
            pool = set(paths)
            self.groups = [filtered for group in state["groups"]
                           if (filtered:=[v for v in group if v.path in pool])]
            self.summary.setText(parent.session_text("restore_tip"))
            self.summary.setWordWrap(True)
            self.rebuild(state["group"])

    def remember(self):
        if not self.groups and self.job and self.callback==self.found:
            return
        if not self.groups and not self.marks:
            self.parent()._variant_state = {}
            return
        self.parent()._variant_state = dict(groups=[list(g) for g in self.groups],
            group=max(0,self.picker.currentIndex()),member=self.last_member,
            strict=self.strict.isChecked(),zoom=self.zoom.value(),large=self.large.isChecked(),mode=self.mode)

    def save_review(self):
        from ..logic.sessions import save
        self.remember()
        parent = self.parent()
        snapshot = parent.review_snapshot()
        path = parent._review_path
        self.status.setText(parent.session_text("live"))
        self.run(lambda job: save(path,snapshot,job.isInterruptionRequested),
                 lambda stamp:self.status.setText(parent.show_saved(stamp)))

    def t(self,key):
        return self.parent().tr("tool.pickler.sets."+key, EN[key])

    def button(self, layout, key, fn):
        button = QPushButton(self.t(key))
        button.setAutoDefault(False)
        button.setToolTip(self.t(key+"_tip"))
        button.clicked.connect(fn)
        layout.addWidget(button)
        return button

    def resize_tiles(self,size):
        self.hits.setGridSize(QSize(size+26,size+62))
        self.hits.doItemsLayout()

    def mode_color(self,mode):
        palette = self.palette()
        base = QColor(self.parent()._color(ROLES[mode],palette.highlight().color().name()))
        # Preserve theme lightness while distinguishing green, yellow and red.
        return QColor.fromHsl(dict(protect=137,move=49,discard=2)[mode],
                              max(175,base.hslSaturation()),base.lightness())

    def switch(self, mode):
        if self.pending or self.job:
            return
        self.mode = mode
        self.buttons[mode].setChecked(True)
        self.status.setText(self.t("protect_status" if mode=="protect" else mode+"_tip"))
        self.sync_tiles()

    def sync_tiles(self):
        for i in range(self.hits.count()):
            self.sync_tile(i)
        self.update_controls()

    def sync_tile(self,i):
        v = self.group()[i]
        tile = self.hits.item(i)
        mode = self.marks.get(v.path,(None,None))[0]
        if self.pending and not self.clearing and v.path in self.pending_paths:
            mode = self.mode
        tile.setData(Qt.UserRole,mode)
        tile.setCheckState(Qt.Checked if mode==self.mode else Qt.Unchecked)
        tile.setToolTip(self.t("tile_tip").format(name=v.path) if not mode else self.t("marked_hint").format(mode=self.t(mode),name=v.path))

    def toggle(self,i):
        if not self.ready or self.job or self.pending:
            return
        v = self.group()[i]
        previous = self.marks.get(v.path)
        if previous and previous[0]!=self.mode:
            self.status.setText(self.t("conflict").format(mode=self.t(previous[0])))
            return
        if previous:
            del self.marks[v.path]
        else:
            self.marks[v.path] = (self.mode,v)
        self.status.setText(self.t("protect_status" if self.mode=="protect" else self.mode+"_tip"))
        self.sync_tile(i)
        self.update_controls()

    def marked(self):
        return tuple(item for mode,item in self.marks.values() if mode==self.mode)

    def prepare_mode(self):
        if self.mode!="protect":
            self.prepare_items(self.marked())

    def request_clear(self):
        if self.pending or self.job or not self.marked():
            return
        self.clearing = True
        self.pending = self.marked()
        self.status.setText(self.t("clear_question").format(mode=self.t(self.mode),n=len(self.pending)))
        self.update_controls()

    def update_controls(self):
        idle = not self.job and not self.exiting and not self.pending
        i = self.picker.currentIndex()
        for w in (self.scan, self.strict):
            w.setEnabled(idle)
        self.save_session.setEnabled(idle and bool(self.parent()._images))
        self.picker.setEnabled(idle and bool(self.groups))
        self.back.setEnabled(idle and i > 0)
        self.forward.setEnabled(idle and 0 <= i < len(self.groups)-1)
        self.undo.setEnabled(idle and bool(self.history))
        self.hits.setEnabled(idle and self.ready)
        counts = dict.fromkeys(MODES,0)
        for mode,_ in self.marks.values():
            counts[mode] += 1
        for mode,button in self.buttons.items():
            button.setText(f"{self.t(mode)} ({counts[mode]})")
            button.setEnabled(idle)
            border = self.mode_color(mode).name()
            button.setStyleSheet(f"QPushButton:checked {{border: 3px solid {border};}}")
        n = counts[self.mode]
        results = bool(self.groups)
        self.welcome.setVisible(not results)
        self.toolbar.setVisible(results or bool(self.marks))
        self.navigation.setVisible(results or bool(self.history))
        self.tip.setVisible(results)
        self.hits.setVisible(results)
        self.image.setVisible(results and self.large.isChecked())
        self.undo.setVisible(bool(self.history))
        self.clear_mode.setVisible(bool(n) and not self.pending)
        self.clear_mode.setEnabled(idle and bool(n))
        self.prepare.setVisible(self.mode!="protect" and bool(n) and not self.pending)
        self.return_button.setVisible(not self.pending)
        self.confirm.setText(self.t("clear_confirm" if self.clearing else "confirm"))
        self.prepare.setEnabled(idle and bool(n))
        self.prepare.setText(self.t("apply_mode").format(mode=self.t(self.mode),n=n))
        selected = sum(self.hits.item(i).checkState()==Qt.Checked for i in range(self.hits.count()))
        self.count.setText(self.t("selection").format(n=selected,total=self.hits.count()))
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
            self.clear_pending()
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
        self.preview_source = None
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
        self.ready = True
        self.sync_tiles()
        self.status.setText(self.t("protect_status" if self.mode=="protect" else self.mode+"_tip"))
        row = next((i for i,v in enumerate(self.group()) if str(v.path)==self.restore_member),0)
        self.restore_member = None
        self.hits.setCurrentRow(row)
        self.hits.scrollToItem(self.hits.item(row))
        if self.ticket is None:
            self.show_member(row)

    def toggle_preview(self, visible):
        self.image.setVisible(visible and bool(self.groups))
        if visible and self.ready:
            self.show_member(max(0,self.hits.currentRow()))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.preview_source is not None:
            self.fit_preview()

    def fit_preview(self):
        self.image.setPixmap(self.preview_source.scaled(self.image.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))

    def show_member(self, i):
        self.preview_source = None
        self.image.clear()
        self.ticket = None
        if self.ready and i>=0:
            self.last_member = str(self.group()[i].path)
        if self.ready and i >= 0 and self.large.isChecked():
            item = self.group()[i]
            self.image.setToolTip(str(item.path))
            self.ticket = self.preview.request(str(item.path))

    def preview_ready(self, ticket, value, error):
        if self.exiting or ticket != self.ticket:
            return
        if error or not value or value["image"].isNull():
            self.image.setText(self.t("failed_preview"))
            return
        self.preview_source = QPixmap.fromImage(value["image"])
        self.fit_preview()

    def context_menu(self,pos):
        tile = self.hits.itemAt(pos)
        if not tile or self.job or self.pending or not self.ready:
            return
        i = self.hits.row(tile)
        self.show_member(i)
        selected = [j for j,v in enumerate(self.group()) if self.marks.get(v.path,(None,))[0]==self.mode]
        available = [j for j,v in enumerate(self.group()) if v.path not in self.marks or j in selected]
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        def option(key, indices):
            action = menu.addAction(self.t(key).format(mode=self.t(self.mode),n=len(indices)))
            action.setEnabled(bool(indices) and all(j in available for j in indices))
            action.setToolTip(self.t(key+"_tip"))
            action.triggered.connect(lambda: self.request_marks(indices))
        option("one",[i])
        if selected and selected != [i]:
            option("some",selected)
        menu.addSeparator()
        option("whole",available)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.hits.viewport().mapToGlobal(pos))

    def request_marks(self, indices):
        if self.job or self.pending or not self.ready or self.exiting:
            return
        items = [self.group()[i] for i in indices]
        items = [v for v in items if self.marks.get(v.path,(self.mode,))[0]==self.mode]
        if not items:
            self.status.setText(self.t("nothing"))
            return
        if self.mode=="protect":
            for item in items:
                self.marks[item.path] = (self.mode,item)
            self.status.setText(self.t("protect_status"))
            self.sync_tiles()
            return
        self.prepare_items(items)

    def prepare_items(self,items):
        if self.job or self.pending or not items or self.mode=="protect":
            return
        self.pending = tuple(items)
        self.pending_paths = {v.path for v in items}
        parent = self.parent()
        folder = "picked" if self.mode=="move" else "discarded"
        dest = parent._custom_dest if self.mode=="move" else None
        if not dest:
            dest = parent._set_folder / folder if parent._set_folder else self.t("destination").format(name=folder)
        self.status.setText(self.t("ready_marks").format(mode=self.t(self.mode),n=len(items),dest=dest))
        self.sync_tiles()

    def clear_pending(self):
        self.clearing = False
        self.pending = ()
        self.status.setText(self.t("review"))
        self.sync_tiles()

    def commit_marks(self):
        pending = self.pending
        if self.clearing:
            for item in pending:
                self.marks.pop(item.path,None)
            self.clear_pending()
            return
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
        start = len(parent._staged)
        saved = {p:self.marks[p] for p in paths if p in self.marks}
        for item in items:
            parent.stage_topic(item.path,dict(path=item.path,identity=item.identity,
                                              caption_identity=item.caption),self.mode)
        affected = [(i,g) for i,g in enumerate(self.groups) if any(v.path in paths for v in g)]
        self.history.append((index,affected,tuple(parent._staged[start:]),saved))
        self.paths = [p for p in self.paths if p not in paths]
        for i,g in reversed(affected):
            remaining = [v for v in g if v.path not in paths]
            if remaining:
                self.groups[i] = remaining
            else:
                self.groups.pop(i)
        self.rebuild(index)

    def restore(self):
        if not self.history or self.job or self.pending:
            return
        index, groups, batch, saved = self.history[-1]
        parent = self.parent()
        if tuple(parent._staged[-len(batch):]) != batch:
            self.history.clear()
            self.update_controls()
            return
        self.history.pop()
        for _ in batch:
            decision = parent._staged.pop()
            parent._pending_counts[decision["action"]] -= 1
            parent._restore_mark(decision)
            self.paths.append(decision["path"])
        for i,group in groups:
            if i<len(self.groups) and self.groups[i][0] in group:
                self.groups[i] = group
            else:
                self.groups.insert(i,group)
        self.marks.update(saved)
        self.rebuild(index)

    def reject(self):
        if self.exiting:
            return
        self.remember()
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
