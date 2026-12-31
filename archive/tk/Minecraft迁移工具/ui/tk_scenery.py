"""Tk 工具条剩余空间中的静态场景。这里只依赖 Pillow，不加载 Qt。"""
import tkinter as tk

from PIL import Image, ImageTk

from ui.window_art import HEIGHT, fit_scene, landscape


class Scenery(tk.Canvas):
    def __init__(self, row, name, height):
        super().__init__(row, width=1, height=height, bd=0, highlightthickness=0, takefocus=0)
        self._name = name
        self._image = self.create_image(0, 0)
        self._key = None
        self.set_corner_bg(row.cget("bg"))
        self.bind("<Configure>", self._paint)

    def set_corner_bg(self, bg):
        # 主题遍历会把父容器实际的底色传给自绘 Canvas。
        self.configure(bg=bg)
        r, g, b = self.winfo_rgb(bg)
        self._night = max(r, g, b) + min(r, g, b) < 65536
        self._paint()

    def _paint(self, event=None):
        width, height = self.winfo_width(), self.winfo_height()
        fitted = fit_scene(width, height)
        if fitted is None:
            self.itemconfigure(self._image, state="hidden")
            return
        # 窗口比完整风景还宽时，拖动只需重新居中。
        key = fitted, self._night
        if key != self._key:
            span, size = fitted
            mode = Image.Resampling.NEAREST if size[1] >= HEIGHT else Image.Resampling.BOX
            image = landscape(self._name, self._night, span).resize(size, mode)
            self._photo = ImageTk.PhotoImage(image, master=self)
            self._key = key
        self.coords(self._image, width // 2, height // 2)
        self.itemconfigure(self._image, image=self._photo, state="normal")


def pack_scene(row, name, height=1):
    """最后 pack，给同排控件和翻译后的长文字让位。"""
    Scenery(row, name, height).pack(side="left", fill="both", expand=True)
