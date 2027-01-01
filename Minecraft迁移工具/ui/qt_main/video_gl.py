"""Windows 视频壁纸的 OpenGL 合成层。只在 Qt 的 windows 平台和视频路径下加载。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtOpenGL
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from shiboken6 import VoidPtr

from ui.qt_gpu import _hardware
from ui.qt_main.backdrop import VIDEO_VEIL_ALPHA, _cover_draw_rects
from ui.qt_scroll_clock import main_list_scrolling


class VideoPlanes:
    """在解码线程拷贝当前帧的有效行，解除映射后不再引用解码器的临时指针。"""

    @classmethod
    def copy_from(cls, frame, mm):
        fmt = frame.surfaceFormat()
        pf = fmt.pixelFormat().name
        space = fmt.colorSpace().name
        w, h = frame.width(), frame.height()
        if (pf not in ("Format_NV12", "Format_YUV420P") or w <= 0 or h <= 0
                or w % 2 or h % 2 or space not in ("ColorSpace_BT601", "ColorSpace_BT709",
                                                   "ColorSpace_Undefined")
                or fmt.colorTransfer().name in ("ColorTransfer_ST2084", "ColorTransfer_STD_B67")):
            return None
        nv12 = pf == "Format_NV12"
        if not frame.map(mm.QVideoFrame.ReadOnly):
            return None
        try:
            if frame.planeCount() != (2 if nv12 else 3):
                return None
            planes = []
            for i in range(frame.planeCount()):
                pw, ph = (w, h) if i == 0 else (w // 2, h // 2)
                channels = 2 if nv12 and i == 1 else 1
                stride = frame.bytesPerLine(i)
                data = frame.bits(i)
                length = stride * (ph - 1) + pw * channels
                if stride < pw * channels or stride % channels or data is None or len(data) < length:
                    return None
                planes.append((pw, ph, channels, stride // channels, bytes(data[:length])))
        finally:
            frame.unmap()
        obj = cls()
        obj.planes = planes
        obj.bt709 = space == "ColorSpace_BT709" or (space == "ColorSpace_Undefined" and h >= 720)
        obj.full = fmt.colorRange().name == "ColorRange_Full"
        # 只在换肤或回退到普通绘制时才需要生成 QImage。
        obj.frame = mm.QVideoFrame(frame)
        return obj

    def isNull(self):
        return False

    def toImage(self):
        return self.frame.toImage()

    def preview_image(self, max_side):
        """弹窗只需一张模糊小图。先缩小已复制的 YUV 平面，避开首次整帧 toImage 的阻塞。"""
        from PIL import Image

        w, h = self.planes[0][:2]
        scale = min(1., max_side / max(w, h))
        size = max(1, round(w * scale)), max(1, round(h * scale))
        bands = []
        for width, height, channels, stride, data in self.planes:
            # NV12 的 U、V 交错存储，YUV420P 的三个通道各自独立。stride 以像素为单位。
            for channel in range(channels):
                plane = Image.frombytes("L", (width, height), data[channel::channels], "raw", "L", stride, 1)
                factor = max(width, height) // max_side
                if factor >= 2:
                    plane = plane.reduce(factor)
                bands.append(plane.resize(size, Image.Resampling.NEAREST))

        # 用 RGB 三个槽位装入 Y、U、V，按下方着色器相同的色域和量程一次转完。
        y = 1. if self.full else 255 / 219
        uv = 1. if self.full else 255 / 224
        offset = 0. if self.full else -16 * y

        def row(u, v):
            return y, uv * u, uv * v, offset - 128 * uv * (u + v)

        if self.bt709:
            matrix = row(0, 1.5748) + row(-.187324, -.468124) + row(1.8556, 0)
        else:
            matrix = row(0, 1.402) + row(-.344136, -.714136) + row(1.772, 0)
        rgb = Image.merge("RGB", bands).convert("RGB", matrix)
        return QtGui.QImage(rgb.tobytes(), *size, size[0] * 3, QtGui.QImage.Format_RGB888).copy()


# 用全屏三角形覆盖整个视口。Qt 图片左上为原点，纹理采样只在这里翻转一次。
_VERTEX = """#version 330
out vec2 uv;
uniform vec4 crop;
void main(){
 vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
 gl_Position=vec4(p*2.0-1.0,0.0,1.0);
 uv=crop.xy+vec2(p.x,1.0-p.y)*crop.zw;
}"""

_FRAGMENT = """#version 330
uniform sampler2D luma, chroma, planeV;
uniform bool planar, fullRange, bt709;
uniform vec4 veil;
uniform float opacity;
in vec2 uv;
out vec4 color;
void main(){
    float y = texture(luma, uv).r;
    vec2 c = texture(chroma, uv).rg;
    if (planar) c.y = texture(planeV, uv).r;
    c -= 128.0 / 255.0;
    if (!fullRange) {
        y = (y - 16.0/255.0) * (255.0/219.0);
        c *= 255.0/224.0;
    }
    vec3 rgb = vec3(y) + (bt709
        ? vec3(1.5748*c.y, -0.187324*c.x - 0.468124*c.y, 1.8556*c.x)
        : vec3(1.402*c.y, -0.344136*c.x - 0.714136*c.y, 1.772*c.x));
    color = vec4(mix(clamp(rgb, 0.0, 1.0), veil.rgb, veil.a), opacity);
}
"""

_TEXTURE_2D, _TEXTURE0, _UNSIGNED_BYTE = 0x0DE1, 0x84C0, 0x1401
_R8, _RED, _RG8, _RG = 0x8229, 0x1903, 0x822B, 0x8227
_ROW_LENGTH, _ALIGNMENT = 0x0CF2, 0x0CF5
_BLEND, _SRC_ALPHA, _ONE_MINUS_SRC_ALPHA = 0x0BE2, 0x0302, 0x0303


class VideoLayer(QOpenGLWidget):
    """前景保留在 Qt backing store 中，视频只更新自己的 FBO。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setUpdateBehavior(QOpenGLWidget.PartialUpdate)
        self.setAutoFillBackground(False)
        self.setGeometry(parent.rect())
        self.pending = False
        self._foreground_veil = False
        self.failed = False
        self.renderer = ""
        self._textures = {}
        self._uploaded = [None, None]  # 当前帧、循环交叉淡化的下一帧
        self.overlays = []
        self._sizes = {}
        self._program = self._vao = None
        self.aboutToCompose.connect(self._compose)
        self._flush = QtCore.QTimer(self)
        self._flush.setSingleShot(True)
        self._flush.setTimerType(QtCore.Qt.PreciseTimer)
        self._flush.timeout.connect(self._request_composition)

    def clear_overlays(self):
        for overlay in tuple(self.overlays):
            overlay.stop()

    def set_foreground_veil(self, active):
        """换肤快照已经包含主题纱，切换期间只合成原视频。暂停帧也要重画。"""
        if self._foreground_veil != active:
            self._foreground_veil = active
            self.request_frame()

    def request_frame(self):
        if self.isVisible() and not self.isValid():
            self._fail()
            return
        self.pending = True
        if main_list_scrolling(self.window()):
            # 优先随下一次清单绘制一起合成，避免在两个滚动帧之间再阻塞一次交换。
            # 慢滚或即将停下时，整数滚动位置可能没有变化，不能一直等前景。
            if not self._flush.isActive():
                self._flush.start(6)
            return
        self._request_composition()

    def _request_composition(self):
        if not self.pending or self.failed or not self.isVisible():
            return
        # GL 控件与普通控件同时 update 时 Qt 会把整张纹理范围并入重绘区。
        # 只请求一次普通合成，在 aboutToCompose 中刷新已保留的纹理。
        self.parentWidget().update(0, 0, 1, 1)

    def _fail(self):
        if not self.failed:
            self.failed = True
            QtCore.QTimer.singleShot(0, self, self._fallback)

    def _fallback(self):
        parent = self.parentWidget()
        if parent is not None and parent._video_layer is self:
            parent._drop_video_layer()
            parent.update()

    def initializeGL(self):
        try:
            ctx = self.context()
            self.renderer = ctx.functions().glGetString(0x1F01) or ""
            if not _hardware(ctx, self.renderer):
                self._fail()
                return
            ctx.aboutToBeDestroyed.connect(self.release_resources)
            shader = QtOpenGL.QOpenGLShader
            self._program = p = QtOpenGL.QOpenGLShaderProgram()
            self._vao = QtOpenGL.QOpenGLVertexArrayObject()
            if not (p.addShaderFromSourceCode(shader.Vertex, _VERTEX)
                    and p.addShaderFromSourceCode(shader.Fragment, _FRAGMENT)
                    and p.link() and self._vao.create()):
                self._fail()
                return
            self._loc = {key: p.uniformLocation(key) for key in
                         ("crop", "veil", "luma", "chroma", "planeV", "planar",
                          "fullRange", "bt709", "opacity")}
        except Exception:
            self._fail()

    def release_resources(self):
        self._uploaded = [None, None]
        if self._program is None:
            return
        if not self.isValid():
            # 上下文已丢失，不能在其它控件的上下文里销毁同名纹理。
            self._textures.clear()
            self._sizes.clear()
            self._vao = self._program = None
            return
        self.makeCurrent()
        try:
            for tex in self._textures.values():
                tex.destroy()
            self._textures.clear()
            self._sizes.clear()
            if self._vao is not None:
                self._vao.destroy()
            self._vao = self._program = None
        finally:
            self.doneCurrent()

    def _compose(self):
        if not self.pending or self.failed or not self.isVisible():
            return
        if not self.isValid() or not self.defaultFramebufferObject():
            self._fail()
            return
        self.makeCurrent()
        try:
            if QtGui.QOpenGLContext.currentContext() is not self.context():
                self._fail()
                return
            self.paintGL()
            # Qt 合成器使用共享上下文，确保本次写入已提交，不阻塞等待 GPU 完成。
            self.context().functions().glFlush()
        finally:
            self.doneCurrent()

    def _upload(self, f, key, plane):
        w, h, channels, stride, data = plane
        if key not in self._textures:
            T = QtOpenGL.QOpenGLTexture
            tex = T(T.Target2D)
            if not tex.create():
                raise RuntimeError("Cannot allocate video texture")
            tex.setMinMagFilters(T.Linear, T.Linear)
            tex.setWrapMode(T.ClampToEdge)
            self._textures[key] = tex
        self._textures[key].bind()
        internal, fmt = (_RG8, _RG) if channels == 2 else (_R8, _RED)
        f.glPixelStorei(_ROW_LENGTH, stride)
        size = (w, h, channels)
        if self._sizes.get(key) != size:
            f.glTexImage2D(_TEXTURE_2D, 0, internal, w, h, 0, fmt, _UNSIGNED_BYTE, VoidPtr(data))
            self._sizes[key] = size
        else:
            f.glTexSubImage2D(_TEXTURE_2D, 0, 0, 0, w, h, fmt, _UNSIGNED_BYTE, VoidPtr(data))

    def _draw(self, f, frame, opacity, stream=0):
        w, h = frame.planes[0][:2]
        src, dst = _cover_draw_rects(w, h, self.width(), self.height(), *self.parentWidget().offset())
        sx, sy = src.width() / dst.width() / w, src.height() / dst.height() / h
        loc = self._loc
        f.glUniform4f(loc["crop"], src.x()/w - dst.x()*sx, src.y()/h - dst.y()*sy,
                      self.width()*sx, self.height()*sy)
        f.glUniform1i(loc["planar"], int(len(frame.planes) == 3))
        f.glUniform1i(loc["fullRange"], int(frame.full))
        f.glUniform1i(loc["bt709"], int(frame.bt709))
        f.glUniform1f(loc["opacity"], opacity)
        # 解码约 24–60Hz，前景动画可能是 144Hz。只上传新帧，重绘时复用已驻留的纹理。
        for index, plane in enumerate(frame.planes):
            key = stream, index
            f.glActiveTexture(_TEXTURE0 + index)
            if frame is self._uploaded[stream]:
                self._textures[key].bind()
            else:
                self._upload(f, key, plane)
        self._uploaded[stream] = frame
        f.glDrawArrays(0x0004, 0, 3)  # GL_TRIANGLES

    def _draw_overlays(self, dpr):
        # aboutToCompose 也会调用 paintGL，此时 QWidget 没有可用的绘制事件。
        # 直接指向当前视频 FBO，坐标与原 QWidget 保持一致。
        device = QtOpenGL.QOpenGLPaintDevice(self.size() * dpr)
        device.setDevicePixelRatio(dpr)
        with QtGui.QPainter(device) as painter:
            if not painter.isActive():
                self._fail()
                return
            for overlay in tuple(self.overlays):
                # 换肤快照已经包含日志和清单，不能再叠一层正在滚动的文字。
                if overlay.full_window == self._foreground_veil:
                    overlay.paint(painter)

    def paintGL(self):
        if self.failed or self._program is None:
            return
        self.pending = False
        self._flush.stop()
        bg = self.parentWidget()
        try:
            f = self.context().functions()
            dpr = self.devicePixelRatioF()
            size = self.size() * dpr
            f.glViewport(0, 0, size.width(), size.height())
            color = bg._bg_color().getRgbF()
            if bg._video_img.isNull():
                f.glClearColor(*color)
                f.glClear(0x4000)
                if self.overlays:
                    self._draw_overlays(dpr)
                return
            if not self._program.bind():
                self._fail()
                return
            self._vao.bind()
            try:
                f.glDisable(_BLEND)
                f.glPixelStorei(_ALIGNMENT, 1)
                for index, key in enumerate(("luma", "chroma", "planeV")):
                    f.glUniform1i(self._loc[key], index)
                veil = 0.0 if self._foreground_veil else VIDEO_VEIL_ALPHA / 255.0
                f.glUniform4f(self._loc["veil"], *color[:3], veil)
                self._draw(f, bg._video_img, 1.0)
                if bg._video_blend_alpha > 0 and not bg._video_blend_img.isNull():
                    f.glEnable(_BLEND)
                    f.glBlendFuncSeparate(_SRC_ALPHA, _ONE_MINUS_SRC_ALPHA, 0, 1)
                    self._draw(f, bg._video_blend_img, min(1.0, bg._video_blend_alpha), stream=1)
                elif self._uploaded[1] is not None:
                    # 淡化结束就释放副帧及其显存，不长期占用两份高分辨率纹理。
                    self._uploaded[1] = None
                    for key in tuple(self._textures):
                        if key[0] == 1:
                            self._textures.pop(key).destroy()
                            self._sizes.pop(key, None)
                if f.glGetError():
                    self._fail()
            finally:
                f.glDisable(_BLEND)
                f.glPixelStorei(_ROW_LENGTH, 0)
                f.glPixelStorei(_ALIGNMENT, 4)
                f.glActiveTexture(_TEXTURE0)
                self._vao.release()
                self._program.release()
            if self.overlays:
                self._draw_overlays(dpr)
        except Exception:
            self._fail()
