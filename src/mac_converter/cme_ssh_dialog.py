"""One modal connection dialog. Only its main-thread poller touches Tk."""

from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import ttkbootstrap as ttk

from .cme_profiles import Profile
from .cme_ssh import ImportErrorCME, read_cme


def _worker(events, cancel, profile, password, key_path, pin, test):
    def confirm(algorithm, fingerprint):
        reply = Queue(maxsize=1)
        events.put(("confirm", (algorithm, fingerprint, reply)))
        while not cancel.is_set():
            try:
                return reply.get(timeout=0.2)
            except Empty:
                continue
        return False

    try:
        result = read_cme(profile, password, key_path, pin, confirm, cancel, test=test)
    except ImportErrorCME as exc:
        events.put(("error", str(exc)))
    except Exception:
        events.put(("error", "Ошибка SSH. Снимок не обновлён. Проверьте параметры подключения."))
    else:
        events.put(("done", result))


class SSHDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.store = app.cme_profiles
        self.title("SSH · Cisco CME - Network Tools")
        self.transient(app.root)
        self.resizable(True, False)
        self.job = None
        self.cancel = None
        self.key_path = ""
        self.selected = None
        self.widgets = []
        self.entries = {}
        self.persist = tk.BooleanVar(self)
        self.cache = tk.BooleanVar(self)
        self.body = body = ttk.Frame(self, padding=(20, 15))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="Подключение к Cisco CME", font=("Segoe UI", 14, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(body, text="Профиль подключения").grid(row=1, column=0, pady=(12, 3), sticky="w")
        self.selector = ttk.Combobox(body, state="readonly", width=35)
        self.selector.grid(row=2, column=0, padx=(0, 8), sticky="ew")
        self.selector.bind("<<ComboboxSelected>>", self.choose)
        self.remove = ttk.Button(body, text="Удалить", command=self.delete)
        self.remove.grid(row=2, column=1, sticky="ew")
        self.widgets.extend((self.selector, self.remove))
        for key, label, row, col, width in (
            ("name", "Название профиля · можно оставить пустым", 3, 0, 35),
            ("host", "IP-адрес / FQDN", 5, 0, 35),
            ("port", "Порт SSH", 5, 1, 9),
            ("username", "Имя пользователя", 7, 0, 35),
            ("password", "Пароль", 9, 0, 35),
        ):
            title = ttk.Label(body, text=label)
            span = 2 if key in ("name", "username") else 1
            pad = (0, 8) if not col and span == 1 else 0
            title.grid(row=row, column=col, columnspan=span, sticky="w", pady=(9, 3))
            field = ttk.Entry(body, width=width)
            field.grid(row=row + 1, column=col, columnspan=span, sticky="ew", padx=pad)
            if key == "password":
                self.password_title = title
                field.configure(show="•", exportselection=False)
                for seq in ("<<Copy>>", "<<Cut>>"):
                    field.bind(seq, lambda event: "break")
            else:
                app._bind_selection(field)
            self.entries[key] = field
            self.widgets.append(field)
        self.key_button = ttk.Button(body, text="SSH-ключ…", command=self.key)
        self.key_button.grid(row=10, column=1, sticky="ew")
        self.widgets.append(self.key_button)
        for row, (title, var) in enumerate(
            (
                ("Запомнить параметры подключения", self.persist),
                ("Запомнить пароль до закрытия программы", self.cache),
            ),
            11,
        ):
            check = ttk.Checkbutton(body, text=title, variable=var, command=self._update_buttons)
            check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
            self.widgets.append(check)
            if var is self.cache:
                self.cache_button = check
        self.status = ttk.Label(body, wraplength=485, bootstyle="secondary")
        self.status.grid(row=13, column=0, columnspan=2, sticky="ew", pady=(10, 12))
        actions = ttk.Frame(body)
        actions.grid(row=14, column=0, columnspan=2, sticky="ew")
        self.save_button = ttk.Button(actions, text="Сохранить", command=self.save)
        self.save_button.pack(side="left")
        self.test_button = ttk.Button(
            actions, text="Проверить", command=lambda: self.start(test=True)
        )
        self.test_button.pack(side="left", padx=6)
        self.load_button = ttk.Button(
            actions, text="Загрузить", bootstyle="primary", command=self.start
        )
        self.load_button.pack(side="right")
        ttk.Button(actions, text="Отмена", command=self.destroy).pack(side="right", padx=6)
        self.widgets.extend((self.test_button, self.load_button, self.save_button))
        self.bind("<Escape>", lambda event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.identity = []
        for key in ("host", "port", "username"):
            var = tk.StringVar(self)
            self.identity.append(var)
            self.entries[key].configure(textvariable=var)
            var.trace_add("write", self._clear_password)
        self._list(app.cme_last_profile)
        self.update_idletasks()
        w = self.winfo_reqwidth()
        h = self.winfo_reqheight()
        self.minsize(w, h)
        self.geometry(
            f"+{max(0, (self.winfo_screenwidth() - w) // 2)}+{max(0, (self.winfo_screenheight() - h) // 2)}"
        )
        self.grab_set()
        self.entries["password" if app.cme_last_profile else "host"].focus_set()

    def _clear_password(self, *_args):
        self.entries["password"].delete(0, "end")

    def _update_buttons(self):
        self.cache_button.state(["disabled" if self.key_path else "!disabled"])
        if not self.cache.get():
            self.app.cme_session_password = None
        self.remove.state(["!disabled" if self.selected else "disabled"])
        self.save_button.state(["!disabled" if self.persist.get() else "disabled"])

    def _list(self, profile=None):
        self.titles = list(self.store.entries)
        self.selector.configure(values=("＋ Новое подключение", *self.titles))
        saved = profile and self.store.entries.get(profile.title) == profile
        self.selector.current(1 + self.titles.index(profile.title) if saved else 0)
        self.choose(profile=profile)

    def choose(self, event=None, *, profile=None):
        i = self.selector.current()
        self.selected = self.titles[i - 1] if i > 0 else None
        p = profile or self.store.entries.get(self.selected) or Profile("", 22, "")
        self.persist.set(bool(self.selected))
        self._set_key("")
        for name, field in self.entries.items():
            field.delete(0, "end")
            field.insert(0, str(getattr(p, name, "")))
        cached = self.app.cme_session_password
        self.cache.set(bool(cached and cached[0] == p))
        if self.cache.get():
            self.entries["password"].insert(0, cached[1])
        self._update_buttons()
        self.status.configure(
            text="Пароль не записывается на диск. Вход сразу в режим #.", bootstyle="secondary"
        )

    def _set_key(self, path):
        self.key_path = path
        self.entries["password"].delete(0, "end")
        self.password_title.configure(text="Пароль ключа · если задан" if path else "Пароль")
        self.key_button.configure(text="Без ключа" if path else "SSH-ключ…")

    def key(self):
        path = (
            ""
            if self.key_path
            else filedialog.askopenfilename(parent=self, title="Закрытый ключ OpenSSH или PEM")
        )
        if path or self.key_path:
            self._set_key(path)
            self.cache.set(False)
            self._update_buttons()
            self.status.configure(
                text="Для этого входа выбран SSH-ключ." if path else "Вход по паролю."
            )

    def _profile(self):
        return Profile.from_fields(
            **{k: v.get() for k, v in self.entries.items() if k != "password"}
        )

    def _save(self, profile, pin=None):
        self.store.replace(self.selected, profile, persist=self.persist.get(), pin=pin)
        if self.persist.get():
            self.selected = profile.title
            self.titles = list(self.store.entries)
            self.selector.configure(values=("＋ Новое подключение", *self.titles))
            self.selector.current(1 + self.titles.index(self.selected))

    def save(self):
        try:
            profile = self._profile()
            self._save(profile)
        except (ValueError, OSError) as exc:
            self.error(str(exc) if isinstance(exc, ValueError) else "Не удалось записать профиль.")
            return
        self.app.cme_last_profile = profile
        password = self.entries["password"].get()
        self.app.cme_session_password = (
            (profile, password) if self.cache.get() and password and not self.key_path else None
        )
        self._update_buttons()
        self.status.configure(
            text="Профиль сохранён без пароля и файла ключа.", bootstyle="success"
        )

    def delete(self):
        if self.selected and messagebox.askyesno(
            "Удалить профиль", f"Удалить «{self.selected}»?", parent=self
        ):
            try:
                self.store.delete(self.selected)
            except OSError:
                self.error("Не удалось удалить профиль.")
                return
            self.app.cme_session_password = None
            self.app.cme_last_profile = None
            self._list()

    def error(self, message):
        self.status.configure(text=message, bootstyle="danger")

    def start(self, *, test=False):
        if self.cancel is not None:
            return
        try:
            profile = self._profile()
        except ValueError as exc:
            self.error(str(exc))
            return
        if (
            self.persist.get()
            and profile.title != self.selected
            and profile.title in self.store.entries
        ):
            self.error("Имя профиля занято. Выберите его в списке или задайте другое имя.")
            return
        password = self.entries["password"].get()
        if not self.key_path and not password:
            self.error("Введите пароль.")
            return
        self.before = self.app.cme_config_input.get("1.0", "end-1c")
        if (
            not test
            and self.before.strip()
            and not self.app.cme_source
            and not messagebox.askyesno(
                "Обновление CUCME",
                "Заменить введённый вручную конфиг после успешной загрузки?",
                parent=self,
            )
        ):
            return
        self.pending = profile
        self.events = Queue()
        self.cancel = threading.Event()
        for widget in self.widgets:
            widget.state(["disabled"])
        self.status.configure(text="Подключение к " + profile.endpoint + "…", bootstyle="secondary")
        threading.Thread(
            target=_worker,
            daemon=True,
            args=(
                self.events,
                self.cancel,
                profile,
                password,
                self.key_path,
                self.store.pins.get(profile.endpoint),
                test,
            ),
        ).start()
        self.job = self.after(75, self.poll)

    def poll(self):
        self.job = None
        try:
            kind, value = self.events.get_nowait()
        except Empty:
            kind = "wait"
        if kind == "confirm":
            algorithm, pin, reply = value
            reply.put(
                messagebox.askyesno(
                    "Проверка ключа SSH",
                    f"Сервер {self.pending.endpoint}\n{algorithm}\n{pin}\n\nСверьте отпечаток с администратором. Доверять этому ключу?",
                    default="no",
                    parent=self,
                )
            )
        if kind in ("wait", "confirm"):
            self.job = self.after(75, self.poll)
            return
        self.cancel = None
        for widget in self.widgets:
            widget.state(["!disabled"])
        self._update_buttons()
        if kind == "error":
            self.app.cme_session_password = None
            self.entries["password"].delete(0, "end")
            self.error(value)
            return
        pin, snapshot = value
        try:
            self._save(self.pending, pin)
        except (OSError, ValueError):
            self.error(
                "Профиль не сохранён. Проверьте доступ к файлу или снимите флажок сохранения."
            )
            return
        self.app.cme_last_profile = self.pending
        self.app.cme_session_password = (
            (self.pending, self.entries["password"].get())
            if self.cache.get() and not self.key_path
            else None
        )
        self._update_buttons()
        if snapshot is None:
            self.status.configure(
                text="Вход выполнен. Получено приглашение #. Сеанс закрыт.", bootstyle="success"
            )
        elif self.before != self.app.cme_config_input.get("1.0", "end-1c"):
            self.error("Текст изменился во время загрузки. Повторите операцию.")
        else:
            self.app.apply_cme_snapshot(self.pending, snapshot)
            self.destroy()

    def destroy(self):
        if self.cancel is not None:
            self.cancel.set()
        if self.job is not None:
            self.after_cancel(self.job)
        for variable in self.identity:
            for _, token in variable.trace_info():
                variable.trace_remove("write", token)
        self.entries["password"].delete(0, "end")
        self.app.cme_ssh_dialog = None
        super().destroy()
