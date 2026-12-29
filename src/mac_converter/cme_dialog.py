"""Modal, offline editor for a new SCCP phone."""

import tkinter as tk

import ttkbootstrap as ttk
from ttkbootstrap.widgets.scrolled import ScrolledFrame

from .cme_generator import MAX_SPEED, MODELS, Handset, generate
from .mac import InvalidMacAddress, format_mac


class PhoneDialog(tk.Toplevel):
    def __init__(self, app, parent, view, tag):
        super().__init__(parent)
        self.withdraw()
        self.app, self.view, self.tag = app, view, tag
        self.title("Новый телефон · Cisco CME")
        self.transient(parent)
        self.minsize(660, 480)
        w, h = min(850, self.winfo_screenwidth() - 40), min(840, self.winfo_screenheight() - 90)
        self.geometry(
            f"{w}x{h}+{(self.winfo_screenwidth() - w) // 2}+{(self.winfo_screenheight() - h) // 2}"
        )
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=3, minsize=160)
        self.rowconfigure(3, weight=2, minsize=100)
        self.fields, self.controls, self.flags = {}, {}, {}
        self.speed_rows = []
        self._traces = []
        self._syncing = True
        self._manual = set()
        self._links = {"label": "number", "dn_description": "number", "description": "name"}
        head = ttk.Frame(self, padding=(18, 12, 18, 8))
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="Новый телефон", font=("Segoe UI", 14, "bold")).pack(side="left")
        ttk.Label(
            head, text="SCCP   ·   Проверка по загруженному конфигу", bootstyle="secondary"
        ).pack(side="right")
        self.form = ScrolledFrame(self, height=230, padding=(12, 0, 6, 6))
        self.form.grid(row=1, column=0, sticky="nsew")
        self.form.columnconfigure(0, weight=1)
        base = self._section(0)
        self._field(base, 0, 0, "phone", "ephone *", next_id=True)
        self._field(base, 0, 1, "dn", "ephone-dn *", next_id=True)
        self._field(base, 0, 2, "model", "Модель *", tuple(MODELS))
        self._field(base, 1, 0, "number", "Номер телефона *")
        self._field(base, 1, 1, "mac", "MAC-адрес *")
        self.controls["mac"].bind("<FocusOut>", self._format_mac)
        self._field(base, 1, 2, "label", "Label")
        self._field(base, 2, 0, "name", "Name")
        self._field(base, 2, 1, "description", "Description аппарата")
        self._field(base, 2, 2, "dn_description", "Description DN")
        switches = ttk.Frame(self.form, padding=(6, 10))
        switches.grid(row=1, column=0, sticky="ew")
        for key, title in (
            ("forward", "Переадресация"),
            ("speed", "Быстрый набор"),
            ("pickup", "Перехват"),
            ("more", "Расширенные"),
        ):
            self._toggle(switches, key, title).pack(side="left", padx=(0, 16))
        self.forward = self._section(2)
        for col, (key, title) in enumerate(
            (("always", "Всегда"), ("busy", "Если занято"), ("no_answer", "Нет ответа"))
        ):
            self._toggle(self.forward, key, title).grid(row=0, column=col, sticky="w", padx=6)
            self._field(self.forward, 1, col, key, "Номер")
        self._field(self.forward, 2, 2, "timeout", "Таймаут, сек.")
        self.speed = self._section(3)
        self._field(
            self.speed, 0, 0, "count", "Количество", tuple(map(str, range(1, MAX_SPEED + 1)))
        )
        self.capacity = ttk.Label(self.speed, bootstyle="secondary")
        self.capacity.grid(row=0, column=1, columnspan=2, sticky="sw", padx=6, pady=8)
        self.pickup = self._section(4)
        self._field(self.pickup, 0, 0, "pickup", "Группа перехвата")
        self.more = self._section(5)
        self._field(self.more, 0, 0, "line", "Режим DN", ("single-line", "dual-line", "octo-line"))
        self._field(self.more, 0, 1, "calls", "max-calls-per-button", ("", *map(str, range(1, 9))))
        ttk.Label(
            self.more, text="Ограничение вызовов\nдействует для octo-line.", bootstyle="secondary"
        ).grid(row=0, column=2, sticky="sw", padx=6, pady=5)
        header = ttk.Frame(self, padding=(18, 8))
        header.grid(row=2, column=0, sticky="ew")
        ttk.Label(header, text="Конфигурация IOS", font=("Segoe UI", 11, "bold")).pack(side="left")
        ttk.Label(
            header,
            text="Вставка из Router#   ·   Без сохранения в startup-config",
            bootstyle="secondary",
        ).pack(side="right")
        frame, self.preview = app._text_widget(self, height=6, readonly=True, resizable=False)
        frame.grid(row=3, column=0, sticky="nsew", padx=18)
        self.preview.configure(
            background=app.colors["field"],
            foreground=app.colors["ink"],
            relief="flat",
            padx=12,
            pady=8,
            wrap="none",
        )
        self.preview.tag_configure(
            "section", foreground=app.colors["accent"], font=(*app.fixed_font, "bold")
        )
        self.preview.tag_configure("key", foreground=app.colors["good"])
        self.status = ttk.Label(self, wraplength=w - 42)
        self.status.grid(row=4, column=0, sticky="ew", padx=18, pady=(8, 0))
        self.bind("<Configure>", self._resize)
        actions = ttk.Frame(self, padding=(18, 10, 18, 14))
        actions.grid(row=5, column=0, sticky="ew")
        ttk.Button(actions, text="Очистить", command=self.reset).pack(side="left")
        self.copy_button = ttk.Button(
            actions, text="Скопировать конфигурацию", bootstyle="primary", command=self.copy
        )
        self.copy_button.pack(side="right")
        ttk.Button(actions, text="Закрыть", command=self.destroy).pack(side="right", padx=8)
        self.bind("<Escape>", lambda event: self.destroy())
        self.bind("<Control-Return>", lambda event: self.copy())
        self.reset()
        self.deiconify()
        self.grab_set()
        self.after_idle(self._focus_first)

    def _resize(self, event):
        if event.widget is self:
            self.status.configure(wraplength=max(400, event.width - 42))

    def _focus_first(self):
        for key in ("phone", "dn", "number"):
            if not self.fields[key].get():
                self.controls[key].focus_set()
                break

    def _section(self, row):
        frame = ttk.Frame(self.form)
        frame.grid(row=row, column=0, sticky="ew", pady=2)
        for i in range(3):
            frame.columnconfigure(i, weight=1, uniform="column")
        return frame

    def _toggle(self, parent, key, title):
        flag = self.flags[key] = tk.BooleanVar(self)
        self._traces.append((flag, flag.trace_add("write", lambda *_: self._changed(key))))
        return ttk.Checkbutton(parent, text=title, variable=flag)

    def _field(self, parent, row, col, key, title, options=None, *, next_id=False):
        frame = ttk.Frame(parent)
        frame.grid(row=row, column=col, sticky="ew", padx=6, pady=3)
        ttk.Label(frame, text=title).pack(anchor="w", pady=(0, 2))
        var = self.fields[key] = tk.StringVar(self)
        if next_id:
            ttk.Button(frame, text="След.", command=lambda: self._next(key)).pack(
                side="right", padx=(4, 0)
            )
        if options:
            entry = ttk.Combobox(frame, values=options, state="readonly", textvariable=var, width=6)
        else:
            entry = ttk.Entry(frame, textvariable=var, width=6)
            self.app._bind_selection(entry)
        self.controls[key] = entry
        entry.pack(fill="x", expand=True)
        entry.bind("<FocusIn>", self._reveal, add="+")
        self._traces.append((var, var.trace_add("write", lambda *_: self._changed(key))))

    def _reveal(self, event):
        widget = event.widget
        top = widget.winfo_rooty() - self.form.winfo_rooty()
        height = max(1, self.form.winfo_height())
        start, end = self.form.yview()
        if top - 26 < start * height:
            self.form.yview_moveto(max(0, (top - 26) / height))
        elif top + widget.winfo_height() + 8 > end * height:
            self.form.yview_moveto((top + widget.winfo_height() + 8) / height - (end - start))

    def _next(self, key):
        raw = self.fields[key].get()
        after = int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 7 else self.tag
        tag = self.view.next_free(after, dn=key == "dn")
        if tag is None:
            self.status.configure(
                text=f"В диапазоне {self.view.first}–{self.view.last} нет свободных ID этого типа.",
                bootstyle="warning",
            )
        else:
            self.fields[key].set(str(tag))

    def _format_mac(self, _event):
        try:
            self.fields["mac"].set(format_mac(self.fields["mac"].get(), "cisco", uppercase=True))
        except InvalidMacAddress:
            pass

    def reset(self):
        self._syncing = True
        self._manual.clear()
        defaults = dict(
            phone="" if self.tag in self.view.config.phones else str(self.tag),
            dn="" if self.view.dn_reason(self.tag) else str(self.tag),
            model=self.app.cme_model,
            count="1",
            line="dual-line",
            calls="2",
            timeout="15",
        )
        for key, var in self.fields.items():
            var.set(defaults.get(key, ""))
        for key, flag in self.flags.items():
            flag.set(key == "no_answer")
        self._syncing = False
        self._changed("")
        self.form.yview_moveto(0)

    def _changed(self, key):
        if self._syncing:
            return
        self._syncing = True
        try:
            if key in self._links:
                self._manual.add(key)
            for target, source in self._links.items():
                if key == source and target not in self._manual:
                    self.fields[target].set(self.fields[source].get())
            if key == "model":
                self.app.cme_model = self.fields[key].get()
            if key in ("always", "busy", "no_answer") and self.flags[key].get():
                for other in ("busy", "no_answer") if key == "always" else ("always",):
                    self.flags[other].set(False)
            if key in self.flags or key in ("", "model", "count"):
                self._layout()
        finally:
            self._syncing = False
        self.refresh()

    def _layout(self):
        for key in ("forward", "speed", "pickup", "more"):
            panel = getattr(self, key)
            if self.flags[key].get():
                panel.grid()
            else:
                panel.grid_remove()
        for key in ("always", "busy", "no_answer", "timeout"):
            frame = self.controls[key].master
            if self.flags["no_answer" if key == "timeout" else key].get():
                frame.grid()
            else:
                frame.grid_remove()
        count = int(self.fields["count"].get()) if self.flags["speed"].get() else 0
        keys = MODELS[self.fields["model"].get()]
        self.capacity.configure(
            text=f"Под быстрый набор доступно кнопок — {keys - 1}"
            if keys
            else "Проверьте раскладку кнопок аппарата"
        )
        while len(self.speed_rows) < count:
            i = len(self.speed_rows) + 1
            row = ttk.Frame(self.speed)
            row.grid(row=i, column=0, columnspan=3, sticky="ew")
            row.columnconfigure(0, weight=1)
            row.columnconfigure(1, weight=2)
            self._field(row, 0, 0, f"dest{i}", f"Номер {i}")
            self._field(row, 0, 1, f"caption{i}", "Подпись")
            self.speed_rows.append(row)
        for i, row in enumerate(self.speed_rows):
            if i < count:
                row.grid()
            else:
                row.grid_remove()

    def _data(self):
        values = {k: v.get() for k, v in self.fields.items()}
        active = {k: v.get() for k, v in self.flags.items()}
        forwards = {
            k: values[k] if active["forward"] and active[k] else None
            for k in ("always", "busy", "no_answer")
        }
        if active["forward"] and all(v is None for v in forwards.values()):
            raise ValueError("Выберите условие переадресации.")
        count = int(values["count"]) if active["speed"] else 0
        return Handset(
            **{
                k: values[k]
                for k in (
                    "phone",
                    "dn",
                    "number",
                    "mac",
                    "model",
                    "name",
                    "label",
                    "description",
                    "dn_description",
                    "line",
                    "calls",
                    "timeout",
                )
            },
            **forwards,
            pickup=values["pickup"] if active["pickup"] else None,
            speed=tuple((values[f"dest{i}"], values[f"caption{i}"]) for i in range(1, count + 1)),
        )

    def refresh(self):
        try:
            if self.app.cme_config is not self.view.config:
                raise ValueError("Конфигурация изменилась. Откройте генератор заново.")
            result = generate(self.view, self._data())
        except ValueError as exc:
            self.app._set_text(self.preview, "")
            self.status.configure(text=str(exc), bootstyle="danger")
            self.copy_button.state(["disabled"])
            return ""
        self.copy_button.state(["!disabled"])
        self.status.configure(
            text=" ".join(result.warnings) or "Конфликтов в снимке не найдено.",
            bootstyle="warning" if result.warnings else "success",
        )
        old = self.preview.yview()[0]
        self.app._set_text(self.preview, result.text)
        for i, line in enumerate(result.text.splitlines(), 1):
            if line.startswith(" "):
                self.preview.tag_add("key", f"{i}.1", f"{i}.{len(line.split()[0]) + 1}")
            else:
                self.preview.tag_add("section", f"{i}.0", f"{i}.end")
        self.preview.yview_moveto(old)
        return result.text

    def copy(self):
        value = self.refresh()
        if value:
            if self.app._copy(value):
                self.status.configure(
                    text="Скопировано. Вставьте конфигурацию из режима Router#.",
                    bootstyle="success",
                )
            else:
                self.status.configure(
                    text="Буфер обмена недоступен. Повторите копирование.", bootstyle="danger"
                )
        return "break"

    def destroy(self):
        for variable, token in self._traces:
            variable.trace_remove("write", token)
        self._traces.clear()
        if self.preview in self.app._plain_text_widgets:
            self.app._plain_text_widgets.remove(self.preview)
        self.app.cme_dialog = None
        super().destroy()
