"""Manual topic review. No file operations are performed by this dialog."""
import json
from pathlib import Path
import random
from time import monotonic
from PySide6.QtCore import Qt, QThread, QTimer, Signal, QSize
from PySide6.QtGui import QPixmap, QIcon
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QSpinBox, QListWidget, QCheckBox, QSizePolicy, QListView, QProgressBar)

from core.visual_topics import TopicIndex, reduced_frame
from core.image_preview import ImagePreview, _identity
from core.metadata.bundle import MetadataBundle
from core.native_threads import native_done, start_worker
from core.components.ui_roles import primary


PAGE = 12


def sample_paths(paths, limit):
    if not limit or len(paths) <= limit:
        return paths
    # Nested reproducible samples for comparisons on the same ordered set.
    rng = random.Random(20261224)
    indices = rng.sample(range(len(paths)), min(200, len(paths)))[:limit]
    return tuple(paths[i] for i in sorted(indices))


def sampled_preview(path, metadata, cancel, loader, samples):
    sample = samples.get(Path(path))
    if sample is None:
        try:
            result = loader(path,metadata,cancel)
            if not result or not result["image"].isNull() or cancel.is_set():
                return result
        except ValueError as exc:
            if str(exc) != "preview_pixel_limit":
                raise
        sample = ((0,),1)
    from PIL import Image
    from PySide6.QtGui import QImage, QPainter
    before = _identity(path)
    if not before or before[2] > 256*1024**2:
        raise ValueError("preview_file_limit")
    plan,total = sample
    with Image.open(path) as image:
        width,height = image.size
        scale = min(1, 1350/width, 1500/(height*len(plan)))
        w,h = max(1,round(width*scale)),max(1,round(height*scale))
        strip = QImage(w,h*len(plan),QImage.Format_RGBA8888)
        strip.fill(Qt.transparent)
        painter = QPainter(strip)
        try:
            for i,frame in enumerate(plan):
                if cancel.is_set():
                    return None
                image.seek(frame)
                pic = reduced_frame(image, max(w,h)).resize((w,h)).convert("RGBA")
                raw = pic.tobytes()
                painter.drawImage(0,i*h,QImage(raw,w,h,w*4,QImage.Format_RGBA8888))
        finally:
            painter.end()
    if before is None or _identity(path)!=before:
        raise ValueError("changed")
    return dict(path=path,image=strip,identity=before,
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


class TopicDialog(QDialog):
    def __init__(self, parent, paths, seed, loader, from_image=False, index=None):
        super().__init__(parent)
        self.engine = index or TopicIndex()
        self.paths, self.seed = paths, seed
        self.reviewed = None
        self.job = None
        self.exiting = False
        self.ticket = None
        self.rows = []
        engine_ref = self.engine
        def preview_loader(path,metadata,cancel):
            return sampled_preview(path,metadata,cancel,loader,engine_ref.samples)
        self.preview = ImagePreview(lambda _: MetadataBundle(), self, loader=preview_loader)
        self.preview.result.connect(self.show_image)
        self.setWindowTitle(self.t("visual_topics",'Visual topics'))
        self.resize(1170, 780)
        self.page = 0
        self.pool = []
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
        self.topics = QComboBox()
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.name.setPlaceholderText(self.t("topic_name",'Topic name'))
        self.note = QLineEdit()
        self.note.setPlaceholderText(self.t("notes_and_exceptions_for_your_reference",'Notes and exceptions (for your reference)'))
        for w, tip in [(self.topics,self.t("choose_a_saved_filter_or_create",'Choose a saved filter or create one')),
                       (self.name,self.t("a_different_name_saves_a_separate",'A different name saves a separate filter')),
                       (self.note,self.t("notes_are_not_interpreted_by_the",'Notes are not interpreted by the model'))]:
            controls.addWidget(w, 1)
            w.setToolTip(tip)
        line = QHBoxLayout()
        layout.addLayout(line)
        self.options = QComboBox()
        self.options.setEditable(True)
        self.options.setInsertPolicy(QComboBox.NoInsert)
        self.options.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.options.setMinimumContentsLength(16)
        self.options.setToolTip(self.t("search_general_wd_tags_in_english",'Search general WD tags in English'))
        line.addWidget(self.options)
        self.button(line,self.t("add",'Add'),self.t("match_any_listed_tag",'Match any listed tag'),self.add_tag)
        self.tags = QLineEdit()
        self.tags.setPlaceholderText(self.t("optional_tags_comma_separated",'Optional tags, comma-separated'))
        self.tags.setToolTip(self.t("use_exact_wd_names_or_leave",'Use exact WD names or leave blank with an example'))
        line.addWidget(self.tags,1)
        self.cut = QSpinBox()
        self.cut.setRange(0,100)
        self.cut.setPrefix(self.t("minimum_score",'Minimum score  '))
        self.cut.setToolTip(self.t("lower_for_more_results_this_is",'Lower for more results. This is not a probability.'))
        line.addWidget(self.cut)
        self.example = QCheckBox(self.t("use_current_image_as_a_positive",'Use current image as a positive example'))
        self.example.setToolTip(self.t("saves_an_example_for_this_topic",'Saves an example for this topic when scanning'))
        filters = QHBoxLayout()
        layout.addLayout(filters)
        filters.addWidget(self.example)
        self.previous = QCheckBox(self.t("previous","Review saved examples"))
        self.previous.setToolTip(self.t("previous_tip","Show prior votes in this set to correct them. Ignores the minimum score."))
        filters.addWidget(self.previous)
        self.previous.toggled.connect(self.clear_hits)
        if seed:
            self.example.setText(self.example.text() + "  ·  " + seed[0].name.replace("&","&&"))
        scope = QHBoxLayout()
        layout.addLayout(scope)
        self.scope = QComboBox()
        for n in (50, 200, 0):
            if n and n >= len(paths):
                continue
            text = self.t("sample", "Sample · {n}") if n else self.t("all", "Full set · {n}")
            self.scope.addItem(text.format(n=min(n or len(paths),len(paths))), n)
            if n and n >= len(paths):
                break
        self.scope.setToolTip(self.t("scope_tip","Repeatable sample of the loaded set. Saved examples remain available across sets."))
        self.scope.currentIndexChanged.connect(self.clear_hits)
        scope.addWidget(self.scope)
        self.safe = QCheckBox(self.t("safe","Practice · no discard marks"))
        self.safe.setChecked(True)
        self.safe.setToolTip(self.t("safe_tip","Save feedback only. Existing Pickler marks are unaffected."))
        self.safe.toggled.connect(self.enable)
        scope.addWidget(self.safe)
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
        self.hits = QListWidget()
        self.hits.setToolTip(self.t("select_a_candidate_to_verify_it",'Select a candidate to verify it'))
        self.hits.currentRowChanged.connect(self.select)
        self.hits.setViewMode(QListView.IconMode)
        self.hits.setMovement(QListView.Static)
        self.hits.setResizeMode(QListView.Adjust)
        self.hits.setIconSize(QSize(130, 116))
        self.hits.setGridSize(QSize(148, 148))
        self.hits.setUniformItemSizes(True)
        self.hits.setSpacing(3)
        body.addWidget(self.hits, 3)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        body.addWidget(self.image, 2)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.yes = self.button(actions,self.t("present_keep",'Present · keep'),self.t("teach_a_positive_example_without_moving",'Teach a positive example without moving the file'),lambda:self.vote(1))
        self.no = self.button(actions,self.t("false_positive",'False positive'),self.t("teach_a_negative_example_for_this",'Teach a negative example for this topic'),lambda:self.vote(0))
        self.discard = self.button(actions,self.t("present_mark_discard",'Present · mark discard'),self.t("save_a_positive_and_stage_in",'Save a positive and stage in Pickler. Applying or closing Pickler moves it.'),lambda:self.vote(1,True))
        self.skip = self.button(actions,self.t("skip",'Skip'),self.t("leave_undecided_for_next_scan",'Leave undecided for next scan'),self.advance)
        actions.addStretch()
        self.stop = self.button(actions,self.t("stop",'Stop'),self.t("stop_after_the_current_image_and",'Stop after the current image and keep cached work'),self.cancel)
        self.go = self.button(actions,self.t("save_and_scan",'Save and scan'),self.t("rank_still_images_locally_excludes_archives",'Rank still images locally. Excludes archives and previous examples.'),self.scan)
        primary(self.go)
        self.fields = [self.scope,self.topics,self.name,self.note,self.options,self.tags,self.cut,self.example,self.previous,line.itemAt(1).widget()]
        self.topics.currentIndexChanged.connect(self.choose)
        for field in (self.name, self.tags):
            field.textEdited.connect(self.clear_hits)
        self.cut.valueChanged.connect(self.refilter)
        self.ready = False
        self.from_image = from_image
        self.run_task(lambda _: self.engine.setup(),self.loaded)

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
        for path,(frames,total) in self.engine.samples.items():
            listing.addItem(f"{path.name}  ·  {self.frame_text(frames,total)}")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def frame_text(self,frames,total):
        return self.t("frames","Sampled frames {frames} of {total}").format(
            frames=", ".join(str(i+1) for i in frames),total=total)

    def progress(self,i,total,count,failed):
        self.bar.setValue(i-1)
        self.report.setText(self.t("report_count","Skipped {n} · animations {a}").format(n=failed,a=len(self.engine.samples)))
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
            if task.error:
                self.status.setText(task.error)
            else:
                callback(task.value)
            self.enable()

    def enable(self):
        free = self.ready and not self.job and not self.exiting
        for w in self.fields+[self.go,self.hits]:
            w.setEnabled(free)
        self.report.setEnabled(free and bool(self.engine.samples or self.engine.issues))
        self.back.setEnabled(free and self.page>0)
        self.forward.setEnabled(free and (self.page+1)*PAGE<len(self.rows))
        self.scope.setEnabled(free and not self.previous.isChecked())
        self.cut.setEnabled(free and not self.previous.isChecked())
        self.example.setEnabled(free and bool(self.seed) and not self.previous.isChecked())
        self.stop.setEnabled(bool(self.job and self.callback == self.results))
        self.skip.setEnabled(free and self.hits.currentRow()>=0)
        for b in [self.yes,self.no,self.discard]:
            b.setEnabled(free and self.reviewed is not None and (b != self.discard or not self.safe.isChecked()))

    def loaded(self,data):
        configs,self.names = data
        self.ready = True
        self.options.addItems(sorted(self.names))
        self.options.completer().setFilterMode(Qt.MatchContains)
        self.options.setCurrentIndex(-1)
        self.topics.addItem(self.t("new_topic",'New topic'))
        for config in configs:
            self.topics.addItem(config[0],config)
        self.example.setChecked(bool(self.seed and self.from_image))
        self.status.setText(self.t("choose_tags_or_use_an_example",'Choose tags or use an example. Only general WD tags contribute to similarity.'))

    def choose(self):
        self.clear_hits()
        name,tags,note,cut = self.topics.currentData() or ("","[]","",35)
        self.name.setText(name)
        self.note.setText(note)
        self.tags.setText(", ".join(json.loads(tags)))
        self.cut.setValue(cut)
        self.example.setChecked(False)
        self.previous.setChecked(False)

    def add_tag(self):
        tag = self.options.currentText().strip()
        if tag in self.names:
            self.clear_hits()
            self.tags.setText((self.tags.text().strip(", ") + ", " + tag).lstrip(", "))

    def clear_hits(self):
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

    def scan(self):
        name = self.name.text().strip()
        tags = list(dict.fromkeys(t.strip() for t in self.tags.text().split(",") if t.strip()))
        bad = [t for t in tags if t not in self.names]
        if not name or bad:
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
        if existing < 0 and not tags and not seed:
            self.status.setText(self.t("add_a_tag_or_positive_example",'Add a tag or positive example'))
            return
        self.clear_hits()
        paths = self.paths if previous else sample_paths(self.paths,self.scope.currentData())
        self.total = len(paths)
        self.started = monotonic()
        self.bar.setRange(0, max(1,self.total))
        self.bar.setValue(0)
        self.bar.show()
        config = self.config
        self.run_task(lambda job:self.engine.scan(config,paths,seed,job.isInterruptionRequested,
                                                 job.progress.emit,previous,collect_all=True),self.results)

    def results(self,result):
        name,tags,note,cut = self.config
        config = (name,json.dumps(tags),note,cut)
        self.topics.blockSignals(True)
        i = self.topics.findText(name)
        if i<0:
            self.topics.addItem(name,config)
            i = self.topics.count()-1
        self.topics.setItemData(i,config)
        self.topics.setCurrentIndex(i)
        self.topics.blockSignals(False)
        self.example.setChecked(False)
        if result is None:
            self.status.setText(self.t("stopped_scan_again_to_reuse_saved",'Stopped. Scan again to reuse saved work.'))
            return
        if result=="seed":
            self.status.setText(self.t("add_a_tag_or_positive_example",'Add a tag or positive example'))
            return
        self.pool,self.failed,self.count = result
        self.seconds = monotonic()-self.started
        self.refilter()

    def refilter(self):
        if not hasattr(self, "seconds"):
            return
        self.rows = [r for r in self.pool if self.previous.isChecked() or r[0]*100 >= self.cut.value()]
        self.page = 0
        self.render_page()
        self.status.setText(self.t("summary","{name} · {n} candidates / {total} files · {failed} skipped · {seconds:.1f} s · adjust the score or rescan after feedback").format(
            name=self.active,n=len(self.rows),total=self.total,failed=self.failed,seconds=self.seconds))

    def change_page(self,delta):
        self.page += delta
        self.render_page()

    def render_page(self, local=0):
        self.generation += 1
        self.thumb_queue.clear()
        self.ticket = self.reviewed = None
        self.image.clear()
        self.hits.blockSignals(True)
        self.hits.clear()
        pages = (len(self.rows)+PAGE-1)//PAGE
        self.page = min(self.page,max(0,pages-1))
        self.position.setText(f"{self.page+1 if pages else 0} / {pages}")
        start = self.page*PAGE
        for i,(score,path,_,identity) in enumerate(self.rows[start:start+PAGE]):
            text = f"{score*100:.1f}"
            if self.previous.isChecked():
                text = self.t("positive","Present") if score else self.t("negative","Absent")
            if path in self.engine.samples:
                text += "  ▶"
            self.hits.addItem(text)
            self.hits.item(i).setToolTip(str(path))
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
        sample = self.engine.samples.get(Path(value["path"]))
        self.image.setToolTip(self.frame_text(*sample) if sample else str(value["path"]))
        self.image.setPixmap(QPixmap.fromImage(value["image"]).scaled(self.image.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))
        self.reviewed = value
        self.enable()

    def vote(self,v,discard=False):
        if not self.reviewed or self.job or (discard and self.safe.isChecked()):
            return
        _,path,sha,_ = self.rows[self.current_index()]
        value = self.reviewed
        def saved(_):
            if discard:
                self.parent().stage_topic(path,value)
                self.paths = tuple(p for p in self.paths if p!=path)
                if self.seed and path==self.seed[0]:
                    self.seed = None
                    self.example.setChecked(False)
            self.advance()
        self.run_task(lambda _:self.engine.vote(self.active,sha,v),saved)

    def advance(self):
        i = self.hits.currentRow()
        if i<0:
            return
        removed = self.rows.pop(self.current_index())
        self.pool.remove(removed)
        self.render_page(i)
        self.status.setText(self.t("remaining","{name} · {n} remaining · rescan to update scores").format(name=self.active,n=len(self.rows)))

    def cancel(self):
        if self.job:
            self.job.requestInterruption()

    def reject(self):
        if self.exiting:
            return
        if self.job and self.callback != self.results:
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
            super().reject()

    def closeEvent(self,event):
        event.ignore()
        self.reject()
