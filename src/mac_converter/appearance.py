"""Small reusable image assets. No display is needed by the Windows icon builder."""

from functools import lru_cache
import random
import tkinter as tk

from PIL import Image, ImageColor, ImageDraw, ImageTk
from ttkbootstrap.style.icons import IconRenderer

NAV = "#142239"
MINT = "#60dfcb"
GLYPH = "diagram-3-fill"
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


@lru_cache(maxsize=1)
def app_badge():
    # The same glyph as in the navigation. Keep a dark backing on light taskbars.
    tile = Image.new("RGBA", (512, 512))
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, 511, 511), radius=104, fill=NAV)
    tile.alpha_composite(IconRenderer.render(GLYPH, 416, MINT), (48, 48))
    return tile.resize((256, 256), Image.Resampling.LANCZOS)


def set_window_icon(root):
    images = [
        ImageTk.PhotoImage(app_badge().resize((size, size), Image.Resampling.LANCZOS), master=root)
        for size in (32, 16, 48, 64, 128, 256)
    ]
    root.iconphoto(True, *images)


def write_ico(path):
    app_badge().save(path, format="ICO", sizes=[(n, n) for n in ICON_SIZES])


def _network_tile(base, scale):
    """Repeat the off-tile links across both boundaries at the same angle."""
    k = scale * 3
    w, h = 232, 136
    image = Image.new("RGB", (w * k, h * k), base)
    draw = ImageDraw.Draw(image)
    light = ImageColor.getrgb(base)[0] > 170
    edge, ring, core = (
        ("#bfdbe9", "#96c6db", "#77b4d2") if light else ("#1e4358", "#28627a", "#4393a3")
    )
    points = [(24, 19), (86, 38), (161, 18), (202, 54), (127, 90), (52, 110), (5, 76), (193, 123)]
    links = [(0, 1), (1, 2), (2, 3), (3, 4), (1, 4), (4, 5), (5, 6), (0, 6), (4, 7), (3, 7)]
    for xoff in (-w, 0, w):
        for yoff in (-h, 0, h):

            def xy(point):
                return ((point[0] + xoff) * k, (point[1] + yoff) * k)

            for a, b in links:
                draw.line([xy(points[a]), xy(points[b])], edge, k)
            for a, b in ((3, (w + 5, 76)), (5, (24, h + 19)), (7, (161, h + 18))):
                draw.line([xy(points[a]), xy(b)], edge, k)
    for i, (x, y) in enumerate(points):
        if i in (1, 3, 5):
            draw.ellipse(((x - 5) * k, (y - 5) * k, (x + 5) * k, (y + 5) * k), base, ring, k)
        r = 2 if i in (1, 3, 5) else 2.5
        draw.ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), core if r == 2 else ring)
    return image.resize((w * scale, h * scale), Image.Resampling.LANCZOS)


@lru_cache(maxsize=10)
def surface_tile(style, base, scale):
    """Controls, code and results stay on solid surfaces."""
    if style in ("scheme", "topology"):
        return _network_tile(base, scale)
    rng = random.Random(2026)
    rgb = ImageColor.getrgb(base)
    offsets = []
    for y in range(80):
        for x in range(80):
            if style == "linen":
                change = rng.randint(-4, 4) + (4 if x % 4 == 0 else -2) + (4 if y % 4 == 0 else -1)
            else:
                change = 10 if (x + y) % 8 == 0 else -3 if (x + y) % 8 == 1 else 0
                if (y % 20, x % 20) in ((0, 0), (0, 1), (1, 0), (1, 1)):
                    change = 22
            offsets.append(tuple(min(255, max(0, c + change)) for c in rgb))
    tile = Image.new("RGB", (80, 80))
    tile.putdata(offsets)
    return tile.resize((80 * scale, 80 * scale), Image.Resampling.NEAREST)


class Surface(tk.Canvas):
    """Tile in Tk on resize. The canvas does not take part in keyboard traversal."""

    def __init__(self, parent):
        super().__init__(parent, width=1, height=1, highlightthickness=0, bd=0, takefocus=False)
        self.tile = self.photo = None
        self.layer = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", self._resize)

    def theme(self, style, base):
        self.configure(bg=base)
        if style in ("linen", "graphite", "scheme", "topology"):
            scale = max(1, round(self.winfo_fpixels("1i") / 96))
            self.tile = ImageTk.PhotoImage(surface_tile(style, base, scale), master=self)
        else:
            self.tile = None
        self._resize()

    def _resize(self, event=None):
        if not self.tile:
            self.itemconfigure(self.layer, image="")
            self.photo = None
            return
        w, h = self.winfo_width(), self.winfo_height()
        self.photo = tk.PhotoImage(master=self, width=w, height=h)
        self.tk.call(str(self.photo), "copy", str(self.tile), "-to", 0, 0, w, h)
        self.itemconfigure(self.layer, image=self.photo)
