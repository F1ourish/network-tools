"""Non-secret Cisco CME connection profiles. Credentials never enter the schema."""

from dataclasses import asdict, dataclass
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import tempfile


@dataclass(frozen=True)
class Profile:
    host: str
    port: int
    username: str
    name: str = ""

    @classmethod
    def from_fields(cls, host, port, username, name=""):
        host = host.strip().lower().removesuffix(".")
        try:
            if "%" in host:
                raise ValueError
            host = str(ip_address(host))
        except ValueError:
            if (
                not host
                or len(host) > 253
                or re.fullmatch(r"[0-9.]+", host)
                or not all(
                    re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in host.split(".")
                )
            ):
                raise ValueError(
                    "Введите IP-адрес или имя сервера без протокола и порта."
                ) from None
        if not re.fullmatch(r"[0-9]{1,5}", str(port)) or not 1 <= int(port) <= 65535:
            raise ValueError("Порт SSH должен быть от 1 до 65535.")
        if not username.strip() or len(username) > 128 or not username.isprintable():
            raise ValueError("Введите имя пользователя.")
        if not name.isprintable() or len(name) > 100:
            raise ValueError("Имя профиля должно содержать до 100 печатных символов.")
        return cls(host, int(port), username.strip(), name.strip())

    @property
    def title(self):
        return self.name or self.host

    @property
    def endpoint(self):
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"


class Profiles:
    def __init__(self, path: Path):
        self.path = path
        self.entries = {}
        self.pins = {}
        try:
            if path.stat().st_size > 512_000:
                raise ValueError
            data = json.loads(path.read_text(encoding="utf-8"))
            for item in data["profiles"]:
                p = Profile.from_fields(**item)
                self.entries[p.title] = p
            for host, pin in data["fingerprints"].items():
                if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", pin):
                    raise ValueError
                self.pins[host] = pin
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            raise ValueError(
                "Не удалось прочитать cme-ssh.json. Проверьте файл профилей."
            ) from None

    def replace(self, previous, profile, *, persist=False, pin=None):
        """Keep host identity independent of the editable display name."""
        entries = self.entries.copy()
        pins = self.pins.copy()
        if pin:
            known = pins.setdefault(profile.endpoint, pin)
            if known != pin:
                raise ValueError("Изменился ключ SSH. Подключение отклонено.")
        if persist:
            if previous is not None:
                entries.pop(previous)
            if profile.title in entries:
                raise ValueError("Такое имя профиля занято. Укажите другое имя.")
            entries[profile.title] = profile
            self._write(entries, pins)
        self.entries, self.pins = entries, pins

    def delete(self, title):
        entries = self.entries.copy()
        entries.pop(title)
        self._write(entries, self.pins)
        self.entries = entries

    def _write(self, entries, pins):
        hosts = {p.endpoint for p in entries.values()}
        data = {
            "profiles": [asdict(p) for p in entries.values()],
            "fingerprints": {k: v for k, v in pins.items() if k in hosts},
        }
        value = json.dumps(data, ensure_ascii=False, indent=2)
        if len(value.encode()) > 512_000:
            raise ValueError("Слишком много профилей.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, delete=False
            ) as out:
                tmp = Path(out.name)
                out.write(value)
            os.replace(tmp, self.path)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
