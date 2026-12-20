"""窗口里的像素远景。Qt 与 Tk 共用同一份原画，不依赖窗口系统或外部图片。"""
from functools import lru_cache
from random import Random

from PIL import Image, ImageChops, ImageDraw

WIDTH, HEIGHT = 448, 48
_C = WIDTH // 2


class _Valley:
    """横坐标从画面中央算起。两翼是可裁掉的远山，地平线在第 35 行。"""

    def __init__(self, night, sky):
        self.image = Image.new("RGBA", (WIDTH, HEIGHT))
        self.draw = ImageDraw.Draw(self.image)
        self.rng = Random(17)
        self.night = night
        self.ink = "#111b35" if night else "#253f52"
        self.stone = "#435579" if night else "#7796a2"
        self.light = "#91b4cc" if night else "#fae3bf"
        self.wood = "#80474a" if night else "#ac5e40"
        self.leaf = "#185266" if night else "#257361"
        self.tip = "#328389" if night else "#7ab65c"
        self.gold = "#ffb951" if night else "#ffce65"
        self.glass = "#fff2ac" if night else "#9be9e6"
        self.sky(*sky)

    def rect(self, x, y, w, h, color):
        self.draw.rectangle((_C+x, y, _C+x+w-1, y+h-1), fill=color)

    def line(self, x, y, u, v, color):
        self.draw.line((_C+x, y, _C+u, v), fill=color)

    def poly(self, color, *points):
        self.draw.polygon([(_C+x, y) for x, y in points], fill=color)

    def disc(self, x, y, r, color):
        self.draw.ellipse((_C+x-r, y-r, _C+x+r, y+r), fill=color)

    def sky(self, top, horizon, sun):
        rng = self.rng
        a, b = bytes.fromhex(top), bytes.fromhex(horizon)
        for y in range(36):
            # 只让天空融入底色，旗帜、星星和蒸汽仍可越过天际线。
            color = tuple((m*(35-y)+n*y)//35 for m, n in zip(a, b))
            self.rect(-_C, y, WIDTH, 1, (*color, min(250, y*18)))
        if self.night:
            for _ in range(85):
                x, y = rng.randrange(-_C, _C), rng.randrange(1, 22)
                self.rect(x, y, 1, 1, rng.choice(("#86acda", "#fae9ca", "#b6f5ff")))
            for x, y in ((-103, 9), (-25, 4), (33, 9), (89, 5), (152, 13)):
                self.rect(x-1, y, 3, 1, "#a9c7ff")
                self.rect(x, y-1, 1, 3, "#e3ffff")
        else:
            for _ in range(14):
                x, y = rng.randrange(-_C, _C), rng.randrange(4, 18)
                self.rect(x, y, 22, 2, "#ebfaff")
                self.rect(x+6, y-2, 11, 2, "#ffffff")
                self.rect(x+9, y-3, 5, 1, "#ffffff")
                self.rect(x-3, y+3, 15, 1, "#d1f2f7")
        self.disc(sun, 12, 7, "#99d9f4" if self.night else "#ffdf80")
        self.disc(sun, 12, 6, "#edffff" if self.night else "#fff8ce")
        if self.night:
            for dx, dy, w in ((-3, -3, 2), (2, 1, 3), (2, 2, 2), (0, 4, 2)):
                self.rect(sun+dx, 12+dy, w, 1, "#c2edf8")
        else:
            for x, y in ((sun+13, 11), (sun+20, 8), (sun+26, 13)):
                self.rect(x, y, 2, 1, self.stone)
                self.rect(x+2, y+1, 1, 1, self.stone)
                self.rect(x+3, y, 2, 1, self.stone)

        # 雪线和背光坡分开画，近山遮住远山的山脚。
        for x in range(-240, 236, 30):
            y = rng.randint(7, 19)
            if abs(x-sun) < 21:
                y = 20
            self.poly("#5269a1" if self.night else "#7fabbc",
                      (x-31, 35), (x, y), (x+30, 35))
            self.poly("#374e85" if self.night else "#628b9c",
                      (x, y+1), (x+30, 35), (x+2, 35), (x+6, y+10))
            self.poly("#b7dbec" if self.night else "#f4ffff",
                      (x-8, y+7), (x, y), (x+8, y+7), (x+2, y+4),
                      (x+2, y+7), (x-2, y+4))
        forest = "#244570" if self.night else "#3b8c8e"
        for x in range(-_C, _C, 2):
            y = 27 + int(4*abs(x % 64-32)/32) - rng.randrange(5)
            self.rect(x, y, 2, 35-y, forest)
        water = "#224b76" if self.night else "#4ba7b1"
        self.rect(-_C, 35, WIDTH, 13, water)
        for _ in range(160):
            x, y = rng.randrange(-_C, _C), rng.randrange(35, 48)
            color = forest if rng.randrange(2) else ("#42729a" if self.night else "#92dad2")
            self.rect(x, y, rng.randint(2, 8), 1, color)
        for y in range(35, 48, 2):
            self.rect(sun+rng.randint(-9, 0), y, rng.randint(4, 12), 1, "#ffdf95")

    def pine(self, x, y, h):
        self.rect(x-1, y-h+2, 2, h-2, self.ink)
        for i in (4, 3, 2):
            w, b = max(2, h*i//14), y-h+h*i//5
            self.poly(self.ink, (x-w, b), (x, b-w-3), (x+w, b))
            self.poly(self.leaf, (x-w, b-1), (x, b-w-3), (x+1, b-2))
            self.line(x-w, b-1, x-1, b-w-2, self.tip)

    def banks(self, gap):
        for side in (-1, 1):
            for i in range(gap, _C+8, 7):
                x = i*side
                y = 36-min(5, (i-gap)//9)+self.rng.randrange(3)
                self.rect(x-5, y, 11, 48-y, self.ink)
                self.rect(x-5, y, 11, 3, self.leaf)
                self.rect(x-5, y, 11, 1, self.tip)
                if i > gap+8:
                    self.pine(x, y, self.rng.randrange(8, 26))

    def lantern(self, x, y):
        self.rect(x-1, y, 3, 4, self.gold)
        self.rect(x, y, 1, 3, "#fff9c6")
        self.rect(x-2, y-1, 5, 1, self.ink)

    def house(self, x, y, w, roof):
        self.rect(x, y-10, w, 10, self.ink)
        self.rect(x+1, y-9, w-4, 9, self.wood)
        self.rect(x+w-6, y-18, 3, 7, self.ink)
        self.poly(self.ink, (x-3, y-9), (x+3, y-16), (x+w-3, y-16), (x+w+2, y-9))
        self.poly(roof, (x-2, y-11), (x+3, y-16), (x+w-4, y-16), (x+w, y-11))
        self.rect(x+3, y-16, w-6, 1, self.light)
        for i in range(x+2, x+w-5, 6):
            self.rect(i, y-7, 4, 5, self.ink)
            self.rect(i, y-6, 3, 3, self.glass)
            self.rect(i+1, y-6, 1, 3, self.gold)

    def railway(self):
        self.banks(82)
        self.house(69, 31, 22, "#bb463b")
        self.house(-90, 31, 16, self.tip)
        # 石砌高架桥下留出湖水和月光。
        for x in range(-84, 85, 24):
            for i, inset in enumerate((8, 5, 3, 2, 1, 1)):
                self.rect(x-2-inset, 33+i, 5+2*inset, 1, self.ink)
            self.rect(x-2, 36, 5, 12, self.ink)
            self.rect(x-2, 35, 2, 13, self.stone)
            self.rect(x-3, 43, 7, 2, self.stone)
        self.rect(-95, 29, 190, 5, self.ink)
        self.rect(-95, 30, 190, 1, self.light)
        for x in range(-90, 90, 5):
            self.rect(x, 32, 3, 1, self.stone)
        for x in (-59, 57):
            self.rect(x, 22, 1, 7, self.ink)
            self.lantern(x, 20)
        # 蒸汽机车和两节木箱货车。
        for x in (-31, -13, 6, 24):
            self.rect(x, 25, 18, 2, self.ink)
            for i in (x+3, x+13):
                self.disc(i, 27, 2, self.ink)
                self.rect(i, 27, 1, 1, self.light)
        for x in (-30, -12):
            for i in (x, x+8):
                self.rect(i, 18, 8, 7, self.ink)
                self.rect(i+1, 19, 6, 5, self.wood)
                self.line(i+1, 19, i+6, 23, self.gold)
                self.line(i+1, 23, i+6, 19, self.gold)
        self.rect(6, 13, 14, 12, self.ink)
        self.rect(4, 12, 18, 2, "#df5941")
        self.rect(9, 16, 8, 5, self.glass)
        self.rect(12, 16, 2, 5, self.ink)
        self.rect(20, 18, 19, 7, "#b93538")
        self.rect(20, 18, 18, 2, "#ff8751")
        self.rect(31, 12, 5, 6, self.ink)
        self.rect(29, 11, 9, 2, self.ink)
        self.rect(5, 24, 34, 1, self.gold)
        self.lantern(39, 21)
        for x, y, r in ((32, 8, 1), (28, 6, 2), (24, 4, 2), (20, 4, 3), (15, 3, 2), (9, 3, 1)):
            self.disc(x, y, r, "#bdd0e7" if self.night else "#fffefa")

    def archive(self):
        self.banks(52)
        self.rect(-44, 34, 88, 4, self.ink)
        self.rect(-43, 35, 86, 1, self.stone)
        for x in (-34, -17, 9, 26):
            self.house(x, 34, 18, "#408787")
        # 临水的钟楼与两翼藏书室。
        self.rect(-11, 13, 22, 21, self.ink)
        self.rect(-9, 13, 16, 21, self.stone)
        self.poly(self.ink, (-14, 14), (0, 2), (14, 14))
        self.poly("#3c9292", (-11, 12), (0, 2), (3, 12))
        self.rect(-13, 13, 26, 1, self.gold)
        self.rect(0, 0, 1, 5, self.ink)
        self.rect(1, 0, 6, 2, "#fa6850")
        self.disc(0, 20, 7, self.ink)
        self.disc(0, 20, 6, self.gold)
        self.disc(0, 20, 5, "#fff8cf")
        self.line(0, 16, 0, 20, self.ink)
        self.line(0, 20, 3, 22, self.ink)
        for x in (-6, -1, 4):
            self.rect(x, 29, 3, 5, self.ink)
            self.rect(x, 30, 2, 4, self.glass)
        for x in (-27, 27):
            self.pine(x, 36, 19)
        for x in range(-40, 42, 8):
            self.rect(x, 38, 3, 4, self.stone)
            self.rect(x, 43, 4, 1, self.gold)

    def towers(self):
        self.banks(45)
        for x, flag in ((-33, "#ff785b"), (33, "#3bd6c1")):
            self.rect(x-8, 17, 16, 20, self.ink)
            self.rect(x-7, 17, 10, 20, self.stone)
            self.rect(x-10, 15, 20, 4, self.ink)
            self.rect(x-10, 16, 20, 1, self.light)
            for i in range(-9, 10, 5):
                self.rect(x+i, 12, 3, 4, self.ink)
            self.rect(x, 3, 1, 13, self.ink)
            self.poly(flag, (x+1, 3), (x+13, 4), (x+9, 6), (x+12, 8), (x+1, 8))
            self.rect(x-2, 20, 5, 10, flag)
            self.rect(x-1, 22, 3, 3, self.glass)
            self.rect(x-11, 35, 22, 5, self.ink)
            self.pine(x+(14 if x > 0 else -14), 37, 17)
        for x in range(-25, 26):
            y = 31-round(7*(x/25)**2)
            self.rect(x, y-5, 1, 1, self.ink)
            self.rect(x, y, 1, 2, self.wood)
            if x % 4 == 0:
                self.rect(x, y-5, 1, 8, self.ink)
                self.rect(x, y-5, 1, 1, self.gold)

    def harbour(self):
        self.banks(82)
        self.house(-45, 35, 26, "#d86541")
        # 栈桥、吊臂和悬在货舱上方的木箱。
        for x in range(-54, 22, 9):
            self.rect(x, 34, 3, 10, self.ink)
        self.rect(-58, 34, 75, 3, self.ink)
        self.rect(-58, 34, 75, 1, self.light)
        self.rect(-10, 10, 5, 24, self.ink)
        self.rect(-10, 10, 2, 24, self.wood)
        self.line(-10, 5, 15, 12, self.ink)
        self.line(-9, 25, 4, 12, self.ink)
        self.line(-9, 24, 4, 11, self.ink)
        self.rect(-18, 11, 35, 3, self.ink)
        self.rect(-18, 11, 35, 1, self.gold)
        self.rect(13, 14, 1, 7, self.ink)
        for x, y in ((9, 20), (-23, 25), (-33, 25), (-30, 16), (-3, 25)):
            self.rect(x, y, 10, 9, self.ink)
            self.rect(x+1, y+1, 8, 7, self.wood)
            self.line(x+1, y+1, x+8, y+7, self.gold)
            self.line(x+1, y+7, x+8, y+1, self.gold)
        self.ship(35)

    def ship(self, x):
        self.poly(self.ink, (x-17, 33), (x+17, 33), (x+12, 39), (x-11, 39))
        self.rect(x-14, 34, 27, 2, self.wood)
        self.rect(x, 11, 1, 23, self.ink)
        self.rect(x, 11, 7, 2, "#fa6842")
        self.poly("#ffefd7", (x-2, 14), (x-2, 31), (x-13, 31))
        self.poly("#ef7251", (x+2, 15), (x+2, 31), (x+14, 31))
        self.rect(x-10, 41, 23, 1, self.stone)

    def lighthouse(self):
        self.ship(-23)
        self.poly(self.ink, (0, 40), (18, 29), (32, 32), (52, 40))
        self.rect(15, 13, 12, 21, "#ffebcb")
        for y in (17, 26):
            self.rect(15, y, 12, 5, "#dc5340")
        self.rect(15, 13, 3, 21, self.wood)
        self.rect(19, 30, 4, 5, self.ink)
        self.rect(12, 12, 18, 3, self.ink)
        self.rect(16, 6, 10, 6, self.gold)
        self.rect(18, 6, 6, 6, "#fff9c6")
        self.poly(self.ink, (13, 6), (21, 1), (29, 6))
        self.poly("#faeb9c", (16, 8), (-28, 4), (-28, 5))
        self.line(16, 9, -20, 13, "#faeb9c")
        self.pine(33, 36, 14)

    def workshop(self):
        self.banks(60)
        self.rect(-51, 34, 88, 5, self.ink)
        for x, h in ((-24, 26), (-11, 30)):
            self.rect(x, 35-h, 8, h, self.ink)
            self.rect(x+1, 35-h, 5, h, self.wood)
            for y in range(35-h, 26, 5):
                self.rect(x, y, 8, 2, "#ce694a")
            self.rect(x-1, 34-h, 10, 2, self.ink)
        self.house(-38, 34, 22, self.stone)
        self.house(6, 34, 23, self.leaf)
        self.rect(-15, 17, 27, 18, self.ink)
        self.poly(self.wood, (-19, 18), (-2, 9), (16, 18))
        self.line(-19, 18, -2, 9, self.gold)
        self.line(-2, 9, 16, 18, self.gold)
        self.rect(-11, 21, 18, 12, self.stone)
        self.rect(-9, 23, 14, 10, self.ink)
        for i, h in enumerate((2, 5, 3, 4, 8, 6, 4, 3, 5, 2)):
            self.rect(i-7, 32-h, 1, h, "#ff6e36")
            self.rect(i-7, 32-h//2, 1, h//2, "#ffdf62")
        for r, color in ((12, self.ink), (11, self.wood), (9, self.ink)):
            self.disc(28, 28, r, color)
        for x, y in ((10, 0), (7, 7), (0, 10), (-7, 7)):
            self.line(28-x, 28-y, 28+x, 28+y, self.gold)
        self.disc(28, 28, 3, self.wood)
        self.disc(28, 28, 1, self.light)
        self.pine(-47, 36, 22)
        self.pine(48, 37, 15)
        for x, y in ((-12, 40), (-4, 43), (-8, 45), (28, 42)):
            self.rect(x, y, 12, 1, self.gold)

    def observatory(self):
        self.banks(60)
        self.poly(self.ink, (-60, 39), (-36, 32), (-16, 25), (22, 25), (50, 39))
        self.disc(0, 21, 15, self.ink)
        self.disc(0, 21, 14, self.stone)
        self.disc(-3, 20, 12, self.light)
        self.disc(0, 20, 11, self.stone)
        self.poly(self.ink, (5, 12), (26, 1), (31, 8), (9, 19))
        self.line(10, 13, 27, 4, self.gold)
        self.line(24, 2, 29, 10, self.gold)
        self.rect(-19, 20, 38, 3, self.ink)
        self.rect(-14, 23, 28, 10, self.stone)
        for x in range(-11, 13, 6):
            self.rect(x, 24, 4, 8, self.ink)
            self.rect(x+1, 25, 2, 4, self.glass)
        self.pine(-29, 36, 19)
        self.pine(25, 35, 16)
        self.line(-34, 8, -15, 2, "#f7f5cf")
        self.disc(-34, 8, 1, "#fffccf")

    def camp(self):
        self.banks(36)
        self.rect(-37, 34, 75, 5, self.ink)
        self.rect(-37, 34, 75, 1, self.tip)
        self.pine(-33, 35, 31)
        self.pine(-21, 34, 22)
        self.pine(33, 35, 25)
        self.poly("#d45d38", (-24, 34), (-12, 15), (4, 15), (16, 34))
        self.poly("#ffbf50", (-24, 34), (-12, 15), (0, 34))
        self.poly(self.ink, (-19, 34), (-12, 21), (-6, 34))
        self.line(-12, 15, 4, 15, self.light)
        self.rect(18, 34, 12, 2, self.wood)
        self.poly("#f25134", (19, 33), (18, 26), (21, 29), (23, 21), (28, 30), (28, 33))
        self.poly("#ffe175", (21, 33), (23, 27), (26, 33))
        for x, y in ((19, 21), (26, 17), (22, 14), (25, 10)):
            self.rect(x, y, 1, 2, self.gold)
        self.lantern(-27, 31)

    def falls(self):
        self.banks(88)
        turf = "#4fcaaa" if self.night else "#9cdb58"
        spray = "#cefbff"
        for x, y, w in ((-72, 17, 15), (-34, 23, 11), (40, 15, 19), (80, 21, 12)):
            # 悬岛的岩层一阶阶收窄，留出底部的水面。
            for level, color in enumerate((self.wood, self.stone, self.ink)):
                r = w - 1 - level * (w // 3)
                v = y + 2 + level * 4
                self.rect(x-r, v, 2*r, 5, self.ink)
                self.rect(x-r+1, v, r, 4, color)
                self.rect(x-r+3, v+3, 3, 3, color)
            self.rect(x-w, y, 2*w, 4, self.leaf)
            self.rect(x-w, y, 2*w, 1, turf)
            for j in range(3):
                self.rect(x-w+2+j*3, y+1, 2, 2+4*(j%2), self.tip)
            # 方冠树和草方块与窗口中央的地图图标呼应。
            u, v = x-5, y-8
            if w >= 15:
                self.rect(u-1, v, 3, 8, self.wood)
                self.rect(u-5, v-2, 11, 6, self.leaf)
                self.rect(u-5, v-2, 5, 5, self.tip)
                self.rect(u-3, v-5, 7, 5, self.tip)
                self.rect(u-3, v-5, 7, 1, turf)
                self.rect(u-2, v-4, 2, 1, turf)
            else:
                self.pine(u, y, 12)
                self.rect(x-1, y-5, 1, 5, self.ink)
                self.lantern(x-1, y-7)
            self.rect(x, y-2, 2, 2, self.gold)
            # 跌水与溅起的水花
            self.rect(x+3, y, 6, 41-y, "#498da9")
            self.rect(x+4, y, 2, 41-y, "#99dfed")
            self.rect(x+3, y, 6, 1, spray)
            for i in range(y+2, 39, 8):
                self.rect(x+7, i, 1, 5, "#85c7e5")
                self.rect(x+4, i+3, 1, 2, spray)
            for i in (0, 2, 9, 12):
                self.rect(x+i, 37-i%3, 1, 1, spray)
            self.rect(x+1, 39, 11, 2, spray)
            self.rect(x+3, 38, 6, 1, spray)
            self.rect(x-5, 42, 18, 1, "#88dfec")


# 日夜各自有天光配色，题材决定日月在画面中的位置。
_SCENES = {
    "railway": (_Valley.railway, "152453", "967ab0", "65c4ed", "ffde9f", -48),
    "archive": (_Valley.archive, "212556", "b77b9a", "8fcde3", "ffcd9a", -54),
    "towers": (_Valley.towers, "202257", "ac73ab", "71bbe6", "ffc6a4", 0),
    "harbour": (_Valley.harbour, "102d50", "539fc2", "62c9ed", "ffeba9", 58),
    "lighthouse": (_Valley.lighthouse, "162855", "7374ab", "6eaff1", "f9e5b1", -49),
    "workshop": (_Valley.workshop, "30264c", "dc8463", "99c3da", "ffbe7e", 42),
    "observatory": (_Valley.observatory, "181a4e", "886bd4", "759fea", "ffd9d1", -49),
    "camp": (_Valley.camp, "152b5a", "4e9fb1", "76cfe7", "ffdd88", 13),
    "falls": (_Valley.falls, "163453", "4198ae", "81cae6", "fcf8d4", 0),
}


@lru_cache(maxsize=len(_SCENES)*2)
def _panorama(name, night):
    subject, a, b, c, d, sun = _SCENES[name]
    scene = _Valley(night, (a, b, sun) if night else (c, d, sun))
    subject(scene)
    return scene.image


def fit_scene(width, height):
    """返回原画裁取宽度和显示尺寸。先裁两翼，再等比缩小，太窄时不画。"""
    if width < 100 or height < 26:
        return None
    span = min(WIDTH, max(136, round(width * HEIGHT / height)))
    scale = min(width / span, height / HEIGHT)
    return span, (round(span * scale), round(HEIGHT * scale))


@lru_cache(maxsize=32)
def landscape(name, night, span):
    """返回只读 RGBA。用透明边缘接入当前窗口的底色，避免缓存任何主题色。"""
    left = (WIDTH-span)//2
    image = _panorama(name, night).crop((left, 0, left+span, HEIGHT))
    feather = span//6
    edge = Image.new("L", (span, 1), 255)
    for x in range(feather):
        t = x/feather
        value = round(255*t*t*(3-2*t))
        edge.putpixel((x, 0), value)
        edge.putpixel((span-x-1, 0), value)
    shore = Image.new("L", (1, HEIGHT), 255)
    for i, value in enumerate((0, 15, 32, 64, 98, 136, 176, 207, 231, 246)):
        shore.putpixel((0, HEIGHT-1-i), value)
    mask = ImageChops.multiply(edge.resize(image.size), shore.resize(image.size))
    image.putalpha(ImageChops.multiply(image.getchannel("A"), mask))
    return image
