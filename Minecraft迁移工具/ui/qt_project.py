"""Modrinth 项目详情。只在用户打开项目后加载，网络任务不持有窗口。"""
from collections import deque
from functools import partial
from html import escape
from html.parser import HTMLParser
import re
import webbrowser

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from core import mod_search as api
from ui.qt_mod_style import ModTabs, SingleLineLabel, fallback_icon, draw_icon
from ui.qt_big_view import _SmoothWheel, _mix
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


class _InlineImages:
    """Qt 导入 Markdown 时会丢失图片外层的链接。先按文本导入，再就地换成图片。"""

    def __init__(self):
        self.items = []

    def add(self, url, attrs):
        def pixels(key):
            raw = attrs.get(key) or ""
            return min(1600, int(raw)) if re.fullmatch(r"[0-9]{1,4}", raw) else 0

        marker = f"\ue000{len(self.items)}\ue001"
        self.items.append((marker, url, pixels("width"), pixels("height")))
        return marker

    def markdown(self, text):
        def replace(match):
            url = match["src"]
            return self.add(url, {}) if api.project_image_url(url) else match[0]

        # 缩进代码与转义的叹号交给 Qt 按原文处理，不能触发额外图片请求。
        return re.sub(r'(?m)^(?: {4}|\t)[^\n]*|(?<!\\)!\[[^\]\n]*\]\('
                      r'<?(?P<src>https://[^\s<>()]+)>?(?:\s+"[^"\n]*")?\)', replace, text)

    def insert(self, doc):
        pos = 0
        for marker, url, width, height in self.items:
            cursor = doc.find(marker, pos)
            if cursor.isNull():
                continue
            fmt = G.QTextImageFormat()
            fmt.setName(url)
            href = cursor.charFormat().anchorHref()
            if href.startswith(("https://", "#")):
                fmt.setAnchor(True)
                fmt.setAnchorHref(href)
                fmt.setToolTip(href)
            # 记录每一处的原始尺寸，窗口缩放后仍能恢复，重复图片可以有不同大小。
            fmt.setProperty(G.QTextFormat.UserProperty, C.QSize(width, height))
            if width and height:
                fmt.setWidth(width)
                fmt.setHeight(height)
            cursor.insertImage(fmt)
            pos = cursor.position()


class _Article(HTMLParser):
    """整篇 HTML 仅保留文档结构和安全链接，不采纳来源的颜色、样式或外部资源。"""

    tags = {"p", "b", "strong", "i", "em", "u", "s", "del", "sub", "sup", "pre",
            "code", "blockquote", "ul", "ol", "li", "table", "tr", "td", "th",
            "h1", "h2", "h3", "h4", "h5", "h6", "div", "br", "hr"}

    def __init__(self, images):
        super().__init__()
        self.images = images
        self.parts = []
        self.skip = 0
        self.anchor = ""

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(escape(data))

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "iframe"):
            self.skip += 1
        if self.skip:
            return
        if tag in self.tags:
            self.parts.append(f"<{tag}>")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.anchor = href if href.startswith(("https://", "#")) else ""
            if self.anchor:
                self.parts.append(f'<a href="{escape(href)}">')
        elif tag == "img":
            attrs = dict(attrs)
            src = attrs.get("src") or ""
            if api.project_image_url(src):
                self.parts.append(self.images.add(src, attrs))
            elif src.startswith("https://"):
                target = C.QUrl(self.anchor).host() or self.anchor
                label = escape(attrs.get("alt") or attrs.get("title") or target or tr("查看外部图片 ↗"))
                self.parts.append(label if self.anchor else f'<a href="{escape(src)}">{label}</a>')

    def handle_endtag(self, tag):
        if tag in ("script", "style", "iframe"):
            self.skip = max(0, self.skip - 1)
        elif not self.skip and tag == "a" and self.anchor:
            self.parts.append("</a>")
            self.anchor = ""
        elif not self.skip and tag in self.tags and tag not in ("br", "hr"):
            self.parts.append(f"</{tag}>")

    def render(self, text):
        # 部分项目用标题标签包裹横幅，图片占位链接不应继承标题字号。
        text = re.sub(r"<(h[1-6])\b[^>]*>\s*(<img\b[^>]*>)\s*</\1>", r"<p>\2</p>", text, flags=re.I)
        self.feed(text)
        self.close()
        return re.sub(r"<(p|h[1-6])>\s*</\1>", "", "".join(self.parts))


class _MarkdownTags(HTMLParser):
    """转换项目说明里常见的排版标签，不交给浏览器执行。"""

    def __init__(self, images):
        super().__init__(convert_charrefs=False)
        self.images = images
        self.parts = []
        self.links = []

    def handle_data(self, data):
        self.parts.append(self.images.markdown(data))

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            attrs = dict(attrs)
            src = attrs.get("src")
            if api.project_image_url(src) and not any(c in src for c in "<>\n"):
                self.parts.append(self.images.add(src, attrs))
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith(("https://", "#")) and not any(c in href for c in "<>\r\n"):
                self.parts.append("[")
                self.links.append(f"](<{href}>)")
            else:
                self.links.append("")
        elif tag in ("br", "p", "summary"):
            self.parts.append("\n\n")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in ("b", "strong", "i", "em", "code", "del", "s"):
            self.handle_endtag(tag)
        elif tag not in ("center", "sup", "sub", "details", "div", "span"):
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if tag == "a" and self.links:
            self.parts.append(self.links.pop())
        elif tag in ("b", "strong", "i", "em", "code", "del", "s"):
            self.parts.append({"code": "`", "i": "*", "em": "*", "del": "~~", "s": "~~"}.get(tag, "**"))
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "summary", "details", "center"):
            self.parts.append("\n\n")

    def handle_entityref(self, name):
        self.parts.append("&" + name + ";")

    def handle_charref(self, name):
        self.parts.append("&#" + name + ";")


def _markdown(text, images):
    # 代码示例中的 HTML 与图片语法都是原文，不能转换成排版标记。
    chunks = re.split(r"(?ms)(^ {0,3}~~~[^\n]*\n.*?^ {0,3}~~~+[ \t]*$|```.*?```|`[^`\n]+`)", text)
    return "".join(chunk if i % 2 else _markdown_prose(chunk, images)
                   for i, chunk in enumerate(chunks))


def _markdown_prose(text, images):
    # Qt 的 Markdown 导入器会直接略过 alt 为空的图片。
    text = text.replace("![](", "![ ](")
    if not re.search(r"<(?:a|img|details|center|h[1-6]|summary|br|b|strong|i|em|del|s|p)\b", text, re.I):
        return images.markdown(text)
    parser = _MarkdownTags(images)
    parser.feed(text)
    parser.close()
    return "".join(parser.parts)


class _Body(_SmoothWheel, W.QTextBrowser):
    """禁用本地资源和自动跳转。只显示由后台显式加载的图片。"""

    _RETRY_IMAGE = G.QTextFormat.UserProperty.value + 1

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._open)
        self.document().setDocumentMargin(14)
        self.images = {}
        self.link_color = None

    def wheel_px(self):
        return max(48, self.fontMetrics().lineSpacing() * 3)

    def _open(self, url):
        if url.isRelative() and url.fragment():
            self.scrollToAnchor(url.fragment())
        elif url.scheme() == "https" and url.host():
            webbrowser.open(url.toString())

    def loadResource(self, kind, url):
        return self.images.get(url.toString(), G.QImage())

    def markdown(self, text, heading=""):
        self._sw_cancel()
        self.images.clear()
        doc = self.document()
        images = _InlineImages()
        if re.match(r"\s*<(?:p|h[1-6]|div|ul|ol|article|html)\b", text, re.I) and not re.search(
                r"(?m)^\s{0,3}(?:#{1,6} |[-*] |```)|!?\[[^\]\n]*\]\(|\*\*[^*\n]+\*\*", text):
            prefix = f"<h2>{escape(heading)}</h2>" if heading else ""
            doc.setHtml(prefix + _Article(images).render(text))
        else:
            prefix = f"## {heading}\n\n" if heading else ""
            doc.setMarkdown(prefix + _markdown(text, images),
                            G.QTextDocument.MarkdownDialectGitHub | G.QTextDocument.MarkdownNoHTML)
        images.insert(doc)
        self._typeset()
        if self.link_color:
            self.set_link_color(self.link_color)
        self.verticalScrollBar().setValue(0)

    def _typeset(self):
        # Qt 默认将 h5/h6 缩得比正文更小，统一两种文档的标题层次与段落间距。
        cursor = G.QTextCursor(self.document())
        cursor.beginEditBlock()
        while True:
            block = cursor.block()
            level = block.blockFormat().headingLevel()
            style = G.QTextBlockFormat()
            # 图片已含自身留白，正文的 130% 行高会在大图下方额外撑出一截空白。
            image_only = not block.text().replace("\ufffc", "").strip()
            style.setLineHeight(100 if image_only else 130, G.QTextBlockFormat.ProportionalHeight.value)
            if level and block.text().strip():
                style.setTopMargin(16 if block.position() else 0)
                style.setBottomMargin(5)
                font = G.QTextCharFormat()
                font.setFontPointSize((18, 16, 15, 14, 12, 11)[min(level, 6) - 1])
                font.setProperty(G.QTextFormat.FontSizeAdjustment, 0)
                font.setFontWeight(G.QFont.Bold)
                cursor.movePosition(G.QTextCursor.EndOfBlock, G.QTextCursor.KeepAnchor)
                cursor.mergeCharFormat(font)
                cursor.clearSelection()
            elif not block.textList():
                style.setTopMargin(0)
                style.setBottomMargin(8)
            cursor.mergeBlockFormat(style)
            if not cursor.movePosition(G.QTextCursor.NextBlock):
                break
        cursor.endEditBlock()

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
                for i in range(fragment.length()):
                    yield fragment.position() + i, fragment.charFormat().toImageFormat()

    def image_failed(self, url):
        # 无法连接图床时仍能访问原链接。保留原图片格式，重试成功后原地恢复。
        cursor = G.QTextCursor(self.document())
        for pos, fmt in reversed(list(self.pictures())):
            if fmt.name() != url:
                continue
            target = fmt.anchorHref() or url
            link = G.QTextCharFormat()
            link.setAnchor(True)
            link.setAnchorHref(target)
            link.setFontUnderline(True)
            if self.link_color:
                link.setForeground(G.QColor(self.link_color))
            link.setProperty(self._RETRY_IMAGE, fmt)
            # 相邻相同的文本格式会被 Qt 合成一个 fragment，重试时必须逐张恢复。
            link.setProperty(self._RETRY_IMAGE + 1, pos)
            cursor.setPosition(pos)
            cursor.setPosition(pos + 1, G.QTextCursor.KeepAnchor)
            cursor.insertText(C.QUrl(target).host() or target, link)

    def put_image(self, url, image):
        scroll = self.verticalScrollBar()
        top = scroll.value()
        cursor = G.QTextCursor(self.document())
        for fragment in reversed(list(self._fragments())):
            fmt = fragment.charFormat().property(self._RETRY_IMAGE)
            if fmt is not None and fmt.name() == url:
                cursor.setPosition(fragment.position())
                cursor.setPosition(fragment.position() + fragment.length(), G.QTextCursor.KeepAnchor)
                cursor.insertImage(fmt)
        # QTextDocument 默认快速缩放会让高清徽标的斜边出现锯齿。
        width = max((fmt.width() or image.width() for _, fmt in self.pictures() if fmt.name() == url),
                    default=image.width())
        pixels = round(width * self.devicePixelRatioF())
        if 0 < pixels < image.width():
            image = image.scaledToWidth(pixels, Qt.SmoothTransformation)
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
            requested = fmt.property(G.QTextFormat.UserProperty)
            w = min(width, img.width())
            if requested and requested.width() > 0:
                w = min(w, requested.width())
            elif requested and requested.height() > 0:
                w = min(w, requested.height() * img.width() / img.height())
            h = w * img.height() / img.width()
            if fmt.width() != w or fmt.height() != h:
                fmt.setWidth(w)
                fmt.setHeight(h)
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


class _Versions(_SmoothWheel, W.QTableWidget):
    def wheel_px(self):
        return self.verticalHeader().defaultSectionSize() * 2


class ProjectPage(W.QWidget):
    back = C.Signal()

    def __init__(self, hit, filters, icon_path, theme, parent):
        super().__init__(parent)
        self.setObjectName("projectPage")
        self.setAttribute(Qt.WA_StyledBackground)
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
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(10)
        toolbar = W.QHBoxLayout()
        toolbar.setSpacing(12)
        self.back_button = W.QPushButton(tr("← 返回搜索"))
        self.back_button.setToolTip("Esc")
        self.back_button.clicked.connect(self.close)
        toolbar.addWidget(self.back_button)
        source = SingleLineLabel("Modrinth")
        source.setObjectName("muted")
        toolbar.addWidget(source, 1)
        home = W.QPushButton(tr("项目主页 ↗"))
        home.setObjectName("primary")
        home.clicked.connect(self._home)
        toolbar.addWidget(home)
        layout.addLayout(toolbar)
        head = W.QGridLayout()
        head.setHorizontalSpacing(15)
        head.setVerticalSpacing(4)
        head.setColumnStretch(1, 1)
        self.icon = W.QLabel()
        self.icon.setFixedSize(72, 72)
        self.set_icon(icon_path)
        head.addWidget(self.icon, 0, 0, 3, 1)
        title = SingleLineLabel(hit["title"])
        title.setObjectName("title")
        self.subtitle = SingleLineLabel(hit.get("description") or "")
        self.subtitle.setObjectName("muted")
        head.addWidget(title, 0, 1)
        head.addWidget(self.subtitle, 1, 1)
        stats = W.QHBoxLayout()
        stats.setSpacing(7)
        head.addLayout(stats, 2, 1)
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
        layout.addLayout(head)
        self.tabs = ModTabs()
        layout.addWidget(self.tabs, 1)
        self.body = _Body()
        self.body.setPlainText(tr("正在加载项目…"))
        self.tabs.addTab(self.body, tr("描述"))
        self.versions = _Versions(0, 4)
        self.versions.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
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
        for button in self.findChildren(W.QPushButton):
            button.setCursor(Qt.PointingHandCursor)
            button.setAutoDefault(False)
        self.tabs.tabBar().setCursor(Qt.PointingHandCursor)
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
        pm = G.QPixmap(self.icon.size() * 2)
        pm.fill(Qt.transparent)
        with G.QPainter(pm) as painter:
            draw_icon(painter, C.QRectF(pm.rect()), source)
        pm.setDevicePixelRatio(2)
        self.icon.setPixmap(pm)

    def set_theme(self, th):
        bg, fg, surface, muted = th["bg"], th["fg"], th["entry_bg"], th["muted_fg"]
        selected, active = th["card_sel_bg"], th["card_sel_fg"]
        edge = _mix(surface, fg, .11)
        thumb = _mix(surface, fg, .32)
        hover = _mix(surface, th["card_sel_bar"], .22)
        self.tabs.tabBar().set_color(selected)
        for browser in (self.body, self.log):
            browser.set_link_color(th.get("data_fg", active))
        self.setStyleSheet(f"""
            QWidget#projectPage {{background:{bg}}}
            QLabel, QTextBrowser, QTableWidget, QPushButton {{color:{fg}}}
            QLabel#title {{font-size:21px;font-weight:bold}}
            QLabel#muted {{color:{muted}}}
            QLabel#tag {{color:{active};background:{selected};padding:4px 9px;border-radius:8px}}
            QTabWidget::pane {{border:0;padding-top:10px}}
            QTabBar {{background:{surface};border-radius:10px}}
            QTabBar::tab {{padding:9px 16px;margin-right:6px;color:{muted};font-weight:bold;
                           background:transparent;border:none}}
            QTabBar::tab:hover {{color:{fg}}}
            QTabBar::tab:selected {{color:{active}}}
            QTextBrowser {{font-size:11pt}}
            QTextBrowser,QTableWidget,_Photo {{background:{surface};border:1px solid {edge};border-radius:12px;
                 padding:6px;alternate-background-color:{bg};selection-background-color:{selected};
                 selection-color:{active}}}
            QHeaderView::section {{background:{surface};color:{muted};padding:9px;border:0}}
            QTableWidget::item {{padding-left:9px;border:0}}
            QTableWidget::item:hover {{background:{hover}}}
            QTableWidget::item:selected {{background:{selected};color:{active}}}
            QPushButton {{padding:7px 12px;border:1px solid {edge};border-radius:9px;background:{surface}}}
            QPushButton#primary {{font-weight:bold;background:{selected};color:{active}}}
            QPushButton:hover,QPushButton#primary:hover {{background:{hover};color:{fg}}}
            QPushButton:pressed,QPushButton#primary:pressed {{background:{edge}}}
            QPushButton:focus {{border-color:{th["card_sel_bar"]}}}
            QPushButton:disabled {{color:{muted};background:{bg}}}
            QScrollBar:vertical {{background:transparent;width:10px;margin:4px 1px}}
            QScrollBar::handle:vertical {{background:{thumb};min-height:26px;border-radius:4px}}
            QScrollBar::handle:vertical:hover {{background:{muted}}}
            QScrollBar::sub-line:vertical,QScrollBar::add-line:vertical {{height:0}}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent}}
        """)
        self.update()

    def event(self, event):
        # 优先消费本层 Esc，避免宿主 DetailStack 的快捷键同时退出模组详情。
        if event.type() == C.QEvent.ShortcutOverride and event.key() == Qt.Key_Escape:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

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
                self.body.image_failed(key[1])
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
        self.versions._sw_cancel()
        with C.QSignalBlocker(self.versions):
            self.versions.setRowCount(0)
            self.versions.setRowCount(min(len(rows), api.PROJECT_PAGE))
            for row, version in enumerate(rows[:api.PROJECT_PAGE]):
                fields = (version.get("version_number"), ", ".join(version.get("game_versions") or []),
                          ", ".join(version.get("loaders") or []), (version.get("date_published") or "")[:10])
                for col, value in enumerate(fields):
                    item = W.QTableWidgetItem(value or "—")
                    item.setTextAlignment(Qt.AlignCenter)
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
            self.log.markdown(version.get("changelog") or tr("该版本没有更新日志。"), heading=title)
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

    def closeEvent(self, event):
        if not self.closed:
            self.closed = True
            self.back.emit()
        super().closeEvent(event)
