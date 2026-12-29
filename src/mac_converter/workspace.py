"""Desktop navigation, layout and result typography for Network Tools."""

import tkinter as tk
from tkinter import font, ttk

from PIL import ImageTk
from ttkbootstrap.style.icons import IconRenderer

from .appearance import NAV, MINT, GLYPH, Surface, set_window_icon
from .settings import THEMES, DARK_THEMES
from .help_content import TOOL_HELP

TITLES = (
    "Конвертер MAC-адресов",
    "Калькулятор IPv4",
    "Расчёт MTU и MSS",
    "Поиск маршрута",
    "Проверка ACL",
    "Генератор паролей",
    "Свободные IP по ARP",
    "Телефония CUCME",
)
SYMBOLS = (
    "hdd-network",
    "diagram-2",
    "layers",
    "signpost-split",
    "shield-check",
    "key",
    "search",
    "telephone",
)
ACTIVE = "#224764"


def ui(size=10, bold=False):
    return (font.nametofont("TkDefaultFont").actual("family"), size, "bold" if bold else "normal")


def palette(style):
    if style == "scheme":
        return dict(
            palette("day"),
            bg="#f6fbff",
            field="#e9f3fb",
            ink="#103151",
            accent="#085d91",
            soft="#d7effb",
            border="#bed7e6",
            hover="#d8eaf7",
        )
    if style == "topology":
        return dict(
            palette("night"),
            bg="#102434",
            field="#0a1927",
            ink="#ebf8ff",
            accent="#69e1ef",
            soft="#114253",
            border="#295067",
            hover="#1c4056",
        )
    if style == "linen":
        return dict(
            palette("day"),
            bg="#fbfaf6",
            ink="#233933",
            field="#f1efe7",
            muted="#53665e",
            border="#d6d5c9",
            accent="#146353",
            soft="#e2efe9",
            hover="#e6e9df",
        )
    if style == "graphite":
        return dict(
            palette("night"),
            bg="#23272e",
            ink="#f2f4f7",
            field="#171b21",
            muted="#b3bfca",
            border="#434952",
            accent="#79e3d3",
            soft="#213e40",
            hover="#353d46",
        )
    if style in DARK_THEMES:
        return dict(
            bg="#182433",
            ink="#edf4ff",
            muted="#abc0d4",
            border="#37495d",
            field="#111c29",
            accent="#68dfcf",
            soft="#193d40",
            good="#6ce2b0",
            yes="#163b34",
            bad="#ff9b9b",
            no="#482834",
            warn="#ffca72",
            pending="#48371e",
            hover="#2b4056",
        )
    return dict(
        bg="#ffffff",
        ink="#16273c",
        muted="#52677f",
        border="#d6e0ea",
        field="#f4f7fb",
        accent="#066863",
        soft="#e5f6f3",
        good="#106747",
        yes="#e4f6ed",
        bad="#a4293d",
        no="#fdebed",
        warn="#865009",
        pending="#fff3db",
        hover="#e4edf5",
    )


def icon(parent, name, size, color):
    pixels = round(parent.winfo_fpixels(f"{size}p"))
    return ImageTk.PhotoImage(IconRenderer.render(name, pixels, color), master=parent)


class Workspace:
    """One notebook keeps focus order, page state and existing Ctrl+1…8 actions."""

    def __init__(self, app):
        self.app = app
        self.root = root = app.root
        self.style = ttk.Style(root)
        self.wide = None
        self.nav = NAV
        set_window_icon(root)
        self.image_cache = {}
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        rail = self.rail = tk.Frame(root, bg=NAV)
        rail.grid(row=0, column=0, sticky="ns")
        self.logo = icon(root, GLYPH, 21, MINT)
        self.brand = tk.Label(
            rail,
            image=self.logo,
            text="  Network Tools",
            compound="left",
            fg="white",
            font=ui(13, True),
            bg=NAV,
            padx=16,
            pady=20,
        )
        self.brand.pack(fill="x")
        self.divider = tk.Frame(rail, height=1)
        self.divider.pack(fill="x", padx=16)
        self.section = tk.Label(
            rail, text="ИНСТРУМЕНТЫ", font=ui(8, True), anchor="w", fg="#9cb1cc", bg=NAV
        )
        self.section.pack(fill="x", padx=19, pady=(23, 9))
        self.buttons = []
        for i, topic in enumerate(TOOL_HELP):
            line = tk.Frame(rail, bg=NAV, cursor="hand2")
            line.pack(fill="x", padx=9, pady=2)
            line.columnconfigure(1, weight=1)
            tk.Frame(line, width=3).grid(row=0, column=0, sticky="ns")
            button = tk.Button(
                line,
                text="  " + topic.name,
                anchor="w",
                compound="left",
                relief="flat",
                overrelief="flat",
                bd=0,
                highlightthickness=0,
                activebackground=ACTIVE,
                activeforeground="white",
                padx=8,
                pady=11,
                font=ui(),
                takefocus=False,
                cursor="hand2",
                command=lambda n=i: app.select_tool(n),
            )
            button.grid(row=0, column=1, sticky="ew")
            key = tk.Label(line, text=f"Ctrl+{i + 1}", font=ui(8), padx=7)
            key.grid(row=0, column=2, sticky="ns")
            key.bind("<Button-1>", lambda e, n=i: app.select_tool(n))
            self.buttons.append((line, button, key))
            for selected in (True, False):
                self.image_cache[i, selected] = icon(
                    root, SYMBOLS[i], 14, MINT if selected else "#b8cce1"
                )
            line.bind("<Enter>", lambda e, n=i: self.paint(n, True))
            line.bind("<Leave>", lambda e, n=i: self.paint(n))
        self.fill = Surface(rail)
        self.fill.pack(fill="both", expand=True, pady=(10, 0))

        shell = tk.Frame(root)
        shell.grid(row=0, column=1, sticky="nsew")
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(2, weight=1)
        self.shell = shell
        header = self.header = Surface(shell)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        self.switcher = ttk.Combobox(
            header, state="readonly", width=15, values=[t.name for t in TOOL_HELP], takefocus=True
        )
        self.switcher.grid(row=0, column=0, padx=(21, 13))
        self.switcher.bind(
            "<<ComboboxSelected>>", lambda e: app.select_tool(self.switcher.current())
        )
        self.heading = header.create_text(21, 0, anchor="w")
        header.bind("<Configure>", self._title, add="+")
        self.switcher.bind("<Configure>", self._title, add="+")
        self.brief = ttk.Button(
            header,
            text="Копировать сводку",
            command=app.copy_brief,
            style="Action.TButton",
            takefocus=False,
        )
        self.brief.grid(row=0, column=2, padx=(5, 12))
        app.theme_selector = ttk.Combobox(
            header,
            textvariable=app.theme_label,
            values=tuple(THEMES.values()),
            state="readonly",
            width=11,
        )
        app.theme_selector.grid(row=0, column=3)
        app.theme_selector.bind("<<ComboboxSelected>>", app._theme_selected)
        app.help_button = ttk.Button(header, text="Помощь  F1", command=app.show_help)
        app.help_button.grid(row=0, column=4, padx=(9, 21), pady=14)
        self.brief.bind("<Configure>", self._title, add="+")
        app.theme_selector.bind("<Configure>", self._title, add="+")
        self.top_rule = tk.Frame(shell, height=1)
        self.top_rule.grid(row=1, column=0, sticky="ew")
        app.notebook = ttk.Notebook(shell, style="Workspace.TNotebook", takefocus=False)
        app.notebook.grid(row=2, column=0, sticky="nsew")
        self.footer = tk.Frame(shell, padx=20, pady=7)
        self.footer.grid(row=3, column=0, sticky="ew")
        self.footer.columnconfigure(0, weight=1)
        self.message = tk.StringVar(root)
        app.status_label = tk.Label(self.footer, textvariable=self.message, anchor="w", font=ui(9))
        app.status_label.grid(row=0, column=0, sticky="ew")
        self.keys = tk.Label(self.footer, font=ui(9), anchor="e")
        self.keys.grid(row=0, column=1, sticky="e")
        app.status.trace_add("write", self.status)
        self.footer.bind(
            "<Configure>",
            lambda e: app.status_label.configure(
                wraplength=max(140, e.width - self.keys.winfo_reqwidth() - 55)
            ),
        )
        root.bind("<Configure>", self.resize, add="+")
        self.index = 0

    def resize(self, event):
        if event.widget is not self.root:
            return
        scale = max(1, self.root.winfo_fpixels("1i") / 96)
        wide = event.width >= 1090 * scale and event.height >= 585 * scale
        self._title()
        if wide != self.wide:
            self.wide = wide
            if wide:
                self.rail.grid()
                self.switcher.grid_remove()
            else:
                self.rail.grid_remove()
                self.switcher.grid()

            self.refresh()

    def _title(self, event=None):
        if self.wide is None:
            return
        slot, _, width, _ = self.header.grid_bbox(1, 0)
        x = max(21, slot)
        self.header.coords(self.heading, x, self.header.winfo_height() / 2)
        self.header.itemconfigure(
            self.heading,
            text=TITLES[self.index],
            font=ui(15 if self.wide else 12, True),
            state="normal",
        )
        if self.header.bbox(self.heading)[2] > slot + width - 4:
            self.header.itemconfigure(self.heading, state="hidden")

    def status(self, *args):
        value = self.app.status.get()
        messages = {
            "Ready": "Готово",
            "Copied": "Скопировано в буфер обмена",
            "Copied · автоочистка буфера через 30 с": "Скопировано · автоочистка буфера через 30 с",
            "Invalid MAC address: use hexadecimal digits 0-9 and A-F": "Используйте цифры 0–9 и буквы A–F.",
            "Expected 12 hexadecimal characters": "Введите 12 шестнадцатеричных цифр.",
            "Clipboard unavailable. Try Copy again.": "Буфер обмена занят. Повторите копирование.",
            "Unexpected error. Restart the application.": "Ошибка приложения. Перезапустите Network Tools.",
        }
        self.message.set(messages.get(value, value))

    def paint(self, i, hover=False):
        selected = self.index == i
        bg = ACTIVE if selected else ("#20344f" if hover else self.nav)
        row, button, key = self.buttons[i]
        row.configure(bg=bg)
        row.winfo_children()[0].configure(bg=MINT if selected else bg)
        button.configure(
            bg=bg, fg="white" if selected else "#d2dfef", image=self.image_cache[i, selected]
        )
        key.configure(bg=bg, fg=MINT if selected else "#9cb1cc")

    def refresh(self):
        if not self.app.notebook.select():
            return
        i = self.index = self.app.notebook.index("current")
        self.switcher.current(i)
        self._title()
        for n in range(len(self.buttons)):
            self.paint(n)
        if i in self.app.briefs:
            self.brief.grid()
            self.brief.state(["!disabled" if self.app.briefs[i] else "disabled"])
        else:
            self.brief.grid_remove()
        hint = "Ctrl+Shift+B   Сводка" if i in self.app.briefs else "Ctrl+1…8   Инструменты"
        self.keys.configure(text=f"Ctrl+L   Ввод      {hint}      Ctrl+Shift+C   Копировать")

    def theme(self):
        p = self.app.colors
        s = self.style
        s.layout("Workspace.TNotebook.Tab", [])
        s.layout("Workspace.TNotebook", [("Notebook.client", {"sticky": "nsew"})])
        s.configure(
            "Workspace.TNotebook",
            bordercolor=p["bg"],
            lightcolor=p["bg"],
            darkcolor=p["bg"],
            borderwidth=0,
            tabmargins=0,
            padding=0,
            background=p["bg"],
        )
        s.configure("TFrame", background=p["bg"])
        for st in ("TLabel", "TCheckbutton", "TRadiobutton"):
            s.configure(st, background=p["bg"], foreground=p["ink"])
        s.configure("secondary.TLabel", foreground=p["muted"], background=p["bg"])
        for st, col in (("danger", "bad"), ("warning", "warn"), ("success", "good")):
            s.configure(st + ".TLabel", foreground=p[col], background=p["bg"])
        s.configure(
            "TButton",
            background=p["field"],
            bordercolor=p["border"],
            foreground=p["ink"],
            padding=(9, 5),
        )
        s.map(
            "TButton",
            background=[("disabled", p["field"]), ("active", p["hover"])],
            foreground=[("disabled", p["muted"]), ("active", p["accent"])],
        )
        for st in ("Action.TButton", "primary.TButton"):
            s.configure(
                st,
                lightcolor="#08776f",
                darkcolor="#08776f",
                background="#08776f",
                foreground="white",
                bordercolor="#08776f",
                padding=(12, 6),
            )
            s.map(
                st,
                bordercolor=[("disabled", p["border"]), ("!disabled", "#08776f")],
                background=[("disabled", p["hover"]), ("active", "#065e59")],
                foreground=[("disabled", p["muted"]), ("!disabled", "white")],
            )
        for st in ("TEntry", "TCombobox"):
            s.configure(
                st,
                padding=(8, 6),
                foreground=p["ink"],
                fieldbackground=p["bg"],
                bordercolor=p["border"],
            )
            s.map(
                st,
                fieldbackground=[("readonly", p["field"]), ("!disabled", p["bg"])],
                foreground=[("readonly", p["ink"])],
                bordercolor=[("focus", p["accent"]), ("!disabled", p["border"])],
            )
        s.configure("Info.TEntry", padding=(7, 5))
        s.map("Info.TEntry", bordercolor=[("focus", p["accent"]), ("readonly", p["field"])])
        s.configure("Treeview", rowheight=font.nametofont("TkDefaultFont").metrics("linespace") + 9)
        style = self.app.theme.get()
        self.shell.configure(bg=p["bg"])
        self.header.theme(
            style,
            {
                "linen": "#e7e4d8",
                "graphite": "#2d343d",
                "scheme": "#e1f1fc",
                "topology": "#102e43",
            }.get(style, p["bg"]),
        )
        self.header.itemconfigure(self.heading, fill=p["ink"])
        self.nav = {
            "linen": "#203b3a",
            "graphite": "#171c24",
            "scheme": "#123452",
            "topology": "#091b2b",
        }.get(style, NAV)
        self.rail.configure(bg=self.nav)
        self.brand.configure(bg=self.nav, fg="white")
        self.divider.configure(bg="#2b3c53")
        self.section.configure(bg=self.nav, fg="#9cb1cc")
        self.fill.theme(self.app.theme.get(), self.nav)
        self.top_rule.configure(bg=p["border"])
        self.footer.configure(bg=p["field"])
        self.app.status_label.configure(bg=p["field"], fg=p["accent"])
        self.keys.configure(bg=p["field"], fg=p["muted"])
        self.refresh()


class Results(tk.Frame):
    """Fixed cells. Their width never depends on pasted data."""

    def __init__(self, app, parent, count):
        super().__init__(parent, bd=0, highlightthickness=0)
        self.app = app
        self.cells = []
        self.rows = []
        for i in range(count):
            self.columnconfigure(i, weight=1, uniform="stats")
            cell = tk.Frame(self, padx=12, pady=9)
            cell.grid(row=0, column=i, sticky="nsew", padx=(0 if not i else 3, 0))
            label = tk.Label(cell, font=ui(9), anchor="w", width=1)
            label.pack(fill="x")
            val = tk.Label(cell, font=ui(12, True), anchor="w", width=1)
            val.pack(fill="x", pady=(2, 0))
            self.cells.append((cell, label, val))
        app.surfaces.append(self)
        self.clear()

    def clear(self):
        self.render([])

    def theme(self):
        self.render(self.rows)

    def render(self, rows):
        self.rows = rows
        if not rows:
            self.grid_remove()
            return
        self.grid()
        p = self.app.colors
        self.configure(bg=p["bg"])
        for (frame, key, val), (name, value, tone) in zip(self.cells, rows, strict=True):
            bg, fg = {
                "good": ("yes", "good"),
                "bad": ("no", "bad"),
                "warn": ("pending", "warn"),
                "accent": ("soft", "accent"),
                "normal": ("field", "ink"),
            }[tone]
            frame.configure(bg=p[bg])
            key.configure(bg=p[bg], fg=p["muted"] if tone == "normal" else p[fg], text=name)
            val.configure(bg=p[bg], fg=p[fg], text=value)


def report_theme(text, p, fixed_font):
    for tag, color in (
        ("win", "accent"),
        ("allow", "good"),
        ("deny", "bad"),
        ("unknown", "warn"),
        ("section", "ink"),
    ):
        text.tag_configure(
            tag, foreground=p[color], font=(*fixed_font, "bold"), spacing1=3, spacing3=2
        )
    text.tag_configure("win", background=p["soft"])
    text.tag_configure("explain", foreground=p["muted"], font=ui(10))
    text.tag_configure("fact", foreground=p["accent"], font=(*fixed_font, "bold"))
    for tag, background, foreground in (
        ("permit_line", "yes", "good"),
        ("deny_line", "no", "bad"),
        ("pending_line", "pending", "warn"),
    ):
        text.tag_configure(tag, background=p[background], foreground=p[foreground])
    text.tag_raise("sel")


def mark_report(text, value):
    """Decorate display only. Click/selection, clipboard and text mirrors use original text."""
    for i, line in enumerate(value.splitlines(), 1):
        if line.startswith("[LPM] "):
            tag = "win"
        elif line.startswith("РАЗРЕШЁН:"):
            tag = "allow"
        elif line.startswith("БЛОКИРУЕТСЯ:"):
            tag = "deny"
        elif line.startswith(("НЕДОСТАТОЧНО ДАННЫХ:", "ВНИМАНИЕ:", "Ответ: ACL не задан")):
            tag = "unknown"
        elif line.startswith(
            (
                "Запрос: ",
                "Ответ: ",
                "Вывод: ",
                "Самый длинный префикс",
                "Равные кандидаты",
                "Другие совпадения",
                "Зачем",
                "Что учитывать",
                "Пример",
                "Как использовать",
            )
        ):
            tag = "section"
        elif line.startswith(
            ("Проверены только", "Интерфейс Cisco:", "IP назначения:", "ACL in:", "ACL out:")
        ):
            tag = "explain"
        elif line.startswith(("MAC-адрес аппарата:", "Телефонный номер (number):")):
            tag = "fact"
        else:
            continue
        text.tag_add(tag, f"{i}.0", f"{i}.end")
