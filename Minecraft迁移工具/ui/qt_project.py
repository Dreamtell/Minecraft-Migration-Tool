"""Modrinth 项目详情。只在用户打开项目后加载，网络任务不持有窗口。"""
from collections import OrderedDict
from functools import partial
from html import escape, unescape
from html.parser import HTMLParser
import re
import webbrowser

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from shiboken6 import isValid

from core import mod_search as api
from ui.qt_button_icons import IconButton
from ui.qt_data_colors import DataLabel, ink
from ui.qt_frame_anim import FrameAnim, draw_slide, translate_slide
from ui.qt_mod_style import ModTabs, SingleLineLabel, fallback_icon, draw_icon
from ui.qt_project_media import AnimatedImage, ImageCache, decode_image, discard_movie, play_visible
from ui.qt_project_art import Landscape, PageEntrance, ReleaseDelegate
from ui.qt_project_versions import (VersionFilters, VersionTable, channel_color, channel_name,
                                    download_link, loader_names, primary_file)
from ui.qt_big_view import _SolidListView, _mix
from utils import fx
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
        try:
            self.reply.ready.emit(self.key, data)
        except RuntimeError:
            # 退出程序时 Qt 可能先销毁信号源，再等网络任务结束。
            if isValid(self.reply):
                raise


class CardProjectCache(C.QObject):
    """单个卡片窗口内复用已访问的 Modrinth 项目。文件核验仍由右键入口完成。"""

    MAX_PROJECTS = 16

    def __init__(self, parent):
        super().__init__(parent)
        self.projects = OrderedDict()
        self.images = ImageCache()
        self._pending = {}

    def get(self, pid):
        if pid in self.projects:
            self.projects.move_to_end(pid)
            return self.projects[pid]

    def request(self, key, fetch, receiver):
        # 网络任务只回到窗口缓存。刚返回又打开时，新页订阅同一请求，
        # 已销毁页面的槽由 Qt 自动断开。
        reply = self._pending.get(key)
        if reply is not None:
            reply.ready.connect(receiver)
            return
        reply = self._pending[key] = _Reply(self)
        reply.ready.connect(receiver)
        C.QThreadPool.globalInstance().start(_Request(key, fetch, self._received))

    @C.Slot(object, object)
    def _received(self, key, data):
        reply = self._pending.pop(key, None)
        if reply is None:
            return
        kind, ident = key
        if kind == "project":
            key = "project"
            if isinstance(data, dict) and data.get("id") == ident:
                self.projects[ident] = data
                if len(self.projects) > self.MAX_PROJECTS:
                    self.projects.popitem(last=False)
            else:
                data = None
        elif data is not None:
            self.images.store(ident, data, ident)
        reply.ready.emit(key, data)
        reply.deleteLater()

    def clear(self):
        self.projects.clear()
        self.images.clear()
        self._pending.clear()
        self.deleteLater()


def _image(url):
    return decode_image(api.fetch_project_image(url))


def _gallery_urls(item):
    return dict.fromkeys(url for url in (item.get("raw_url"), item.get("url"))
                         if api.project_image_url(url))


def _gallery_image(item):
    """原图过大、格式不支持或不可用时，尝试同一张图的预览。"""
    for url in _gallery_urls(item):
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
        label = (attrs.get("alt") or attrs.get("title") or "").strip()
        self.items.append((marker, url, pixels("width"), pixels("height"), label))
        return marker

    def markdown(self, text):
        def replace(match):
            url = match["src"]
            return self.add(url, {"alt": match["alt"]}) if url else match[0]

        # 缩进代码与转义的叹号交给 Qt 按原文处理，不能触发额外图片请求。
        return re.sub(r'(?m)^(?: {4}|\t)[^\n]*|(?<!\\)!\[(?P<alt>[^\]\n]*)\]\('
                      r'<?(?P<src>https://[^\s<>()]+)>?(?:\s+"[^"\n]*")?\)', replace, text)

    def insert(self, doc):
        pos = 0
        for marker, url, width, height, label in self.items:
            cursor = doc.find(marker, pos)
            if cursor.isNull():
                continue
            href = cursor.charFormat().anchorHref()
            if not api.project_image_url(url):
                # 保留包住图片的链接，避免没有 alt 的横幅只剩一条空白下划线。
                target = href if href.startswith(("https://", "#")) else url
                link = cursor.charFormat()
                link.setAnchor(True)
                link.setAnchorHref(target)
                link.setToolTip(target)
                cursor.insertText(label or C.QUrl(href).host() or tr("查看外部图片 ↗"), link)
                pos = cursor.position()
                continue
            fmt = G.QTextImageFormat()
            fmt.setName(url)
            fmt.setProperty(G.QTextFormat.ImageAltText, label)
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


class _ProjectTags(HTMLParser):
    """HTML 和 Markdown 混排共用嵌入内容规则，不创建浏览器、不自动加载视频。"""

    _skip_tags = ("iframe", "script", "style")
    _aliases = {"ins": "u", "kbd": "code", "strike": "s"}

    def __init__(self, images, *, markdown=False):
        # 整段接收文字，避免把 Markdown 链接查询串的 &name= 当成实体并补上分号。
        super().__init__()
        self.images = images
        self.markdown = markdown
        self.parts = []
        self.skip = 0
        self.frame_ends = 0

    def feed(self, data):
        # HTMLParser 默认会把网址里的 &region=、&copy= 误读成没有分号的实体。
        # 保留原文，Markdown 正文中的实体交给 Qt 解析，避免 &gt; 被识别成引用。
        super().feed(data.replace("&", "&amp;"))

    @staticmethod
    def _decode(text):
        if not text or "&" not in text:
            return text
        return re.sub(r"&(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#[xX][0-9a-fA-F]+);",
                      lambda m: unescape(m[0]), text)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(self.images.markdown(data) if self.markdown else escape(self._decode(data)))

    def handle_startendtag(self, tag, attrs):
        if tag == "iframe":
            if not self.skip:
                self._video(attrs)
        else:
            super().handle_startendtag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        attrs = [(name, self._decode(value)) for name, value in attrs]
        if tag in self._skip_tags:
            if tag == "iframe" and not self.skip:
                self._video(attrs)
                # 只考虑后续正文中的结束标签。最后一个视频缺闭合时不能吞掉整篇。
                if not self.frame_ends:
                    return
            self.skip += 1
        elif not self.skip and tag == "img":
            attrs = dict(attrs)
            src = (attrs.get("src") or "").strip()
            if src.startswith("https://") and not any(c in src for c in "<>\r\n"):
                self.parts.append(self.images.add(src, attrs))
        elif not self.skip:
            self._start(self._aliases.get(tag, tag), attrs)

    def handle_endtag(self, tag):
        if tag in self._skip_tags:
            if tag == "iframe":
                self.frame_ends = max(0, self.frame_ends - 1)
            self.skip = max(0, self.skip - 1)
        elif not self.skip:
            self._end(self._aliases.get(tag, tag))

    def _video(self, attrs):
        src = (dict(attrs).get("src") or "").strip()
        match = re.fullmatch(r"https://(?:www\.)?youtube(?:-nocookie)?\.com/embed/"
                             r"([a-z0-9_-]{11})/?(?:[?#].*)?", src, re.I | re.ASCII)
        if match:
            # 仅从已识别的嵌入地址提取视频 ID，不转发自动播放等参数。
            url = "https://www.youtube.com/watch?v=" + match[1]
            label = tr("在 YouTube 观看视频 ↗")
            self.parts.append(f"\n\n[{label}]({url})\n\n" if self.markdown else
                              f'<p><a href="{url}">{escape(label)}</a></p>')


class _Article(_ProjectTags):
    """整篇 HTML 仅保留文档结构和安全链接，不采纳来源的颜色、样式或外部资源。"""

    tags = {"p", "b", "strong", "i", "em", "u", "s", "del", "sub", "sup", "pre",
            "code", "blockquote", "ul", "ol", "li", "dl", "dt", "dd", "table", "tr", "td", "th",
            "h1", "h2", "h3", "h4", "h5", "h6", "div", "br", "hr"}

    def __init__(self, images):
        super().__init__(images)
        self.anchor = ""

    def _start(self, tag, attrs):
        if tag in self.tags:
            self.parts.append(f"<{tag}>")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.anchor = href if href.startswith(("https://", "#")) else ""
            if self.anchor:
                self.parts.append(f'<a href="{escape(href)}">')

    def _end(self, tag):
        if tag == "a" and self.anchor:
            self.parts.append("</a>")
            self.anchor = ""
        elif tag in self.tags and tag not in ("br", "hr"):
            self.parts.append(f"</{tag}>")

    def render(self, text):
        # 部分项目用标题标签包裹横幅，图片占位链接不应继承标题字号。
        text = re.sub(r"<(h[1-6])\b[^>]*>\s*(<img\b[^>]*>)\s*</\1>", r"<p>\2</p>", text, flags=re.I)
        self.frame_ends = text.lower().count("</iframe>")
        self.feed(text)
        self.close()
        return re.sub(r"<(p|h[1-6])>\s*</\1>", "", "".join(self.parts))


class _MarkdownTags(_ProjectTags):
    """转换项目说明里常见的排版标签，不交给浏览器执行。"""

    _delimiters = {"b": "**", "strong": "**", "i": "*", "em": "*", "code": "`", "del": "~~", "s": "~~"}
    _wrappers = ("center", "sup", "sub", "details", "div", "span", "mark", "small", "font", "abbr",
                 "picture", "source", "thead", "tbody", "tfoot", "colgroup", "col")
    _blocks = ("br", "p", "summary", "ul", "ol", "pre", "blockquote", "article", "section",
               "dl", "dt", "dd", "figure", "figcaption", "table", "caption", "tr")
    # 行内代码会把首尾标签分到不同片段，不能只检测起始标签。
    _markup = re.compile(r"</?(?:" + "|".join((
        *_ProjectTags._skip_tags, *_ProjectTags._aliases, *_delimiters, *_wrappers,
        *_blocks, "u", "a", "img", "h[1-6]", "li", "hr", "td", "th",
    )) + r")(?=[\s/>])", re.I)

    def __init__(self, images):
        super().__init__(images, markdown=True)
        self.links = []
        self.in_code = False
        self.row_cells = None
        self.underlines = []
        self._prefix = C.QUuid.createUuid().toString(C.QUuid.Id128)

    def handle_data(self, data):
        if self.in_code and not self.skip:
            self.parts.append(self._decode(data))  # <code> 内的 ![示例](...) 不是待下载图片。
        else:
            if self.row_cells is not None and "\n" in data:
                data = data.strip()  # HTML 缩进不能让整行变成 Markdown 代码块。
            super().handle_data(data)

    def _start(self, tag, attrs):
        if tag == "code":
            self.in_code = True
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith(("https://", "#")) and not any(c in href for c in "<>\r\n"):
                self.parts.append("[")
                self.links.append(f"](<{href}>)")
            else:
                self.links.append("")
        elif tag in self._blocks:
            if tag == "tr":
                self.row_cells = 0
            self.parts.append("\n\n")
        elif tag in ("td", "th"):
            # 混排里的表格逐行显示，避免相邻单元格的文字粘在一起。
            if self.row_cells:
                self.parts.append(" · ")
            self.row_cells = (self.row_cells or 0) + 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "hr":
            self.parts.append("\n\n---\n\n")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "u":
            self._underline(True)
        elif tag in self._delimiters:
            self.parts.append(self._delimiters[tag])
        elif tag not in self._wrappers:
            self.parts.append(self.get_starttag_text())

    def _end(self, tag):
        if tag in ("tr", "table"):
            self.row_cells = None
        if tag == "code":
            self.in_code = False
        if tag == "a" and self.links:
            self.parts.append(self.links.pop())
        elif tag == "u":
            self._underline(False)
        elif tag in self._delimiters:
            self.parts.append(self._delimiters[tag])
        elif tag in self._blocks or tag in ("h1", "h2", "h3", "h4", "h5", "h6", "details", "center"):
            self.parts.append("\n\n")

    # Qt 的 _text_ 在相邻汉字、空格和行内代码旁不一定生效。导入后只合并
    # 下划线，不替换已有的粗体、链接和等宽字，也不打开 Markdown 的 HTML 支持。
    def _underline(self, opening):
        # 边界必须是标点，否则紧邻 **问句？** 的星号会被 Qt 当成普通字符。
        marker = f"⟦{self._prefix}{len(self.underlines)}⟧"
        self.underlines.append((marker, opening))
        self.parts.append(marker)

    def apply_underlines(self, doc):
        if not self.underlines:
            return
        style = G.QTextCharFormat()
        style.setFontUnderline(True)
        starts = []
        pos = 0
        edit = G.QTextCursor(doc)
        edit.beginEditBlock()
        for marker, opening in self.underlines:
            cursor = doc.find(marker, pos)
            if cursor.isNull():
                continue
            cursor.removeSelectedText()
            pos = cursor.position()
            if opening:
                starts.append(pos)
            elif starts:
                cursor.setPosition(starts.pop(), G.QTextCursor.KeepAnchor)
                cursor.mergeCharFormat(style)
        edit.endEditBlock()

    # 成对的反引号必须等长。平台截断的围栏延伸到文末，内部不能识别标签或请求图片。
    _literal = re.compile(
        r"^ {0,3}(?P<fence>`{3,}|~{3,})[^`\n]*\n.*?(?:^ {0,3}(?P=fence)[`~]*[ \t]*$|\Z)"
        r"|(?<!`)(?P<ticks>`+)(?!`)[^\n]+?(?<!`)(?P=ticks)(?!`)"
        r"|(?P<comment><!--.*?-->)"
        r"|```.*?```|(?<!\\)\\<|(?:\A|(?<=\n\n))(?: {4}|\t)[^\n]*(?:\n(?: {4}|\t)[^\n]*)*",
        re.M | re.S)

    def render(self, text):
        # 代码示例与转义尖括号保留原文。整段共用解析器，避免遇到反引号就漏出嵌入内容。
        chunks = []
        pos = 0
        for match in self._literal.finditer(text):
            chunks.extend((text[pos:match.start()], "" if match["comment"] else match[0]))
            pos = match.end()
        chunks.append(text[pos:])
        self.frame_ends = sum(chunk.lower().count("</iframe>") for chunk in chunks[::2])
        for i, chunk in enumerate(chunks):
            if i % 2:
                if not self.skip:
                    self.parts.append(chunk)
            else:
                # Qt 的 Markdown 导入器会直接略过 alt 为空的图片。
                chunk = chunk.replace("![](", "![ ](")
                if self.skip or self._markup.search(chunk):
                    self.feed(chunk)
                else:
                    self.handle_data(chunk)
        self.close()
        return "".join(self.parts)


class _Body(_SolidListView, W.QTextBrowser):
    """禁用本地资源和自动跳转。只显示由后台显式加载的图片。"""

    _RETRY_IMAGE = G.QTextFormat.UserProperty.value + 1
    _MAX_INLINE_URLS = 64

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._open)
        self.document().setDocumentMargin(14)
        self.images = {}
        self._image_costs = {}
        self.urls = ()
        self.failed = set()
        self.movies = {}
        self._movie_cursors = {}
        self.link_color = None
        self.verticalScrollBar().valueChanged.connect(self._sync_movies)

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
        self.stop_movies()
        self.images.clear()
        self._image_costs.clear()
        self.failed.clear()
        doc = self.document()
        images = _InlineImages()
        text = text.replace("\r\n", "\n")
        if re.match(r"\s*<(?:p|h[1-6]|div|ul|ol|dl|table|article|html)\b", text, re.I) and not re.search(
                r"(?m)^\s{0,3}(?:#{1,6} |[-*] |```|~~~)|`[^`\n]+`|\\<|"
                r"\n\n[ \t]*<(?:ins|u)\b|!?\[[^\]\n]*\]\(|\*\*[^*\n]+\*\*", text, re.I):
            prefix = f"<h2>{escape(heading)}</h2>" if heading else ""
            doc.setHtml(prefix + _Article(images).render(text))
        else:
            prefix = f"## {heading}\n\n" if heading else ""
            parser = _MarkdownTags(images)
            doc.setMarkdown(prefix + parser.render(text),
                            G.QTextDocument.MarkdownDialectGitHub | G.QTextDocument.MarkdownNoHTML)
            parser.apply_underlines(doc)
        images.insert(doc)
        # Qt 自行识别的 Markdown 引用式图片也计入同一篇文档的请求上限。
        urls = tuple(dict.fromkeys(fmt.name() for _, fmt in self.pictures()
                                   if api.project_image_url(fmt.name())))
        self.urls = urls[:self._MAX_INLINE_URLS]
        if len(urls) > len(self.urls):
            self._image_links(set(urls[len(self.urls):]))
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
        self.failed.add(url)
        self._image_links({url})

    def _image_links(self, urls):
        cursor = G.QTextCursor(self.document())
        for pos, fmt in reversed(list(self.pictures())):
            if fmt.name() not in urls:
                continue
            target = fmt.anchorHref() or fmt.name()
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
            cursor.insertText(fmt.property(G.QTextFormat.ImageAltText) or C.QUrl(target).host() or target, link)

    def put_image(self, url, image):
        self.failed.discard(url)
        # QTextDocument 持有已显示的资源，淘汰共享缓存不会释放它们。超预算保留原链接。
        cost = ImageCache._cost(image)
        if sum(self._image_costs.values()) - self._image_costs.get(url, 0) + cost > ImageCache.MAX_BYTES:
            self.urls = tuple(other for other in self.urls if other != url)
            self._image_links({url})
            return
        self._image_costs[url] = cost
        scroll = self.verticalScrollBar()
        top = scroll.value()
        if url in self.movies:
            discard_movie(self.movies.pop(url))
        if isinstance(image, AnimatedImage):
            movie = image.player(self)
            movie.setObjectName(url)
            movie.frameChanged.connect(self._frame)
            self.movies[url] = movie
            image = image.first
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
        self._sync_movies()

    def stop_movies(self):
        for movie in self.movies.values():
            discard_movie(movie)
        self.movies.clear()
        self._movie_cursors.clear()

    @C.Slot(int)
    def _frame(self, _index):
        movie = self.sender()
        url = movie.objectName()
        if self.movies.get(url) is not movie:
            return
        frame = movie.currentImage()
        if not frame.isNull():
            # 保持 QTextImageFormat、链接和滚动位置，换帧不用重排整份文档。
            self.images[url] = frame
            self.document().addResource(G.QTextDocument.ImageResource, C.QUrl(url), frame)
            for cursor in self._movie_cursors.get(url, ()):
                line = self.cursorRect(cursor)
                self.viewport().update(0, line.top() - 2, self.viewport().width(), line.height() + 4)

    def _sync_movies(self):
        if not self.movies:
            return
        visible = self.isVisible() and not self.window().isMinimized()
        viewport = self.viewport().rect()
        for url, movie in self.movies.items():
            cursors = self._movie_cursors.get(url, ())
            play_visible(movie, visible and any(self.cursorRect(c).intersects(viewport) for c in cursors))

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_movies()

    def hideEvent(self, event):
        for movie in self.movies.values():
            play_visible(movie, False)
        super().hideEvent(event)

    def _fit(self):
        if not self.images:
            return
        doc = self.document()
        width = max(1, self.viewport().width() - 2 * doc.documentMargin() - 2)
        self._movie_cursors.clear()
        for pos, fmt in list(self.pictures()):
            img = self.images.get(fmt.name())
            if img is None:
                continue
            # 文本光标随文档编辑自动更新位置，滚动时只检查动图所在行。
            if fmt.name() in self.movies:
                anchor = G.QTextCursor(doc)
                anchor.setPosition(pos)
                self._movie_cursors.setdefault(fmt.name(), []).append(anchor)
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
        self._sync_movies()


class _Photo(DataLabel):
    image = None
    media = None
    movie = None

    def __init__(self):
        super().__init__()
        self.slide = FrameAnim(self, smooth_long_frames=True)
        self.slide.setStartValue(0.)
        self.slide.setEndValue(1.)
        self.slide.setEasingCurve(C.QEasingCurve.OutCubic)
        self.slide.valueChanged.connect(self._step)
        self.slide.finished.connect(self._settle)
        self._previous = None
        self._blend = None

    def _step(self, value):
        self.progress = value
        self.update()

    def _settle(self):
        self.slide.stop()
        self._previous = self._blend = None
        self.update()

    def display(self, media, direction=0):
        if media is self.media:
            return
        duration = fx.ms(210, floor=0)
        previous = None
        if direction and duration and media is not None and self.image is not None and self.isVisible():
            # 快速折返时沿用最后实际画出的合成帧，不能闪到尚未到达的终点。
            if self._blend is not None:
                previous = G.QPixmap.fromImage(self._blend)
            else:
                previous = self._previous if self._previous is not None else self.image
        self._settle()
        if previous is not None:
            self._previous = previous
            self.direction = direction
            self.progress = 0.
            self.slide.setDuration(duration)
            self.slide.start()
        if self.movie is not None:
            discard_movie(self.movie)
            self.movie = None
        self.media = media
        if isinstance(media, AnimatedImage):
            self.image = media.first
            self.movie = media.player(self)
            self.movie.frameChanged.connect(self._frame)
            play_visible(self.movie, self.isVisible())
        else:
            self.image = media
        self.update()

    def _frame(self):
        if self.sender() is self.movie:
            self.image = self.movie.currentImage()
            self.update()

    def showEvent(self, event):
        super().showEvent(event)
        play_visible(self.movie, True)

    def hideEvent(self, event):
        self._settle()
        play_visible(self.movie, False)
        super().hideEvent(event)

    def resizeEvent(self, event):
        self._settle()
        super().resizeEvent(event)

    def paintEvent(self, event):
        if self.image is None:
            return super().paintEvent(event)
        with G.QPainter(self) as painter:
            painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
            if self._previous is None:
                self._draw(painter, self.image, 0)
                return
            # 复用一张透明层，只保留到翻图结束。直接叠两张半透明图会透出底色。
            scale = self.devicePixelRatioF()
            if self._blend is None or self._blend.devicePixelRatio() != scale:
                self._blend = G.QImage(self.size() * scale, G.QImage.Format_ARGB32_Premultiplied)
                self._blend.setDevicePixelRatio(scale)
            self._blend.fill(Qt.transparent)
            distance = min(48, self.width() * .05) * self.direction
            with G.QPainter(self._blend) as layer:
                layer.setRenderHint(G.QPainter.SmoothPixmapTransform)
                offset = -distance * self.progress
                if isinstance(self._previous, G.QPixmap):
                    draw_slide(layer, self._previous, C.QPointF(offset, 0))
                else:
                    self._draw(layer, self._previous, offset)
                # Source 配合全局透明度直接按比例插值两图的预乘颜色与 alpha。
                layer.setCompositionMode(G.QPainter.CompositionMode_Source)
                layer.setOpacity(self.progress)
                target = self._draw(layer, self.image, distance * (1 - self.progress))
                # 横图换竖图时也要同步淡出新图没有盖住的部分。
                outside = G.QPainterPath()
                outside.addRect(C.QRectF(self.rect()))
                outside.addRect(target)
                layer.setOpacity(1.)
                layer.setCompositionMode(G.QPainter.CompositionMode_DestinationOut)
                layer.fillPath(outside, G.QColor(0, 0, 0, round(255 * self.progress)))
            painter.drawImage(0, 0, self._blend)

    def _draw(self, painter, image, offset):
        area = self.size() - C.QSize(24, 24)
        rect = C.QRect(C.QPoint(), image.size().scaled(area, Qt.KeepAspectRatio))
        rect.moveCenter(self.rect().center())
        painter.save()
        translate_slide(painter, C.QPointF(offset, 0))
        painter.drawImage(rect, image)
        painter.restore()
        return C.QRectF(rect).translated(offset, 0.)


class _ReleaseList(_SolidListView, W.QListWidget):
    def wheel_px(self):
        return max(56, self.sizeHintForRow(0))


class _Changelog(W.QWidget):
    """左侧时间线与版本表共用选中行，右侧标题固定，正文单独滚动。"""

    def __init__(self):
        super().__init__()
        layout = W.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.rail = W.QFrame()
        self.rail.setObjectName("rail")
        self.rail.setMinimumWidth(185)
        self.rail.setMaximumWidth(245)
        side = W.QVBoxLayout(self.rail)
        side.setContentsMargins(6, 10, 5, 6)
        side.setSpacing(5)
        label = W.QLabel(tr("版本历史"))
        label.setObjectName("railLabel")
        side.addWidget(label)
        self.history = _ReleaseList()
        self.history.setAccessibleName(label.text())
        self.history.setFrameShape(W.QFrame.NoFrame)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.history.setUniformItemSizes(True)
        self.history.setMouseTracking(True)
        self.history.viewport().setCursor(Qt.PointingHandCursor)
        self.history.setItemDelegate(ReleaseDelegate(self.history))
        side.addWidget(self.history, 1)
        layout.addWidget(self.rail, 1)
        self.card = W.QFrame()
        self.card.setObjectName("releaseCard")
        layout.addWidget(self.card, 4)
        content = W.QVBoxLayout(self.card)
        content.setContentsMargins(0, 0, 0, 9)
        content.setSpacing(0)
        self.head = W.QWidget()
        head = W.QGridLayout(self.head)
        head.setContentsMargins(18, 13, 18, 12)
        head.setHorizontalSpacing(10)
        head.setVerticalSpacing(6)
        self.title = SingleLineLabel()
        self.title.setObjectName("releaseTitle")
        self.kind = W.QLabel()
        self.kind.setObjectName("releaseKind")
        self.meta = SingleLineLabel()
        self.meta.setObjectName("muted")
        head.addWidget(self.title, 0, 0)
        head.addWidget(self.kind, 0, 1, Qt.AlignVCenter)
        head.addWidget(self.meta, 1, 0, 1, 2)
        head.setColumnStretch(0, 1)
        content.addWidget(self.head)
        self.rule = W.QFrame()
        self.rule.setFixedHeight(1)
        self.rule.setObjectName("rule")
        content.addWidget(self.rule)
        self.body = _Body()
        self.body.setObjectName("changes")
        self.body.document().setDocumentMargin(16)
        content.addWidget(self.body, 1)
        self.placeholder = DataLabel()
        self.placeholder.setObjectName("muted")
        self.placeholder.setAlignment(Qt.AlignCenter)
        content.addWidget(self.placeholder, 1)
        self.fill([])
        self.show_version({})

    def fill(self, rows):
        self.rail.setVisible(len(rows) > 1)
        self.history._sw_cancel()
        self.history.itemDelegate().tiles.clear()
        with C.QSignalBlocker(self.history):
            self.history.clear()
            for row in rows[:api.PROJECT_PAGE]:
                number = row.get("version_number") or row.get("name") or "—"
                date = (row.get("date_published") or "")[:10]
                loaders = loader_names(row.get("loaders"))
                item = W.QListWidgetItem(number + "\n" + date)
                item.setData(Qt.UserRole, loaders)
                item.setToolTip(item.text() + "  " + loaders)
                self.history.addItem(item)
            self.history.scrollToTop()

    def show_version(self, version):
        for widget in (self.head, self.rule, self.body):
            widget.setVisible(bool(version))
        self.placeholder.setVisible(not version)
        if not version:
            if not self.body.document().isEmpty():
                self.body.markdown("")
            return
        self.title.setText(version.get("name") or version.get("version_number") or tr("更新日志"))
        kind = channel_name(version.get("version_type"))
        self.kind.setText(kind)
        self.kind.setVisible(bool(kind))
        self.kind.setProperty("channel", version.get("version_type", ""))
        self.kind.style().unpolish(self.kind)
        self.kind.style().polish(self.kind)
        number = version.get("version_number") or ""
        games = ", ".join(version.get("game_versions") or [])
        loader = loader_names(version.get("loaders"))
        title = self.title.text().casefold()
        self.meta.setText("    ·    ".join(filter(None, (
            number if number.casefold() not in title else "",
            (version.get("date_published") or "")[:10],
            loader if loader.casefold() not in title else "",
            "Minecraft " + games if games and games not in title else "",
            trp("下载 {0}", api.format_downloads(version["downloads"])) if version.get("downloads") else "",
        ))))
        self.body.markdown(version.get("changelog") or tr("该版本没有更新日志。"))


class ProjectPage(W.QWidget):
    back = C.Signal()
    descriptionReady = C.Signal()

    def __init__(self, hit, filters, icon_path, theme, parent, *, card_cache=None):
        super().__init__(parent)
        self.setObjectName("projectPage")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFont(G.QFont("Microsoft YaHei", 10))
        self.hit = dict(hit)
        self.pid = hit["project_id"]
        self.source = hit.get("source", "modrinth")
        self.project_url = hit.get("project_url") or ""
        if self.source == "modrinth" and not self.project_url:
            self.project_url = "https://modrinth.com/mod/" + self.pid
        self.filters = filters
        self.page = self.photo_index = 0
        self.version_row = 0
        self.pending = set()
        self.project = None
        self._card_cache = card_cache
        self._parked = False
        self.inline_cache = card_cache.images if card_cache is not None else ImageCache()
        self.pages = {}
        self._page_positions = {}
        self._page_direction = 0
        self._log_dirty = False
        self.gallery = []
        self.photos = ImageCache()
        self.closed = False
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(10)
        toolbar = W.QHBoxLayout()
        toolbar.setSpacing(12)
        self.back_button = IconButton(tr("← 返回搜索"))
        self.back_button.setToolTip("Esc")
        self.back_button.clicked.connect(self.close)
        toolbar.addWidget(self.back_button)
        platform = "CurseForge" if self.source == "curseforge" else "Modrinth"
        if hit.get("match_kind") == "exact":
            platform += "  ·  " + tr("精确匹配")
        self.platform = SingleLineLabel(platform)
        self.platform.setObjectName("muted")
        toolbar.addWidget(self.platform, 1)
        home = W.QPushButton(tr("项目主页 ↗"))
        home.setObjectName("primary")
        home.setEnabled(bool(self.project_url))
        home.clicked.connect(self._home)
        toolbar.addWidget(home)
        layout.addLayout(toolbar)
        self.landscape = Landscape()
        head = W.QGridLayout(self.landscape)
        head.setContentsMargins(18, 14, 12, 14)
        head.setHorizontalSpacing(15)
        head.setVerticalSpacing(4)
        head.setColumnStretch(1, 3)
        head.setColumnStretch(2, 2)
        self.icon = W.QLabel()
        self.icon.setFixedSize(72, 72)
        self.set_icon(icon_path)
        head.addWidget(self.icon, 0, 0, 3, 1)
        self.title = title = SingleLineLabel(hit["title"])
        title.setObjectName("title")
        self.subtitle = SingleLineLabel(hit.get("description") or "")
        self.subtitle.setObjectName("muted")
        head.addWidget(title, 0, 1)
        head.addWidget(self.subtitle, 1, 1)
        stats = W.QHBoxLayout()
        stats.setSpacing(7)
        head.addLayout(stats, 2, 1)
        self.stats = DataLabel()
        stats.addWidget(self.stats)
        self.tags = [W.QLabel() for _ in range(2)]
        for tag in self.tags:
            tag.setObjectName("tag")
            tag.setTextFormat(Qt.PlainText)
            stats.addWidget(tag, 0, Qt.AlignVCenter)
        stats.addStretch()
        self._stats(hit)
        layout.addWidget(self.landscape)
        self.tabs = ModTabs()
        self.version_filters = VersionFilters(filters)
        self.tabs.setCornerWidget(self.version_filters)
        self.version_filters.changed.connect(self._filter_versions)
        self.entrance = PageEntrance(self.tabs)
        self._last_tab = 0
        self._photo_direction = 0
        layout.addWidget(self.tabs, 1)
        self.body = _Body()
        self.body.setPlainText(tr("正在加载项目…"))
        self.tabs.addTab(self.body, tr("描述"))
        self.versions = VersionTable(theme)
        self.versions.logRequested.connect(self._show_log)
        self.tabs.addTab(self.versions, tr("版本"))
        self.changes = _Changelog()
        self.log = self.changes.body
        self.tabs.addTab(self.changes, tr("更新日志"))
        self.photo = _Photo()
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Ignored)
        self.tabs.addTab(self.photo, tr("图库"))
        nav = W.QHBoxLayout()
        self.note = SingleLineLabel()
        self.note.setObjectName("muted")
        nav.addWidget(self.note, 1)
        self.retry = W.QPushButton(tr("重试"))
        self.previous = IconButton("‹")
        self.next = IconButton("›")
        self.counter = DataLabel()
        self.open_version = W.QPushButton(tr("版本详情 ↗"))
        self.copy_link = W.QPushButton(tr("复制下载链接"))
        self.copy_link.setObjectName("primary")
        self.copy_link.clicked.connect(self._copy_link)
        self._copied = C.QTimer(self, singleShot=True, interval=1500)
        self._copied.timeout.connect(self._reset_copy)
        self.retry.clicked.connect(self._retry)
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self.open_version.clicked.connect(self._version_link)
        for widget in (self.retry, self.open_version, self.copy_link, self.previous, self.counter, self.next):
            nav.addWidget(widget)
        layout.addLayout(nav)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.versions.currentCellChanged.connect(self._row_changed)
        self.changes.history.currentRowChanged.connect(self._choose_release)
        for view in (self.body, self.versions, self.changes.history, self.log):
            view.verticalScrollBar().valueChanged.connect(self._scrolled)
        for button in self.findChildren(W.QPushButton):
            button.setCursor(Qt.PointingHandCursor)
            button.setAutoDefault(False)
        self.tabs.tabBar().setCursor(Qt.PointingHandCursor)
        self._file_fields = self._file_summary() if self.source == "curseforge" else ()
        self.set_theme(theme)
        # 按文件命中时已取到项目资料。留到切页后排版，避免重复请求和阻塞点击。
        data = hit.get("project_data")
        if self.source == "modrinth" and card_cache is not None and not data:
            data = card_cache.get(self.pid)
        if self.source == "curseforge":
            # 文件核对已带回平台的项目摘要。只展示已取得的字段，不向 Modrinth
            # 发送 CurseForge ID，也不为显示详情额外要求中转权限。
            self.project = self.hit
            for tab in range(1, self.tabs.count()):
                self.tabs.setTabVisible(tab, False)
            self.tabs.tabBar().hide()
        elif data and data.get("id") == self.pid:
            if card_cache is not None:
                # 右键返回已读项目时，侧滑的第一张快照就应含有正文。
                self._received("project", data)
                return
            self.pending.add("project")
            C.QTimer.singleShot(0, self, lambda: self._received("project", data))
        else:
            self._request("project", partial(api.fetch_modrinth_project, self.pid))
        self._render()

    def _file_summary(self):
        hit = self.hit
        info = [field for field in (
            (tr("项目 ID"), self.pid, "id"),
            (tr("匹配文件"), hit.get("matched_filename"), "path"),
            (tr("文件 ID"), hit.get("matched_file_id"), "id"),
            (tr("发布版本"), hit.get("matched_version"), "id"),
            (tr("适用版本"), " · ".join(map(str, hit.get("matched_games") or ())), "id"),
        ) if field[1]]
        rows = "".join("<tr><td><b>%s</b></td><td>%s</td></tr>" % (escape(label), escape(str(value)))
                       for label, value, _ in info)
        # 标题区只能展示一行，窄窗在这里换行显示平台返回的简介。
        summary = escape(str(hit.get("description") or "")).replace("\n", "<br>")
        intro = "<p>%s</p>" % summary if summary else ""
        self.body.setHtml("%s<h3>%s</h3><table cellpadding='6'>%s</table>" % (
            intro, escape(tr("本地 JAR 的发布信息")), rows))
        # 表格只构建一次。换肤时按单元格改字色，保留选区、滚动位置和原始简介。
        fields = []
        for table in self.body.document().rootFrame().childFrames():
            if isinstance(table, G.QTextTable):
                for row, (_, _, kind) in enumerate(info):
                    for column, role in enumerate(("key", kind)):
                        cell = table.cellAt(row, column)
                        cursor = cell.firstCursorPosition()
                        cursor.setPosition(cell.lastCursorPosition().position(), G.QTextCursor.KeepAnchor)
                        fields.append((cursor, role))
        return fields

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
        self.entrance.finish()
        self._page_direction = 0
        self.photo._settle()
        bg, fg, surface, muted = th["bg"], th["fg"], th["entry_bg"], th["muted_fg"]
        self.background = bg
        self.versions.set_theme(th)
        self.version_filters.set_theme(th)
        for label in (self.platform, self.stats, self.counter, self.note, self.photo,
                      self.changes.title, self.changes.meta, self.changes.placeholder):
            label.set_theme(th)
        for cursor, kind in self._file_fields:
            fmt = G.QTextCharFormat()
            fmt.setForeground(G.QColor(ink(th, kind)))
            cursor.mergeCharFormat(fmt)
        self.changes.history.theme = th
        self.changes.history.itemDelegate().tiles.clear()
        self.changes.history.viewport().update()
        selected, active = th["card_sel_bg"], th["card_sel_fg"]
        edge = _mix(surface, fg, .11)
        thumb = _mix(surface, fg, .32)
        hover = _mix(surface, th["card_sel_bar"], .22)
        ok = channel_color(th, "release")
        beta = channel_color(th, "beta")
        warn = channel_color(th, "alpha")
        self.landscape.set_theme(_mix(surface, th["card_sel_bar"], .085), edge)
        self.tabs.tabBar().set_color(selected)
        for browser in (self.body, self.log):
            browser.set_link_color(th.get("data_fg", active))
        self.setStyleSheet(f"""
            QWidget#projectPage {{background:{"transparent" if not self.isWindow() else bg}}}
            QLabel, QTextBrowser, QTableWidget, QPushButton {{color:{fg}}}
            QLabel {{background:transparent}}
            QLabel#title {{font-size:21px;font-weight:bold}}
            QLabel#releaseTitle {{font-size:18px;font-weight:bold}}
            QLabel#railLabel {{padding:2px 10px 4px;color:{muted};font-weight:bold}}
            QLabel#releaseKind {{color:{active};background:{selected};padding:4px 10px;border-radius:9px;font-weight:bold}}
            QLabel#releaseKind[channel="release"] {{color:{ok};background:{_mix(surface, ok, .11)}}}
            QLabel#releaseKind[channel="beta"] {{color:{beta};background:{_mix(surface, beta, .10)}}}
            QLabel#releaseKind[channel="alpha"] {{color:{warn};background:{_mix(surface, warn, .09)}}}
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
            QHeaderView::section {{background:{surface};color:{muted};padding:9px 2px;border:0;font-weight:bold}}
            QHeaderView::section:first {{padding-left:17px}}
            QTableWidget {{outline:0}}
            QFrame#rail,QFrame#releaseCard {{background:{surface};border:1px solid {edge};border-radius:12px}}
            QFrame#rule {{background:{edge};border:none}}
            QListWidget {{color:{fg};background:{surface};border:0;outline:0;padding:0}}
            QTextBrowser#changes {{background:{surface};border:none;padding:2px;border-radius:0}}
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
            if self._card_cache is not None and (key == "project" or key[0] == "body"):
                shared = ("project", self.pid) if key == "project" else key
                self._card_cache.request(shared, fetch, self._received)
            else:
                C.QThreadPool.globalInstance().start(_Request(key, fetch, self._received))

    def set_parked(self, parked):
        # 返回列表后允许在途响应落地，等到再次进入才继续取图。
        self._parked = parked
        if not parked:
            self._load_inline()
            if self.tabs.currentIndex() == 3:
                self._load_gallery()

    def _load_inline(self):
        if self._parked:
            return
        # 描述和所选版本共用缓存，同一 URL 同时只发一次请求。
        active = sum(key[0] == "body" for key in self.pending)
        for browser in ((self.log, self.body) if self.tabs.currentIndex() == 2 else (self.body,)):
            for url in browser.urls:
                if url in browser.images or url in browser.failed or ("body", url) in self.pending:
                    continue
                if url in self.inline_cache:
                    self.inline_cache.move_to_end(url)
                    browser.put_image(url, self.inline_cache[url])
                elif active < 2:
                    self._request(("body", url), partial(_image, url))
                    active += 1

    def _load_gallery(self):
        count = len(self.gallery)
        if self._parked or not count:
            return
        # 首尾也是邻图。优先补当前图和滑动方向的下一张，单图、双图靠 pending 去重。
        index = self.photo_index
        step = self._photo_direction or 1
        active = sum(key[0] == "photo" for key in self.pending)
        for i in (index, (index + step) % count, (index - step) % count):
            if active >= 2:
                break
            if i not in self.photos and ("photo", i) not in self.pending:
                self._request(("photo", i), partial(_gallery_image, self.gallery[i]))
                active += 1

    @C.Slot(object, object)
    def _received(self, key, data):
        if self.closed:
            return
        self.pending.discard(key)
        direction = 0
        if key == "project":
            if data and data.get("id", self.pid) != self.pid:
                data = None
            self.project = data
            if data is None:
                self.body.setPlainText(self.hit.get("description") or tr("（该模组未提供描述）"))
            else:
                if data.get("title"):
                    self.title.setText(data["title"])
                self._stats(data)
                self.version_filters.populate(data, self.version_filters.values())
                self.subtitle.setText(data.get("description") or self.subtitle.text())
                self.body.markdown(data.get("body") or self.subtitle.text() or tr("（该模组未提供描述）"))
                self.gallery = [x for x in data.get("gallery") or [] if _gallery_urls(x)]
        elif key[0] == "body":
            url = key[1]
            if data is not None and self._card_cache is None:
                self.inline_cache.store(url, data, url)
            # 快速换版本后，旧请求只暖缓存，不能把旧图插进新的日志。
            for browser in (self.body, self.log):
                if url in browser.urls:
                    if data is not None:
                        browser.put_image(url, data)
                    else:
                        browser.image_failed(url)
            # 后台图片返回时，不能为无关的版本表或图库多截一次整页快照。
            visible = {0: self.body, 2: self.log}.get(self.tabs.currentIndex())
            if visible is None or url not in visible.urls:
                self._load_inline()
                return
        elif key[0] == "photo":
            self.photos.store(key[1], data, self.photo_index)
            if self.tabs.currentIndex() != 3:
                return
            if key[1] != self.photo_index:
                self._load_gallery()
                return
        elif key[0] == "versions":
            if key[2] != self.version_filters.values():
                return
            self.pages[key[1]] = data
            if self.page != key[1]:
                return
            direction, self._page_direction = self._page_direction, 0
            self._fill_versions(data or [])
        self._render()
        if key == "project" and self.tabs.currentIndex() == 0:
            # 缓存命中时描述会在外层过渡期间排好，立刻替换“正在加载”的快照。
            self.descriptionReady.emit()
        if direction and data:
            self._page_entrance(direction)

    def _filter_versions(self):
        # 项目内的筛选不改上层搜索条件。切换后旧响应不能覆盖同页码的新结果。
        self.entrance.finish()
        self.pages.clear()
        self._page_positions.clear()
        self._page_direction = 0
        self.page = self.version_row = 0
        self._fill_versions([])
        self._render()

    def _fill_versions(self, rows):
        self.changes.fill(rows)
        self.versions.fill(rows[:api.PROJECT_PAGE], self.version_row)
        self._select_version()

    def _row_changed(self, row, column, previous, old_column):
        if row != previous:
            self._select_version()
            if self.tabs.currentIndex() == 1:
                self.entrance.finish()
                self._render()

    def _scrolled(self):
        # 切页后立即滚动时要直接看到列表位移，不能让入场快照挡住前几帧。
        if self.entrance.isVisible() and self.sender().isVisible():
            self.entrance.finish()

    def _selected(self):
        rows = self.pages.get(self.page) or []
        row = self.versions.currentRow()
        return rows[row] if 0 <= row < len(rows) else {}

    def _select_version(self):
        self._reset_copy()
        if self._selected():
            self.version_row = self.versions.currentRow()
        # 在页签获得焦点前同步时间线，避免 Qt 自动选择首项覆盖当前行。
        with C.QSignalBlocker(self.changes.history):
            self.changes.history.setCurrentRow(self.versions.currentRow())
        # 方向键浏览版本时，不在后台反复排版整篇更新日志。
        self._log_dirty = True

    def _choose_release(self, row):
        if row < 0 or row == self.version_row:
            return
        self.entrance.finish()
        direction = 1 if row > self.version_row else -1
        self.versions.selectRow(row)
        self._render()
        if W.QApplication.mouseButtons() & Qt.LeftButton:
            self.entrance.play(self.changes.card, direction, self.background, vertical=True)

    def _tab_changed(self, tab):
        direction = 1 if tab > self._last_tab else -1
        self._last_tab = tab
        self._page_direction = 0
        self.entrance.finish()
        self._photo_direction = 0
        self._render()
        if not self.tabs.tabBar().keyboard_select:
            self.entrance.play(self.tabs.currentWidget(), direction, self.background)

    def resizeEvent(self, event):
        self.entrance.finish()
        super().resizeEvent(event)

    def hideEvent(self, event):
        self.entrance.finish()
        self._page_direction = 0
        super().hideEvent(event)

    def _show_log(self, row):
        self.versions.selectRow(row)
        self.tabs.setCurrentIndex(2)

    def _copy_link(self):
        url = download_link(self._selected())
        if url:
            W.QApplication.clipboard().setText(url)
            self.copy_link.setText(tr("已复制链接"))
            self._copied.start()

    def _reset_copy(self):
        self._copied.stop()
        self.copy_link.setText(tr("复制下载链接"))

    def _home(self):
        webbrowser.open(self.project_url)

    def _version_link(self):
        version = self._selected().get("id")
        if version and version.isalnum():
            webbrowser.open(f"{self.project_url}/version/{version}")

    def _move(self, offset):
        self.entrance.finish()
        self._page_direction = 0
        if self.tabs.currentIndex() == 3:
            if len(self.gallery) < 2:
                return
            self._photo_direction = offset
            self.photo_index = (self.photo_index + offset) % len(self.gallery)
        elif self.tabs.currentIndex() == 2 and 0 <= self.version_row + offset < self.versions.rowCount():
            self.versions.selectRow(self.version_row + offset)
        else:
            listing = self.tabs.currentIndex() == 1
            bar = self.versions.verticalScrollBar()
            if listing and self.versions.rowCount():
                self._page_positions[self.page] = (self.version_row, bar.value())
            self.page += offset
            if self.page not in self.pages:
                # 尚未缓存时，等这一页真正到达才播放。切走、改条件、乱序回包都不抢画面。
                self._page_direction = offset
            # 列表翻页记住上次读到的位置。日志跨页则顺着版本顺序读。
            if listing:
                self.version_row, top = self._page_positions.get(self.page, (0, 0))
            else:
                self.version_row = api.PROJECT_PAGE - 1 if offset < 0 else 0
            self._fill_versions(self.pages.get(self.page) or [])
            if listing and top:
                bar.setValue(top)
        self._render()
        self._page_entrance(offset)

    def _page_entrance(self, offset):
        if self.tabs.currentIndex() == 2 and self._selected():
            self.entrance.play(self.changes.card, offset, self.background, vertical=True)
        elif self.tabs.currentIndex() == 1 and self.versions.rowCount():
            self.entrance.play(self.versions, offset, self.background)

    def _retry(self):
        if self.tabs.currentIndex() == 2 and self.log.failed:
            self.log.failed.clear()
        elif self.tabs.currentIndex() in (1, 2):
            self.pages.pop(self.page, None)
        elif self.project is None:
            self._request("project", partial(api.fetch_modrinth_project, self.pid))
        elif self.tabs.currentIndex() == 0:
            self.body.failed.clear()
        else:
            self.photos.pop(self.photo_index, None)
        self._render()

    def _render(self):
        tab = self.tabs.currentIndex()
        if tab == 2 and self._log_dirty:
            self._log_dirty = False
            self.changes.show_version(self._selected())
        self._load_inline()
        versions = tab in (1, 2)
        self.version_filters.setVisible(versions)
        self.open_version.setVisible(versions and bool(self._selected()))
        self.open_version.setEnabled(bool(self._selected().get("id")))
        self.copy_link.setVisible(tab == 1 and bool(download_link(self._selected())))
        failed = False
        note = tr("加载中…")
        note_kind = None
        counter = ""
        if versions:
            filters = self.version_filters.values()
            if self.page not in self.pages:
                self._request(("versions", self.page, filters),
                              partial(api.fetch_modrinth_versions, self.pid, self.page, *filters))
            rows = self.pages.get(self.page)
            failed = self.page in self.pages and rows is None
            if rows:
                if tab == 1:
                    filename = primary_file(self._selected()).get("filename")
                    note = filename or tr("双击版本查看更新日志")
                    note_kind = "path" if filename else None
                else:
                    note = tr("当前版本的更新日志")
                counter = trp("第 {0} 页", self.page + 1)
            elif rows == []:
                note = tr("没有符合筛选条件的版本。")
            self.previous.setEnabled(self.page > 0)
            self.next.setEnabled(len(rows or []) > api.PROJECT_PAGE)
            if tab == 2 and rows:
                position = self.page * api.PROJECT_PAGE + self.version_row + 1
                counter = (f"{position} / {self.page * api.PROJECT_PAGE + len(rows)}"
                           if len(rows) <= api.PROJECT_PAGE else str(position))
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
                    trp("发布版本 {0}", self.hit["matched_version"]) if self.hit.get("matched_version") else "",
                    trp("作者 {0}", author) if author else "",
                    trp("更新于 {0}", updated) if updated else "",
                    trp("许可证 {0}", license_id) if license_id else "",
                )))
            elif self.gallery:
                index = self.photo_index
                item = self.gallery[index]
                counter = f"{index + 1} / {len(self.gallery)}"
                self.previous.setEnabled(len(self.gallery) > 1)
                self.next.setEnabled(len(self.gallery) > 1)
                self._load_gallery()
                if index in self.photos:
                    self.photos.move_to_end(index)
                    failed = self.photos[index] is None
                    self.photo.display(self.photos[index], self._photo_direction)
                    if not failed:
                        note = item.get("title") or item.get("description") or self.hit["title"]
                    self._photo_direction = 0
            else:
                note = tr("项目暂未提供图库。")
        if failed:
            note = tr("加载失败，请重试或打开项目主页。")
            note_kind = "bad"
        elif (tab == 0 and self.body.failed) or (tab == 2 and self.log.failed):
            failed = True
            note = tr("部分图片未能加载。")
            note_kind = "warn"
        if tab == 3:
            self.photo.setText("" if self.photo.image is not None else note)
        if tab == 1 and not self.versions.rowCount():
            self.versions.empty.setText(note)
        if tab == 2 and not self._selected():
            self.changes.placeholder.setText(note)
        self.note.setText("" if versions and not self._selected() else note, data_kind=note_kind)
        self.retry.setVisible(failed)
        self.counter.setText(counter)
        titles = {2: (tr("上一个版本"), tr("下一个版本")), 3: (tr("上一张"), tr("下一张"))}
        for button, title in zip((self.previous, self.next), titles.get(tab, (tr("上一页"), tr("下一页")))):
            button.setToolTip(title)
            button.setAccessibleName(title)
            button.setVisible(bool(counter) or (versions and self.page > 0))
        self.entrance.refresh()

    def closeEvent(self, event):
        if not self.closed:
            self.closed = True
            self.body.stop_movies()
            self.log.stop_movies()
            if self._card_cache is None:
                self.inline_cache.clear()
            self.photo.display(None)
            self.photos.clear()
            self.back.emit()
        super().closeEvent(event)
