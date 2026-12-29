"""Generate one new SCCP handset and DN from a validated, read-only snapshot."""

from dataclasses import dataclass
import re

from .cme import MAX_TAG, SectionAvailability, _PHONE_TOKEN
from .mac import InvalidMacAddress, format_mac

# Line keys on the basic layout, without expansion modules. Special layouts vary.
MODELS = {"7942": 2, "7945": 2, "7962": 6, "7965": 6, "7911": 1, "7931": None, "CIPC": None}
MAX_SPEED = 24


@dataclass(frozen=True)
class Handset:
    phone: str
    dn: str
    number: str
    mac: str
    model: str
    name: str = ""
    label: str = ""
    description: str = ""
    dn_description: str = ""
    line: str = "dual-line"
    calls: str = "2"
    pickup: str | None = None
    always: str | None = None
    busy: str | None = None
    no_answer: str | None = None
    timeout: str = "15"
    speed: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Preview:
    text: str
    warnings: tuple[str, ...]


def _integer(raw, title, low, high):
    if not re.fullmatch(r"[0-9]{1,7}", raw) or not low <= int(raw) <= high:
        raise ValueError(f"{title} — целое число от {low} до {high}.")
    return int(raw)


def _digits(raw, title, limit=16):
    if not re.fullmatch(r"[0-9]+", raw) or len(raw) > limit:
        raise ValueError(f"{title} — от 1 до {limit} цифр.")
    return raw


def _text(raw, title, limit=30):
    # IOS treats '?' as online help and control characters as terminal actions.
    allowed = r"[A-Za-z0-9 ,%]*" if title == "Name" else r"[A-Za-z0-9 ._(),/-]*"
    if len(raw) > limit or not re.fullmatch(allowed, raw):
        raise ValueError(f"{title} — до {limit} знаков. Используйте латиницу, цифры и пробелы.")
    return raw.strip()


def _check_inventory(view, data):
    config = view.config
    phone = _integer(data.phone, "ephone", 1, MAX_TAG)
    dn = _integer(data.dn, "ephone-dn", 1, MAX_TAG)
    if phone in config.phones:
        raise ValueError(f"ephone {phone} уже занят.")
    if reason := view.dn_reason(dn):
        raise ValueError(f"ephone-dn {dn} недоступен — {reason}.")
    if config.max_ephones is not None and len(config.phones) >= config.max_ephones:
        raise ValueError(f"Достигнут лимит аппаратов max-ephones {config.max_ephones}.")
    _digits(data.number, "Номер телефона")
    for record in config.dns.values():
        for number in (record.number, record.secondary):
            pattern = number.removeprefix("+")
            if len(pattern) == len(data.number) and all(
                a == b or a == "." for a, b in zip(pattern, data.number)
            ):
                raise ValueError(
                    f"Номер {data.number} занят или попадает под шаблон ephone-dn {record.tag}."
                )
        if any(
            n.removeprefix("+") == data.number for n in _PHONE_TOKEN.findall(record.description)
        ):
            raise ValueError(f"Номер {data.number} найден в description ephone-dn {record.tag}.")
    try:
        mac = format_mac(data.mac, "cisco", uppercase=True)
    except InvalidMacAddress:
        raise ValueError("Введите MAC аппарата, например 0011.2233.4455.") from None
    if mac == "0000.0000.0000" or int(mac[:2], 16) & 1:
        raise ValueError("Нужен индивидуальный ненулевой MAC-адрес аппарата.")
    for existing in config.phones.values():
        if existing.mac == mac:
            raise ValueError(f"MAC {mac} уже назначен ephone {existing.tag}.")
    return phone, dn, mac


def generate(view: SectionAvailability, data: Handset) -> Preview:
    phone, dn, mac = _check_inventory(view, data)
    if data.model not in MODELS:
        raise ValueError("Выберите модель телефона.")
    if data.line not in ("single-line", "dual-line", "octo-line"):
        raise ValueError("Выберите режим линии.")
    mode = "" if data.line == "single-line" else " " + data.line
    lines = ["configure terminal", f"ephone-dn {dn}{mode}", f" number {data.number}"]
    for key, raw, title, limit in (
        ("label", data.label, "Label", 30),
        ("description", data.dn_description, "Description DN", 40),
        ("name", data.name, "Name", 30),
    ):
        if value := _text(raw, title, limit):
            lines.append(f" {key} {value}")
    if data.pickup is not None:
        lines.append(" pickup-group " + _digits(data.pickup, "Группа перехвата", 32))
    if data.always is not None and (data.busy is not None or data.no_answer is not None):
        raise ValueError("Для безусловной переадресации отключите остальные условия.")
    for kind, dest in (("all", data.always), ("busy", data.busy), ("noan", data.no_answer)):
        if dest is not None:
            _digits(dest, f"Номер переадресации {kind}")
            if dest == data.number:
                raise ValueError("Нельзя переадресовать вызов на собственный номер.")
            line = f" call-forward {kind} {dest}"
            if kind == "noan":
                line += " timeout " + str(_integer(data.timeout, "Таймаут, с", 3, 60000))
            lines.append(line)
    lines.extend([" exit", f"ephone {phone}"])
    if description := _text(data.description, "Description аппарата", 40):
        lines.append(f" description {description}")
    lines.append(f" mac-address {mac}")
    if data.calls:
        calls = _integer(data.calls, "max-calls-per-button", 1, 8)
        lines.append(f" max-calls-per-button {calls}")
    lines.extend([f" type {data.model}", f" button 1:{dn}"])
    if len(data.speed) > MAX_SPEED:
        raise ValueError(f"Генератор поддерживает до {MAX_SPEED} быстрых наборов.")
    for i, (dest, label) in enumerate(data.speed, 1):
        line = f" speed-dial {i} " + _digits(dest, f"Быстрый набор {i}")
        if caption := _text(label, f"Подпись {i}"):
            line += f" label {caption}"
        lines.append(line)
    lines.extend([" exit", "end"])
    warnings = []
    if view.config.has_sip or view.config.has_templates:
        warnings.append("Проверьте SIP и шаблоны отдельно.")
    if not data.name.strip() or not data.label.strip():
        warnings.append("Не заполнено Name или Label.")
    if data.speed:
        keys = MODELS[data.model]
        if keys is None:
            warnings.append("Проверьте раскладку кнопок модели.")
        elif len(data.speed) >= keys:
            warnings.append(f"Физических кнопок под быстрый набор — {keys - 1}.")
    return Preview("\n".join(lines) + "\n", tuple(warnings))
