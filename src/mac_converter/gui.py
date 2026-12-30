"""Themed desktop tools; calculation rules are separate from widgets."""

from ipaddress import IPv4Network
from pathlib import Path
import re
import tkinter as tk
from tkinter import font, ttk as native
from types import TracebackType

import ttkbootstrap as ttk

from ttkbootstrap.widgets import ToolTip

from . import __version__
from .acl import AclSyntaxError, interface_report, make_flow, normalize_acl_paste
from .acl_editor import AclEditor, AutoScrollbar
from .acl_objects import (
    HEADERS,
    GroupRef,
    ObjectGroupSyntaxError,
    group_paste,
    missing_groups,
    normalize_object_paste,
    parse_group_catalog,
)
from .clipboard import ClipboardUnavailable, clear_if_matches
from .cme_gui import CMEPanel
from .help_content import TOOL_HELP
from .panels import ResizableArea, expand_button, grid_split
from .text_windows import open_text_field
from .free_ips import (
    COPY_ALL_LIMIT,
    DEFAULT_EXCLUSIONS,
    ArpSyntaxError,
    all_candidate_addresses,
    calculate_free_ips,
    check_address,
    free_ip_page,
    normalize_arp_paste,
)
from .mac import InvalidMacAddress, format_mac
from .passwords import (
    DEFAULT_SYMBOLS,
    InvalidPasswordOptions,
    PasswordOptions,
    entropy_bits,
    generate_password,
)
from .network import (
    InvalidNetworkInput,
    IPv4Calculation,
    calculate_ipv4,
    check_wildcard,
    host_page,
    lookup_routes,
    prefix_from_mask,
)
from .mtu import BASES, CIPHERS, PROFILES, TLS_SHARES, MtuOptions, calculate_mtu
from .settings import ThemeSettings, THEMES, DARK_THEMES, THEME_TOGGLE
from .workspace import Workspace, Results, ui, palette, mark_report, report_theme, icon

IPV4_MASK_CHOICES = tuple(f"/{prefix} - {IPv4Network((0, prefix)).netmask}" for prefix in range(33))


class OutputTable:
    def __init__(self, app, parent, labels):
        self.frame = ttk.Frame(parent)
        self.frame.columnconfigure(1, weight=1)
        self.values, self.entries, self.buttons = {}, {}, {}
        for row, label in enumerate(labels):
            value = tk.StringVar(app.root, value="-")
            self.values[label] = value
            ttk.Label(self.frame, text=label, wraplength=145, bootstyle="secondary").grid(
                row=row, column=0, sticky="w", padx=(0, 10), pady=4
            )
            entry = native.Entry(
                self.frame,
                textvariable=value,
                state="readonly",
                width=14,
                font=app.fixed_font,
                style="Info.TEntry",
            )
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            app._bind_selection(entry)
            self.entries[label] = entry
            button = ttk.Button(
                self.frame,
                image=app.copy_icon,
                text="Копировать",
                command=lambda variable=value: app._copy(variable.get()),
                state="disabled",
            )
            button.grid(row=row, column=2, padx=(7, 0), pady=4)
            ToolTip(button, text=f"Копировать · {label}", delay=450)
            self.buttons[label] = button

    def update(self, rows):
        for label, variable in self.values.items():
            variable.set(rows.get(label, "-"))
            self.buttons[label].state(["!disabled" if variable.get() != "-" else "disabled"])

    def clear(self):
        for label, variable in self.values.items():
            variable.set("-")
            self.buttons[label].state(["disabled"])


class MacConverterApp(CMEPanel):
    def __init__(self, root: tk.Misc, *, settings_path: Path | None = None) -> None:
        self.root = root
        root.title(f"Network Tools {__version__}")
        root.resizable(True, True)
        root.report_callback_exception = self._report_callback_error
        self.settings = ThemeSettings(settings_path)
        self.theme = tk.StringVar(root, value=self.settings.load())
        self.theme_label = tk.StringVar(root, value=THEMES[self.theme.get()])
        self.style = ttk.Style()
        windows = root.tk.call("tk", "windowingsystem") == "win32"
        self.fixed_font = ("Consolas" if windows else "DejaVu Sans Mono", 10)
        family = "Segoe UI" if windows else "DejaVu Sans"
        font.nametofont("TkDefaultFont").configure(family=family, size=10)
        self._plain_text_widgets = []
        self._canvases = []
        self._syncing_ipv4 = False
        self.ipv4_calculation: IPv4Calculation | None = None
        self.host_window = None
        self.host_page_number = 0
        self.help_window = None
        self._clipboard_job = None
        self._copied_password = None
        self._clipboard_retries = 0
        self._acl_job = None
        self._free_ip_job = None
        self._syncing_free_ip = False
        self.free_ip_calculation = None
        self.free_ip_page_number = 0
        self._acl_editor_windows = {}
        self.acl_objects_window = None
        self.acl_objects_editor = None
        self.acl_objects_value = ""
        self._acl_prompt_job = None
        self._acl_dismissed = set()
        self.acl_missing = ()
        self.mtu_calculation = None
        self.status = tk.StringVar(root, value="Ready")

        self.surfaces = []
        self.briefs = dict.fromkeys((1, 2, 3, 4, 6, 7), "")
        self.colors = palette(self.theme.get())
        self.copy_icon = icon(root, "copy", 12, "#458a9a")
        self.workspace = Workspace(self)
        self.pages = []
        for topic in TOOL_HELP:
            name = topic.name
            viewport = ttk.Frame(self.notebook)
            viewport.columnconfigure(0, weight=1)
            viewport.rowconfigure(0, weight=1)
            canvas = tk.Canvas(viewport, highlightthickness=0, borderwidth=0, takefocus=False)
            canvas.grid(row=0, column=0, sticky="nsew")
            scrollbar = AutoScrollbar(
                viewport, orient="vertical", command=canvas.yview, takefocus=False
            )
            scrollbar.grid(row=0, column=1, sticky="ns")
            horizontal = AutoScrollbar(
                viewport, orient="horizontal", command=canvas.xview, takefocus=False
            )
            horizontal.grid(row=1, column=0, sticky="ew")
            canvas.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal.set)
            page = ttk.Frame(canvas, padding=(21, 16))
            content = canvas.create_window(0, 0, window=page, anchor="nw")
            page.bind(
                "<Configure>",
                lambda event, surface=canvas, panel=page, item=content: self._fit_tool_page(
                    surface, panel, item
                ),
            )
            canvas.bind(
                "<Configure>",
                lambda event, surface=canvas, panel=page, item=content: self._fit_tool_page(
                    surface, panel, item
                ),
            )
            page.columnconfigure(0, weight=1)
            self.notebook.add(viewport, text=name)
            self.pages.append(page)
            self._canvases.append(canvas)
        for builder, page in zip(
            (
                self._build_mac,
                self._build_ipv4,
                self._build_mss,
                self._build_routes,
                self._build_acl,
                self._build_passwords,
                self._build_free_ips,
                self._build_cme,
            ),
            self.pages,
            strict=True,
        ):
            builder(page)
        root.bind("<Control-Shift-B>", self.copy_brief)
        root.bind("<Control-Shift-b>", self.copy_brief)
        self.notebook.bind("<<NotebookTabChanged>>", self._tool_changed)
        root.bind("<F1>", self.show_help)
        root.bind("<Destroy>", self._destroyed, add="+")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-l>", self.focus_input)
        root.bind("<Control-L>", self.focus_input)
        for index in range(len(TOOL_HELP)):
            root.bind(
                f"<Control-Key-{index + 1}>", lambda event, page=index: self.select_tool(page)
            )
        root.bind("<Control-Shift-c>", self.copy_current_tool)
        root.bind("<Control-Shift-C>", self.copy_current_tool)
        root.bind("<Control-Shift-t>", self.toggle_theme)
        root.bind("<Control-Shift-T>", self.toggle_theme)
        root.bind("<Control-KeyPress>", self._tool_key)
        root.bind("<MouseWheel>", self._scroll_tool)
        root.bind("<FocusIn>", self._show_focused_field)
        self._apply_theme()
        self._ipv4_update()
        self._mss_update()
        self._routes_update()
        self._acl_update()
        self._acl_flow_update()
        self._free_ip_update()
        self.status.set("Ready")
        root.minsize(820, 610)
        width = max(820, min(1200, root.winfo_screenwidth() - 80))
        height = max(610, min(850, root.winfo_screenheight() - 90))
        x = max(0, (root.winfo_screenwidth() - width) // 2)
        y = max(0, (root.winfo_screenheight() - height - 90) // 2)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.after_idle(self.input_entry.focus_set)

    @staticmethod
    def _fit_tool_page(canvas, page, item):
        width = max(1, canvas.winfo_width(), page.winfo_reqwidth())
        height = max(canvas.winfo_height(), page.winfo_reqheight())
        if (
            int(float(canvas.itemcget(item, "width"))) != width
            or int(float(canvas.itemcget(item, "height"))) != height
        ):
            canvas.itemconfigure(item, width=width, height=height)
        canvas.configure(scrollregion=(0, 0, width, height))

    def _bind_selection(self, widget):
        widget.bind("<Control-a>", self._select_all)
        widget.bind("<Control-A>", self._select_all)
        widget.bind("<<Paste>>", lambda event: self._paste(event.widget))
        widget.bind("<<Copy>>", lambda event: self._copy_selection(event.widget))
        widget.bind("<<Cut>>", lambda event: self._cut_selection(event.widget))
        widget.bind("<Control-KeyPress>", self._clipboard_key)
        widget.bind("<Button-3>", self._clipboard_menu)
        widget.bind("<Shift-F10>", self._clipboard_menu)

    @staticmethod
    def _editable(widget):
        return str(widget.cget("state")) == "normal"

    def _clipboard_key(self, event):
        if event.state & 1:  # Keep Ctrl+Shift+C for the complete tool report.
            return None
        if self.root.tk.call("tk", "windowingsystem") == "win32":
            key = {65: "a", 67: "c", 86: "v", 88: "x"}.get(event.keycode)
        else:
            key = event.keysym.lower()
        if key == "a":
            return self._select_all(event)
        action = {"c": "<<Copy>>", "v": "<<Paste>>", "x": "<<Cut>>"}.get(key)
        if action:
            event.widget.event_generate(action)
            return "break"
        return None

    def _tool_key(self, event):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            return None
        if event.state & 1:
            if event.keycode == 66:
                return self.copy_brief(event)
            if event.keycode == 67:
                return self.copy_current_tool(event)
            if event.keycode == 84:
                return self.toggle_theme(event)
        elif event.keycode == 76:
            return self.focus_input(event)
        elif 49 <= event.keycode < 49 + len(TOOL_HELP):
            return self.select_tool(event.keycode - 49)
        return None

    def _paste(self, widget, *, replace=False):
        if not self._editable(widget):
            return "break"
        try:
            value = self.root.clipboard_get()
        except tk.TclError:
            self.status.set("В буфере нет доступного текста. Попробуйте вставить ещё раз.")
            return "break"
        if getattr(widget, "acl_normalize", False):
            value = getattr(widget, "paste_normalizer", normalize_acl_paste)(value)
        if not isinstance(widget, tk.Text):
            value = value.strip()
            if "\n" in value or "\r" in value:
                self.status.set("Для этого поля вставьте одну строку.")
                return "break"
        if widget is getattr(self, "ipv4_entry", None) and "/" in value:
            try:
                result = calculate_ipv4(value)
            except InvalidNetworkInput:
                pass
            else:
                self._syncing_ipv4 = True
                self.ipv4_address.set(str(result.address))
                self.ipv4_mask.set(IPV4_MASK_CHOICES[result.network.prefixlen])
                self._syncing_ipv4 = False
                self._ipv4_update()
                return "break"
        if isinstance(widget, tk.Text):
            if replace:
                widget.delete("1.0", tk.END)
            elif widget.tag_ranges(tk.SEL):
                start = widget.index(tk.SEL_FIRST)
                widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
                widget.mark_set(tk.INSERT, start)
            widget.insert(tk.INSERT, value)
        else:
            if replace:
                widget.delete(0, tk.END)
            elif widget.selection_present():
                start = widget.index(tk.SEL_FIRST)
                widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
                widget.icursor(start)
            widget.insert(tk.INSERT, value)
        return "break"

    @staticmethod
    def _selection(widget):
        try:
            if isinstance(widget, tk.Text):
                return widget.get(tk.SEL_FIRST, tk.SEL_LAST)
            return widget.get()[widget.index(tk.SEL_FIRST) : widget.index(tk.SEL_LAST)]
        except tk.TclError:
            return ""

    def _copy_selection(self, widget):
        value = self._selection(widget)
        if widget is getattr(self, "password_result_entry", None):
            self._copy_password_value(value)
        else:
            self._copy(value)
        return "break"

    def _cut_selection(self, widget):
        if self._editable(widget) and (value := self._selection(widget)):
            if self._copy(value):
                widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
        return "break"

    def _clipboard_menu(self, event):
        widget = event.widget
        widget.focus_set()
        menu = tk.Menu(widget, tearoff=False)
        editable = self._editable(widget)
        selected = bool(self._selection(widget))
        menu.add_command(
            label="Вырезать",
            command=lambda: self._cut_selection(widget),
            state="normal" if editable and selected else "disabled",
        )
        menu.add_command(
            label="Копировать",
            command=lambda: self._copy_selection(widget),
            state="normal" if selected else "disabled",
        )
        menu.add_command(
            label="Вставить",
            command=lambda: self._paste(widget),
            state="normal" if editable else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="Выделить всё", command=lambda: self._select_all(event))
        # Keep a reference for inspection and destroy the previous menu.
        previous = getattr(self, "clipboard_menu", None)
        if previous is not None:
            previous.destroy()
        self.clipboard_menu = menu
        x = event.x_root or widget.winfo_rootx()
        y = event.y_root or widget.winfo_rooty() + widget.winfo_height()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
        return "break"

    def _field(self, parent, label, variable, column=0, *, values=None):
        frame = ttk.Frame(parent)
        frame.grid(row=0, column=column, sticky="ew", padx=(0, 8) if column == 0 else (5, 0))
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=label, font=ui(10, True), wraplength=270).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 7)
        )
        if values is None:
            entry = ttk.Entry(frame, textvariable=variable, font=self.fixed_font, width=14)
        else:
            entry = ttk.Combobox(
                frame, textvariable=variable, values=values, font=self.fixed_font, width=16
            )
        entry.grid(row=1, column=0, sticky="ew")
        self._bind_selection(entry)
        if values is None:
            button = ttk.Button(
                frame,
                text="Вставить",
                takefocus=False,
                command=lambda: self._paste(entry, replace=True),
            )
            button.grid(row=1, column=1, padx=(6, 0))
            entry.paste_button = button
        return entry

    def _build_mac(self, page):
        self.input_value = tk.StringVar(self.root)
        self.output_format = tk.StringVar(self.root, value="colon")
        self.uppercase = tk.BooleanVar(self.root, value=False)
        self.result = tk.StringVar(self.root)
        inputs = ttk.Frame(page)
        inputs.grid(row=0, column=0, sticky="ew")
        inputs.columnconfigure(0, weight=1)
        self.input_entry = self._field(inputs, "MAC-адрес", self.input_value)
        self.input_entry.configure(font=(self.fixed_font[0], 13))
        self.mac_example = ttk.Button(
            inputs,
            text="Пример",
            takefocus=False,
            command=lambda: self.input_value.set("0011.2233.aabb"),
        )
        self.mac_example.grid(row=0, column=1, sticky="s")
        self.mac_hint = tk.StringVar(self.root)
        self.mac_tip = ttk.Label(page, textvariable=self.mac_hint, bootstyle="secondary")
        self.mac_tip.grid(row=1, column=0, sticky="w", pady=(7, 22))
        formats = ttk.Frame(page)
        options = ttk.Frame(page)
        options.grid(row=2, column=0, sticky="ew", pady=(4, 9))
        ttk.Label(options, text="Варианты записи", font=ui(12, True)).pack(side="left")
        formats.grid(row=3, column=0, sticky="ew")
        formats.columnconfigure(1, weight=1)
        self.mac_values = {}
        self.mac_copies = {}
        self.format_buttons = {}
        for column, (name, value) in enumerate(
            (("Cisco", "cisco"), ("Colon", "colon"), ("Hyphen", "hyphen"), ("Plain", "plain"))
        ):
            button = ttk.Radiobutton(
                formats, text=name, variable=self.output_format, value=value, takefocus=True
            )
            button.grid(row=column, column=0, sticky="w", padx=(0, 26), pady=8)
            self.format_buttons[value] = button
            var = self.mac_values[value] = tk.StringVar(self.root)
            field = native.Entry(
                formats,
                textvariable=var,
                font=(self.fixed_font[0], 11),
                state="readonly",
                style="Info.TEntry",
                takefocus=False,
            )
            field.grid(row=column, column=1, sticky="ew", pady=6)
            self._bind_selection(field)
            desc = ("Группы по четыре", "Двоеточия", "Дефисы", "Без разделителей")[column]
            ttk.Label(formats, text=desc, width=20, bootstyle="secondary").grid(
                row=column, column=2, padx=16, sticky="w"
            )
            copy = ttk.Button(
                formats,
                text="  Копировать",
                image=self.copy_icon,
                compound="left",
                takefocus=False,
                command=lambda v=var: self._copy(v.get()),
                state="disabled",
            )
            copy.grid(row=column, column=3)
            self.mac_copies[value] = copy
        self.uppercase_button = ttk.Checkbutton(
            options, text="Верхний регистр", variable=self.uppercase, takefocus=True
        )
        self.uppercase_button.pack(side="right")
        ttk.Separator(page).grid(row=4, column=0, sticky="ew", pady=(21, 20))
        ttk.Label(page, text="Выбранный формат", font=ui(11, True)).grid(
            row=5, column=0, sticky="w", pady=(0, 9)
        )
        output = ttk.Frame(page)
        output.grid(row=6, column=0, sticky="ew")
        output.columnconfigure(0, weight=1)
        self.result_entry = ttk.Entry(
            output,
            textvariable=self.result,
            state="readonly",
            font=(self.fixed_font[0], 15, "bold"),
        )
        self.result_entry.grid(row=0, column=0, sticky="ew")
        self._bind_selection(self.result_entry)
        self.copy_button = ttk.Button(
            output,
            text="Копировать   Ctrl+Shift+C",
            command=self.copy_result,
            state="disabled",
            bootstyle="primary",
        )
        self.copy_button.grid(row=0, column=1, padx=(10, 0))
        for variable in (self.input_value, self.output_format, self.uppercase):
            variable.trace_add("write", self._convert)
        self._convert()

    def _build_ipv4(self, page):
        self.ipv4_address = tk.StringVar(self.root, value="192.168.1.0")
        self.ipv4_mask = tk.StringVar(self.root, value=IPV4_MASK_CHOICES[24])
        self.ipv4_strict = tk.BooleanVar(self.root, value=False)
        self.ipv4_note = tk.StringVar(self.root)
        self.ipv4_error = tk.StringVar(self.root)
        inputs = ttk.Frame(page)
        inputs.grid(row=0, column=0, sticky="ew")
        inputs.columnconfigure(0, weight=3)
        inputs.columnconfigure(1, weight=2)
        self.ipv4_entry = self._field(inputs, "IPv4 / сеть", self.ipv4_address)
        self.ipv4_mask_entry = self._field(
            inputs, "Маска / префикс", self.ipv4_mask, 1, values=IPV4_MASK_CHOICES
        )
        self.ipv4_mask_entry.configure(postcommand=self._ipv4_mask_menu)
        self.ipv4_entry.bind("<FocusOut>", self._normalize_ipv4)
        self.ipv4_entry.bind("<Return>", self._normalize_ipv4)
        options = ttk.Frame(page)
        options.grid(row=1, column=0, sticky="ew", pady=(10, 8))
        options.columnconfigure(0, weight=1)
        ttk.Checkbutton(
            options, text="Проверить именно адрес сети", variable=self.ipv4_strict
        ).grid(row=0, column=0, sticky="w")
        self.ipv4_copy_button = ttk.Button(
            options, text="Копировать всё", command=self.copy_ipv4, bootstyle="primary"
        )
        self.ipv4_copy_button.grid(row=0, column=1)
        ttk.Label(page, textvariable=self.ipv4_error, bootstyle="danger", wraplength=730).grid(
            row=2, column=0, sticky="ew", pady=(0, 4)
        )
        self.ip_stats = Results(self, page, 3)
        self.ip_stats.grid(row=3, column=0, sticky="ew", pady=(0, 16))
        results = ttk.Frame(page)
        results.grid(row=4, column=0, sticky="ew")
        results.columnconfigure(0, weight=1, uniform="results")
        results.columnconfigure(1, weight=1, uniform="results")
        self.ipv4_addresses_table = OutputTable(
            self,
            results,
            (
                "Адрес подсети",
                "Первый хост",
                "Последний хост",
                "Хостовых позиций",
                "Всего адресов",
                "Broadcast подсети",
            ),
        )
        self.ipv4_addresses_table.frame.grid(row=0, column=0, sticky="new", padx=(0, 20))
        self.ipv4_mask_table = OutputTable(
            self, results, ("Подсеть CIDR", "Префикс", "Полная маска", "Wildcard")
        )
        self.ipv4_mask_table.frame.grid(row=0, column=1, sticky="new")
        self.ipv4_range_table = OutputTable(self, page, ("Диапазон хостов",))
        self.ipv4_range_table.frame.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        self.ipv4_binary = tk.StringVar(self.root)
        binary_frame = ttk.Frame(page)
        binary_frame.grid(row=6, column=0, sticky="ew", pady=(7, 6))
        binary_frame.columnconfigure(1, weight=1)
        ttk.Label(binary_frame, text="Двоичная маска", bootstyle="secondary").grid(
            row=0, column=0, padx=(0, 12)
        )
        self.ipv4_binary_entry = native.Entry(
            binary_frame,
            textvariable=self.ipv4_binary,
            state="readonly",
            font=self.fixed_font,
            style="Info.TEntry",
        )
        self.ipv4_binary_entry.grid(row=0, column=1, sticky="ew")
        self._bind_selection(self.ipv4_binary_entry)
        self.ipv4_binary_copy = ttk.Button(
            binary_frame,
            text="Копировать",
            image=self.copy_icon,
            command=lambda: self._copy(self.ipv4_binary.get()),
        )
        ToolTip(self.ipv4_binary_copy, text="Копировать двоичную маску", delay=450)
        self.ipv4_binary_copy.grid(row=0, column=2, padx=(8, 0))
        self.bits = tk.Canvas(page, height=39, width=50, highlightthickness=0, takefocus=False)
        self.bits.grid(row=7, column=0, sticky="ew", pady=(8, 0))
        self.bits.bind("<Configure>", self._draw_bits)
        ttk.Label(page, textvariable=self.ipv4_note, wraplength=730, bootstyle="secondary").grid(
            row=8, column=0, sticky="ew", pady=(8, 10)
        )
        self.hosts_button = ttk.Button(page, text="Список хостов", command=self.show_hosts)
        self.hosts_button.grid(row=9, column=0, sticky="w")
        self.ipv4_address.trace_add("write", self._ipv4_update)
        self.ipv4_mask.trace_add("write", self._ipv4_mask_changed)
        self.ipv4_strict.trace_add("write", self._ipv4_update)

    def _build_mss(self, page):
        self.mtu_value = tk.StringVar(self.root, value="1500")
        self.overhead_value = tk.StringVar(self.root, value="0")
        self.ip_version = tk.StringVar(self.root, value="IPv4")
        self.outer_ip_version = tk.StringVar(self.root, value="IPv4")
        self.mtu_basis = tk.StringVar(self.root, value=next(iter(BASES)))
        self.mtu_profile = tk.StringVar(self.root, value=next(iter(PROFILES)))
        self.mtu_vlan_tags = tk.StringVar(self.root, value="0")
        self.mtu_inner_tags = tk.StringVar(self.root, value="0")
        self.mtu_pppoe = tk.BooleanVar(self.root, value=False)
        self.mtu_gre_checksum = tk.BooleanVar(self.root, value=False)
        self.mtu_gre_key = tk.BooleanVar(self.root, value=False)
        self.mtu_gre_sequence = tk.BooleanVar(self.root, value=False)
        self.mtu_esp_mode = tk.StringVar(self.root, value="tunnel")
        self.mtu_esp_cipher = tk.StringVar(self.root, value="AES-GCM-16")
        self.mtu_nat_t = tk.BooleanVar(self.root, value=False)
        self.mtu_openvpn_format = tk.StringVar(self.root, value="DATA_V2")
        self.mtu_openvpn_mode = tk.StringVar(self.root, value="TUN")
        self.mtu_l2tp_length = tk.BooleanVar(self.root, value=False)
        self.mtu_l2tp_sequence = tk.BooleanVar(self.root, value=False)
        self.mtu_ppp_header = tk.StringVar(self.root, value="4")
        self.mtu_mpls = tk.StringVar(self.root, value="0")
        self.mtu_geneve = tk.StringVar(self.root, value="0")
        self.mss_error = tk.StringVar(self.root)
        self.mtu_controls = {}

        def row(number):
            frame = ttk.Frame(page)
            frame.grid(row=number, column=0, sticky="ew", pady=(0, 12))
            for column in range(3):
                frame.columnconfigure(column, weight=1, uniform="fields")
            return frame

        def choice(parent, label, variable, column, values):
            entry = self._field(parent, label, variable, column, values=values)
            entry.configure(state="readonly")
            self.mtu_controls[label] = entry
            return entry

        inputs = row(0)
        self.mtu_entry = self._field(inputs, "Исходный размер, байт", self.mtu_value)
        choice(inputs, "Что измерено", self.mtu_basis, 1, tuple(BASES))
        self.version_entry = choice(inputs, "Внутренний IP", self.ip_version, 2, ("IPv4", "IPv6"))
        inputs = row(1)
        choice(inputs, "Инкапсуляция", self.mtu_profile, 0, tuple(PROFILES))
        choice(inputs, "Внешний IP", self.outer_ip_version, 1, ("IPv4", "IPv6"))
        self.overhead_entry = self._field(inputs, "Дополнительно, байт", self.overhead_value, 2)
        inputs = row(2)
        choice(inputs, "VLAN · 0 / 802.1Q / QinQ", self.mtu_vlan_tags, 0, ("0", "1", "2"))
        tags = ttk.Frame(inputs)
        tags.grid(row=0, column=1, sticky="w", padx=10)
        ppp = ttk.Checkbutton(tags, text="PPPoE", variable=self.mtu_pppoe)
        ppp.pack(side="left")
        ToolTip(ppp, text="PPPoE + PPP занимают 8 Б в кадре.")
        ttk.Label(tags, text="MPLS").pack(side="left", padx=(10, 5))
        mpls = ttk.Combobox(
            tags, textvariable=self.mtu_mpls, values=tuple(range(17)), width=3, state="readonly"
        )
        mpls.pack(side="left")
        ToolTip(mpls, text="Число меток. Каждая добавляет 4 Б к кадру.")
        ToolTip(
            self.mtu_controls["VLAN · 0 / 802.1Q / QinQ"],
            text="Один тег добавляет 4 Б. QinQ добавляет два тега.",
        )
        advanced = ttk.Frame(page)
        advanced.grid(row=3, column=0, sticky="ew")
        advanced.columnconfigure(0, weight=1)
        self.mtu_advanced = {}
        for profile in ("gre", "vxlan", "ipsec", "openvpn", "l2tp", "geneve"):
            frame = ttk.Frame(advanced)
            frame.grid(row=0, column=0, sticky="ew", pady=(0, 12))
            for column in range(3):
                frame.columnconfigure(column, weight=1)
            self.mtu_advanced[profile] = frame
        frame = self.mtu_advanced["gre"]
        for col, (label, variable) in enumerate(
            (
                ("Checksum", self.mtu_gre_checksum),
                ("Key", self.mtu_gre_key),
                ("Sequence", self.mtu_gre_sequence),
            )
        ):
            ttk.Checkbutton(frame, text=f"GRE {label} (+4)", variable=variable).grid(
                row=0, column=col, sticky="w"
            )
        choice(
            self.mtu_advanced["vxlan"],
            "Внутренние VLAN-теги",
            self.mtu_inner_tags,
            0,
            ("0", "1", "2"),
        )
        frame = self.mtu_advanced["geneve"]
        choice(frame, "VLAN внутри Geneve", self.mtu_inner_tags, 0, ("0", "1", "2"))
        geneve = choice(frame, "Опции Geneve, Б", self.mtu_geneve, 1, tuple(range(0, 253, 4)))
        ToolTip(geneve, text="Метаданные идут после базового заголовка Geneve в 8 Б.")
        frame = self.mtu_advanced["ipsec"]
        choice(frame, "ESP mode", self.mtu_esp_mode, 0, ("tunnel", "transport"))
        choice(frame, "ESP cipher / integrity", self.mtu_esp_cipher, 1, tuple(CIPHERS))
        ttk.Checkbutton(frame, text="NAT-T UDP (+8)", variable=self.mtu_nat_t).grid(
            row=0, column=2, sticky="w"
        )
        frame = self.mtu_advanced["openvpn"]
        choice(frame, "OpenVPN data format", self.mtu_openvpn_format, 0, ("DATA_V1", "DATA_V2"))
        choice(frame, "OpenVPN interface", self.mtu_openvpn_mode, 1, ("TUN", "TAP"))
        choice(frame, "TAP VLAN-теги", self.mtu_inner_tags, 2, ("0", "1", "2"))
        frame = self.mtu_advanced["l2tp"]
        choice(frame, "ESP cipher / integrity", self.mtu_esp_cipher, 0, tuple(CIPHERS))
        choice(frame, "PPP header, байт", self.mtu_ppp_header, 1, ("1", "2", "4"))
        options = ttk.Frame(frame)
        options.grid(row=0, column=2, sticky="w")
        for label, variable in (
            ("NAT-T (+8)", self.mtu_nat_t),
            ("L2TP Length (+2)", self.mtu_l2tp_length),
            ("L2TP Sequence (+4)", self.mtu_l2tp_sequence),
        ):
            ttk.Checkbutton(options, text=label, variable=variable).pack(anchor="w")
        self.mtu_packet_mode = tk.BooleanVar(self.root, value=False)
        self.mtu_probe = tk.StringVar(self.root, value="1500")
        self.mtu_df = tk.BooleanVar(self.root, value=True)
        self.mtu_ip_options = tk.StringVar(self.root, value="0")
        self.mtu_tcp_options = tk.StringVar(self.root, value="0")
        self.mtu_tls = tk.StringVar(self.root, value="Выключен")
        self.mtu_hello = tk.StringVar(self.root, value="300")
        self.mtu_packet_toggle = ttk.Checkbutton(
            inputs, text="Пакет, DF и TLS 1.3", variable=self.mtu_packet_mode
        )
        self.mtu_packet_toggle.grid(row=0, column=2, sticky="w")
        ToolTip(
            self.mtu_packet_toggle,
            text="Проверить размер внутреннего IP-пакета и оценить рукопожатие TLS поверх TCP.",
        )
        self.mtu_packet_box = ttk.Frame(advanced)
        self.mtu_packet_box.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        for col in range(3):
            self.mtu_packet_box.columnconfigure(col, weight=1, uniform="packet")

        def compact(label, variable, col, line, hint, values=None):
            field = ttk.Frame(self.mtu_packet_box)
            field.grid(row=line, column=col, sticky="ew", padx=(0, 10), pady=(0, 7))
            field.columnconfigure(0, weight=1)
            caption = ttk.Label(field, text=label, font=ui(10, True))
            caption.grid(row=0, column=0, sticky="w", pady=(0, 4))
            if values:
                entry = ttk.Combobox(
                    field, textvariable=variable, values=values, state="readonly", width=15
                )
            else:
                entry = ttk.Entry(field, textvariable=variable, width=10)
                self._bind_selection(entry)
            entry.grid(row=1, column=0, sticky="ew")
            for target in (caption, entry):
                ToolTip(target, text=hint, delay=300)
            return entry

        compact(
            "IP-пакет целиком, Б",
            self.mtu_probe,
            0,
            0,
            "С заголовком IP. Сравнение с внутренним MTU, без отправки пакета.",
        )
        compact(
            "Опции IP / расширения, Б",
            self.mtu_ip_options,
            1,
            0,
            "Дополнительные заголовки внутри IP-пакета уменьшают место для TCP и UDP.",
        )
        compact(
            "Опции TCP, Б",
            self.mtu_tcp_options,
            2,
            0,
            "Например, 12 Б для Timestamp с выравниванием. Уменьшают место для данных.",
        )
        compact(
            "TLS 1.3 · обмен ключами",
            self.mtu_tls,
            0,
            1,
            "ML-KEM увеличивает сообщения Hello. Обычно меняется число сегментов.",
            ("Выключен", *TLS_SHARES),
        )
        self.mtu_base_entry = compact(
            "ClientHello без key_share, Б",
            self.mtu_hello,
            1,
            1,
            "Пример 300 Б. Включите заголовки TLS и Handshake, исключите расширение key_share целиком.",
        )
        self.mtu_df_button = ttk.Checkbutton(
            self.mtu_packet_box, text="DF · не фрагментировать", variable=self.mtu_df
        )
        self.mtu_df_button.grid(row=1, column=2, sticky="sw", pady=(0, 12))
        ToolTip(self.mtu_df_button, text="IPv4, +0 Б. При превышении MTU нужен меньший пакет.")
        self.mtu_ipv6_note = ttk.Label(
            self.mtu_packet_box,
            text="IPv6 · DF нет\nФрагментирует отправитель",
            bootstyle="secondary",
        )
        self.mtu_ipv6_note.grid(row=1, column=2, sticky="w")
        self.mtu_packet_status = tk.StringVar(self.root)
        self.mtu_packet_label = ttk.Label(
            self.mtu_packet_box,
            textvariable=self.mtu_packet_status,
            wraplength=730,
            bootstyle="secondary",
        )
        self.mtu_packet_label.grid(row=2, column=0, columnspan=3, sticky="ew")
        ttk.Label(page, textvariable=self.mss_error, wraplength=730, bootstyle="danger").grid(
            row=4, column=0, sticky="ew", pady=(4, 4)
        )
        self.mtu_stats = Results(self, page, 3)
        self.mtu_stats.grid(row=5, column=0, sticky="ew", pady=(0, 10))
        details = ttk.Frame(page)
        details.grid(row=6, column=0, sticky="nsew")
        page.rowconfigure(6, weight=1)
        for i, label in enumerate(("Параметры, байт", "Состав и ограничения")):
            details.columnconfigure(i, weight=1, uniform="mtu")
            ttk.Label(details, text=label, font=ui(10, True)).grid(
                row=0, column=i, sticky="w", pady=(4, 8)
            )
        details.rowconfigure(1, weight=1)
        self.mss_table = OutputTable(self, details, calculate_mtu(MtuOptions()).rows().keys())
        self.mss_table.frame.grid(row=1, column=0, sticky="new", padx=(0, 17))
        container, self.mtu_breakdown = self._text_widget(details, height=7, readonly=True)
        self.mtu_breakdown.report = True
        self.mtu_breakdown.configure(font=ui())
        container.grid(row=1, column=1, sticky="nsew")
        for variable in (
            self.mtu_value,
            self.overhead_value,
            self.ip_version,
            self.outer_ip_version,
            self.mtu_basis,
            self.mtu_profile,
            self.mtu_vlan_tags,
            self.mtu_inner_tags,
            self.mtu_pppoe,
            self.mtu_gre_checksum,
            self.mtu_gre_key,
            self.mtu_gre_sequence,
            self.mtu_esp_mode,
            self.mtu_esp_cipher,
            self.mtu_nat_t,
            self.mtu_openvpn_format,
            self.mtu_openvpn_mode,
            self.mtu_l2tp_length,
            self.mtu_l2tp_sequence,
            self.mtu_ppp_header,
            self.mtu_mpls,
            self.mtu_geneve,
            self.mtu_packet_mode,
            self.mtu_probe,
            self.mtu_df,
            self.mtu_ip_options,
            self.mtu_tcp_options,
            self.mtu_tls,
            self.mtu_hello,
        ):
            variable.trace_add("write", self._mss_update)

    def _text_widget(self, parent, *, height=8, readonly=False, resizable=True):
        container = (
            ResizableArea(self, parent, height=height * 19 + 20) if resizable else ttk.Frame(parent)
        )
        body = container.body if resizable else container
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        text = tk.Text(
            body, height=height, width=30, wrap="word", font=self.fixed_font, takefocus=True
        )
        text.grid(row=0, column=0, sticky="nsew")
        scrollbar = AutoScrollbar(body, orient="vertical", command=text.yview, takefocus=False)
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal = AutoScrollbar(body, orient="horizontal", command=text.xview, takefocus=False)
        horizontal.grid(row=1, column=0, sticky="ew")
        text.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal.set)
        self._bind_selection(text)
        text.bind("<Tab>", self._traverse_text)
        text.bind("<Shift-Tab>", lambda event: self._traverse_text(event, backwards=True))
        text.bind("<ISO_Left_Tab>", lambda event: self._traverse_text(event, backwards=True))
        if readonly:
            text.configure(state="disabled")
        self._plain_text_widgets.append(text)
        text.field_area = container
        return container, text

    @staticmethod
    def _traverse_text(event, *, backwards=False):
        target = event.widget.tk_focusPrev() if backwards else event.widget.tk_focusNext()
        target.focus_set()
        return "break"

    def _build_routes(self, page):
        page.rowconfigure(2, weight=1)
        page.rowconfigure(5, weight=1)
        self.route_address = tk.StringVar(self.root, value="10.20.30.40")
        self.routes_error = tk.StringVar(self.root)
        inputs = ttk.Frame(page)
        inputs.grid(row=0, column=0, sticky="ew")
        inputs.columnconfigure(0, weight=1)
        self.route_entry = self._field(inputs, "IP назначения", self.route_address)
        header = ttk.Frame(page)
        header.grid(row=1, column=0, sticky="ew", pady=(12, 7))
        ttk.Label(header, text="Маршруты: CIDR и необязательная подпись / next-hop").pack(
            side="left"
        )
        container, self.routes_input = self._text_widget(page, height=5)
        self.routes_input_area = container
        container.grid(row=2, column=0, sticky="nsew")
        self.routes_paste_button = ttk.Button(
            inputs,
            text="Вставить маршруты",
            takefocus=False,
            command=lambda: self._paste(self.routes_input, replace=True),
        )
        self.routes_paste_button.grid(row=0, column=1, padx=(10, 0), sticky="s")
        self.routes_input.insert(
            "1.0", "0.0.0.0/0 default\n10.20.0.0/16 core\n10.20.30.0/24 access"
        )
        self.routes_input.edit_modified(False)
        self.routes_input.bind("<<Modified>>", self._routes_modified)
        self.routes_input_expand_button = expand_button(
            header, lambda: open_text_field(self, self.routes_input, "Маршруты"), takefocus=False
        )
        self.routes_input_expand_button.pack(side="right")
        self.routes_input.bind(
            "<Control-Return>", lambda _e: self.routes_input_expand_button.invoke()
        )
        ttk.Label(page, textvariable=self.routes_error, bootstyle="danger", wraplength=730).grid(
            row=3, column=0, sticky="ew", pady=(8, 4)
        )
        actions = ttk.Frame(page)
        actions.grid(row=4, column=0, sticky="ew", pady=(4, 8))
        actions.columnconfigure(0, weight=1)
        ttk.Label(actions, text="Совпадения по длине префикса").grid(row=0, column=0, sticky="w")
        self.routes_copy_button = ttk.Button(
            actions, text="Копировать", command=self.copy_routes, bootstyle="primary"
        )
        self.routes_copy_button.grid(row=0, column=1)
        self.routes_expand_button = expand_button(
            actions,
            lambda: open_text_field(self, self.routes_output, "Совпадения маршрутов"),
            takefocus=False,
        )
        self.routes_expand_button.grid(row=0, column=2, padx=(6, 0))
        container, self.routes_output = self._text_widget(page, height=5, readonly=True)
        self.routes_output_area = container
        self.routes_output.report = True
        self.route_stats = Results(self, page, 3)
        self.route_stats.grid(row=3, column=0, sticky="ew", pady=(10, 5))
        container.vertical_side = "top"
        container.grid(row=5, column=0, sticky="nsew")
        self.routes_output.bind("<Control-Return>", lambda _e: self.routes_expand_button.invoke())
        grid_split(
            page,
            self.routes_input_area,
            container,
            axis="y",
            slots=(2, 5),
            areas=(self.routes_input_area, container),
        )
        ttk.Label(
            page,
            text="Анализируется введённый список. Выбор VRF, PBR и разрешение next-hop не моделируются.",
            wraplength=730,
            bootstyle="secondary",
        ).grid(row=6, column=0, sticky="ew", pady=(12, 0))
        self.route_address.trace_add("write", self._routes_update)

    def _build_acl(self, page):
        page.rowconfigure(3, weight=1)
        page.rowconfigure(6, weight=1)
        self.acl_objects_summary = tk.StringVar(self.root, value="Группы не заданы")
        self.acl_objects_error = tk.StringVar(self.root)
        self.acl_object_kind = tk.StringVar(self.root, value="object-group")
        self.acl_object_name = tk.StringVar(self.root)
        self.acl_source = tk.StringVar(self.root, value="192.0.2.10")
        self.acl_destination = tk.StringVar(self.root, value="198.51.100.20")
        self.acl_protocol = tk.StringVar(self.root, value="TCP")
        self.acl_source_port = tk.StringVar(self.root, value="53000")
        self.acl_destination_port = tk.StringVar(self.root, value="443")
        self.acl_ack = tk.BooleanVar(self.root, value=False)
        self.acl_flow_error = tk.StringVar(self.root)
        self.acl_conclusion = tk.StringVar(self.root)
        self.acl_matches = {}
        self.acl_conclusion.trace_add("write", self._invalidate_acl_summary)
        self.acl_absent = [tk.BooleanVar(self.root, value=False) for _ in range(2)]
        self.acl_interface = tk.StringVar(self.root, value="Со стороны источника")
        self.acl_direction_labels = [tk.StringVar(self.root) for _ in range(2)]
        inputs = ttk.Frame(page)
        inputs.grid(row=0, column=0, sticky="ew")
        for column in range(3):
            inputs.columnconfigure(column, weight=1, uniform="aclfields")
        self.acl_entry = self._field(inputs, "IPv4 источника", self.acl_source)
        self.acl_destination_entry = self._field(inputs, "IPv4 назначения", self.acl_destination, 1)
        self.acl_protocol_entry = self._field(
            inputs, "Тип трафика", self.acl_protocol, 2, values=("TCP", "UDP")
        )
        self.acl_protocol_entry.configure(state="readonly")
        ports = ttk.Frame(page)
        ports.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        for column in range(3):
            ports.columnconfigure(column, weight=1, uniform="aclfields")
        self.acl_source_port_entry = self._field(ports, "Порт источника", self.acl_source_port)
        ToolTip(
            self.acl_source_port_entry,
            text="Можно оставить пустым, если порт не нужен для проверки.",
            delay=450,
        )
        self.acl_destination_port_entry = self._field(
            ports, "Порт назначения", self.acl_destination_port, 1
        )
        self.acl_ack_button = ttk.Checkbutton(
            ports, text="TCP-запрос: ACK или RST", variable=self.acl_ack
        )
        self.acl_ack_button.grid(row=0, column=2, sticky="w", padx=12)
        summary = ttk.Frame(page)
        summary.grid(row=2, column=0, sticky="ew", pady=(12, 8))
        summary.columnconfigure(0, weight=1)
        self.acl_stats = Results(self, summary, 2)
        self.acl_stats.grid(row=0, column=0, sticky="ew")
        for i, cell in enumerate(self.acl_stats.cells):
            for target in cell:
                target.bind("<Button-1>", lambda e, n=i: self._reveal_rule(n))
        interface = ttk.Frame(summary)
        interface.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        ttk.Label(interface, text="Интерфейс Cisco").pack(side="left", padx=(0, 8))
        self.acl_interface_entry = ttk.Combobox(
            interface,
            textvariable=self.acl_interface,
            values=("Со стороны источника", "Со стороны назначения"),
            state="readonly",
            width=27,
        )
        self.acl_interface_entry.pack(side="left")
        ttk.Label(interface, textvariable=self.acl_objects_summary, bootstyle="secondary").pack(
            side="right"
        )
        lists = ttk.Frame(page)
        lists.grid(row=3, column=0, sticky="nsew")
        lists.rowconfigure(0, weight=1)
        self.acl_inputs = []
        self.acl_editors = []
        self.acl_expand_buttons = []
        self.acl_absent_buttons = []
        self.acl_input_panels = []
        for column in range(2):
            lists.columnconfigure(column, weight=1, uniform="acllists")
            frame = ttk.Frame(lists)
            frame.grid(row=0, column=column, sticky="nsew", padx=(0, 8) if column == 0 else (8, 0))
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(1, weight=1)
            self.acl_input_panels.append(frame)
            ttk.Label(frame, textvariable=self.acl_direction_labels[column], wraplength=340).grid(
                row=0, column=0, sticky="w"
            )
            editor = AclEditor(
                self,
                frame,
                height=3,
                changed=lambda e, index=column: self._acl_editor_changed(e, index),
            )
            editor.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
            widget = editor.text
            self.acl_editors.append(editor)
            buttons = ttk.Frame(frame)
            buttons.grid(row=3, column=0, sticky="ew", pady=(6, 0))
            button = ttk.Button(
                buttons,
                text="Вставить ACL",
                command=lambda entry=widget: self._paste(entry, replace=True),
            )
            button.pack(side="left")
            widget.paste_button = button
            expand = expand_button(buttons, lambda index=column: self.open_acl_editor(index))
            expand.pack(side="left", padx=(6, 0))
            self.acl_expand_buttons.append(expand)
            absent = ttk.Checkbutton(
                frame, text="ACL в этом направлении не назначена", variable=self.acl_absent[column]
            )
            absent.grid(row=4, column=0, sticky="w", pady=(5, 0))
            self.acl_absent_buttons.append(absent)
            widget.bind("<Control-Return>", lambda _e, index=column: self.open_acl_editor(index))
            self.acl_inputs.append(widget)
        self.acl_forward_input, self.acl_reverse_input = self.acl_inputs
        self.acl_inbound_input, self.acl_outbound_input = self.acl_inputs
        self.acl_editors[1].horizontal_side = "left"
        grid_split(lists, *self.acl_input_panels, axis="x", slots=(0, 1), areas=self.acl_editors)
        actions = ttk.Frame(page)
        actions.grid(row=4, column=0, sticky="ew", pady=(10, 4))
        self.acl_example_button = ttk.Button(
            actions, text="Пример HTTPS", command=self._acl_example
        )
        self.acl_example_button.pack(side="left")
        ttk.Button(actions, text="Сброс ACL", command=self._acl_clear).pack(side="left", padx=5)
        self.acl_objects_button = ttk.Button(
            actions, text="Группы ACL", command=self.open_acl_objects
        )
        self.acl_objects_button.pack(side="left")
        self.acl_clean_button = ttk.Button(actions, text="Очистить вывод", command=self._acl_clean)
        self.acl_clean_button.pack(side="left", padx=5)
        self.acl_copy_button = ttk.Button(
            actions, text="Копировать отчёт", bootstyle="primary", command=self.copy_acl
        )
        self.acl_copy_button.pack(side="right")
        self.acl_output_expand_button = expand_button(
            actions,
            lambda: open_text_field(self, self.acl_output, "Заключение ACL"),
            takefocus=False,
        )
        self.acl_output_expand_button.pack(side="right", padx=(0, 6))
        self.acl_problem = ttk.Label(
            summary, textvariable=self.acl_flow_error, wraplength=730, bootstyle="danger"
        )
        self.acl_problem.grid(row=0, column=0, sticky="ew", pady=(4, 4))
        self.acl_flow_error.trace_add(
            "write",
            lambda *_: self.acl_problem.grid()
            if self.acl_flow_error.get()
            else self.acl_problem.grid_remove(),
        )
        container, self.acl_output = self._text_widget(page, height=4, readonly=True)
        self.acl_output_area = container
        self.acl_output.report = True
        self.acl_output.bind("<Control-Return>", lambda _e: self.acl_output_expand_button.invoke())
        container.vertical_side = "top"
        container.grid(row=6, column=0, sticky="nsew")
        grid_split(
            page, lists, container, axis="y", slots=(3, 6), areas=(*self.acl_editors, container)
        )
        ttk.Label(
            page,
            text="Решает первое совпадение. Если совпадений нет, действует неявный deny.",
            wraplength=730,
            bootstyle="secondary",
        ).grid(row=7, column=0, sticky="ew", pady=(8, 8))
        self.acl_wildcard_visible = tk.BooleanVar(self.root, value=False)
        ttk.Checkbutton(
            page,
            text="Дополнительно: проверить одно условие wildcard",
            variable=self.acl_wildcard_visible,
            command=self._toggle_wildcard,
        ).grid(row=8, column=0, sticky="w")
        extra = ttk.Frame(page)
        extra.grid(row=9, column=0, sticky="ew", pady=(12, 0))
        extra.columnconfigure(0, weight=1)
        self.acl_wildcard_frame = extra
        self.acl_base = tk.StringVar(self.root, value="10.10.0.0")
        self.acl_wildcard = tk.StringVar(self.root, value="0.0.255.254")
        self.acl_address = tk.StringVar(self.root, value="10.10.5.2")
        self.acl_error = tk.StringVar(self.root)
        inputs = ttk.Frame(extra)
        inputs.grid(row=0, column=0, sticky="ew")
        for column in range(3):
            inputs.columnconfigure(column, weight=1)
        self.acl_base_entry = self._field(inputs, "Базовый IPv4", self.acl_base)
        self._field(inputs, "Wildcard", self.acl_wildcard, 1)
        self._field(inputs, "Проверяемый IPv4", self.acl_address, 2)
        ttk.Label(extra, textvariable=self.acl_error, wraplength=730, bootstyle="danger").grid(
            row=1, column=0, sticky="ew"
        )
        self.acl_table = OutputTable(
            self, extra, check_wildcard("10.10.0.0", "0.0.255.254", "10.10.5.2").rows().keys()
        )
        self.acl_table.frame.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        for variable in (self.acl_base, self.acl_wildcard, self.acl_address):
            variable.trace_add("write", self._acl_update)
        self._toggle_wildcard()
        self._acl_example()
        for variable in (
            self.acl_source,
            self.acl_destination,
            self.acl_protocol,
            self.acl_source_port,
            self.acl_destination_port,
            self.acl_ack,
            *self.acl_absent,
        ):
            variable.trace_add("write", self._acl_flow_update)
        for widget in self.acl_inputs:
            widget.edit_modified(False)
        self.acl_interface.trace_add("write", self._acl_direction_update)
        self._acl_direction_update()

    def _acl_direction_update(self, *_args):
        origin = self.acl_interface.get() == "Со стороны источника"
        for index, direction in enumerate(("in", "out")):
            role = "запрос" if (index == 0) == origin else "ответ"
            motion = (
                "Из подключённой сети в устройство."
                if direction == "in"
                else "Из устройства в подключённую сеть."
            )
            self.acl_direction_labels[index].set(
                f"ACL {direction} - {role}: ip access-group <name> {direction}\n{motion}"
            )
        self._acl_flow_update()

    def _acl_editor_changed(self, event, index):
        value = event.widget.get("1.0", "end-1c")
        editors = [self.acl_editors[index]]
        if index in self._acl_editor_windows:
            editors.append(self._acl_editor_windows[index][1])
        for editor in editors:
            if editor.text is not event.widget:
                editor.set_text(value)
        self._acl_modified(event)

    def _set_acl_text(self, index, value):
        self.acl_editors[index].set_text(value)
        if index in self._acl_editor_windows:
            self._acl_editor_windows[index][1].set_text(value)

    def open_acl_editor(self, index):
        if index in self._acl_editor_windows:
            window, editor = self._acl_editor_windows[index]
            window.lift()
            window.after_idle(editor.text.focus_set)
            return "break"
        window = tk.Toplevel(self.root)
        window.title(("ACL in", "ACL out")[index] + " - Network Tools")
        window.geometry(
            f"{max(700, self.root.winfo_screenwidth() - 60)}x{max(500, self.root.winfo_screenheight() - 100)}+20+20"
        )
        window.minsize(600, 400)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(window, textvariable=self.acl_direction_labels[index], padding=12).grid(
            row=0, column=0, sticky="ew"
        )
        editor = AclEditor(
            self, window, height=24, changed=lambda e: self._acl_editor_changed(e, index)
        )
        editor.grid(row=1, column=0, sticky="nsew", padx=12)
        editor.set_text(self.acl_inputs[index].get("1.0", "end-1c"))
        self._acl_editor_windows[index] = (window, editor)
        self._mark_rule(index, editor.text)
        ttk.Label(
            window,
            textvariable=self.acl_flow_error,
            wraplength=max(500, self.root.winfo_screenwidth() - 100),
            bootstyle="danger",
        ).grid(row=2, column=0, sticky="ew", padx=12, pady=(6, 0))
        controls = ttk.Frame(window, padding=12)
        controls.grid(row=3, column=0, sticky="ew")
        ttk.Button(
            controls, text="Вставить ACL", command=lambda: self._paste(editor.text, replace=True)
        ).pack(side="left")
        ttk.Button(controls, text="Очистить вывод", command=self._acl_clean).pack(
            side="left", padx=6
        )
        ttk.Checkbutton(controls, text="ACL не назначена", variable=self.acl_absent[index]).pack(
            side="left", padx=12
        )

        def close(_event=None):
            self.acl_editors[index].set_text(editor.text.get("1.0", "end-1c"))
            del self._acl_editor_windows[index]
            window.destroy()
            self._acl_flow_update()
            self.root.lift()
            self.acl_inputs[index].focus_set()
            return "break"

        ttk.Button(controls, text="Вернуться", command=close).pack(side="right")
        window.protocol("WM_DELETE_WINDOW", close)
        window.bind("<Escape>", close)

        def focus_editor(event):
            key = (
                event.keycode == 76
                if self.root.tk.call("tk", "windowingsystem") == "win32"
                else event.keysym.lower() == "l"
            )
            if key:
                editor.text.focus_set()
                editor.text.tag_add(tk.SEL, "1.0", "end-1c")
                return "break"
            return None

        window.bind("<Control-KeyPress>", focus_editor)
        try:
            window.state("zoomed")
        except tk.TclError:
            pass
        self._apply_theme()
        window.after_idle(editor.text.focus_set)
        self._acl_flow_update()
        return "break"

    def _acl_clean(self):
        for index, widget in enumerate(self.acl_inputs):
            self._set_acl_text(index, normalize_acl_paste(widget.get("1.0", "end-1c")))
        self._acl_flow_update()

    def _acl_objects_validate(self):
        active = [
            widget.get("1.0", "end-1c")
            for widget, absent in zip(self.acl_inputs, self.acl_absent, strict=True)
            if not absent.get()
        ]
        self.acl_missing = missing_groups(active, self.acl_objects_value)
        if len(active) == 2:
            self._acl_dismissed.intersection_update(self.acl_missing)
        if self.acl_objects_editor is not None:
            self.acl_objects_editor.show_error()
            self._acl_refresh_choices()
        try:
            groups = parse_group_catalog(self.acl_objects_value)
        except InvalidNetworkInput as error:
            self.acl_objects_error.set(str(error))
            self.acl_objects_summary.set("Группы ACL · исправьте состав")
            if isinstance(error, ObjectGroupSyntaxError) and self.acl_objects_editor is not None:
                self.acl_objects_editor.show_error(error.line)
        else:
            self.acl_objects_error.set("")
            count = len(groups.networks) + len(groups.nexus)
            summary = f"Групп загружено · {count}" if count else "Группы не заданы"
            if self.acl_missing:
                summary = f"Не хватает групп · {len(self.acl_missing)}"
            self.acl_objects_summary.set(summary)

    def _acl_refresh_choices(self, preferred=None):
        refs = self.acl_missing
        current = GroupRef(self.acl_object_kind.get(), self.acl_object_name.get())
        self.acl_group_picker.configure(values=[f"{ref.kind}   {ref.name}" for ref in refs])
        if refs:
            self.acl_group_picker.grid()
            selected = preferred if preferred in refs else current if current in refs else refs[0]
            self.acl_group_picker.current(refs.index(selected))
            if (
                preferred
                or not current.name
                or (current in self._previous_missing and current not in refs)
            ):
                self._acl_select_missing()
        else:
            self.acl_group_picker.grid_remove()
        self._previous_missing = refs

    def _acl_select_missing(self, _event=None):
        index = self.acl_group_picker.current()
        if 0 <= index < len(self.acl_missing):
            ref = self.acl_missing[index]
            self.acl_object_kind.set(ref.kind)
            self.acl_object_name.set(ref.name)

    def _acl_prompt_groups(self, refs):
        if self.acl_objects_window is not None:
            return
        wanted = next(
            (ref for ref in refs if ref in self.acl_missing and ref not in self._acl_dismissed),
            None,
        )
        if wanted is None:
            return

        def prompt():
            self._acl_prompt_job = None
            if self.notebook.index("current") == 4 and self.acl_objects_window is None:
                self.open_acl_objects(preferred=wanted)

        self._acl_prompt_job = self.root.after(500, prompt)

    def _acl_cancel_prompt(self):
        if self._acl_prompt_job is not None:
            self.root.after_cancel(self._acl_prompt_job)
            self._acl_prompt_job = None

    def _acl_paste_group(self):
        try:
            raw = self.root.clipboard_get()
        except tk.TclError:
            self.acl_objects_error.set("Нет текста в буфере обмена.")
            return
        ref = GroupRef(self.acl_object_kind.get(), self.acl_object_name.get().strip())
        try:
            block = group_paste(raw, ref)
        except InvalidNetworkInput as error:
            self.acl_objects_error.set(str(error))
            return
        self._acl_append_group(block)

    def _acl_append_group(self, block):
        text = self.acl_objects_editor.text
        value = text.get("1.0", "end-1c").rstrip()
        self._set_acl_objects((value + "\n" if value else "") + block)
        text.mark_set(tk.INSERT, "end-1c")
        text.see(tk.INSERT)
        text.focus_set()

    def _acl_objects_changed(self, event):
        self.acl_objects_value = event.widget.get("1.0", "end-1c")
        self._acl_modified(event)

    def open_acl_objects(self, *, preferred=None):
        self._acl_cancel_prompt()
        if self.acl_objects_window is not None:
            self.acl_objects_window.deiconify()
            self.acl_objects_window.lift()
            self.acl_objects_window.after_idle(self.acl_objects_editor.text.focus_set)
            return "break"
        window = tk.Toplevel(self.root)
        self.acl_objects_window = window
        window.transient(self.root)
        window.configure(bg=self.colors["bg"])
        window.title("Группы ACL - Network Tools")
        width = min(900, self.root.winfo_screenwidth() - 60)
        height = min(590, self.root.winfo_screenheight() - 100)
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2 - 20)
        window.geometry(f"{width}x{height}+{x}+{y}")
        window.minsize(680, 440)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)
        intro = ttk.Frame(window, padding=12)
        intro.grid(row=0, column=0, sticky="ew")
        intro.columnconfigure(0, weight=1)
        ttk.Label(intro, text="Группы для ACL in и out", font=ui(13, True)).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(intro, textvariable=self.acl_objects_summary, bootstyle="secondary").grid(
            row=0, column=1, sticky="e"
        )
        self.acl_group_picker = ttk.Combobox(intro, state="readonly", width=33)
        self.acl_group_picker.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.acl_group_picker.bind("<<ComboboxSelected>>", self._acl_select_missing)
        instructions = ttk.Label(
            intro,
            text="Вставьте блоки в любом порядке. Для списка без заголовка выберите тип, имя и «Вставить состав».\n"
            "IOS · host или маска подсети. NX-OS · префикс или wildcard. Порты · 443, eq 80, range 8000 8099.",
            wraplength=width - 24,
            bootstyle="secondary",
        )
        instructions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        naming = ttk.Frame(window, padding=(12, 0, 12, 8))
        naming.grid(row=1, column=0, sticky="ew")
        naming.columnconfigure(1, weight=1)
        ttk.Combobox(
            naming,
            textvariable=self.acl_object_kind,
            values=tuple(HEADERS),
            state="readonly",
            width=15,
        ).grid(row=0, column=0)
        name_entry = ttk.Entry(naming, textvariable=self.acl_object_name, width=15)
        name_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self._bind_selection(name_entry)
        self._previous_missing = ()
        self._acl_refresh_choices(preferred or next(iter(self.acl_missing), None))
        ttk.Button(naming, text="Добавить группу", command=self._acl_add_object_group).grid(
            row=0, column=2
        )
        self.acl_paste_group_button = ttk.Button(
            naming, text="Вставить состав", style="Action.TButton", command=self._acl_paste_group
        )
        self.acl_paste_group_button.grid(row=0, column=3, padx=(8, 0))
        editor = AclEditor(self, window, height=24, changed=self._acl_objects_changed)
        self.acl_objects_editor = editor
        editor.text.paste_normalizer = normalize_object_paste

        def paste_members(event):
            # In an empty prompt Ctrl+V can accept the requested raw list directly.
            if self.acl_missing and not event.widget.get("1.0", "end-1c").strip():
                self._acl_paste_group()
                return "break"
            return self._paste(event.widget)

        editor.text.bind("<<Paste>>", paste_members)
        editor.grid(row=2, column=0, sticky="nsew", padx=12)
        editor.set_text(self.acl_objects_value)
        error_label = ttk.Label(
            window,
            textvariable=self.acl_objects_error,
            bootstyle="danger",
            wraplength=max(600, self.root.winfo_screenwidth() - 100),
        )
        error_label.grid(row=3, column=0, sticky="ew", padx=12, pady=(6, 0))

        def wrap(event):
            if event.widget is window:
                for label in (instructions, error_label):
                    label.configure(wraplength=max(300, event.width - 30))

        window.bind("<Configure>", wrap)
        controls = ttk.Frame(window, padding=12)
        controls.grid(row=4, column=0, sticky="ew")
        ttk.Button(
            controls,
            text="Заменить всё",
            command=lambda: self._paste(editor.text, replace=True),
        ).pack(side="left")
        ttk.Button(
            controls,
            text="Очистить вывод",
            command=lambda: self._set_acl_objects(normalize_object_paste(self.acl_objects_value)),
        ).pack(side="left", padx=8)
        ttk.Button(
            controls, text="Очистить группы", command=lambda: self._set_acl_objects("")
        ).pack(side="left")

        def close(_event=None):
            self.acl_objects_value = editor.text.get("1.0", "end-1c")
            self._acl_dismissed.update(self.acl_missing)
            self.acl_objects_window = self.acl_objects_editor = None
            window.destroy()
            self._acl_flow_update()
            self.root.lift()
            self.acl_objects_button.focus_set()
            return "break"

        ttk.Button(controls, text="Вернуться", command=close).pack(side="right")
        window.protocol("WM_DELETE_WINDOW", close)
        window.bind("<Escape>", close)

        def focus_editor(event):
            key = (
                event.keycode == 76
                if self.root.tk.call("tk", "windowingsystem") == "win32"
                else event.keysym.lower() == "l"
            )
            if key:
                editor.text.focus_set()
                editor.text.tag_add(tk.SEL, "1.0", "end-1c")
                return "break"
            return None

        window.bind("<Control-KeyPress>", focus_editor)
        self._apply_theme()

        # Request focus only after the native window is mapped, including on restore.
        def focus_on_map(event):
            if event.widget is window:
                window.after_idle(editor.text.focus_set)

        window.bind("<Map>", focus_on_map, add="+")
        if window.winfo_ismapped():
            editor.text.focus_set()
        self._acl_flow_update()
        return "break"

    def _set_acl_objects(self, value):
        self.acl_objects_value = value
        if self.acl_objects_editor is not None:
            self.acl_objects_editor.set_text(value)
        self._acl_flow_update()

    def _acl_add_object_group(self):
        name = self.acl_object_name.get().strip()
        if not name or re.search(r"\s", name):
            self.acl_objects_error.set("Укажите имя группы без пробелов.")
            return
        ref = GroupRef(self.acl_object_kind.get(), name)
        self._acl_append_group(ref.header + "\n")

    def _toggle_wildcard(self):
        if self.acl_wildcard_visible.get():
            self.acl_wildcard_frame.grid()
        else:
            self.acl_wildcard_frame.grid_remove()

    def _acl_example(self):
        self.acl_source.set("192.0.2.10")
        self.acl_destination.set("198.51.100.20")
        self.acl_protocol.set("TCP")
        self.acl_source_port.set("53000")
        self.acl_destination_port.set("443")
        self.acl_ack.set(False)
        self.acl_interface.set("Со стороны источника")
        for absent in self.acl_absent:
            absent.set(False)
        examples = (
            "ip access-list extended REQUEST\n10 permit tcp host 192.0.2.10 host 198.51.100.20 eq https\n20 deny ip any any log",
            "ip access-list extended REPLY\n10 permit tcp host 198.51.100.20 eq https host 192.0.2.10 range 1024 65535 established\n20 deny ip any any log",
        )
        for index, text in enumerate(examples):
            self._set_acl_text(index, text)
        self._acl_flow_update()

    def _acl_clear(self):
        for index in range(2):
            self._set_acl_text(index, "")
        self._acl_flow_update()

    def _mark_rule(self, index, text):
        for tag in ("permit_line", "deny_line", "pending_line"):
            text.tag_remove(tag, "1.0", "end")
        if index in self.acl_matches:
            line, tag = self.acl_matches[index]
            text.tag_add(tag, f"{line}.0", f"{line}.end")

    def _show_acl_matches(self, report=None):
        self.acl_matches.clear()
        if report is not None:
            for direction, decision in zip(
                report.directions, (report.request, report.response), strict=True
            ):
                if decision is not None and decision.rule:
                    tag = {True: "permit_line", False: "deny_line", None: "pending_line"}[
                        decision.allowed
                    ]
                    self.acl_matches[int(direction == "out")] = (decision.rule.line, tag)
        for i, editor in enumerate(self.acl_editors):
            self._mark_rule(i, editor.text)
            if i in self._acl_editor_windows:
                self._mark_rule(i, self._acl_editor_windows[i][1].text)
            role = i if self.acl_interface.get() == "Со стороны источника" else 1 - i
            for target in self.acl_stats.cells[role]:
                target.configure(cursor="hand2" if i in self.acl_matches else "")

    def _reveal_rule(self, role):
        index = role if self.acl_interface.get() == "Со стороны источника" else 1 - role
        if index not in self.acl_matches:
            return
        text = self.acl_inputs[index]
        if index in self._acl_editor_windows:
            window, editor = self._acl_editor_windows[index]
            window.deiconify()
            window.lift()
            text = editor.text
        text.focus_set()
        text.see(f"{self.acl_matches[index][0]}.0")

    def _invalidate_acl_summary(self, *_args):
        self._set_brief(4)
        self.acl_stats.clear()
        self._show_acl_matches()

    def _acl_modified(self, event):
        self._acl_cancel_prompt()
        if not event.widget.edit_modified():
            return
        event.widget.edit_modified(False)
        if self._acl_job is not None:
            self.root.after_cancel(self._acl_job)
        self._set_text(self.acl_output, "")
        self.acl_copy_button.state(["disabled"])
        self.acl_flow_error.set("Проверка правил...")
        self.acl_conclusion.set("Проверка правил...")
        self._acl_job = self.root.after(180, self._acl_flow_update)

    def _acl_flow_update(self, *_args):
        self._acl_cancel_prompt()
        if self._acl_job is not None:
            self.root.after_cancel(self._acl_job)
            self._acl_job = None
        self.acl_ack_button.state(["!disabled" if self.acl_protocol.get() == "TCP" else "disabled"])
        self._acl_objects_validate()
        for editor in self.acl_editors:
            editor.show_error()
        for _window, editor in self._acl_editor_windows.values():
            editor.show_error()
        try:
            flow = make_flow(
                self.acl_source.get(),
                self.acl_destination.get(),
                self.acl_protocol.get(),
                self.acl_source_port.get(),
                self.acl_destination_port.get(),
                self.acl_ack.get(),
            )
            result = interface_report(
                self.acl_inbound_input.get("1.0", "end-1c"),
                self.acl_outbound_input.get("1.0", "end-1c"),
                flow,
                interface_at_source=self.acl_interface.get() == "Со стороны источника",
                inbound_absent=self.acl_absent[0].get(),
                outbound_absent=self.acl_absent[1].get(),
                object_group_value=self.acl_objects_value,
            )
        except InvalidNetworkInput as error:
            if isinstance(error, AclSyntaxError) and error.side is not None:
                self._acl_prompt_groups((error.missing_group,))
                self.acl_editors[error.side].show_error(error.line)
                if error.side in self._acl_editor_windows:
                    self._acl_editor_windows[error.side][1].show_error(error.line)
            self.acl_flow_error.set(str(error))
            self.acl_conclusion.set("Проверка недоступна: исправьте входные данные.")
            self._set_text(self.acl_output, "")
            self.acl_copy_button.state(["disabled"])
            return
        self.acl_flow_error.set("")
        self._acl_prompt_groups(
            ref
            for decision in (result.request, result.response)
            if decision and decision.allowed is None and decision.rule
            for ref in decision.rule.unresolved
        )
        self.acl_conclusion.set(result.conclusion)
        self.acl_stats.render(result.overview())
        self._show_acl_matches(result)
        self._set_brief(4, result.brief())
        self._set_text(self.acl_output, result.text)
        self.acl_output.yview_moveto(0)
        self.acl_copy_button.state(["!disabled"])

    def copy_acl(self):
        if self.acl_copy_button.instate(["!disabled"]):
            self._copy(self.acl_output.get("1.0", "end-1c"))

    def _build_free_ips(self, page):
        page.rowconfigure(5, weight=1)
        self.free_ip_network = tk.StringVar(self.root, value="192.168.1.0")
        self.free_ip_mask = tk.StringVar(self.root, value="/24")
        self.free_ip_exclusions = tk.StringVar(self.root, value=DEFAULT_EXCLUSIONS)
        self.free_ip_check_value = tk.StringVar(self.root)
        self.free_ip_check_status = tk.StringVar(
            self.root, value="Введите IPv4 для проверки по ARP."
        )
        self.free_ip_address_check = None
        self.free_ip_error = tk.StringVar(self.root)
        self.free_ip_summary = tk.StringVar(self.root)
        self.free_ip_page_label = tk.StringVar(self.root)
        self.free_ip_page_value = tk.StringVar(self.root, value="1")
        inputs = ttk.Frame(page)
        inputs.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        for column in range(2):
            inputs.columnconfigure(column, weight=1, uniform="free_ip_fields")
        self.free_ip_network_entry = self._field(inputs, "Сеть / IPv4 с CIDR", self.free_ip_network)
        self.free_ip_mask_entry = self._field(
            inputs,
            "Маска подсети",
            self.free_ip_mask,
            1,
            values=tuple(f"/{prefix}" for prefix in range(1, 33)),
        )
        exclusions = ttk.Frame(page)
        exclusions.grid(row=1, column=0, sticky="ew")
        for column in range(2):
            exclusions.columnconfigure(column, weight=1, uniform="free_ip_fields")
        self.free_ip_exclusions_entry = self._field(
            exclusions, "Исключения", self.free_ip_exclusions
        )
        self.free_ip_check_entry = self._field(
            exclusions, "Проверить конкретный IPv4", self.free_ip_check_value, 1
        )
        feedback = ttk.Frame(page)
        feedback.grid(row=2, column=0, sticky="ew", pady=(5, 7))
        for column in range(2):
            feedback.columnconfigure(column, weight=1, uniform="free_ip_fields")
        ttk.Label(
            feedback,
            text=".33, .34, .50-.60, 192.0.2.100-192.0.2.110; короткая запись - последний октет.",
            bootstyle="secondary",
            wraplength=370,
        ).grid(row=0, column=0, sticky="nw", padx=(0, 12))
        self.free_ip_check_label = ttk.Label(
            feedback, textvariable=self.free_ip_check_status, wraplength=370, bootstyle="secondary"
        )
        self.free_ip_check_label.grid(row=0, column=1, sticky="nw")
        ttk.Label(page, textvariable=self.free_ip_error, bootstyle="danger", wraplength=730).grid(
            row=3, column=0, sticky="ew"
        )
        self.arp_stats = Results(self, page, 4)
        self.arp_stats.grid(row=4, column=0, sticky="ew", pady=(0, 10))
        self.arp_empty = ttk.Label(
            page, text="Вставьте ARP-таблицу или список IPv4-адресов.", bootstyle="secondary"
        )
        self.arp_empty.grid(row=4, column=0, sticky="w", pady=(0, 10))
        lists = ttk.Frame(page)
        lists.grid(row=5, column=0, sticky="nsew")
        lists.rowconfigure(1, weight=1)
        for column in range(2):
            lists.columnconfigure(column, weight=1, uniform="free_ip_lists")
        headers = []
        for column, title in enumerate(("ARP-список", "Кандидаты по ARP")):
            header = ttk.Frame(lists)
            header.grid(
                row=0, column=column, sticky="ew", pady=(0, 6), padx=(0, 10) if column == 0 else 0
            )
            ttk.Label(header, text=title).pack(side="left")
            headers.append(header)
        self.free_ip_arp_editor = AclEditor(self, lists, height=6, changed=self._free_ip_changed)
        self.free_ip_arp_editor.grid(row=1, column=0, sticky="nsew", padx=(0, 10))
        self.free_ip_arp_input = self.free_ip_arp_editor.text
        self.free_ip_arp_input.paste_normalizer = normalize_arp_paste
        container, self.free_ip_output = self._text_widget(lists, height=6, readonly=True)
        self.free_ip_output.configure(wrap="none")
        self.free_ip_output_area = container
        container.horizontal_side = "left"
        container.grid(row=1, column=1, sticky="nsew")
        grid_split(
            lists,
            self.free_ip_arp_editor,
            container,
            axis="x",
            slots=(0, 1),
            areas=(self.free_ip_arp_editor, container),
        )
        self.free_ip_input_expand_button = expand_button(
            headers[0],
            lambda: open_text_field(self, self.free_ip_arp_input, "ARP-список", numbered=True),
            takefocus=False,
        )
        self.free_ip_output_expand_button = expand_button(
            headers[1],
            lambda: open_text_field(self, self.free_ip_output, "Кандидаты по ARP"),
            takefocus=False,
        )
        for button, widget in (
            (self.free_ip_input_expand_button, self.free_ip_arp_input),
            (self.free_ip_output_expand_button, self.free_ip_output),
        ):
            button.pack(side="right")
            widget.bind("<Control-Return>", lambda _e, b=button: b.invoke())
        actions = ttk.Frame(lists)
        actions.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.free_ip_paste_button = ttk.Button(
            actions,
            text="Вставить ARP",
            command=lambda: self._paste(self.free_ip_arp_input, replace=True),
        )
        self.free_ip_paste_button.pack(side="left")
        self.free_ip_clean_button = ttk.Button(
            actions, text="Очистить вывод", command=self.clean_free_ip_arp
        )
        self.free_ip_clean_button.pack(side="left", padx=(5, 0))
        self.free_ip_example_button = ttk.Button(
            actions, text="Пример", command=self.free_ip_example
        )
        self.free_ip_example_button.pack(side="left", padx=(5, 0))
        copies = ttk.Frame(lists)
        copies.grid(row=2, column=1, sticky="w", pady=(8, 0))
        self.free_ip_copy_page_button = ttk.Button(
            copies, text="Копировать IP", command=self.copy_free_ip_page
        )
        self.free_ip_copy_page_button.pack(side="left")
        self.free_ip_copy_all_button = ttk.Button(
            copies, text="Все IP", command=self.copy_all_free_ips
        )
        self.free_ip_copy_all_button.pack(side="left", padx=(5, 0))
        self.free_ip_copy_report_button = ttk.Button(
            copies, text="Отчёт", command=self.copy_free_ip_report
        )
        self.free_ip_copy_report_button.pack(side="left", padx=(5, 0))
        navigation = ttk.Frame(page)
        navigation.grid(row=6, column=0, sticky="ew", pady=(9, 0))
        self.free_ip_prev_button = ttk.Button(
            navigation, text="Назад", command=lambda: self._free_ip_move(-1)
        )
        self.free_ip_prev_button.pack(side="left")
        self.free_ip_next_button = ttk.Button(
            navigation, text="Далее", command=lambda: self._free_ip_move(1)
        )
        self.free_ip_next_button.pack(side="left", padx=5)
        self.free_ip_jump_entry = ttk.Entry(
            navigation, textvariable=self.free_ip_page_value, width=8
        )
        self.free_ip_jump_entry.pack(side="left")
        self._bind_selection(self.free_ip_jump_entry)
        self.free_ip_jump_button = ttk.Button(
            navigation, text="Перейти", command=self._free_ip_jump
        )
        self.free_ip_jump_button.pack(side="left", padx=5)
        ttk.Label(navigation, textvariable=self.free_ip_page_label).pack(side="left", padx=(5, 0))
        ttk.Label(
            page,
            text="Отсутствие в ARP не подтверждает свободный IP. Перед назначением сверить IPAM/DHCP и проверить конфликт.",
            wraplength=730,
            bootstyle="secondary",
        ).grid(row=7, column=0, sticky="ew", pady=(9, 0))
        self.free_ip_network.trace_add("write", self._free_ip_changed)
        self.free_ip_mask.trace_add("write", self._free_ip_mask_changed)
        self.free_ip_exclusions.trace_add("write", self._free_ip_changed)
        self.free_ip_check_value.trace_add("write", self._free_ip_check_update)
        self.free_ip_check_status.trace_add("write", self._arp_brief)

    def _arp_brief(self, *_args):
        model = self.free_ip_calculation
        if model is None:
            self._set_brief(6)
            return
        lines = [
            f"{model.network} · кандидатов по ARP: {model.total}",
            f"В ARP внутри подсети: {model.arp_in_subnet} · исключения: {model.excluded_hosts}",
        ]
        if self.free_ip_check_value.get().strip():
            lines.append(self.free_ip_check_status.get())
        lines.append("Сверить IPAM/DHCP и проверить конфликт перед назначением.")
        self._set_brief(6, "\n".join(lines))

    def _cancel_free_ip_job(self):
        if self._free_ip_job is not None:
            self.root.after_cancel(self._free_ip_job)
            self._free_ip_job = None

    def _clear_free_ip_result(self):
        self.free_ip_calculation = None
        self._free_ip_check_update()
        self.free_ip_page_number = 0
        self.free_ip_summary.set("")
        self.arp_stats.clear()
        self.arp_empty.grid_remove()
        self._set_brief(6)
        self.free_ip_page_label.set("")
        self.free_ip_page_value.set("1")
        self._set_text(self.free_ip_output, "")
        for button in (
            self.free_ip_copy_page_button,
            self.free_ip_copy_all_button,
            self.free_ip_copy_report_button,
            self.free_ip_prev_button,
            self.free_ip_next_button,
            self.free_ip_jump_button,
            self.free_ip_jump_entry,
        ):
            button.state(["disabled"])

    def _free_ip_changed(self, *_args):
        if self._syncing_free_ip:
            return
        self._cancel_free_ip_job()
        self._clear_free_ip_result()
        self.free_ip_error.set("")
        self.free_ip_arp_editor.show_error()
        self._free_ip_job = self.root.after(180, self._free_ip_update)

    def _free_ip_mask_changed(self, *_args):
        if self._syncing_free_ip:
            return
        if "/" in self.free_ip_network.get():
            self._syncing_free_ip = True
            self.free_ip_network.set(self.free_ip_network.get().split("/", 1)[0])
            self._syncing_free_ip = False
        self._free_ip_changed()

    def _free_ip_update(self):
        self._cancel_free_ip_job()
        self._clear_free_ip_result()
        self.free_ip_arp_editor.show_error()
        raw = self.free_ip_arp_input.get("1.0", "end-1c")
        if not raw.strip():
            self.free_ip_error.set("")
            self.free_ip_summary.set("Вставьте ARP-таблицу или список IPv4-адресов.")
            self.arp_empty.grid()
            return
        try:
            result = calculate_free_ips(
                self.free_ip_network.get(),
                raw,
                self.free_ip_exclusions.get(),
                self.free_ip_mask.get(),
            )
        except InvalidNetworkInput as error:
            self.free_ip_error.set(str(error))
            if isinstance(error, ArpSyntaxError):
                self.free_ip_arp_editor.show_error(error.line)
            return
        if "/" in self.free_ip_network.get():
            self._syncing_free_ip = True
            self.free_ip_mask.set(f"/{result.network.prefixlen}")
            self._syncing_free_ip = False
        self.free_ip_error.set("")
        self.free_ip_calculation = result
        self.arp_stats.render(
            [
                ("Кандидаты по ARP", f"{result.total:,}".replace(",", " "), "accent"),
                ("В ARP внутри сети", str(result.arp_in_subnet), "normal"),
                ("Исключения", f"{result.excluded_hosts:,}".replace(",", " "), "normal"),
                ("Вне подсети", str(len(result.arp.addresses) - result.arp_in_subnet), "normal"),
            ]
        )
        self.free_ip_summary.set(
            f"{result.network} · ARP в подсети: {result.arp_in_subnet}; вне: {len(result.arp.addresses) - result.arp_in_subnet}. "
            f"Исключения: {result.excluded_hosts}; кандидатов: {result.total}."
        )
        self._render_free_ip_page()
        self._free_ip_check_update()

    def _free_ip_check_update(self, *_args):
        self.free_ip_address_check = None
        self.free_ip_check_label.configure(bootstyle="secondary")
        value = self.free_ip_check_value.get()
        if not value.strip():
            self.free_ip_check_status.set("Введите IPv4 для проверки по ARP.")
            return
        if self.free_ip_calculation is None:
            self.free_ip_check_status.set(
                "Для проверки адреса нужны корректные подсеть, ARP и исключения."
            )
            return
        try:
            check = check_address(self.free_ip_calculation, value)
        except InvalidNetworkInput as error:
            self.free_ip_check_status.set(f"Проверка IPv4: {error}")
            self.free_ip_check_label.configure(bootstyle="danger")
            return
        self.free_ip_address_check = check
        self.free_ip_check_status.set(check.summary())
        self.free_ip_check_label.configure(bootstyle="success" if check.candidate else "warning")

    def _render_free_ip_page(self):
        result = self.free_ip_calculation
        if result is None:
            return
        page = free_ip_page(result, self.free_ip_page_number)
        self._set_text(self.free_ip_output, "\n".join(page.addresses))
        self.free_ip_page_label.set(
            f"Страница {page.page + 1} / {page.pages} · IP: {len(page.addresses)}"
        )
        self.free_ip_page_value.set(str(page.page + 1))
        self.free_ip_prev_button.state(["disabled"] if page.page == 0 else ["!disabled"])
        self.free_ip_next_button.state(
            ["disabled"] if page.page + 1 == page.pages else ["!disabled"]
        )
        self.free_ip_jump_entry.state(["!disabled"])
        self.free_ip_jump_button.state(["!disabled"])
        self.free_ip_copy_page_button.state(["!disabled"] if page.addresses else ["disabled"])
        self.free_ip_copy_all_button.state(
            ["!disabled"] if 0 < result.total <= COPY_ALL_LIMIT else ["disabled"]
        )
        self.free_ip_copy_report_button.state(["!disabled"])

    def _free_ip_move(self, delta):
        if self.free_ip_calculation is None:
            return
        page = free_ip_page(self.free_ip_calculation, self.free_ip_page_number)
        target = page.page + delta
        if 0 <= target < page.pages:
            self.free_ip_page_number = target
            self.free_ip_error.set("")
            self._render_free_ip_page()

    def _free_ip_jump(self):
        if self.free_ip_calculation is None:
            return
        try:
            text = self.free_ip_page_value.get().strip()
            if not re.fullmatch(r"[0-9]{1,10}", text):
                raise InvalidNetworkInput("Введите номер страницы.")
            target = int(text) - 1
            free_ip_page(self.free_ip_calculation, target)
        except InvalidNetworkInput as error:
            self.free_ip_error.set(str(error))
            return
        self.free_ip_page_number = target
        self.free_ip_error.set("")
        self._render_free_ip_page()

    def clean_free_ip_arp(self):
        value = normalize_arp_paste(self.free_ip_arp_input.get("1.0", "end-1c"))
        self.free_ip_arp_editor.set_text(value)
        self._free_ip_changed()

    def free_ip_example(self):
        self.free_ip_network.set("192.0.2.0/24")
        self.free_ip_exclusions.set(DEFAULT_EXCLUSIONS)
        self.free_ip_check_value.set("192.0.2.3")
        self.free_ip_arp_editor.set_text(
            "Internet 192.0.2.1 0 0011.2233.4401 ARPA Vlan10\n"
            "Internet 192.0.2.2 2 0011.2233.4402 ARPA Vlan10\n"
            "Internet 198.51.100.10 0 0011.2233.4410 ARPA Vlan20"
        )
        self._free_ip_changed()

    def copy_free_ip_page(self):
        if self.free_ip_copy_page_button.instate(["!disabled"]):
            self._copy(self.free_ip_output.get("1.0", "end-1c"))

    def copy_all_free_ips(self):
        if self.free_ip_copy_all_button.instate(["!disabled"]):
            self._copy("\n".join(all_candidate_addresses(self.free_ip_calculation)))

    def copy_free_ip_report(self):
        if self.free_ip_calculation is not None:
            report = self.free_ip_calculation.report(self.free_ip_page_number)
            if self.free_ip_check_value.get().strip():
                report = (
                    (
                        self.free_ip_address_check.text()
                        if self.free_ip_address_check is not None
                        else self.free_ip_check_status.get()
                    )
                    + "\n\n"
                    + report
                )
            self._copy(report)

    def _build_passwords(self, page):
        self.password_length = tk.StringVar(self.root, value="20")
        self.password_groups = {
            name: tk.BooleanVar(self.root, value=True)
            for name in ("lowercase", "uppercase", "digits", "symbols")
        }
        self.password_ambiguous = tk.BooleanVar(self.root, value=True)
        self.password_symbols = tk.StringVar(self.root, value=DEFAULT_SYMBOLS)
        self.password_result = tk.StringVar(self.root)
        self.password_error = tk.StringVar(self.root)
        self.password_info = tk.StringVar(self.root)
        self.password_show = tk.BooleanVar(self.root, value=False)
        self.password_auto_clear = tk.BooleanVar(self.root, value=True)
        inputs = ttk.Frame(page)
        inputs.grid(row=0, column=0, sticky="ew")
        inputs.columnconfigure(0, weight=1)
        inputs.columnconfigure(1, weight=3)
        self.password_length_entry = self._field(inputs, "Длина · 8-128", self.password_length)
        self.password_symbols_entry = self._field(
            inputs, "Допустимые спецсимволы", self.password_symbols, 1
        )
        self.password_symbols_reset_button = ttk.Button(
            self.password_symbols_entry.master,
            text="Сбросить",
            command=self.reset_password_symbols,
            bootstyle="secondary",
        )
        self.password_symbols_reset_button.grid(row=1, column=2, padx=(6, 0))
        choices = ttk.Frame(page)
        choices.grid(row=1, column=0, sticky="w", pady=(16, 10))
        self.password_group_buttons = {}
        for col, (name, label) in enumerate(
            (
                ("lowercase", "a-z"),
                ("uppercase", "A-Z"),
                ("digits", "0-9"),
                ("symbols", "Спецсимволы"),
            )
        ):
            button = ttk.Checkbutton(
                choices, text=label, variable=self.password_groups[name], takefocus=True
            )
            button.grid(row=0, column=col, padx=(0, 24))
            self.password_group_buttons[name] = button
        self.password_ambiguous_button = ttk.Checkbutton(
            page, text="Без похожих символов: 0 O 1 I l |", variable=self.password_ambiguous
        )
        self.password_ambiguous_button.grid(row=2, column=0, sticky="w", pady=(2, 10))
        ttk.Label(page, textvariable=self.password_error, bootstyle="danger", wraplength=730).grid(
            row=3, column=0, sticky="ew", pady=(0, 8)
        )
        self.password_generate_button = ttk.Button(
            page, text="Сгенерировать", command=self.generate_password, bootstyle="primary"
        )
        self.password_generate_button.grid(row=4, column=0, sticky="w", pady=(0, 16))
        output = ttk.Frame(page)
        output.grid(row=5, column=0, sticky="ew")
        output.columnconfigure(0, weight=1)
        self.password_result_entry = ttk.Entry(
            output,
            textvariable=self.password_result,
            state="readonly",
            show="*",
            font=self.fixed_font,
        )
        self.password_result_entry.grid(row=0, column=0, sticky="ew")
        self._bind_selection(self.password_result_entry)
        self.password_copy_button = ttk.Button(
            output, text="Копировать", command=self.copy_password, state="disabled"
        )
        self.password_copy_button.grid(row=0, column=1, padx=(10, 0))
        self.password_clear_button = ttk.Button(
            output, text="Очистить", command=self.clear_password
        )
        self.password_clear_button.grid(row=0, column=2, padx=(8, 0))
        self.password_show_button = ttk.Checkbutton(
            page, text="Показать", variable=self.password_show, command=self._password_visibility
        )
        self.password_show_button.grid(row=6, column=0, sticky="w", pady=(12, 8))
        ttk.Checkbutton(
            page,
            text="Очищать скопированный пароль из буфера через 30 с",
            variable=self.password_auto_clear,
        ).grid(row=7, column=0, sticky="w", pady=(0, 12))
        ttk.Label(
            page, textvariable=self.password_info, bootstyle="secondary", wraplength=730
        ).grid(row=8, column=0, sticky="ew")
        ttk.Label(
            page,
            text="Каждая выбранная группа попадёт в пароль. Генерация выполняется локально; пароли не сохраняются. Правила целевой системы могут ограничивать символы.",
            wraplength=730,
            bootstyle="secondary",
        ).grid(row=9, column=0, sticky="ew", pady=(16, 0))
        for variable in (
            self.password_length,
            self.password_symbols,
            self.password_ambiguous,
            *self.password_groups.values(),
        ):
            variable.trace_add("write", self._password_options_changed)
        self.password_auto_clear.trace_add("write", self._password_auto_clear_changed)
        self._password_options_changed()

    def _password_options(self):
        text = self.password_length.get().strip()
        if not re.fullmatch(r"[0-9]{1,3}", text):
            raise InvalidPasswordOptions("Длина: целое число от 8 до 128.")
        return PasswordOptions(
            length=int(text),
            exclude_ambiguous=self.password_ambiguous.get(),
            symbol_chars=self.password_symbols.get(),
            **{name: value.get() for name, value in self.password_groups.items()},
        )

    def _password_options_changed(self, *_args):
        self.password_result.set("")
        self.password_copy_button.state(["disabled"])
        self.password_show.set(False)
        self._password_visibility()
        self.password_symbols_entry.configure(
            state="normal" if self.password_groups["symbols"].get() else "disabled"
        )
        self.password_symbols_reset_button.state(
            ["disabled"] if self.password_symbols.get() == DEFAULT_SYMBOLS else ["!disabled"]
        )
        try:
            options = self._password_options()
            bits = entropy_bits(options)
        except InvalidPasswordOptions as error:
            self.password_error.set(str(error))
            self.password_info.set("")
            self.password_generate_button.state(["disabled"])
            return
        self.password_error.set("")
        self.password_generate_button.state(["!disabled"])
        hint = (
            " Для обычных учётных записей лучше использовать 16-20 и более символов."
            if options.length < 16
            else ""
        )
        if bits < 64:
            hint += " Небольшое пространство вариантов: увеличьте длину или набор символов."
        self.password_info.set(f"Энтропия равномерной генерации: ≈{bits:.1f} бит.{hint}")

    def reset_password_symbols(self):
        if self.password_symbols.get() != DEFAULT_SYMBOLS:
            self.password_symbols.set(DEFAULT_SYMBOLS)
            self.status.set("Стандартные спецсимволы восстановлены")

    def generate_password(self):
        self.password_result.set("")
        self.password_copy_button.state(["disabled"])
        self._password_visibility()
        try:
            value = generate_password(self._password_options())
        except InvalidPasswordOptions as error:
            self.password_error.set(str(error))
            return
        except OSError:
            self.password_error.set("Системный источник случайности недоступен. Пароль не создан.")
            return
        self.password_result.set(value)
        self.password_error.set("")
        self.password_copy_button.state(["!disabled"])
        self.status.set("Пароль создан")

    def _password_visibility(self):
        self.password_result_entry.configure(show="" if self.password_show.get() else "*")

    def copy_password(self):
        self._copy_password_value(self.password_result.get())

    def _copy_password_value(self, value):
        if not value:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self.root.update_idletasks()
        except tk.TclError:
            self.status.set("Clipboard unavailable. Try Copy again.")
            return
        self._cancel_clipboard_job()
        self._copied_password = value
        self._clipboard_retries = 0
        if self.password_auto_clear.get():
            self._clipboard_job = self.root.after(30000, self._clear_password_clipboard)
            self.status.set("Copied · автоочистка буфера через 30 с")
        else:
            self.status.set("Copied")

    def _password_auto_clear_changed(self, *_args):
        self._cancel_clipboard_job()
        if self.password_auto_clear.get() and self._copied_password:
            self._clipboard_job = self.root.after(30000, self._clear_password_clipboard)

    def _cancel_clipboard_job(self):
        if self._clipboard_job is not None:
            self.root.after_cancel(self._clipboard_job)
            self._clipboard_job = None

    def _clear_password_clipboard(self, *, retry=True):
        self._cancel_clipboard_job()
        if self._copied_password is None:
            return
        try:
            cleared = clear_if_matches(self.root, self._copied_password)
        except ClipboardUnavailable:
            if retry and self._clipboard_retries < 3:
                self._clipboard_retries += 1
                self._clipboard_job = self.root.after(1000, self._clear_password_clipboard)
                return
            self.status.set("Очистить буфер не удалось; проверьте его вручную.")
        else:
            if cleared:
                self.status.set("Пароль удалён из буфера")
        self._copied_password = None
        self._clipboard_retries = 0

    def clear_password(self):
        self.password_result.set("")
        self.password_copy_button.state(["disabled"])
        self.password_show.set(False)
        self._password_visibility()
        self._clear_password_clipboard()
        self.status.set("Пароль очищен")

    def close(self):
        self._cancel_cme_job()
        self._cancel_free_ip_job()
        if self._acl_job is not None:
            self.root.after_cancel(self._acl_job)
            self._acl_job = None
        self._clear_password_clipboard(retry=False)
        self.password_result.set("")
        self.root.destroy()

    def _destroyed(self, event):
        if event.widget == self.root:
            self.cme_session_password = None
            self._cancel_cme_job()
            self._cancel_free_ip_job()
            if self._acl_job is not None:
                self.root.after_cancel(self._acl_job)
                self._acl_job = None
            self._clear_password_clipboard(retry=False)
            self.password_result.set("")

    def _set_brief(self, index, value=""):
        self.briefs[index] = value
        if index == self.workspace.index:
            self.workspace.brief.state(["!disabled" if value else "disabled"])

    def copy_brief(self, _event=None):
        self._copy(self.briefs.get(self.notebook.index("current"), ""))
        return "break"

    def _tool_changed(self, _event=None):
        self.workspace.refresh()
        self.status.set("Ready")
        if hasattr(self, "password_show"):
            self.password_show.set(False)
            self._password_visibility()
        if self.help_window is not None and self.help_window.winfo_exists():
            self._update_help()

    def show_help(self, _event=None):
        if self.help_window is not None and self.help_window.winfo_exists():
            self._update_help()
            self.help_window.lift()
            self.help_text.focus_set()
            return "break"
        window = tk.Toplevel(self.root)
        self.help_window = window
        window.transient(self.root)
        window.geometry("700x570")
        window.minsize(540, 400)
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        self.help_title = tk.StringVar(window)
        ttk.Label(frame, textvariable=self.help_title, font=("TkDefaultFont", 14, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 12)
        )
        container, self.help_text = self._text_widget(frame, height=20, readonly=True)
        self.help_text.configure(font="TkDefaultFont")
        container.grid(row=1, column=0, sticky="nsew")
        self.help_close_button = ttk.Button(frame, text="Закрыть", command=window.destroy)
        self.help_close_button.grid(row=2, column=0, sticky="e", pady=(12, 0))
        window.bind("<Escape>", lambda _event: window.destroy())
        self._update_help()
        self._apply_theme()
        window.after_idle(self.help_text.focus_set)
        return "break"

    def _update_help(self):
        index = self.notebook.index(self.notebook.select())
        topic = TOOL_HELP[index]
        self.help_window.title(f"Помощь - {topic.name}")
        self.help_title.set(topic.name)
        self.help_text.report = True
        self._set_text(self.help_text, topic.text())

    def _theme_selected(self, _event=None):
        index = self.theme_selector.current()
        if index >= 0:
            self.set_theme(tuple(THEMES)[index])

    def set_theme(self, theme):
        if theme not in THEMES:
            raise ValueError("Unknown theme")
        self.theme.set(theme)
        self.theme_label.set(THEMES[theme])
        self._apply_theme()
        try:
            self.settings.save(theme)
        except OSError:
            self.status.set("Тема изменена; сохранить настройку не удалось.")
        else:
            self.status.set("Ready")

    def toggle_theme(self, _event=None):
        self.set_theme(THEME_TOGGLE[self.theme.get()])
        return "break"

    def _apply_theme(self):
        self.style.theme_use(
            "bootstrap-dark" if self.theme.get() in DARK_THEMES else "bootstrap-light"
        )
        colors = self.style.colors
        self.colors = palette(self.theme.get())
        self.workspace.theme()
        self._draw_bits()
        for surface in self.surfaces:
            surface.theme()
        self.root.configure(background=self.colors["bg"])
        for canvas in self._canvases:
            canvas.configure(background=self.colors["bg"])
        for area in self._resize_areas:
            area.apply_theme()
        for text in self._plain_text_widgets:
            if text.winfo_exists():
                report_theme(text, self.colors, self.fixed_font)
                text.configure(
                    background=colors.inputbg
                    if getattr(text, "cme_result", False)
                    else self.colors["field"],
                    foreground=self.colors["ink"],
                    insertbackground=self.colors["ink"],
                    spacing1=1,
                    spacing3=1,
                    selectbackground=colors.selectbg,
                    selectforeground=colors.selectfg,
                    relief="flat",
                    padx=10,
                    pady=8,
                )

    def _reset_mac(self):
        for name, var in self.mac_values.items():
            var.set("")
            self.mac_copies[name].state(["disabled"])

    def _convert(self, *_trace_args):
        value = self.input_value.get()
        self._reset_mac()
        self.mac_hint.set("12 шестнадцатеричных цифр. Например, 0011.2233.aabb")
        self.mac_tip.configure(bootstyle="secondary")
        if not value.strip():
            self.result.set("")
            self.copy_button.state(["disabled"])
            self.status.set("Ready")
            return
        try:
            result = format_mac(value, self.output_format.get(), self.uppercase.get())
        except InvalidMacAddress as error:
            raw = value.strip().translate(str.maketrans("", "", ".:- "))
            self.mac_hint.set(
                f"Введено символов: {len(raw)} из 12."
                if re.fullmatch("[0-9a-fA-F]*", raw)
                else "Допустимы 0–9, A–F и разделители «.», «:», «-» или пробел."
            )
            self.mac_tip.configure(bootstyle="danger")
            self.result.set("")
            self.copy_button.state(["disabled"])
            self.status.set(str(error))
            return
        for name, var in self.mac_values.items():
            var.set(format_mac(value, name, self.uppercase.get()))
            self.mac_copies[name].state(["!disabled"])
        self.mac_tip.configure(bootstyle="success")
        self.mac_hint.set("MAC-48  ·  Формат корректен")
        self.result.set(result)
        self.copy_button.state(["!disabled"])
        self.status.set("Ready")

    def _ipv4_mask_menu(self):
        value = self.ipv4_mask.get().strip()
        if value not in IPV4_MASK_CHOICES:
            try:
                prefix = prefix_from_mask(value)
            except InvalidNetworkInput:
                return
            self.ipv4_mask.set(IPV4_MASK_CHOICES[prefix])

    def _ipv4_mask_changed(self, *_args):
        if self._syncing_ipv4:
            return
        if "/" in self.ipv4_address.get():
            self._syncing_ipv4 = True
            self.ipv4_address.set(self.ipv4_address.get().split("/", 1)[0])
            self._syncing_ipv4 = False
        self._ipv4_update()

    def _draw_bits(self, _event=None):
        bar, p = self.bits, self.colors
        bar.configure(bg=p["bg"])
        bar.delete("all")
        if not self.ipv4_calculation:
            return
        prefix = self.ipv4_calculation.network.prefixlen
        w = bar.winfo_width()
        for i in range(32):
            left = round(w * i / 32)
            right = round(w * (i + 1) / 32) - (6 if i % 8 == 7 and i != 31 else 2)
            bar.create_rectangle(
                left, 1, right, 10, fill=p["accent"] if i < prefix else p["border"], outline=""
            )
        bar.create_text(
            0, 16, anchor="nw", font=ui(9), fill=p["accent"], text=f"Биты сети  ·  {prefix}"
        )
        bar.create_text(
            w - 2,
            16,
            anchor="ne",
            font=ui(9),
            fill=p["muted"],
            text=f"Биты хоста  ·  {32 - prefix}",
        )

    def _ipv4_update(self, *_args):
        if self._syncing_ipv4:
            return
        try:
            mask = self.ipv4_mask.get().strip()
            if mask in IPV4_MASK_CHOICES:
                mask = f"/{IPV4_MASK_CHOICES.index(mask)}"
            result = calculate_ipv4(
                self.ipv4_address.get(),
                mask,
                require_network=self.ipv4_strict.get(),
            )
        except InvalidNetworkInput as error:
            self.ipv4_calculation = None
            self.ip_stats.clear()
            self._set_brief(1)
            self._draw_bits()
            self.ipv4_addresses_table.clear()
            self.ipv4_mask_table.clear()
            self.ipv4_range_table.clear()
            self.ipv4_binary.set("")
            for button in (self.ipv4_copy_button, self.ipv4_binary_copy, self.hosts_button):
                button.state(["disabled"])
            text = self.ipv4_address.get().strip()
            incomplete = (
                not text
                or not self.ipv4_mask.get().strip().strip("/")
                or text.endswith("/")
                or re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{0,3}){0,2}\.?", text)
            )
            self.ipv4_error.set("" if incomplete else str(error))
            self.ipv4_note.set("Введите полный IPv4-адрес и маску." if incomplete else "")
            return
        if "/" in self.ipv4_address.get():
            self._syncing_ipv4 = True
            self.ipv4_mask.set(IPV4_MASK_CHOICES[result.network.prefixlen])
            self._syncing_ipv4 = False
        self.ipv4_calculation = result
        self._draw_bits()
        count = (
            "Весь IPv4" if result.host_count is None else f"{result.host_count:,}".replace(",", " ")
        )
        self.ip_stats.render(
            [
                ("Подсеть", str(result.network), "accent"),
                (
                    "Всего адресов" if result.host_count is None else "Хостовых позиций",
                    "4 294 967 296" if result.host_count is None else count,
                    "normal",
                ),
                (
                    "Broadcast",
                    result.rows()["Broadcast подсети"]
                    if result.host_count is not None
                    else "Ограниченный",
                    "normal",
                ),
            ]
        )
        brief = [f"{result.network} · маска {result.network.netmask}"]
        if result.host_count is None:
            brief.append(result.note)
        else:
            brief.extend(
                [
                    f"Хосты ({count}) — {result.first_host} – {result.last_host}",
                    f"Broadcast — {result.rows()['Broadcast подсети']}",
                ]
            )
        self._set_brief(1, "\n".join(brief))
        self.ipv4_addresses_table.update(result.rows())
        self.ipv4_mask_table.update(result.rows())
        self.ipv4_range_table.update(result.rows())
        self.ipv4_binary.set(result.binary_mask)
        self.ipv4_note.set(result.note)
        self.ipv4_error.set("")
        for button in (self.ipv4_copy_button, self.ipv4_binary_copy, self.hosts_button):
            button.state(["!disabled"])
        self.hosts_button.configure(
            text="Адреса блока (/0)" if result.network.prefixlen == 0 else "Список хостов"
        )

    def _normalize_ipv4(self, _event=None):
        if self.ipv4_calculation is not None and "/" in self.ipv4_address.get():
            self.ipv4_address.set(str(self.ipv4_calculation.address))

    def _mss_update(self, *_args):
        profile = PROFILES.get(self.mtu_profile.get(), "")
        packet_mode = self.mtu_packet_mode.get()
        tls = self.mtu_tls.get() if packet_mode and self.mtu_tls.get() != "Выключен" else ""
        if packet_mode:
            self.mtu_packet_box.grid()
        else:
            self.mtu_packet_box.grid_remove()
        if self.ip_version.get() == "IPv4":
            self.mtu_df_button.grid()
            self.mtu_ipv6_note.grid_remove()
        else:
            self.mtu_df_button.grid_remove()
            self.mtu_ipv6_note.grid()
        self.mtu_base_entry.state(["!disabled" if tls else "disabled"])
        self.mtu_packet_status.set("")
        for key, frame in self.mtu_advanced.items():
            if key == profile:
                frame.grid()
            else:
                frame.grid_remove()
        try:

            def integer(variable):
                text = variable.get().strip()
                if not re.fullmatch(r"[0-9]{1,5}", text):
                    raise InvalidNetworkInput("Размеры и overhead: целые неотрицательные числа.")
                return int(text)

            if packet_mode and self.mtu_probe.get().strip().lstrip("0") == "":
                raise InvalidNetworkInput("Укажите размер IP-пакета с заголовком.")
            result = calculate_mtu(
                MtuOptions(
                    size=integer(self.mtu_value),
                    basis=BASES[self.mtu_basis.get()],
                    profile=profile,
                    inner_ip={"IPv4": 4, "IPv6": 6}[self.ip_version.get()],
                    outer_ip={"IPv4": 4, "IPv6": 6}[self.outer_ip_version.get()],
                    extra=integer(self.overhead_value),
                    vlan_tags=integer(self.mtu_vlan_tags),
                    pppoe=self.mtu_pppoe.get(),
                    inner_tags=integer(self.mtu_inner_tags),
                    gre_checksum=self.mtu_gre_checksum.get(),
                    gre_key=self.mtu_gre_key.get(),
                    gre_sequence=self.mtu_gre_sequence.get(),
                    esp_mode=self.mtu_esp_mode.get(),
                    esp_cipher=self.mtu_esp_cipher.get(),
                    nat_t=self.mtu_nat_t.get(),
                    openvpn_v2=self.mtu_openvpn_format.get() == "DATA_V2",
                    openvpn_tap=self.mtu_openvpn_mode.get() == "TAP",
                    l2tp_length=self.mtu_l2tp_length.get(),
                    l2tp_sequence=self.mtu_l2tp_sequence.get(),
                    ppp_header=integer(self.mtu_ppp_header),
                    mpls_labels=integer(self.mtu_mpls),
                    geneve_options=integer(self.mtu_geneve) if profile == "geneve" else 0,
                    probe=integer(self.mtu_probe) if packet_mode else 0,
                    df=self.mtu_df.get(),
                    tls_group=tls,
                    hello_base=integer(self.mtu_hello) if tls else 300,
                    ip_options=integer(self.mtu_ip_options) if packet_mode else 0,
                    tcp_options=integer(self.mtu_tcp_options) if packet_mode else 0,
                )
            )
        except (InvalidNetworkInput, KeyError) as error:
            self.mtu_calculation = None
            self.mtu_stats.clear()
            self._set_brief(2)
            self.mss_table.clear()
            self._set_text(self.mtu_breakdown, "")
            self.mss_error.set(
                str(error)
                if isinstance(error, InvalidNetworkInput)
                else "Выберите параметры из списка."
            )
            return
        status = result.packet_outcome()
        if estimate := result.tls_estimate():
            status += f"\nClientHello ≈ {estimate.client_hello} Б · минимум сегментов TCP: {estimate.segments} · данные TLS до {estimate.application} Б в одном сегменте."
        self.mtu_packet_label.configure(
            bootstyle="warning" if result.options.probe > result.inner_mtu else "secondary"
        )
        self.mtu_packet_status.set(status)
        self.mtu_calculation = result
        warnings = [
            line for line in result.explanation().splitlines() if line.startswith("ВНИМАНИЕ")
        ]
        self.mtu_stats.render(
            [
                ("Эффективный MTU", f"{result.inner_mtu} Б", "warn" if warnings else "accent"),
                ("TCP MSS", f"{result.mss} Б", "accent"),
                ("Инкапсуляция", f"{result.packet - result.inner_mtu} Б", "normal"),
            ]
        )
        self._set_brief(
            2,
            "\n".join(
                [
                    f"{self.mtu_profile.get()} · {self.ip_version.get()} · расчёт без измерения Path MTU",
                    f"Внешний MTU {result.outer_mtu} Б · внутренний MTU {result.inner_mtu} Б · TCP MSS {result.mss} Б",
                    *([status] if status else []),
                    *warnings,
                ]
            ),
        )
        self.mss_table.update(result.rows())
        self._set_text(self.mtu_breakdown, result.explanation())
        self.mss_error.set("")

    def _routes_modified(self, _event):
        if self.routes_input.edit_modified():
            self.routes_input.edit_modified(False)
            self._routes_update()

    @staticmethod
    def _set_text(widget, value):
        widget.configure(state="normal")
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        if getattr(widget, "report", False):
            mark_report(widget, value)
        widget.configure(state="disabled")

    def _routes_update(self, *_args):
        try:
            result = lookup_routes(self.route_address.get(), self.routes_input.get("1.0", "end-1c"))
        except InvalidNetworkInput as error:
            self.route_stats.clear()
            self._set_brief(3)
            self.routes_error.set(str(error))
            self._set_text(self.routes_output, "")
            self.routes_copy_button.state(["disabled"])
            return
        self.routes_error.set("")
        best = result.best
        self.route_stats.render(
            [
                (
                    "Самый длинный префикс",
                    str(best[0].network) if best else "Нет совпадений",
                    "accent" if best else "warn",
                ),
                (
                    "Равные кандидаты" if len(best) > 1 else "Кандидаты LPM",
                    str(len(best)),
                    "warn" if len(best) > 1 else "normal",
                ),
                ("Всего совпадений", str(len(result.matches)), "normal"),
            ]
        )
        brief = [f"{result.address} · LPM по введённым маршрутам"]
        brief.extend(f"{item.network}  {item.label}".rstrip() for item in best[:5])
        if not best:
            brief.append("Совпадений нет.")
        if len(best) > 5:
            brief.append(f"Ещё {len(best) - 5} равных кандидатов в полном отчёте.")
        self._set_brief(3, "\n".join(brief))
        self._set_text(self.routes_output, result.copy_text())
        self.routes_output.yview_moveto(0)
        self.routes_copy_button.state(["!disabled"])

    def _acl_update(self, *_args):
        try:
            result = check_wildcard(
                self.acl_base.get(), self.acl_wildcard.get(), self.acl_address.get()
            )
        except InvalidNetworkInput as error:
            self.acl_table.clear()
            self.acl_error.set(str(error))
            return
        self.acl_error.set("")
        self.acl_table.update(result.rows())

    def _copy(self, value):
        if not value:
            return False
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self.root.update_idletasks()
        except tk.TclError:
            self.status.set("Clipboard unavailable. Try Copy again.")
            return False
        self.status.set("Copied")
        return True

    def copy_result(self):
        self._copy(self.result.get())

    def copy_ipv4(self):
        if self.ipv4_calculation is not None:
            self._copy(self.ipv4_calculation.copy_text())

    def copy_routes(self):
        if self.routes_copy_button.instate(["!disabled"]):
            self._copy(self.routes_output.get("1.0", "end-1c"))

    def copy_current_tool(self, _event=None):
        index = self.notebook.index(self.notebook.select())
        if index == 0:
            self.copy_result()
        elif index == 1:
            self.copy_ipv4()
        elif index == 3:
            self.copy_routes()
        elif index == 5:
            self.copy_password()
        elif index == 6:
            self.copy_free_ip_report()
        elif index == 7:
            self.copy_cme_report()
        elif index == 4:
            self.copy_acl()
        elif self.mtu_calculation is not None:
            self._copy(self.mtu_calculation.copy_text())
        return "break"

    def show_hosts(self):
        if self.ipv4_calculation is None:
            return
        if self.host_window is not None and self.host_window.winfo_exists():
            self.host_window.destroy()
        self.host_calculation = self.ipv4_calculation
        self.host_page_number = 0
        window = tk.Toplevel(self.root)
        self.host_window = window
        window.title(f"Адреса: {self.host_calculation.network}")
        window.transient(self.root)
        window.geometry("490x540")
        window.minsize(440, 400)
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        label = "Адреса блока" if self.host_calculation.network.prefixlen == 0 else "Адреса хостов"
        ttk.Label(frame, text=f"{label}: {self.host_calculation.network}").grid(
            row=0, column=0, sticky="w"
        )
        self.host_page_label = tk.StringVar(window)
        ttk.Label(frame, textvariable=self.host_page_label).grid(
            row=1, column=0, sticky="w", pady=(7, 10)
        )
        container, self.host_text = self._text_widget(frame, height=15, readonly=True)
        container.grid(row=2, column=0, sticky="nsew")
        navigation = ttk.Frame(frame)
        navigation.grid(row=3, column=0, sticky="ew", pady=(12, 8))
        self.host_prev_button = ttk.Button(
            navigation, text="Назад", command=lambda: self._host_move(-1)
        )
        self.host_prev_button.pack(side="left")
        self.host_next_button = ttk.Button(
            navigation, text="Далее", command=lambda: self._host_move(1)
        )
        self.host_next_button.pack(side="left", padx=8)
        self.host_page_entry_value = tk.StringVar(window, value="1")
        ttk.Entry(navigation, textvariable=self.host_page_entry_value, width=10).pack(side="left")
        ttk.Button(navigation, text="Перейти", command=self._host_jump).pack(side="left", padx=8)
        ttk.Button(frame, text="Копировать страницу", command=self.copy_host_page).grid(
            row=4, column=0, sticky="w"
        )
        self._render_host_page()
        self._apply_theme()
        window.after_idle(self.host_text.focus_set)

    def _render_host_page(self):
        result = host_page(self.host_calculation, self.host_page_number)
        self.host_page_label.set(
            f"Страница {result.page + 1} / {result.pages} · адресов {result.total}"
        )
        self.host_page_entry_value.set(str(result.page + 1))
        self._set_text(self.host_text, "\n".join(result.addresses))
        self.host_prev_button.state(["disabled" if result.page == 0 else "!disabled"])
        self.host_next_button.state(
            ["disabled" if result.page + 1 == result.pages else "!disabled"]
        )

    def _host_move(self, delta):
        result = host_page(self.host_calculation, self.host_page_number)
        target = result.page + delta
        if 0 <= target < result.pages:
            self.host_page_number = target
            self._render_host_page()

    def _host_jump(self):
        try:
            text = self.host_page_entry_value.get().strip()
            if not re.fullmatch(r"[0-9]{1,10}", text):
                raise InvalidNetworkInput("Введите номер страницы.")
            target = int(text) - 1
            host_page(self.host_calculation, target)
        except InvalidNetworkInput as error:
            self.host_page_label.set(str(error))
            return
        self.host_page_number = target
        self._render_host_page()

    def copy_host_page(self):
        self._copy(self.host_text.get("1.0", "end-1c"))

    @staticmethod
    def _select_all(event):
        if isinstance(event.widget, tk.Text):
            event.widget.tag_add(tk.SEL, "1.0", "end-1c")
        else:
            event.widget.selection_range(0, tk.END)
            event.widget.icursor(tk.END)
        return "break"

    def focus_input(self, _event=None):
        index = self.notebook.index(self.notebook.select())
        self._canvases[index].yview_moveto(0)
        self._canvases[index].xview_moveto(0)
        entry = (
            self.input_entry,
            self.ipv4_entry,
            self.mtu_entry,
            self.route_entry,
            self.acl_entry,
            self.password_length_entry,
            self.free_ip_network_entry,
            self.cme_first_entry if self.cme_mode.get() == "free" else self.cme_query_entry,
        )[index]
        entry.focus_set()
        entry.selection_range(0, tk.END)
        return "break"

    def select_tool(self, index):
        self.notebook.select(index)
        self.root.after_idle(self.focus_input)
        return "break"

    def _scroll_tool(self, event):
        if isinstance(event.widget, (tk.Text, ttk.Treeview)):
            return None
        canvas = self._canvases[self.notebook.index(self.notebook.select())]
        canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _show_focused_field(self, event):
        if not isinstance(event.widget, tk.Misc):
            return
        index = self.notebook.index(self.notebook.select())
        page, canvas = self.pages[index], self._canvases[index]
        if not str(event.widget).startswith(str(page) + "."):
            return
        width = max(page.winfo_width(), 1)
        left = event.widget.winfo_rootx() - page.winfo_rootx()
        edge = left + event.widget.winfo_width()
        visible_left = canvas.xview()[0] * width
        if left < visible_left:
            canvas.xview_moveto(max(0, left - 8) / width)
        elif edge > visible_left + canvas.winfo_width():
            canvas.xview_moveto((edge + 8 - canvas.winfo_width()) / width)
        height = max(page.winfo_height(), 1)
        top = event.widget.winfo_rooty() - page.winfo_rooty()
        bottom = top + event.widget.winfo_height()
        visible_top = canvas.yview()[0] * height
        visible_bottom = visible_top + canvas.winfo_height()
        if top < visible_top:
            canvas.yview_moveto(max(0, top - 8) / height)
        elif bottom > visible_bottom:
            canvas.yview_moveto((bottom + 8 - canvas.winfo_height()) / height)

    def _report_callback_error(
        self,
        _exception: type[BaseException],
        _value: BaseException,
        _traceback: TracebackType | None,
    ) -> None:
        self.result.set("")
        self._reset_mac()
        self.mac_hint.set("")
        for idx in self.briefs:
            self._set_brief(idx)
        for stats in (
            self.ip_stats,
            self.mtu_stats,
            self.route_stats,
            self.acl_stats,
            self.arp_stats,
        ):
            stats.clear()
        self.copy_button.state(["disabled"])
        self.clear_password()
        self._cancel_free_ip_job()
        self._clear_free_ip_result()
        self._cancel_cme_job()
        self.cme_config = None
        self._cme_clear_result()
        self.cme_error.set(
            "Внутренняя ошибка приложения. Результат очищен; конфиг сохранён. Повторите операцию или сообщите об ошибке."
        )
        self._cme_update_notes()
        self.ipv4_calculation = None
        self._draw_bits()
        self.ipv4_binary.set("")
        for table in (
            self.ipv4_addresses_table,
            self.ipv4_mask_table,
            self.ipv4_range_table,
            self.mss_table,
            self.acl_table,
        ):
            table.clear()
        self._set_text(self.routes_output, "")
        self._set_text(self.acl_output, "")
        self._set_text(self.mtu_breakdown, "")
        self.acl_conclusion.set("")
        self.mtu_calculation = None
        for button in (
            self.acl_copy_button,
            self.ipv4_copy_button,
            self.ipv4_binary_copy,
            self.hosts_button,
            self.routes_copy_button,
        ):
            button.state(["disabled"])
        self.status.set("Unexpected error. Restart the application.")
