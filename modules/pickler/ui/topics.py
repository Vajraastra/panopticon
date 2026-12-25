"""Manual topic review. No file operations are performed by this dialog."""
import json
from pathlib import Path
import random
from time import monotonic
from PySide6.QtCore import Qt, QThread, QTimer, Signal, QSize
from PySide6.QtGui import QPixmap, QIcon, QColor, QPen, QPainter
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QSlider, QInputDialog, QMenu, QStyledItemDelegate, QStyle, QScrollArea, QWidget, QComboBox, QLineEdit, QSpinBox, QListWidget, QCheckBox, QSizePolicy, QListView, QProgressBar)

from core.visual_search import basic_tags, library_images, suggest_tags
from core.visual_topics import TopicIndex, reduced_frame, evaluate
from core.topic_classifier import MIN_CLASS
from core.topic_evaluation import balanced, estimate
from core.topic_discovery import discover
from .discovery import DiscoveryDialog
from core.image_preview import ImagePreview, _identity
from core.metadata.bundle import MetadataBundle
from core.native_threads import native_done, start_worker
from core.components.ui_roles import primary, section, hint


PAGE = 12


def sample_paths(paths, limit):
    if not limit or len(paths) <= limit:
        return paths
    # Nested reproducible samples for comparisons on the same ordered set.
    rng = random.Random(20261224)
    indices = rng.sample(range(len(paths)), min(200, len(paths)))[:limit]
    return tuple(paths[i] for i in sorted(indices))


def sampled_preview(path, metadata, cancel, loader, samples):
    if Path(path) not in samples:
        try:
            result = loader(path,metadata,cancel)
            if not result or not result["image"].isNull() or cancel.is_set():
                return result
        except ValueError as exc:
            if str(exc) != "preview_pixel_limit":
                raise
    from PIL import Image
    from PySide6.QtGui import QImage
    before = _identity(path)
    if not before or before[2] > 256*1024**2:
        raise ValueError("preview_file_limit")
    with Image.open(path) as image:
        width,height = image.size
        scale = min(1, 1350/width, 1500/height)
        w,h = max(1,round(width*scale)),max(1,round(height*scale))
        if cancel.is_set():
            return None
        pic = reduced_frame(image, max(w,h)).resize((w,h)).convert("RGBA")
        preview = QImage(pic.tobytes(),w,h,w*4,QImage.Format_RGBA8888).copy()
    if before is None or _identity(path)!=before:
        raise ValueError("changed")
    return dict(path=path,image=preview,identity=before,
                caption_identity=_identity(Path(path).with_suffix(".txt")))


class Task(QThread):
    progress = Signal(int, int, int, int)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.error = None

    def run(self):
        try:
            self.value = self.fn(self)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class TopicTile(QStyledItemDelegate):
    """Keep a fixed hit area even while an icon is loading or absent."""
    def __init__(self, dialog):
        super().__init__(dialog.hits)
        self.dialog = dialog

    def sizeHint(self, option, index):
        return self.dialog.hits.gridSize()

    def paint(self, painter, option, index):
        palette = option.palette
        color = self.dialog.parent()._color
        selected = bool(option.state & QStyle.State_Selected)
        edge = color("accent_main", palette.highlight().color().name()) if selected else (
            color("border_strong", palette.mid().color().name()))
        rect = option.rect.adjusted(4, 4, -4, -4)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(color("bg_panel", palette.base().color().name())))
        painter.setPen(QPen(QColor(edge), 3 if selected else 1))
        painter.drawRoundedRect(rect, 6, 6)
        footer = option.fontMetrics.height() + 8
        area = rect.adjusted(6, 6, -6, -footer)
        painter.setPen(QColor(color("text_primary", palette.text().color().name())))
        icon = index.data(Qt.DecorationRole)
        if icon and not icon.isNull():
            icon.paint(painter, area, Qt.AlignCenter)
        else:
            painter.drawText(area, Qt.AlignCenter, index.data(Qt.UserRole) or "…")
        painter.drawText(rect.adjusted(3, rect.height()-footer, -3, -2),
                         Qt.AlignCenter, index.data())
        painter.restore()


class TopicDialog(QDialog):
    def __init__(self, parent, paths, seed, loader, from_image=False, index=None):
        super().__init__(parent)
        self.engine = index or TopicIndex()
        self.paths, self.seed = paths, seed
        self.handoff = ()
        self.reviewed = None
        self.job = None
        self.exiting = False
        self.ticket = None
        self.rows = []
        engine_ref = self.engine
        def preview_loader(path,metadata,cancel):
            return sampled_preview(path,metadata,cancel,loader,engine_ref.samples)
        self.discovery_cancelled = False
        self.discovery_dialog = None
        self.discovery_loader = preview_loader
        self.preview = ImagePreview(lambda _: MetadataBundle(), self, loader=preview_loader)
        self.preview.result.connect(self.show_image)
        self.setWindowTitle(self.t("visual_topics",'Visual topics'))
        screen = self.screen().availableGeometry()
        self.resize(min(1650,int(screen.width()*.94)), min(1050,int(screen.height()*.91)))
        self.page = 0
        self.pool = []
        self.deferred = set()
        self.test_rows, self.test_labels = [], {}
        self.finished_test = False
        self.generation = 0
        from core.image_preview import load_preview
        def thumb_loader(path,metadata,cancel):
            return sampled_preview(path,metadata,cancel,load_preview,{})
        self.thumbs = ImagePreview(lambda _: MetadataBundle(), self,loader=thumb_loader)
        self.thumbs.result.connect(self.thumb_ready)
        self.thumb_ticket = None
        self.thumb_queue = []
        self.icons = {}
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        controls.addWidget(section(self.t("filter_label","Filter")))
        self.kind = QComboBox()
        self.kind.addItems([self.t("theme_kind","Topic"), self.t("character_kind","Character")])
        self.kind.setToolTip(self.t("kind_tip","Choose a type for a new filter. Character profiles use names or examples from different artists."))
        controls.addWidget(self.kind)
        self.topics = QComboBox()
        self.topics.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.topics.setMinimumContentsLength(15)
        controls.addWidget(self.topics, 1)
        self.topics.setToolTip(self.t("choose_a_saved_filter_or_create","Choose a saved filter or create one"))
        self.new_filter = self.button(controls, self.t("new_filter", "+ New filter"),
            self.t("new_tip", "Start with empty fields. Unsaved edits will be cleared."), self.start_filter)
        self.edit = self.button(controls,self.t("edit","Edit filter"),
            self.t("edit_tip","Show or hide the filter settings."),self.enable)
        self.edit.setCheckable(True)
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.name.setPlaceholderText(self.t("topic_name",'Topic name'))
        self.note = QLineEdit()
        self.note.setPlaceholderText(self.t("notes_and_exceptions_for_your_reference",'Notes and exceptions (for your reference)'))
        for w, tip in [(self.name,self.t("name_tip","Use a unique name for this filter")),
                       (self.note,self.t("notes_are_not_interpreted_by_the",'Notes are not interpreted by the model'))]:
            if w is self.name:
                controls.addWidget(w,1)
            w.setToolTip(tip)
        self.editor = QWidget()
        layout.addWidget(self.editor)
        editor = QVBoxLayout(self.editor)
        editor.setContentsMargins(0,0,0,0)
        line = QHBoxLayout()
        editor.addLayout(line)
        self.options = QComboBox()
        self.options.setEditable(True)
        self.options.lineEdit().setPlaceholderText(self.t("find","Find tag…"))
        self.options.setInsertPolicy(QComboBox.NoInsert)
        self.options.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.options.setMinimumContentsLength(16)
        self.options.setToolTip(self.t("search_general_wd_tags_in_english",'Search general WD tags in English'))
        line.addWidget(self.options)
        self.button(line,self.t("add",'Add'),self.t("match_any_listed_tag",'Match any listed tag'),self.add_tag)
        self.exclude = self.button(line,self.t("except","Exclude"),
            self.t("except_tip","Skip candidates when this tag scores at least 50, even at minimum score zero."),
            lambda: self.add_tag(True))
        self.tags = QLineEdit()
        self.tags.setPlaceholderText(self.t("optional_tags_comma_separated",'Optional tags, comma-separated'))
        self.tags.setToolTip(self.t("use_exact_wd_names_or_leave",'Use exact WD names or leave blank with an example'))
        line.addWidget(self.tags,1)
        self.cut = QSpinBox()
        self.cut.setRange(0,100)
        self.cut.setPrefix(self.t("minimum_score",'Minimum score  '))
        self.normal_cut_tip = self.t("lower_for_more_results_this_is","Lower the cutoff for more results. A score is not a probability.")
        self.cut.setToolTip(self.normal_cut_tip)
        controls.addWidget(self.cut)
        self.example = QCheckBox(self.t("use_current_image_as_a_positive",'Use current image as a positive example'))
        self.example.setToolTip(self.t("saves_an_example_for_this_topic",'Saves an example for this topic when scanning'))
        filters = QHBoxLayout()
        editor.addLayout(filters)
        filters.addWidget(self.note,1)
        filters.addWidget(self.example)
        self.previous = QCheckBox(self.t("previous","Review saved examples"))
        self.previous.setToolTip(self.t("previous_tip","Show prior votes in this set to correct them. Ignores the minimum score."))
        self.describe = self.button(line,self.t("from_text","Describe in words…"),
            self.t("describe_tip","Ask the local language model for editable tags. No images are sent."),self.describe_filter)
        self.library = QCheckBox(self.t("library","Entire library"))
        self.library.setToolTip(self.t("library_tip","Search indexed images across folders. Votes only, no discard marks."))
        self.library.toggled.connect(self.change_scope)
        self.kind.currentIndexChanged.connect(self.change_kind)
        self.previous.toggled.connect(self.clear_hits)
        if seed:
            self.example.setToolTip(self.example.toolTip() + "\n" + seed[0].name)
        scope = QHBoxLayout()
        layout.addLayout(scope)
        self.scope = QComboBox()
        self.scope.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.change_scope(False)
        self.scope.setToolTip(self.t("scope_tip","Repeatable sample of the loaded set. Saved examples remain available across sets."))
        self.scope.currentIndexChanged.connect(self.clear_hits)
        scope.addWidget(section(self.t("range_label","Scan")))
        scope.addWidget(self.library)
        scope.addWidget(self.scope)
        scope.addWidget(self.previous)
        self.safe = QCheckBox(self.t("safe","Practice · no discard marks"))
        self.safe.setChecked(True)
        self.safe.setToolTip(self.t("safe_tip","Save feedback only. Existing Pickler marks are unaffected."))
        self.safe.toggled.connect(self.enable)
        self.report = self.button(scope,self.t("report","Scan details"),self.t("report_tip","Show omitted files and animation frame coverage"),self.show_report)
        self.report.setEnabled(False)
        self.bar = QProgressBar()
        self.bar.setMaximumHeight(18)
        self.bar.hide()
        scope.addWidget(self.bar,1)
        scope.addStretch()
        self.back = self.button(scope,"‹",self.t("back","Previous page"),lambda:self.change_page(-1))
        self.position = QLabel()
        scope.addWidget(self.position)
        self.forward = self.button(scope,"›",self.t("forward","Next page"),lambda:self.change_page(1))
        body = QHBoxLayout()
        layout.addLayout(body,1)
        self.welcome = QWidget()
        welcome = QVBoxLayout(self.welcome)
        welcome.addStretch()
        self.intro_title = section("")
        self.intro_help = QLabel()
        self.intro_next = QLabel()
        self.intro_safe = hint(self.t("how_safe","Reviewing matches does not move files."))
        for label in (self.intro_title,self.intro_help,self.intro_next,self.intro_safe):
            label.setFixedWidth(460)
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignCenter)
            welcome.addWidget(label,0,Qt.AlignHCenter)
        self.discover_btn = self.button(welcome,self.t("discover","Discover topics"),
            self.t("discover_tip","Look for recurring WD tags in this scope. No filter or votes are saved."),self.start_discovery)
        welcome.setAlignment(self.discover_btn,Qt.AlignHCenter)
        welcome.addStretch()
        body.addWidget(self.welcome,1)
        self.hits = QListWidget()
        self.hits.setToolTip(self.t("select_a_candidate_to_verify_it",'Select a candidate to verify it'))
        self.hits.currentRowChanged.connect(self.select)
        self.hits.setViewMode(QListView.IconMode)
        self.hits.setMovement(QListView.Static)
        self.hits.setResizeMode(QListView.Adjust)
        self.hits.setIconSize(QSize(440,440))
        self.hits.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.hits.setGridSize(QSize(266,290))
        self.hits.setItemDelegate(TopicTile(self))
        self.hits.setUniformItemSizes(True)
        self.hits.setSpacing(3)
        body.addWidget(self.hits, 5)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        body.addWidget(self.image, 3)
        self.build_review_menu(body)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setToolTipDuration(20000)
        self.learning_tip = self.t("classifier_tip", "Compare after 12 distinct examples per class. Add varied examples of both kinds.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.teach = QCheckBox(self.t("learn","Teach filter"))
        self.teach.setToolTip(self.t("learn_tip","Review up to 12 unlabelled images near the cutoff, including misses. Files stay in place."))
        self.teach.toggled.connect(self.refresh_round)
        actions.addWidget(self.teach)
        self.audit = QCheckBox(self.t("audit","Evaluate"))
        self.audit.setToolTip(self.t("audit_tip","Blind review of eligible images. Labels are stored separately from training."))
        self.audit.toggled.connect(self.toggle_audit)
        actions.addWidget(self.audit)
        self.learning = QLabel()
        self.learning.setToolTipDuration(20000)
        self.learning.setToolTip(self.t("counts_tip","Saved examples across all folders. These counts do not measure accuracy."))
        actions.addWidget(self.learning)
        self.save_filter = self.button(actions, self.t("save_only", "Save filter"),
            self.t("save_tip", "Save the filter without scanning the set"), lambda: self.scan(True))
        self.zoom_label = QLabel(parent.tr("tool.pickler.sets.size","Thumbnails"))
        actions.addWidget(self.zoom_label)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(140,440)
        self.zoom.setValue(240)
        self.zoom.setToolTip(parent.tr("tool.pickler.sets.size_tip","Resize thumbnails without cropping."))
        self.zoom.setMaximumWidth(220)
        self.zoom.valueChanged.connect(self.resize_tiles)
        actions.addWidget(self.zoom)
        actions.addStretch()
        self.stop = self.button(actions,self.t("stop",'Stop'),self.t("stop_after_the_current_image_and",'Stop after the current image and keep cached work'),self.cancel)
        self.go = self.button(actions,self.t("save_and_scan",'Save and scan'),self.t("rank_still_images_locally_excludes_archives",'Scan locally. Only the first frame of each animation is analyzed.'),lambda: self.scan())
        primary(self.go)
        self.summary_btn = self.button(actions,self.t("audit_finish","See results"),
            self.t("audit_finish_tip","Summarize reviewed images. Reopen evaluation to resume."),self.finish_audit)
        self.fields = [self.library,self.kind,self.describe,self.exclude,self.new_filter,self.save_filter,self.scope,self.topics,self.name,self.note,self.options,self.tags,self.cut,self.example,self.previous,line.itemAt(1).widget()]
        self.topics.currentIndexChanged.connect(self.choose)
        for field in (self.name, self.tags):
            field.textEdited.connect(self.clear_hits)
        self.cut.valueChanged.connect(self.refilter)
        self.ready = False
        if not paths and parent._service is not None:
            self.library.setChecked(True)
        self.from_image = from_image
        self.run_task(lambda _: self.engine.setup(),self.loaded)

    def resize_tiles(self, size):
        self.hits.setGridSize(QSize(size+26,size+50))
        self.hits.doItemsLayout()
        if self.hits.currentItem():
            self.hits.scrollToItem(self.hits.currentItem())

    def build_review_menu(self, body):
        self.menu = QMenu(self)
        self.menu.setToolTipsVisible(True)
        self.menu_target = None
        self.hits.setContextMenuPolicy(Qt.CustomContextMenu)
        self.hits.customContextMenuRequested.connect(self.open_tile_menu)
        self.image.setContextMenuPolicy(Qt.CustomContextMenu)
        self.image.customContextMenuRequested.connect(
            lambda pos: self.open_review_menu(self.image.mapToGlobal(pos)))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(264)
        panel = QWidget()
        guide = QVBoxLayout(panel)
        guide.addWidget(section(self.t("controls","Decisions")))
        guide.addWidget(self.safe)
        self.mode_hint = hint("")
        guide.addWidget(self.mode_hint)
        guide.addSpacing(6)
        self.character_title = section(self.t("character_tools","Character search"))
        guide.addWidget(self.character_title)
        self.block = QCheckBox(self.t("block","Ignore in other searches"))
        self.block.setToolTip(self.t("block_tip","Saved immediately. Uses the saved score (35 if zero). Direct searches and example review remain available."))
        self.block.clicked.connect(self.toggle_block)
        guide.addWidget(self.block)
        self.condition = QComboBox()
        self.condition.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.condition.setMinimumContentsLength(10)
        self.condition.addItem(self.t("any_topic","Any topic"), None)
        self.condition.setToolTip(self.t("condition_tip","Require the character AND this saved topic. Uses the topic's saved score (35 if zero)."))
        self.condition.currentIndexChanged.connect(self.clear_hits)
        guide.addWidget(self.condition)
        self.curate = self.button(guide,self.t("curate","Open results in Pickler"),
            self.t("curate_tip","Replace the current set with all remaining results across pages for individual review. No files are moved."),self.open_results)
        self.character_help = hint(self.t("character_help","Choose a topic to narrow the search. Review files individually in Pickler to keep or discard them."))
        guide.addWidget(self.character_help)
        self.block_info = hint("")
        guide.addWidget(self.block_info)
        guide.addWidget(section(self.t("review_title", "Review with right-click")))
        guide.addWidget(hint(self.t("review_help", "Right-click a thumbnail or the preview. Wait for the preview before voting.")))

        self.vote_guide = []
        def action(key, title, tip_key, tip, callback):
            label = self.t(key, title)
            help_text = self.t(tip_key, tip)
            item = self.menu.addAction(label)
            item.setToolTip(help_text)
            item.triggered.connect(lambda: self.apply_choice(callback))
            heading = QLabel(label)
            heading.setWordWrap(True)
            font = heading.font()
            font.setBold(True)
            heading.setFont(font)
            guide.addSpacing(4)
            guide.addWidget(heading)
            detail = hint(help_text)
            guide.addWidget(detail)
            if key != "skip":
                self.vote_guide.extend([heading,detail])
            return item

        self.yes = action("present_keep", "Add positive", "teach_a_positive_example_without_moving",
            "The topic is present. Save an example and keep the file.", lambda: self.vote(1))
        self.no = action("false_positive", "Mark as negative", "teach_a_negative_example_for_this",
            "The topic is absent. Save a counterexample and keep the file.", lambda: self.vote(0))
        self.skip = action("skip", "Skip", "leave_undecided_for_next_scan",
            "Hide for now without changing any vote.", self.advance)
        self.menu.addSeparator()
        self.discard = action("present_mark_discard", "Positive + mark for discard", "save_a_positive_and_stage_in",
            "Save a positive. Applying or closing Pickler moves the file to discarded.", lambda: self.vote(1, True))
        self.discard_only = self.menu.addAction(self.t("discard_only","Mark discard without voting"))
        self.discard_only.setToolTip(self.t("discard_only_tip","Stage this file in Pickler without changing the character profile."))
        self.discard_only.triggered.connect(lambda: self.apply_choice(lambda: self.vote(None,True)))
        self.original_choices = [(a.text(),a.toolTip()) for a in (self.yes,self.no)]
        guide.addStretch()
        scroll.setWidget(panel)
        body.addWidget(scroll)

    def toggle_block(self, checked):
        name = self.topics.currentText()
        self.run_task(lambda _: self.engine.set_blocked(name,checked), lambda _: self.enable())

    def open_results(self):
        if self.job or self.exiting or not self.rows or self.previous.isChecked() or self.teach.isChecked() or self.audit.isChecked():
            return
        if self.parent()._staged:
            self.status.setText(self.t("pending_marks","Apply or undo pending marks in Pickler before replacing the set."))
            return
        self.handoff = tuple(row[1] for row in self.rows)
        self.reject()

    def open_tile_menu(self, pos):
        item = self.hits.itemAt(pos)
        if item and not self.job:
            self.hits.setCurrentItem(item)
            self.open_review_menu(self.hits.viewport().mapToGlobal(pos))

    def open_review_menu(self, pos):
        if not self.job and not self.exiting and self.hits.currentRow() >= 0:
            self.menu_target = (self.generation, self.current_index())
            self.menu.popup(pos)

    def apply_choice(self, callback):
        target, self.menu_target = self.menu_target, None
        if not self.job and not self.exiting and target == (self.generation, self.current_index()):
            self.menu.close()
            callback()

    def start_filter(self):
        self.topics.setCurrentIndex(0)
        self.name.setFocus()

    def t(self,key,default):
        return self.parent().tr("tool.pickler.topic."+key,default)

    def button(self,layout,title,tip,slot):
        b = QPushButton(title)
        b.setAutoDefault(False)
        b.setToolTip(tip)
        b.clicked.connect(slot)
        layout.addWidget(b)
        return b

    def run_task(self,fn,callback):
        if self.job or self.exiting:
            return
        self.job = Task(fn)
        self.callback = callback
        self.job.progress.connect(self.progress)
        self.job.finished.connect(self.poll, Qt.QueuedConnection)
        self.enable()
        start_worker(self.job,self)

    def show_report(self):
        dialog = QDialog(self)
        dialog.resize(860,480)
        dialog.setWindowTitle(self.report.text())
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setToolTip(self.report.toolTip())
        layout.addWidget(listing)
        for path,kind,detail in self.engine.issues:
            reason = detail
            for code in ("file_limit","image_limit","changed"):
                if detail.startswith(code):
                    reason = self.t(code,code) + detail[len(code):]
            listing.addItem(f"{path.name}  ·  {kind}  ·  {reason}")
        for path in self.engine.samples:
            listing.addItem(f"{path.name}  ·  {self.frame_text()}")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def frame_text(self):
        return self.t("frames","First frame only")

    def progress(self,i,total,count,failed):
        self.bar.setRange(0,max(1,total))
        self.bar.setValue(i-1)
        self.report.setText(self.t("report_count","Skipped {n} · animations {a}").format(n=failed,a=len(self.engine.samples)))
        if self.callback == self.discovered:
            self.status.setText(self.t("discover_progress","Exploring {i}/{n} · {k} distinct · {f} skipped").format(
                i=i,n=total,k=count,f=failed))
            return
        self.status.setText(self.t("scanning_i_n_c_candidates_f",'Scanning {i}/{n} · {c} candidates · {f} skipped').format(i=i,n=total,c=count,f=failed))

    def poll(self):
        if not native_done(self.job):
            QTimer.singleShot(25,self,self.poll)
            return
        task,self.job = self.job,None
        task.deleteLater()
        callback, self.callback = self.callback, None
        if not self.exiting:
            self.bar.hide()
            self.report.setText(self.t("report_count","Skipped {n} · animations {a}").format(n=len(self.engine.issues),a=len(self.engine.samples)))
            if hasattr(task,"total"):
                self.total = task.total
            if task.error:
                self.status.setText(self.t("library_changed","Library changed. Scan again.") if task.error == "library_changed" else task.error)
            else:
                callback(task.value)
            self.enable()

    def enable(self):
        free = self.ready and not self.job and not self.exiting
        for w in self.fields+[self.go,self.hits]:
            w.setEnabled(free)
        creating = self.topics.currentIndex() <= 0
        character = bool(self.kind.currentIndex())
        teaching = self.teach.isChecked()
        self.teach.setVisible(teaching or (bool(self.pool) and not self.previous.isChecked()))
        auditing = self.audit.isChecked()
        self.audit.setVisible(auditing or (bool(self.pool) and not teaching and not self.previous.isChecked()))
        self.audit.setEnabled(free)
        if not (auditing and self.finished_test):
            self.status.setToolTip("")
            self.cut.setToolTip(self.normal_cut_tip)
        self.summary_btn.setVisible(auditing and not self.finished_test)
        self.summary_btn.setEnabled(free and bool(self.test_labels))
        self.teach.setEnabled(free and not auditing)
        if auditing:
            self.teach.hide()
        self.learning.setVisible(not creating)
        if free and not creating:
            pos, neg, missing = self.engine.counts.get(self.topics.currentText(), (0,0,0))
            label = self.t("counts","Examples: {pos} positive · {neg} negative").format(pos=pos,neg=neg)
            if missing:
                label += self.t("pending_vectors"," · {n} need rescanning").format(n=missing)
            tip = self.t("counts_tip","Counts do not measure accuracy.")
            report = self.engine.evaluations.get(self.topics.currentText())
            if report and report.state == "active":
                label += self.t("personalized"," · Personalized")
            if report and report.state != "collect":
                tip += "\n" + self.t("validation","Cross-validation on {n} examples per class at {cut}. Balanced accuracy: base {base:.1%}, personalized {new:.1%}.").format(
                    n=report.positive, cut=report.cutoff, base=report.baseline, new=report.learned)
                if report.state == "baseline":
                    tip += "\n" + self.t("base_kept","Base scoring retained.")
            elif report:
                tip += "\n" + self.t("training_need","For comparison, add {p} distinct positives and {n} distinct negatives.").format(
                    p=max(0, MIN_CLASS-report.positive), n=max(0, MIN_CLASS-report.negative))
            self.learning.setToolTip(tip + "\n" + self.learning_tip)
            self.learning.setText(label)
        discovering = bool(self.job and self.callback == self.discovered)
        self.discover_btn.setVisible(creating and not character and not self.job)
        self.discover_btn.setEnabled(free and creating and not character and bool(self.paths or self.library.isChecked()))
        showing = bool(self.rows)
        self.welcome.setVisible(not showing)
        for w in (self.hits,self.image,self.zoom_label,self.zoom):
            w.setVisible(showing)
        if not showing:
            scanning = self.job and (self.callback==self.results or discovering)
            finished = hasattr(self,"seconds")
            title = (self.t("how_scan","Looking for matches…") if scanning else
                     self.t("how_done","No images left to review") if finished else
                     self.t("first","What are you looking for?"))
            self.intro_title.setText(title.upper())
            if finished:
                self.intro_help.setText(self.t("no_examples","No saved examples.") if self.previous.isChecked()
                    else self.t("no_results","No matches. Lower the score or edit the filter."))
            else:
                self.intro_help.setText(self.t("how","Choose Topic or Character.") if creating else
                    self.t("how_saved","Choose a saved filter and a search scope."))
            if teaching:
                self.intro_help.setText(self.t("round_done","No more unlabelled images in this scan. Uncheck Teach filter to see matches."))
            if auditing:
                self.intro_title.setText(self.t("audit_done","Evaluation"))
                self.intro_help.setText(self.t("audit_end","Change the cutoff to compare results or uncheck Evaluate to return.") if self.test_labels else
                                        self.t("audit_empty","No independent labels. Try a larger scan or resume unlabelled images."))
            self.intro_help.setVisible(not scanning)
            self.intro_next.setText(self.t("how_next","Name the filter and describe it.") if creating else
                self.t("why_score","Lower the minimum to see more images."))
            self.intro_next.setVisible(not scanning and not finished and not self.previous.isChecked())
            for label in (self.intro_title,self.intro_help,self.intro_next,self.intro_safe):
                label.setMinimumHeight(label.heightForWidth(460)+3)
        for widget in (self.character_title, self.block, self.condition, self.curate, self.character_help):
            widget.setVisible(character)
        locked = bool(self.reviewed and self.parent().variant_locked(Path(self.reviewed["path"])))
        self.discard_only.setVisible(character)
        self.discard_only.setEnabled(not locked and character and free and self.reviewed is not None
                                     and not self.safe.isChecked() and not self.library.isChecked())
        self.block.setEnabled(free and not creating)
        self.block.setChecked(not creating and self.topics.currentText() in self.engine.blocked)
        searching = free and not self.previous.isChecked()
        self.condition.setVisible(character and self.condition.count()>1 and not self.previous.isChecked())
        self.curate.setVisible(character and bool(self.rows) and not self.previous.isChecked())
        self.block.setVisible(character and not creating)
        self.condition.setEnabled(searching and self.condition.count() > 1)
        self.curate.setEnabled(searching and bool(self.rows))
        ignored = sorted(self.engine.blocked - {self.topics.currentText()})
        self.block_info.setVisible(bool(ignored) and not self.previous.isChecked())
        self.block_info.setText(self.t("blocked_list","Ignored characters: ") + ", ".join(ignored))
        self.kind.setEnabled(free and creating)
        self.library.setEnabled(free and (bool(self.paths) or not self.library.isChecked()) and self.parent()._service is not None)
        self.safe.setEnabled(free and not self.library.isChecked())
        self.new_filter.setVisible(not creating)
        self.new_filter.setEnabled(free and not creating)
        self.edit.setVisible(not creating)
        self.edit.setEnabled(free)
        self.edit.setText(self.t("hide_edit","Hide editor") if self.edit.isChecked() else self.t("edit","Edit filter"))
        self.editor.setVisible(creating or self.edit.isChecked())
        self.topics.setVisible(self.topics.count()>1)
        self.example.setVisible(bool(self.seed) and not self.previous.isChecked())
        self.previous.setVisible(not creating)
        self.library.setVisible(self.parent()._service is not None)
        self.safe.setVisible(not self.library.isChecked())
        self.scope.setVisible(not self.previous.isChecked())
        self.cut.setVisible(not self.previous.isChecked())
        self.stop.setVisible(bool(self.job and (self.callback==self.results or discovering)))
        self.report.setVisible(bool(self.engine.issues or self.engine.samples))
        for w in (self.position,self.forward,self.back):
            w.setVisible(len(self.rows)>PAGE)
        self.name.setVisible(creating)
        self.save_filter.setVisible(creating)
        self.previous.setEnabled(free and not creating)
        self.go.setText(self.t("create_scan","Create and scan") if creating else self.t("save_and_scan","Save and scan"))
        self.mode_hint.setText(self.t("practice_help","Practice saves examples but blocks discard marks.")
            if self.safe.isChecked() else self.t("live_help","Discard marks are enabled. Undoing a mark keeps the example."))
        if self.library.isChecked():
            self.mode_hint.setText(self.t("library_tip","Search indexed images across folders. Votes only, no discard marks."))
        self.report.setEnabled(free and bool(self.engine.samples or self.engine.issues))
        self.back.setEnabled(free and self.page>0)
        self.forward.setEnabled(free and (self.page+1)*PAGE<len(self.rows))
        self.scope.setEnabled(free and not self.previous.isChecked())
        self.cut.setEnabled(free and not self.previous.isChecked())
        self.example.setEnabled(free and bool(self.seed) and not self.previous.isChecked())
        self.stop.setEnabled(bool(self.job and (self.callback==self.results or discovering)))
        self.skip.setEnabled(free and self.hits.currentRow()>=0)
        for b in [self.yes,self.no,self.discard]:
            b.setEnabled(free and self.reviewed is not None and (b != self.discard or not (self.safe.isChecked() or self.library.isChecked())))

        if teaching or auditing:
            self.go.setVisible(False)
            self.safe.setVisible(False)
            self.curate.hide()
            self.edit.setEnabled(False)
            for field in self.fields + [self.discard, self.discard_only, self.block, self.condition, self.curate]:
                field.setEnabled(False)
            self.mode_hint.setText(self.t("round_help","Vote yes or no, or skip. Each new batch uses your votes. Discards are disabled."))
        else:
            self.go.setVisible(True)
        if auditing:
            self.discard_only.setVisible(False)
            self.mode_hint.setText(self.t("audit_help","Right-click to say whether the subject is present. This cannot train the filter or move files."))
            if self.finished_test:
                self.cut.setEnabled(free)
                self.mode_hint.setText(self.t("audit_errors","Only mistakes are shown. Right-click to correct an evaluation label."))
                self.skip.setEnabled(False)
        if locked:
            self.discard.setEnabled(False)
            self.mode_hint.setText(self.parent().tr("tool.pickler.sets.protected","Protected in Similar sets."))

    def loaded(self,data):
        configs,self.general_names = data
        self.names = self.general_names
        self.ready = True
        self.options.addItems(sorted(self.names))
        self.options.completer().setFilterMode(Qt.MatchContains)
        self.options.setCurrentIndex(-1)
        self.topics.addItem(self.t("new_topic",'New topic'))
        for config in configs:
            self.topics.addItem(config[0],config)
            if config[0] not in self.engine.profiles:
                self.condition.addItem(config[0],config[0])
        self.example.setChecked(bool(self.seed and self.from_image))
        self.status.setText(self.t("choose_tags_or_use_an_example",'Choose tags or use an example. Only general WD tags contribute to similarity.'))

    def choose(self):
        self.edit.setChecked(False)
        self.condition.setCurrentIndex(0)
        self.previous.setChecked(False)
        self.options.setCurrentIndex(-1)
        self.options.clearEditText()
        self.clear_hits()
        name,tags,note,cut = self.topics.currentData() or ("","[]","",35)
        self.kind.setCurrentIndex(int(name in self.engine.profiles))
        self.name.setText(name)
        self.note.setText(note)
        self.tags.setText(", ".join(json.loads(tags)))
        self.cut.setValue(cut)
        self.example.setChecked(False)
        if name:
            self.status.setText(self.t("saved_help","Select the scope and choose Save and scan."))
        else:
            self.status.setText(self.t("choose_tags_or_use_an_example","Name the filter and add tags or a positive example."))

    def change_scope(self, library):
        self.scope.blockSignals(True)
        self.scope.clear()
        if library:
            self.safe.setChecked(True)
        for n in (50, 200, 0):
            if not library and n and n >= len(self.paths):
                continue
            if library and not n:
                text = self.t("all_indexed","All indexed images")
            elif n:
                text = self.t("sample","Sample · {n}").format(n=n)
            else:
                text = self.t("all","Full set · {n}").format(n=len(self.paths))
            self.scope.addItem(text, n)
        self.scope.blockSignals(False)
        if hasattr(self, "fields"):
            self.clear_hits()

    def change_kind(self, character):
        self.condition.setCurrentIndex(0)
        self.clear_hits()
        self.tags.clear()
        self.options.clear()
        self.names = self.engine.characters if character else self.general_names
        self.options.lineEdit().setPlaceholderText(self.t("find_character","Find character…") if character else self.t("find","Find tag…"))
        self.options.addItems(sorted(self.names))
        self.options.setCurrentIndex(-1)
        self.options.clearEditText()
        if character:
            self.status.setText(self.t("character_hint","Choose a character or use a reference. Confirm examples from different artists to refine the profile."))

    def start_discovery(self):
        if self.job or self.exiting or self.discovery_dialog or self.topics.currentIndex()!=0 or self.kind.currentIndex():
            return
        self.discovery_cancelled = False
        library,limit = self.library.isChecked(),self.scope.currentData()
        service,paths = self.parent()._service,self.paths
        self.clear_hits()
        self.bar.setRange(0,0)
        self.bar.show()
        self.status.setText(self.t("discover_start","Preparing the selected sample…"))
        def analyze(job):
            stop = job.isInterruptionRequested
            inputs = library_images(service,limit,stop) if library else sample_paths(paths,limit)
            if inputs is None or stop():
                return None
            return discover(self.engine,inputs,stop,job.progress.emit)
        self.run_task(analyze,self.discovered)

    def discovered(self,report):
        if report is None or self.discovery_cancelled:
            self.status.setText(self.t("discover_cancel","Stopped. Cached work is kept and the draft is unchanged."))
            return
        summary = self.t("discover_summary","Unique {n} · Duplicates {d} · Blocked {b} · Skipped {f}").format(
            n=report.unique,d=report.duplicates,b=report.blocked,f=report.failed)
        if not report.themes:
            self.status.setText(summary+" · "+self.t("discover_none","No recurring tags. Try a larger sample."))
            return
        self.status.setText(summary)
        dialog = self.discovery_dialog = DiscoveryDialog(self,report,self.discovery_loader)
        def closed(code):
            self.discovery_dialog = None
            if self.exiting or not code or not dialog.chosen:
                return
            tag = dialog.chosen
            tags = [v.strip() for v in self.tags.text().split(",") if v.strip()]
            if "except:"+tag in tags:
                self.status.setText(self.t("discover_excluded","Remove the exclusion for {tag} before adding it.").format(tag=tag))
                return
            if tag not in tags:
                tags.append(tag)
                self.tags.setText(", ".join(tags))
            if not self.name.text().strip() and self.topics.findText(tag)<0:
                self.name.setText(tag)
            self.status.setText(self.t("discover_draft","Review {tag} in the draft before saving.").format(tag=tag))
        dialog.finished.connect(closed)
        dialog.open()

    def describe_filter(self):
        description, ok = QInputDialog.getText(self, self.describe.text(),
            self.t("describe_prompt","Describe the subject and exceptions. Only this text goes to the local model."))
        if not ok or not description.strip():
            return
        names = set(self.names)
        character = bool(self.kind.currentIndex())
        self.status.setText(self.t("suggesting","Asking the local model for tags…"))
        def suggest(_):
            result = suggest_tags(description,names,character)
            if result is None:
                return basic_tags(description,names,character), None
            return result
        self.run_task(suggest, self.suggested)

    def suggested(self, result):
        if result is None:
            self.status.setText(self.t("no_model","No valid reply. Check the model in Settings."))
            return
        tags, unknown = result
        if tags:
            self.clear_hits()
            current = [t.strip() for t in self.tags.text().split(",") if t.strip()]
            self.tags.setText(", ".join(dict.fromkeys(current + tags)))
        message = self.t("suggest_review","Review the suggested tags before saving.") if tags else self.t("no_tags","No matching tags. Try a reference image.")
        if unknown is None:
            message = self.t("basic_mode","Basic vocabulary only. Check the model in Settings.") + " " + message
        if unknown:
            message += " " + self.t("ignored","Ignored: ") + ", ".join(unknown)
        self.status.setText(message)

    def add_tag(self, exclude=False):
        tag = self.options.currentText().strip()
        if tag in self.names:
            self.clear_hits()
            if exclude:
                tag = "except:" + tag
            self.tags.setText((self.tags.text().strip(", ") + ", " + tag).lstrip(", "))

    def clear_hits(self):
        self.audit.blockSignals(True)
        self.audit.setChecked(False)
        self.audit.blockSignals(False)
        self.test_rows, self.test_labels = [], {}
        self.finished_test = False
        self.audit_choices(False)
        self.teach.blockSignals(True)
        self.teach.setChecked(False)
        self.teach.blockSignals(False)
        self.deferred.clear()
        self.ticket = self.reviewed = None
        self.generation += 1
        self.thumb_queue.clear()
        self.pool = []
        self.page = 0
        self.position.clear()
        self.hits.clear()
        self.image.clear()
        self.status.clear()
        if hasattr(self,'seconds'):
            del self.seconds
        self.rows = []
        self.enable()

    def scan(self, save_only=False):
        if self.teach.isChecked() or self.audit.isChecked():
            return
        name = self.name.text().strip()
        tags = list(dict.fromkeys(t.strip() for t in self.tags.text().split(",") if t.strip()))
        bad = [t for t in tags if t.removeprefix("except:") not in self.names
               or "except:" + t in tags]
        if not name:
            self.status.setText(self.t("missing_name","Enter a name for the new filter."))
            self.name.setFocus()
            return
        if bad:
            self.status.setText(self.t("enter_a_name_and_check_unknown",'Enter a name and check unknown tags: ')+", ".join(bad))
            return
        existing = self.topics.findText(name)
        if existing == 0 or (existing > 0 and self.topics.currentIndex() != existing):
            self.status.setText(self.t("select_the_existing_topic_or_change",'Select the existing topic or change its name'))
            return
        self.active = name
        self.config = (name,tags,self.note.text(),self.cut.value())
        previous = self.previous.isChecked()
        seed = self.seed if self.example.isChecked() and not previous else None
        if existing < 0 and not any(not t.startswith("except:") for t in tags) and not seed:
            self.status.setText(self.t("add_a_tag_or_positive_example",'Add a tag or positive example'))
            return
        self.clear_hits()
        paths = self.paths if previous else sample_paths(self.paths,self.scope.currentData())
        self.save_only = save_only
        if save_only:
            paths = ()
        self.total = len(paths)
        self.started = monotonic()
        self.bar.setRange(0, max(1,self.total))
        self.bar.setValue(0)
        self.bar.show()
        config = self.config
        library = self.library.isChecked() and not save_only
        service = self.parent()._service
        limit = 0 if previous else self.scope.currentData()
        character = bool(self.kind.currentIndex())
        required = self.condition.currentData() if character and not save_only else None
        if library:
            self.bar.setRange(0,0)
            self.status.setText(self.t("reading_library","Reading the library index…"))

        def analyze(job):
            inputs = library_images(service, limit, job.isInterruptionRequested) if library else paths
            if inputs is None:
                return "cancelled_before_save"
            job.total = len(inputs)
            return self.engine.scan(config,inputs,seed,job.isInterruptionRequested,
                job.progress.emit,previous,collect_all=True,character=character,required_topic=required)
        self.run_task(analyze,self.results)

    def results(self,result):
        if result == "cancelled_before_save":
            self.status.setText(self.t("cancelled_library","Stopped before saving the filter."))
            return
        name,tags,note,cut = self.config
        config = (name,json.dumps(tags),note,cut)
        self.topics.blockSignals(True)
        i = self.topics.findText(name)
        if i<0:
            self.topics.addItem(name,config)
            if name not in self.engine.profiles:
                self.condition.addItem(name,name)
            i = self.topics.count()-1
        self.topics.setItemData(i,config)
        self.topics.setCurrentIndex(i)
        self.topics.blockSignals(False)
        self.example.setChecked(False)
        self.edit.setChecked(result=="seed")
        if result is None:
            self.status.setText(self.t("stopped_scan_again_to_reuse_saved",'Stopped. Scan again to reuse saved work.'))
            return
        if result=="seed":
            self.status.setText(self.t("add_a_tag_or_positive_example",'Add a tag or positive example'))
            return
        if self.save_only:
            self.status.setText(self.t("saved","Filter saved: {name}").format(name=name))
            return
        self.pool,self.failed,self.count = result
        self.seconds = monotonic()-self.started
        self.refilter()

    def audit_choices(self, on):
        for w in self.vote_guide:
            w.setVisible(not on)
        for i, action in enumerate((self.yes,self.no)):
            text, tip = self.original_choices[i]
            if on:
                text = self.t("positive","Present") if not i else self.t("negative","Absent")
                tip = self.t("audit_label","Save this evaluation only. No training or file actions.")
            action.setText(text)
            action.setToolTip(tip)
        self.discard.setVisible(not on)

    def toggle_audit(self, on):
        self.audit_choices(on)
        self.finished_test = False
        self.test_rows, self.test_labels = [], {}
        if not on:
            self.refilter()
            return
        self.safe.setChecked(True)
        self.edit.setChecked(False)
        self.rows = []
        self.render_page()
        self.status.setText(self.t("audit_loading","Preparing blind review…"))
        name, pool, cut = self.active, self.pool, self.cut.value()
        def prepare(_):
            rows, labels = self.engine.evaluation(name,pool)
            sample, strata = balanced(rows,cut)
            shown = {r[2] for r in sample}
            return sample, strata, {k:v for k,v in labels.items() if k in shown}
        def loaded(result):
            self.test_rows,self.test_strata,self.test_labels = result
            self.rows = [r for r in self.test_rows if r[2] not in self.test_labels]
            self.audit_status()
        self.run_task(prepare,loaded)

    def finish_audit(self):
        if self.audit.isChecked() and not self.job:
            self.finished_test = True
            self.audit_status()

    def audit_status(self, local=0):
        if self.rows and not self.finished_test:
            self.status.setText(self.t("audit_progress","Blind review · {done}/{total} labelled · {left} remaining").format(
                done=len(self.test_labels),total=len(self.test_rows),left=len(self.rows)))
        else:
            self.finished_test = True
            stats,self.rows = evaluate(self.test_rows,self.test_labels,self.cut.value())
            self.status.setToolTip(self.t("metrics_tip",
                "Precision: {tp} of {predicted} matches were correct. Recall: {tp} of {actual} actual cases were found. A dash means no denominator.").format(
                    tp=stats["tp"], predicted=stats["tp"]+stats["fp"], actual=stats["tp"]+stats["fn"]))
            self.cut.setToolTip(self.t("test_cut_tip","Try a different cutoff on the same scores. This does not save or train the filter."))
            for key,value in estimate(self.test_strata,self.test_labels,self.cut.value()).items():
                stats[key] = "—" if value is None else "{:.0%} ({:.0f}–{:.0f})".format(value[0],value[1]*100,value[2]*100)
            self.status.setText(self.t("audit_summary","Reviewed {done}/{total} · cutoff {cut} · TP {tp} · TN {tn} · FP {fp} · FN {fn} · precision {precision} · recall {recall}").format(
                done=len(self.test_labels),total=len(self.test_rows),cut=self.cut.value(),**stats))
        self.render_page(local)

    def refresh_round(self):
        if self.job or self.exiting or not hasattr(self,"seconds"):
            return
        if self.teach.isChecked():
            self.safe.setChecked(True)
            self.edit.setChecked(False)
        self.rows = []
        self.render_page()
        self.status.setText(self.t("updating","Updating scores from saved examples…"))
        config = (*self.config[:3], self.cut.value())
        pool, deferred = self.pool, self.deferred.copy()
        def done(result):
            if result is None:
                return
            self.pool, batch = result
            if self.teach.isChecked():
                self.rows = batch
                self.render_page()
                self.round_status()
            else:
                self.refilter()
        self.run_task(lambda job: self.engine.review_round(config,pool,deferred,job.isInterruptionRequested),done)

    def round_status(self):
        self.status.setText(self.t("round_status","{n} left in this batch · cutoff {cut} · includes scores below the cutoff").format(
            n=len(self.rows), cut=self.cut.value()))

    def refilter(self):
        if self.audit.isChecked() and self.finished_test and not self.job:
            self.page = 0
            self.audit_status()
            return
        if self.teach.isChecked() or self.audit.isChecked():
            return
        if not hasattr(self, "seconds"):
            return
        self.rows = [r for r in self.pool if self.previous.isChecked() or r[0] >= self.cut.value() / 100]
        self.page = 0
        self.render_page()
        self.status.setText(self.t("summary","{name} · {n} candidates / {total} files · {failed} skipped · {seconds:.1f} s · adjust the score or rescan after feedback").format(
            name=self.active,n=len(self.rows),total=self.total,failed=self.failed,seconds=self.seconds))

        if self.engine.ignored:
            self.status.setText(self.status.text() + self.t("blocked_count"," · {n} ignored by character").format(n=self.engine.ignored))

    def change_page(self,delta):
        self.page += delta
        self.render_page()

    def review_tip(self, score, path):
        if self.audit.isChecked():
            if self.finished_test:
                if score < self.cut.value()/100:
                    help_text = self.t("miss_tip","You marked it present but the score fell below the cutoff. Right-click to correct your label.")
                else:
                    help_text = self.t("false_alarm_tip","You marked it absent but the score reached the cutoff. Right-click to correct your label.")
            else:
                help_text = self.t("audit_help","Right-click to evaluate without training or moving files.")
        elif self.teach.isChecked():
            help_text = self.t("learn_tile_tip","Right-click to teach the filter. Skipping saves no vote.")
        elif self.previous.isChecked():
            help_text = self.t("previous_tip","Right-click to correct the saved example.")
        else:
            help_text = self.hits.toolTip()
        if Path(path) in self.engine.samples:
            help_text += "\n" + self.frame_text()
        return help_text + "\n" + str(path)

    def render_page(self, local=0):
        self.generation += 1
        self.thumb_queue.clear()
        self.ticket = self.reviewed = None
        self.image.clear()
        self.image.setToolTip("")
        self.hits.blockSignals(True)
        self.hits.clear()
        pages = (len(self.rows)+PAGE-1)//PAGE
        self.page = min(self.page,max(0,pages-1))
        self.position.setText(f"{self.page+1 if pages else 0} / {pages}")
        start = self.page*PAGE
        for i,(score,path,_,identity) in enumerate(self.rows[start:start+PAGE]):
            text = f"{score*100:.1f}"
            if self.teach.isChecked():
                text = ("↓ " if score < self.cut.value() / 100 else "↑ ") + text
            if self.previous.isChecked():
                text = self.t("positive","Present") if score else self.t("negative","Absent")
            if self.audit.isChecked():
                text = self.t("blind","Unlabelled")
                if self.finished_test:
                    text = self.t("miss","False negative") if score < self.cut.value() / 100 else self.t("false_alarm","False positive")
            if path in self.engine.samples:
                text += "  ▶"
            self.hits.addItem(text)
            self.hits.item(i).setToolTip(self.review_tip(score,path))
            key = (path,identity)
            if key in self.icons:
                self.hits.item(i).setIcon(self.icons[key])
            else:
                self.thumb_queue.append((self.generation,i,path,identity))
        self.hits.blockSignals(False)
        if self.hits.count():
            self.hits.setCurrentRow(min(local,self.hits.count()-1))
        self.next_thumb()
        self.enable()

    def next_thumb(self):
        if self.exiting or self.thumb_ticket is not None or not self.thumb_queue:
            return
        self.requested = self.thumb_queue.pop(0)
        self.thumb_ticket = self.thumbs.request(str(self.requested[2]))

    def thumb_ready(self,ticket,value,error):
        if self.exiting or ticket!=self.thumb_ticket:
            return
        self.thumb_ticket = None
        generation,i,path,identity = self.requested
        if (generation==self.generation and not error and value and value["identity"]==identity
                and not value["image"].isNull()):
            scaled = value["image"].scaled(self.hits.iconSize(),Qt.KeepAspectRatio,Qt.SmoothTransformation)
            if len(self.icons)>=48:
                self.icons.pop(next(iter(self.icons)))
            self.icons[path,identity] = QIcon(QPixmap.fromImage(scaled))
            self.hits.item(i).setIcon(self.icons[path,identity])
        elif generation == self.generation:
            self.hits.item(i).setData(Qt.UserRole, self.t("no_thumb","No preview"))
        self.next_thumb()

    def current_index(self):
        return self.page*PAGE + self.hits.currentRow()

    def select(self,i):
        self.ticket = self.reviewed = None
        self.image.clear()
        if i>=0 and self.current_index()<len(self.rows) and not self.exiting:
            i = self.current_index()
            self.ticket = self.preview.request(str(self.rows[i][1]))
        self.enable()

    def show_image(self,ticket,value,error):
        if self.exiting or ticket!=self.ticket:
            return
        if error or not value or value["image"].isNull() or value["identity"]!=self.rows[self.current_index()][3]:
            self.image.setText(self.t("unavailable_or_changed_rescan",'Unavailable or changed. Rescan.'))
            return
        self.image.setToolTip(self.review_tip(self.rows[self.current_index()][0],value["path"]))
        self.image.setPixmap(QPixmap.fromImage(value["image"]).scaled(self.image.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))
        self.reviewed = value
        self.enable()

    def vote(self,v,discard=False):
        if (not self.reviewed or self.job or self.hits.currentRow() < 0
                or (discard and (self.safe.isChecked() or self.library.isChecked() or self.teach.isChecked()))):
            return
        _,path,sha,_ = self.rows[self.current_index()]
        value = self.reviewed
        if Path(value["path"]) != path or (discard and self.parent().variant_locked(path)):
            return
        if self.audit.isChecked():
            if discard or v not in (0,1):
                return
            name = self.active
            def labelled(_):
                self.test_labels[sha] = v
                if self.finished_test:
                    self.audit_status()
                else:
                    self.advance()
            self.run_task(lambda _: self.engine.record_evaluation(name,sha,v),labelled)
            return
        def saved(_):
            if discard:
                self.parent().stage_topic(path,value)
                self.paths = tuple(p for p in self.paths if p!=path)
                if self.seed and path==self.seed[0]:
                    self.seed = None
                    self.example.setChecked(False)
            self.advance()
        if v is None and discard:
            saved(None)
        else:
            self.run_task(lambda _:self.engine.vote(self.active,sha,v),saved)

    def advance(self):
        i = self.hits.currentRow()
        if i<0:
            return
        if self.audit.isChecked():
            if not self.finished_test:
                self.rows.pop(self.current_index())
                self.audit_status(i)
            return
        removed = self.rows.pop(self.current_index())
        if self.teach.isChecked():
            self.deferred.add(removed[2])
            if not self.rows:
                self.refresh_round()
            else:
                self.render_page(i)
                self.round_status()
            return
        self.pool.remove(removed)
        self.render_page(i)
        self.status.setText(self.t("remaining","{name} · {n} remaining · rescan to update scores").format(name=self.active,n=len(self.rows)))

    def cancel(self):
        if self.job:
            if self.callback == self.discovered:
                self.discovery_cancelled = True
            self.job.requestInterruption()

    def reject(self):
        if self.exiting:
            return
        if self.discovery_dialog:
            self.discovery_dialog.reject()
            QTimer.singleShot(40,self,self.reject)
            return
        if self.job and self.callback not in (self.results,self.discovered):
            self.job.requestInterruption()
            QTimer.singleShot(40,self,self.reject)
            return
        self.exiting = True
        self.cancel()
        self.thumbs.close()
        self.preview.close()
        self.finish_close()

    def finish_close(self):
        if self.job or not self.preview.shutdown_ready() or not self.thumbs.shutdown_ready():
            QTimer.singleShot(30,self,self.finish_close)
        else:
            self.engine.close()
            super().reject()

    def closeEvent(self,event):
        event.ignore()
        self.reject()
