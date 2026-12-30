"""Read-only, user-initiated Cisco IOS snapshot. No shell command from user input."""

from contextlib import contextmanager
from dataclasses import dataclass
import re
import socket
import threading
import time

import paramiko

from .cme import MAX_CONFIG_CHARS, parse_config
from .cme_profiles import Profile
from .network import InvalidNetworkInput

PAGING = "terminal length 0"
SECTIONS = "show running-config | section ^ephone"
LIMITS = "show running-config | include ^telephony-service|^ max-(dn|ephones)|^voice reg"
PROMPT = re.compile(rb"(?:^|[\r\n])([A-Za-z0-9_.:/-]{1,128}[>#]) *\Z")


class ImportErrorCME(Exception):
    """Only operator-facing messages. Never include a transcript or credentials."""


@dataclass(frozen=True)
class Snapshot:
    text: str
    max_dn: int | None
    max_ephones: int | None


def snapshot(sections, limits):
    """Keep only inventory commands. Discard local phone passwords and unrelated CLI output."""
    headers = []
    service = False
    sip = False
    for line in limits.splitlines():
        if line.strip() == "telephony-service":
            headers.append("telephony-service")
            service = True
        elif line.startswith("voice register "):
            service = False
            sip = True
        elif service and re.match(r"^\s+max-(?:ephones|dn)\b", line):
            headers.append(line.rstrip())
    if sip:
        headers.append("voice register global")
    inventory = []
    for line in sections.splitlines():
        if not line.strip() or line.startswith("!"):
            continue
        if line[0].isspace():
            if line.split()[0].lower() in {
                "number",
                "description",
                "label",
                "name",
                "call-forward",
                "pickup-group",
                "type",
                "mac-address",
                "button",
                "ephone-template",
                "ephone-dn-template",
                "speed-dial",
                "max-calls-per-button",
                "device-security-mode",
                "no",
            }:
                if not re.match(r"\s*no\s+(?:password|username|pin|secret)\b", line, re.I):
                    inventory.append(line.rstrip())
        elif line.startswith("ephone"):
            inventory.append(line.rstrip())
        else:
            raise ImportErrorCME("Неожиданный вывод IOS. Проверьте поддержку фильтра section.")
    value = "\n".join([*headers, "!", *inventory])
    try:
        model = parse_config(value)
    except InvalidNetworkInput:
        raise ImportErrorCME(
            "Не удалось разобрать секции SCCP. Проверьте права на show running-config и вывод IOS."
        ) from None
    if not model.dns or not model.phones:
        raise ImportErrorCME("Неполный снимок. Нужны обе секции ephone и ephone-dn.")
    return Snapshot(value, model.max_dn, model.max_ephones)


def _check(cancel):
    if cancel.is_set():
        raise ImportErrorCME("Загрузка отменена.")


def _read(channel, cancel, prompt=None):
    deadline = time.monotonic() + (35 if prompt else 12)
    buf = bytearray()
    while time.monotonic() < deadline:
        _check(cancel)
        try:
            block = channel.recv(32768)
        except socket.timeout:
            continue
        if not block:
            raise ImportErrorCME("Сервер прервал вывод. Прежний снимок сохранён.")
        buf.extend(block)
        if len(buf) > MAX_CONFIG_CHARS * 2:
            raise ImportErrorCME("Ответ IOS превышает допустимый размер.")
        tail = buf[-512:]
        if b"--More--" in tail:
            raise ImportErrorCME("IOS требует листания. Проверьте доступ к terminal length 0.")
        found = PROMPT.search(tail)
        if found and (not prompt or found[1] == prompt) and not channel.recv_ready():
            if found[1].endswith(b">"):
                raise ImportErrorCME("Ожидался режим Router#. Проверьте права TACACS+.")
            body = bytes(buf[: len(buf) - len(tail) + found.start()])
            return found[1], body.decode("utf-8", errors="replace").replace("\r", "")
    raise ImportErrorCME("Истекло время ожидания приглашения IOS. Снимок не обновлён.")


def _command(channel, cancel, prompt, command):
    _check(cancel)
    channel.sendall((command + "\n").encode("ascii"))
    _, body = _read(channel, cancel, prompt)
    lines = body.splitlines()
    if lines and lines[0].strip() == command:
        lines.pop(0)
    if any(
        re.match(r"\s*(?:%|ERROR:|Authorization failed|Command authorization failed)", line, re.I)
        or "--More--" in line
        for line in lines
    ):
        raise ImportErrorCME(f"IOS отклонил «{command}». Проверьте синтаксис и права TACACS+.")
    return "\n".join(lines)


def _login(transport, profile, password, key_path):
    if key_path:
        try:
            key = paramiko.PKey.from_path(
                key_path, password=password.encode() if password else None
            )
        except Exception:
            raise ImportErrorCME("Проверьте файл закрытого ключа и пароль к нему.") from None
        transport.auth_publickey(profile.username, key)
    else:
        try:
            transport.auth_password(profile.username, password, fallback=False)
        except paramiko.BadAuthenticationType as error:
            if "keyboard-interactive" not in error.allowed_types:
                raise
            sent = False

            def respond(title, instructions, fields):
                nonlocal sent
                if not fields:
                    return []
                if sent or len(fields) != 1 or fields[0][1]:
                    raise paramiko.AuthenticationException("Unsupported challenge")
                sent = True
                return [password]

            transport.auth_interactive(profile.username, respond)
    if not transport.is_authenticated():
        raise ImportErrorCME("Устройство требует дополнительный способ входа.")


@contextmanager
def _connection(profile, cancel):
    # Bound even blocking channel.get_pty/invoke_shell and interrupt on cancel.
    with socket.create_connection((profile.host, profile.port), timeout=10) as sock:
        done = threading.Event()

        def guard():
            end = time.monotonic() + 120
            while not done.wait(0.2):
                if cancel.is_set() or time.monotonic() >= end:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    break

        threading.Thread(target=guard, daemon=True).start()
        try:
            yield sock
        finally:
            done.set()


def read_cme(profile: Profile, password, key_path, expected, confirm, cancel, *, test=False):
    """Verify server identity before the only credential exchange, then read in one shell."""
    try:
        _check(cancel)
        with _connection(profile, cancel) as sock:
            _check(cancel)
            with paramiko.Transport(sock) as transport:
                transport.auth_timeout = 15
                transport.banner_timeout = 10
                transport.start_client(timeout=15)
                server = transport.get_remote_server_key()
                fingerprint = server.fingerprint
                _check(cancel)
                if expected and expected != fingerprint:
                    raise ImportErrorCME(
                        "Ключ SSH изменился. Вход заблокирован. Сверьте ключ с администратором."
                    )
                if not expected and not confirm(server.get_name(), fingerprint):
                    raise ImportErrorCME(
                        "Ключ сервера не подтверждён. Данные для входа не переданы."
                    )
                _check(cancel)
                _login(transport, profile, password, key_path)
                _check(cancel)
                with transport.open_session(timeout=10) as channel:
                    channel.get_pty(term="vt100", width=511, height=1000)
                    channel.invoke_shell()
                    channel.settimeout(0.35)
                    prompt, _ = _read(channel, cancel)
                    if test:
                        return fingerprint, None
                    _command(channel, cancel, prompt, PAGING)
                    sections = _command(channel, cancel, prompt, SECTIONS)
                    limits = _command(channel, cancel, prompt, LIMITS)
                    return fingerprint, snapshot(sections, limits)
    except paramiko.AuthenticationException:
        raise ImportErrorCME(
            "Вход отклонён. Проверьте учётную запись и способ входа. Повторных попыток не было."
        ) from None
    except paramiko.ssh_exception.IncompatiblePeer:
        raise ImportErrorCME(
            "Устройство и клиент не согласовали алгоритмы SSH. Проверьте версию IOS."
        ) from None
    except socket.gaierror:
        raise ImportErrorCME("Не удалось разрешить имя сервера. Проверьте DNS.") from None
    except (TimeoutError, EOFError, OSError, paramiko.SSHException):
        raise ImportErrorCME(
            "Ошибка SSH. Проверьте доступность устройства, порт и настройки SSH."
        ) from None
