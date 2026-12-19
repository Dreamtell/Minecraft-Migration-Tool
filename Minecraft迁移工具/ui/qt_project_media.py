"""项目图片的解码、按需播放和有界缓存。工作线程只返回 QImage 和压缩数据。"""
from collections import OrderedDict
from dataclasses import dataclass

from PySide6 import QtCore as C, QtGui as G


@dataclass(frozen=True)
class AnimatedImage:
    first: G.QImage
    data: bytes
    format: bytes

    def player(self, parent):
        # QMovie 需要可回绕的缓冲区，生命周期跟随播放器。逐帧解码，不缓存整段位图。
        movie = G.QMovie(parent)
        buf = C.QBuffer(movie)
        buf.setData(self.data)
        buf.open(C.QIODevice.ReadOnly)
        movie.setDevice(buf)
        movie.setFormat(self.format)
        movie.setScaledSize(self.first.size())
        movie.setCacheMode(G.QMovie.CacheNone)
        return movie


def decode_image(data):
    buf = C.QBuffer()
    buf.setData(data)
    buf.open(C.QIODevice.ReadOnly)
    reader = G.QImageReader(buf)
    size = reader.size()
    kind = bytes(reader.format())
    if (size.isEmpty() or size.width() * size.height() > 16000000
            or kind not in (b"png", b"jpeg", b"webp", b"gif")):
        return None
    if max(size.width(), size.height()) > 1600:
        reader.setScaledSize(size.scaled(1600, 1600, C.Qt.KeepAspectRatio))
    animated = reader.supportsAnimation() and reader.imageCount() != 1
    img = reader.read()
    if img.isNull():
        return None
    return AnimatedImage(img, data, kind) if animated else img


def play_visible(movie, visible):
    if movie is None:
        return
    if visible and movie.state() == G.QMovie.NotRunning:
        movie.start()
    elif visible and movie.state() == G.QMovie.Paused:
        movie.setPaused(False)
    elif not visible and movie.state() == G.QMovie.Running:
        movie.setPaused(True)


def discard_movie(movie):
    movie.stop()
    movie.deleteLater()


class ImageCache(OrderedDict):
    """仅在当前项目内保留最近看过的图。动图只计压缩数据与首帧。"""

    MAX_COUNT = 12
    MAX_BYTES = 64 * 1024 * 1024

    @staticmethod
    def _cost(image):
        if isinstance(image, AnimatedImage):
            return image.first.sizeInBytes() + len(image.data)
        return image.sizeInBytes() if image is not None else 0

    def store(self, index, image, current):
        self[index] = image
        self.move_to_end(index)
        if current in self:
            self.move_to_end(current)
        total = sum(self._cost(item) for item in self.values())
        while len(self) > 1 and (len(self) > self.MAX_COUNT or total > self.MAX_BYTES):
            _, old = self.popitem(last=False)
            total -= self._cost(old)
