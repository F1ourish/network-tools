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


@lru_cache(maxsize=6)
def surface_tile(style, base, scale):
    """Repeat an 80px swatch. Controls, code and result text stay on solid surfaces."""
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
        if style in ("linen", "graphite"):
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
