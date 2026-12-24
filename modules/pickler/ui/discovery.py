"""Read-only topic browser. Only explicit acceptance returns a WD tag to the editor."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QVBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QSizePolicy, QCheckBox)
from core.components.ui_roles import hint, primary
from core.image_preview import ImagePreview
from core.metadata.bundle import MetadataBundle


class DiscoveryDialog(QDialog):
    def __init__(self, parent, report, loader):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        t = self.t = parent.t
        self.report = report
        self.chosen = None
        self.closing = False
        self.preview = ImagePreview(lambda _: MetadataBundle(),self,loader=loader)
        self.preview.result.connect(self.delivered)
        self.ticket = None
        self.queue = []
        self.setWindowTitle(t("discover","Discover topics"))
        screen = self.screen().availableGeometry()
        self.resize(min(1380,int(screen.width()*.90)),min(760,int(screen.height()*.80)))
        layout = QVBoxLayout(self)
        layout.addWidget(hint(t("discover_intro","Counts include distinct images scoring at least 35. Tags need two matches. Check examples before adding a tag.")))
        body = QHBoxLayout()
        layout.addLayout(body,1)
        left = QVBoxLayout()
        body.addLayout(left,1)
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("discover_find","Find a tag…"))
        self.query.setToolTip(t("discover_find_tip","Type part of a WD tag. Spaces also match underscores."))
        left.addWidget(self.query)
        self.show_all = QCheckBox(t("discover_all","Show all {n} tags").format(n=len(report.themes)))
        self.show_all.setToolTip(t("discover_all_tip","Show more than the first 20 tags. Search always checks all tags."))
        self.show_all.setVisible(len(report.themes)>20)
        self.show_all.toggled.connect(lambda _: self.filter_list(self.query.text()))
        left.addWidget(self.show_all)
        self.listing = QListWidget()
        self.listing.setToolTip(t("discover_list_tip","Select a tag to review its three highest scoring examples."))
        left.addWidget(self.listing)
        right = QVBoxLayout()
        body.addLayout(right,3)
        self.headline = QLabel()
        self.headline.setTextFormat(Qt.PlainText)
        self.headline.setWordWrap(True)
        self.headline.setToolTip(t("discover_count_tip","This is the fraction of images with a matching tag, not model accuracy."))
        right.addWidget(self.headline)
        photos = QHBoxLayout()
        right.addLayout(photos,1)
        self.images = []
        for _ in range(3):
            label = QLabel()
            label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)
            photos.addWidget(label,1)
            self.images.append(label)
        self.related = hint("")
        self.related.setTextFormat(Qt.PlainText)
        self.related.setToolTip(t("discover_related_tip","These tags often appear together. Only the selected tag is added."))
        right.addWidget(self.related)
        layout.addWidget(hint(t("discover_summary","Unique {n} · Duplicates {d} · Blocked {b} · Skipped {f}").format(
            n=report.unique,d=report.duplicates,b=report.blocked,f=report.failed)))
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.back = QPushButton(t("discover_back","Back"))
        self.back.setToolTip(t("discover_back_tip","Return without changing your draft. Cached analysis is kept."))
        self.back.clicked.connect(self.reject)
        buttons.addWidget(self.back)
        buttons.addStretch()
        self.use = primary(QPushButton(t("discover_use","Add to draft")))
        self.use.setToolTip(t("discover_use_tip","Add only the selected tag. The filter stays unsaved."))
        self.use.clicked.connect(self.choose)
        buttons.addWidget(self.use)
        for b in (self.back,self.use):
            b.setAutoDefault(False)
        self.listing.currentRowChanged.connect(self.select)
        self.query.textChanged.connect(self.filter_list)
        self.filter_list("")

    def filter_list(self,text):
        query = text.strip().lower().replace(" ","_")
        self.show_all.setEnabled(not query)
        self.listing.blockSignals(True)
        self.listing.clear()
        themes = self.report.themes if query or self.show_all.isChecked() else self.report.themes[:20]
        for i,theme in enumerate(themes):
            if query not in theme.tag:
                continue
            item = QListWidgetItem(f"{theme.count}   ·   {theme.tag}")
            item.setData(Qt.UserRole,i)
            item.setToolTip(self.listing.toolTip())
            self.listing.addItem(item)
        self.listing.setCurrentRow(0 if self.listing.count() else -1)
        self.listing.blockSignals(False)
        self.select(self.listing.currentRow())

    def select(self,row):
        self.ticket = None
        self.queue.clear()
        self.related.clear()
        for label in self.images:
            label.clear()
            label.setToolTip("")
            label.hide()
        self.use.setEnabled(row>=0)
        if row<0:
            self.headline.setText(self.t("discover_none","No matching tags. Clear the search or try more images."))
            return
        theme = self.report.themes[self.listing.item(row).data(Qt.UserRole)]
        self.headline.setText(self.t("discover_count","{tag} · {k} of {n} images ({ratio:.1%})").format(
            tag=theme.tag,k=theme.count,n=self.report.unique,ratio=theme.count/self.report.unique))
        if theme.related:
            self.related.setText(self.t("discover_related","Often seen with {tags}").format(tags=", ".join(theme.related)))
        for label,(_,path,identity) in zip(self.images,theme.examples):
            label.show()
            label.setText(self.t("discover_loading","Loading preview…"))
            label.setToolTip(self.t("discover_photo_tip","Example only. Animations use the first frame.")+"\n"+str(path))
            self.queue.append((label,path,identity))
        self.next_image()

    def next_image(self):
        if self.queue and not self.closing:
            self.target,path,self.identity = self.queue.pop(0)
            self.ticket = self.preview.request(str(path))

    def delivered(self,ticket,value,error):
        if self.closing or ticket!=self.ticket:
            return
        if error or not value or value["identity"]!=self.identity or value["image"].isNull():
            self.target.setText(self.t("unavailable_or_changed_rescan","Unavailable or changed. Rescan."))
        else:
            self.target.setPixmap(QPixmap.fromImage(value["image"]).scaled(
                self.target.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))
        self.next_image()

    def choose(self):
        item = self.listing.currentItem()
        if item and not self.closing:
            self.chosen = self.report.themes[item.data(Qt.UserRole)].tag
            self.done(QDialog.Accepted)

    def done(self,code):
        if self.closing:
            return
        self.closing = True
        self.setEnabled(False)
        self.preview.close()
        self.finish(code)

    def finish(self,code):
        if self.preview.shutdown_ready():
            super().done(code)
        else:
            QTimer.singleShot(25,self,lambda: self.finish(code))
