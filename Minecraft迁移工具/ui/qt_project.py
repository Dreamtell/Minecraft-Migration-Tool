"""Modrinth 项目详情。只在用户打开项目后加载，网络任务不持有窗口。"""
from collections import deque
from functools import partial
from html.parser import HTMLParser
import re
import webbrowser

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from core import mod_search as api
from ui.qt_mod_style import ModTabs, SingleLineLabel, fallback_icon, draw_icon
from ui.qt_win import fit_window
from utils.helpers import style_window_hwnd
from utils.i18n import tr, trp

Qt = C.Qt


class _Reply(C.QObject):
    ready = C.Signal(object, object)


class _Request(C.QRunnable):
    def __init__(self, key, fetch, receiver):
        super().__init__()
        self.key = key
        self.fetch = fetch
        self.reply = _Reply()
        self.reply.ready.connect(receiver, Qt.QueuedConnection)

    def run(self):
        try:
            data = self.fetch()
        except Exception:
            data = None
        self.reply.ready.emit(self.key, data)


def _image(url):
    data = api.fetch_project_image(url)
    buf = C.QBuffer()
    buf.setData(data)
    buf.open(C.QIODevice.ReadOnly)
    reader = G.QImageReader(buf)
    size = reader.size()
    if (not size.isValid() or size.width() * size.height() > 16000000
            or bytes(reader.format()) not in (b"png", b"jpeg", b"webp", b"gif")):
        return None
    if max(size.width(), size.height()) > 1600:
        reader.setScaledSize(size.scaled(1600, 1600, Qt.KeepAspectRatio))
    img = reader.read()
    return None if img.isNull() else img


def _gallery_image(item):
    """原图过大、格式不支持或不可用时，尝试同一张图的预览。"""
    for url in dict.fromkeys((item.get("raw_url"), item.get("url"))):
        if not api.project_image_url(url):
            continue
        try:
            image = _image(url)
        except (OSError, ValueError):
            continue
        if image is not None:
            return image
    return None


class _MarkdownTags(HTMLParser):
    """转换项目说明里常见的排版标签，不交给浏览器执行。"""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.parts = []
        self.links = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            src = dict(attrs).get("src")
            if api.project_image_url(src) and not any(c in src for c in "<>\n"):
                self.parts.append(f"![ ](<{src}>)")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith(("https://", "#")) and not any(c in href for c in "<>\r\n"):
                self.parts.append("[")
                self.links.append(f"](<{href}>)")
            else:
                self.links.append("")
        elif tag in ("br", "p", "summary"):
            self.parts.append("\n\n")
        elif tag in ("h1", "h2", "h3", "h4"):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag not in ("center", "sup", "sub", "details", "div", "span"):
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if tag == "a" and self.links:
            self.parts.append(self.links.pop())
        elif tag in ("h1", "h2", "h3", "h4", "p", "summary", "details", "center"):
            self.parts.append("\n\n")

    def handle_entityref(self, name):
        self.parts.append("&" + name + ";")

    def handle_charref(self, name):
        self.parts.append("&#" + name + ";")


def _markdown(text):
    # Qt 的 Markdown 导入器会直接略过 alt 为空的图片。
    text = text.replace("![](", "![ ](")
    if not re.search(r"<(?:a|img|details|center|h[1-4]|summary|br)\b", text, re.I):
        return text
    parser = _MarkdownTags()
    parser.feed(text)
    parser.close()
    return "".join(parser.parts)


class _Body(W.QTextBrowser):
    """禁用本地资源和自动跳转。只显示由后台显式加载的图片。"""

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._open)
        self.document().setDocumentMargin(12)
        self.images = {}
        self.link_color = None

    def _open(self, url):
        if url.isRelative() and url.fragment():
            self.scrollToAnchor(url.fragment())
        elif url.scheme() == "https" and url.host():
            webbrowser.open(url.toString())

    def loadResource(self, kind, url):
        return self.images.get(url.toString(), G.QImage())

    def markdown(self, text):
        self.images.clear()
        doc = self.document()
        doc.setMarkdown(_markdown(text), G.QTextDocument.MarkdownDialectGitHub | G.QTextDocument.MarkdownNoHTML)
        if self.link_color:
            self.set_link_color(self.link_color)
        self.verticalScrollBar().setValue(0)

    def _fragments(self):
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                yield it.fragment()
                it += 1
            block = block.next()

    def set_link_color(self, color):
        # Qt 导入 Markdown 时把系统链接颜色写进了文档，换调色板不会更新已有链接。
        self.link_color = color
        links = [(f.position(), f.length()) for f in self._fragments()
                 if f.charFormat().anchorHref() and not f.charFormat().isImageFormat()]
        style = G.QTextCharFormat()
        style.setForeground(G.QColor(color))
        style.setFontUnderline(True)
        cursor = G.QTextCursor(self.document())
        cursor.beginEditBlock()
        for pos, length in links:
            cursor.setPosition(pos)
            cursor.setPosition(pos + length, G.QTextCursor.KeepAnchor)
            cursor.mergeCharFormat(style)
        cursor.endEditBlock()

    def pictures(self):
        for fragment in self._fragments():
            if fragment.charFormat().isImageFormat():
                yield fragment.position(), fragment.charFormat().toImageFormat()

    def put_image(self, url, image):
        scroll = self.verticalScrollBar()
        top = scroll.value()
        self.images[url] = image
        self.document().addResource(G.QTextDocument.ImageResource, C.QUrl(url), image)
        self._fit()
        scroll.setValue(top)

    def _fit(self):
        if not self.images:
            return
        doc = self.document()
        width = max(1, self.viewport().width() - 2 * doc.documentMargin() - 2)
        for pos, fmt in list(self.pictures()):
            img = self.images.get(fmt.name())
            if img is None:
                continue
            w = min(width, img.width())
            if fmt.width() != w:
                fmt.setWidth(w)
                fmt.setHeight(w * img.height() / img.width())
                cursor = G.QTextCursor(doc)
                cursor.setPosition(pos)
                cursor.movePosition(G.QTextCursor.NextCharacter, G.QTextCursor.KeepAnchor)
                cursor.setCharFormat(fmt)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class _Photo(W.QLabel):
    image = None

    def paintEvent(self, event):
        if self.image is None:
            return super().paintEvent(event)
        area = self.size() - C.QSize(24, 24)
        rect = C.QRect(C.QPoint(), self.image.size().scaled(area, Qt.KeepAspectRatio))
        rect.moveCenter(self.rect().center())
        with G.QPainter(self) as painter:
            painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
            painter.drawImage(rect, self.image)


class ProjectDialog(W.QDialog):
    def __init__(self, hit, filters, icon_path, theme, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFont(G.QFont("Microsoft YaHei", 10))
        self.hit = dict(hit)
        self.pid = hit["project_id"]
        self.project_url = hit.get("project_url") or "https://modrinth.com/mod/" + self.pid
        self.filters = filters
        self.page = self.photo_index = 0
        self.version_row = 0
        self.pending = set()
        self.project = None
        self.inline_queue = deque()
        self.missing_images = set()
        self.pages = {}
        self.gallery = []
        self.photos = {}
        self.closed = False
        self.setWindowTitle(hit["title"] + " · Modrinth")
        fit_window(self, 600, 430, 900, 730)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        head = W.QGridLayout()
        head.setHorizontalSpacing(15)
        head.setVerticalSpacing(4)
        head.setColumnStretch(1, 1)
        self.icon = W.QLabel()
        self.icon.setFixedSize(88, 88)
        self.set_icon(icon_path)
        head.addWidget(self.icon, 0, 0, 3, 1)
        title = SingleLineLabel(hit["title"])
        title.setObjectName("title")
        self.subtitle = SingleLineLabel(hit.get("description") or "")
        self.subtitle.setObjectName("muted")
        head.addWidget(title, 0, 1)
        head.addWidget(self.subtitle, 1, 1, 1, 2)
        stats = W.QHBoxLayout()
        stats.setSpacing(7)
        head.addLayout(stats, 2, 1, 1, 2)
        self.stats = W.QLabel()
        self.stats.setTextFormat(Qt.PlainText)
        stats.addWidget(self.stats)
        self.tags = [W.QLabel() for _ in range(2)]
        for tag in self.tags:
            tag.setObjectName("tag")
            tag.setTextFormat(Qt.PlainText)
            stats.addWidget(tag, 0, Qt.AlignVCenter)
        stats.addStretch()
        self._stats(hit)
        home = W.QPushButton(tr("项目主页 ↗"))
        home.setObjectName("primary")
        home.clicked.connect(self._home)
        head.addWidget(home, 0, 2, Qt.AlignTop)
        layout.addLayout(head)
        line = W.QFrame()
        line.setObjectName("rule")
        line.setFixedHeight(1)
        layout.addWidget(line)
        self.tabs = ModTabs()
        source = W.QLabel("Modrinth")
        source.setObjectName("muted")
        self.tabs.setCornerWidget(source)
        layout.addWidget(self.tabs, 1)
        self.body = _Body()
        self.body.setPlainText(tr("正在加载项目…"))
        self.tabs.addTab(self.body, tr("描述"))
        self.versions = W.QTableWidget(0, 4)
        self.versions.setHorizontalHeaderLabels([tr("版本"), "Minecraft", tr("加载器"), tr("发布日期")])
        self.versions.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        self.versions.verticalHeader().hide()
        self.versions.verticalHeader().setDefaultSectionSize(42)
        self.versions.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.versions.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.versions.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.versions.setShowGrid(False)
        self.versions.setAlternatingRowColors(True)
        self.versions.cellDoubleClicked.connect(self._show_log)
        self.tabs.addTab(self.versions, tr("版本"))
        self.log = _Body()
        self.tabs.addTab(self.log, tr("更新日志"))
        self.photo = _Photo()
        self.photo.setTextFormat(Qt.PlainText)
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Ignored)
        self.tabs.addTab(self.photo, tr("图库"))
        nav = W.QHBoxLayout()
        self.note = SingleLineLabel()
        self.note.setObjectName("muted")
        nav.addWidget(self.note, 1)
        self.retry = W.QPushButton(tr("重试"))
        self.previous = W.QPushButton("‹")
        self.next = W.QPushButton("›")
        self.counter = W.QLabel()
        self.open_version = W.QPushButton(tr("版本详情 ↗"))
        self.retry.clicked.connect(self._retry)
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self.open_version.clicked.connect(self._version_link)
        for widget in (self.retry, self.open_version, self.previous, self.counter, self.next):
            nav.addWidget(widget)
        layout.addLayout(nav)
        self.tabs.currentChanged.connect(self._render)
        self.versions.currentCellChanged.connect(self._select_version)
        self.set_theme(theme)
        self._request("project", partial(api.fetch_modrinth_project, self.pid))
        self._render()

    def _stats(self, data):
        tags = api.categories_cn(data.get("categories") or self.hit.get("categories"))
        downloads = data.get("downloads", self.hit.get("downloads", 0))
        parts = [trp("下载 {0}", api.format_downloads(downloads))]
        if data.get("followers") is not None:
            parts.append(trp("关注 {0}", api.format_downloads(data["followers"])))
        self.stats.setText("  ·  ".join(parts))
        for i, tag in enumerate(self.tags):
            tag.setText(tr(tags[i]) if i < len(tags) else "")
            tag.setVisible(bool(tag.text()))

    def set_icon(self, path):
        source = G.QPixmap(path) if path else G.QPixmap()
        if source.isNull():
            source = fallback_icon(self.hit["title"])
        pm = G.QPixmap(176, 176)
        pm.fill(Qt.transparent)
        with G.QPainter(pm) as painter:
            draw_icon(painter, C.QRectF(pm.rect()), source)
        pm.setDevicePixelRatio(2)
        self.icon.setPixmap(pm)

    def set_theme(self, th):
        bg, fg, surface, muted = th["bg"], th["fg"], th["entry_bg"], th["muted_fg"]
        selected, active = th["card_sel_bg"], th["card_sel_fg"]
        self.tabs.tabBar().set_color(selected)
        for browser in (self.body, self.log):
            browser.set_link_color(th.get("data_fg", active))
        self.setStyleSheet(f"""
            QDialog {{background:{bg}}}
            QLabel, QTextBrowser, QTableWidget, QPushButton {{color:{fg}}}
            QLabel#title {{font-size:21px;font-weight:bold}}
            QLabel#muted {{color:{muted}}}
            QLabel#tag {{color:{active};background:{selected};padding:4px 9px;border-radius:8px}}
            QFrame#rule {{background:{muted}}}
            QTabWidget::pane {{border:0;padding-top:10px}}
            QTabBar {{background:{surface};border-radius:15px}}
            QTabBar::tab {{padding:10px 18px;margin-right:6px;color:{fg};font-weight:bold;
                           background:transparent;border:none}}
            QTabBar::tab:selected {{color:{active}}}
            QTextBrowser {{font-size:11pt}}
            QTextBrowser,QTableWidget,_Photo {{background:{surface};border:0;border-radius:12px;
                 padding:6px;alternate-background-color:{bg};selection-background-color:{selected};
                 selection-color:{active}}}
            QHeaderView::section {{background:{surface};color:{muted};padding:9px;border:0}}
            QPushButton {{padding:8px 14px;border:0;border-radius:10px;background:{surface}}}
            QPushButton#primary,QPushButton:hover {{background:{selected};color:{active}}}
            QPushButton#primary {{font-weight:bold}}
            QPushButton:disabled {{color:{muted};background:{bg}}}
        """)
        self.dark = G.QColor(bg).lightness() < 128
        if self.isVisible():
            style_window_hwnd(int(self.winId()), self.dark)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        style_window_hwnd(int(self.winId()), self.dark)

    def _request(self, key, fetch):
        if key not in self.pending and not self.closed:
            self.pending.add(key)
            C.QThreadPool.globalInstance().start(_Request(key, fetch, self._received))

    def _load_inline(self):
        # 描述可能包含一长串徽章或截图，给其他搜索任务留出线程。
        active = sum(key[0] == "body" for key in self.pending)
        while self.inline_queue and active < 2 and not self.closed:
            url = self.inline_queue.popleft()
            self._request(("body", url), partial(_image, url))
            active += 1

    @C.Slot(object, object)
    def _received(self, key, data):
        if self.closed:
            return
        self.pending.discard(key)
        if key == "project":
            self.project = data
            if data is None:
                self.body.setPlainText(self.hit.get("description") or tr("（该模组未提供描述）"))
            else:
                self._stats(data)
                self.subtitle.setText(data.get("description") or self.subtitle.text())
                self.body.markdown(data.get("body") or self.subtitle.text() or tr("（该模组未提供描述）"))
                self.gallery = [x for x in data.get("gallery") or [] if api.project_image_url(x.get("url"))]
                urls = dict.fromkeys(fmt.name() for _, fmt in self.body.pictures()
                                     if api.project_image_url(fmt.name()))
                self.inline_queue.extend(urls)
                self._load_inline()
        elif key[0] == "body":
            if data is not None:
                self.body.put_image(key[1], data)
            else:
                self.missing_images.add(key[1])
            self._load_inline()
            if self.tabs.currentIndex() != 0:
                return
        elif key[0] == "photo":
            if key[1] != self.photo_index:
                return
            self.photos = {key[1]: data}
        else:
            self.pages[key[1]] = data
            if self.page != key[1]:
                return
            self._fill_versions(data or [])
        self._render()

    def _fill_versions(self, rows):
        with C.QSignalBlocker(self.versions):
            self.versions.setRowCount(0)
            self.versions.setRowCount(min(len(rows), api.PROJECT_PAGE))
            for row, version in enumerate(rows[:api.PROJECT_PAGE]):
                fields = (version.get("version_number"), ", ".join(version.get("game_versions") or []),
                          ", ".join(version.get("loaders") or []), (version.get("date_published") or "")[:10])
                for col, value in enumerate(fields):
                    item = W.QTableWidgetItem(value or "—")
                    item.setToolTip(value or "")
                    self.versions.setItem(row, col, item)
            if rows:
                self.versions.selectRow(min(self.version_row, self.versions.rowCount() - 1))
            self.versions.scrollToTop()
        self._select_version()

    def _selected(self):
        rows = self.pages.get(self.page) or []
        row = self.versions.currentRow()
        return rows[row] if 0 <= row < len(rows) else {}

    def _select_version(self):
        version = self._selected()
        if version:
            self.version_row = self.versions.currentRow()
            title = "  ·  ".join(filter(None, (version.get("version_number"),
                                              ", ".join(version.get("loaders") or []),
                                              (version.get("date_published") or "")[:10])))
            self.log.markdown("## " + title + "\n\n" +
                              (version.get("changelog") or tr("该版本没有更新日志。")))
        else:
            self.log.clear()
        self.open_version.setEnabled(bool(version.get("id")))

    def _show_log(self, row, column):
        self.versions.selectRow(row)
        self.tabs.setCurrentIndex(2)

    def _home(self):
        webbrowser.open(self.project_url)

    def _version_link(self):
        version = self._selected().get("id")
        if version and version.isalnum():
            webbrowser.open(f"{self.project_url}/version/{version}")

    def _move(self, offset):
        if self.tabs.currentIndex() == 3:
            self.photo_index += offset
        elif self.tabs.currentIndex() == 2 and 0 <= self.version_row + offset < self.versions.rowCount():
            self.versions.selectRow(self.version_row + offset)
        else:
            self.version_row = api.PROJECT_PAGE - 1 if offset < 0 and self.tabs.currentIndex() == 2 else 0
            self.page += offset
            self._fill_versions(self.pages.get(self.page) or [])
        self._render()

    def _retry(self):
        if self.tabs.currentIndex() in (1, 2):
            self.pages.pop(self.page, None)
        elif self.project is None:
            self._request("project", partial(api.fetch_modrinth_project, self.pid))
        elif self.tabs.currentIndex() == 0:
            self.inline_queue.extend(self.missing_images)
            self.missing_images.clear()
            self._load_inline()
        else:
            self.photos.clear()
        self._render()

    def _render(self):
        tab = self.tabs.currentIndex()
        versions = tab in (1, 2)
        self.open_version.setVisible(versions)
        self.open_version.setEnabled(bool(self._selected().get("id")))
        failed = False
        note = tr("加载中…")
        counter = ""
        if versions:
            if self.page not in self.pages:
                self._request(("versions", self.page),
                              partial(api.fetch_modrinth_versions, self.pid, self.page, *self.filters))
            rows = self.pages.get(self.page)
            failed = self.page in self.pages and rows is None
            context = " · ".join(x for x in self.filters if x)
            if rows:
                note = tr("双击版本查看更新日志") if tab == 1 else tr("当前版本的更新日志")
                counter = str(self.page + 1)
            elif rows == []:
                note = tr("没有符合筛选条件的版本。")
            if context:
                note = context + "    ·    " + note
            self.previous.setEnabled(self.page > 0)
            self.next.setEnabled(len(rows or []) > api.PROJECT_PAGE)
            if tab == 2 and rows:
                counter = str(self.page * api.PROJECT_PAGE + self.version_row + 1)
                self.previous.setEnabled(self.page > 0 or self.version_row > 0)
                self.next.setEnabled(self.version_row + 1 < len(rows))
        elif "project" not in self.pending:
            if not self.project:
                failed = True
            elif tab == 0:
                author = self.hit.get("author")
                updated = (self.project.get("updated") or "")[:10]
                license_id = (self.project.get("license") or {}).get("id")
                note = "    ·    ".join(filter(None, (
                    trp("作者 {0}", author) if author else "",
                    trp("更新于 {0}", updated) if updated else "",
                    trp("许可证 {0}", license_id) if license_id else "",
                )))
            elif self.gallery:
                index = self.photo_index
                item = self.gallery[index]
                counter = f"{index + 1} / {len(self.gallery)}"
                self.previous.setEnabled(index > 0)
                self.next.setEnabled(index + 1 < len(self.gallery))
                if index not in self.photos:
                    self._request(("photo", index), partial(_gallery_image, item))
                elif self.photos[index] is None:
                    failed = True
                else:
                    note = item.get("title") or item.get("description") or self.hit["title"]
                self.photo.image = self.photos.get(index)
                self.photo.update()
            else:
                note = tr("项目暂未提供图库。")
        if failed:
            note = tr("加载失败，请重试或打开项目主页。")
        elif tab == 0 and self.missing_images:
            failed = True
            note = tr("部分介绍图片未能加载。")
        if tab == 3:
            self.photo.setText("" if self.photo.image is not None else note)
        self.note.setText(note)
        self.retry.setVisible(failed)
        self.counter.setText(counter)
        titles = {2: (tr("上一个版本"), tr("下一个版本")), 3: (tr("上一张"), tr("下一张"))}
        for button, title in zip((self.previous, self.next), titles.get(tab, (tr("上一页"), tr("下一页")))):
            button.setToolTip(title)
            button.setAccessibleName(title)
            button.setVisible(bool(counter) or (versions and self.page > 0))

    def done(self, result):
        self.closed = True
        super().done(result)
