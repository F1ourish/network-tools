"""Offline Cisco IOS network groups and NX-OS IPv4 address and port groups."""

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import re

from .acl_conditions import AddressCondition, PortCondition, OPERATORS, port_number
from .network import InvalidNetworkInput, ipv4_address

PROMPT = re.compile(r"^[\w./:@()-]+[>#]\s*(.*)$")
SHOW_COMMAND = re.compile(r"^(?:sh(?:ow)?\s+|conf(?:igure)?\s+|enable$)", re.I)
GROUP_HEADER = re.compile(r"(?:object-group\s+network|Network\s+object\s+group)\s+(\S+)", re.I)


def cli_payload(line: str) -> str | None:
    """Remove Cisco terminal wrappers; keep commands that may contain policy."""
    text = line.strip()
    if text in ('"', "'", "```", "```text", "```cisco"):
        return None
    if match := PROMPT.fullmatch(text.lstrip('"')):
        text = match[1].strip()
        if not text:
            return None
    if SHOW_COMMAND.match(text) or re.match(
        r"^(?:Building configuration|Current configuration\s*:)", text, re.I
    ):
        return None
    return text


def normalize_object_paste(value: str) -> str:
    lines = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(text for line in lines if (text := cli_payload(line)) is not None)


class ObjectGroupSyntaxError(InvalidNetworkInput):
    def __init__(self, line: int, text: str, detail: str):
        self.line, self.rule, self.detail = line, text, detail
        super().__init__(f"Группы ACL: строка {line}: {detail}\nОбъект: {text[:300]}")


@dataclass(frozen=True)
class NetworkGroup:
    name: str
    networks: tuple[IPv4Network, ...]

    def matches(self, address: IPv4Address) -> bool:
        return any(address in network for network in self.networks)

    def match_text(self, address: IPv4Address, direction: str) -> str:
        network = next(network for network in self.networks if address in network)
        member = str(network.network_address) if network.prefixlen == 32 else str(network)
        return f"IP-группа {self.name} {direction}: {address} входит в {member}."


def _network(text: str) -> IPv4Network:
    words = text.split()
    if len(words) == 1 and words[0].lower() == "any":
        return IPv4Network("0.0.0.0/0")
    if len(words) == 2 and words[0].lower() == "host":
        return IPv4Network((int(ipv4_address(words[1])), 32))
    if len(words) not in (1, 2):
        raise InvalidNetworkInput("Нужен host IPv4, IPv4/префикс или IPv4 с маской подсети.")
    address = words[0]
    mask = words[1] if len(words) == 2 else None
    if mask is not None:
        if "/" in address:
            raise InvalidNetworkInput("Укажите маску один раз.")
        if mask.startswith("/"):
            address += mask
        else:
            # IPv4Network also accepts wildcard masks; IOS network groups do not.
            bits = int(ipv4_address(mask))
            inverse = bits ^ 0xFFFFFFFF
            if inverse & (inverse + 1):
                raise InvalidNetworkInput(
                    "В IP-группе нужна непрерывная маска подсети, не wildcard."
                )
            address += f"/{bits.bit_count()}"
    if "/" in address and not re.fullmatch(r"[0-9]{1,2}", address.split("/", 1)[1]):
        raise InvalidNetworkInput("После / нужен числовой префикс 0-32, не wildcard.")
    try:
        return IPv4Network(address, strict=False)
    except ValueError:
        raise InvalidNetworkInput(
            "Нужна подсеть IPv4 с корректной маской или префиксом 0-32."
        ) from None


@dataclass(frozen=True)
class GroupRef:
    kind: str
    name: str

    @property
    def header(self):
        return f"{HEADERS[self.kind]} {self.name}"


HEADERS = {
    "object-group": "object-group network",
    "addrgroup": "object-group ip address",
    "portgroup": "object-group ip port",
}
NX_HEADER = re.compile(
    r"(?:object-group\s+ip\s+(port|address)|ip(?:v4)?\s+(port|address)\s+object\s+group)\s+(\S+)",
    re.I,
)


def group_header(text: str) -> GroupRef | None:
    if match := GROUP_HEADER.fullmatch(text):
        return GroupRef("object-group", match[1])
    if match := NX_HEADER.fullmatch(text):
        kind = "portgroup" if (match[1] or match[2]).lower() == "port" else "addrgroup"
        return GroupRef(kind, match[3])
    return None


@dataclass(frozen=True)
class AddressGroup:
    name: str
    members: tuple[tuple[AddressCondition, str], ...]

    def matches(self, address):
        return any(test.matches(address) for test, _ in self.members)

    def match_text(self, address, direction):
        member = next(text for test, text in self.members if test.matches(address))
        return f"addrgroup {self.name} {direction}: {address} входит в {member}."


@dataclass(frozen=True)
class PortGroup:
    name: str
    members: tuple[tuple[PortCondition, str], ...]

    def matches(self, port):
        return any(test.matches(port) for test, _ in self.members)

    def match_text(self, port, direction):
        member = next(text for test, text in self.members if test.matches(port))
        return f"portgroup {self.name} {direction}: порт {port} соответствует {member}."


@dataclass
class GroupCatalog:
    networks: dict[str, NetworkGroup]
    nexus: dict[GroupRef, AddressGroup | PortGroup]


def _port_member(words):
    # A bare number is a convenience for manual lists, one port per line.
    if len(words) == 1:
        return PortCondition("eq", port_number(words[0]))
    op = words[0].lower()
    if op not in OPERATORS or len(words) != (3 if op == "range" else 2):
        raise InvalidNetworkInput("Укажите порт, eq/neq/lt/gt <порт> или range <от> <до>.")
    first = port_number(words[1])
    last = port_number(words[2]) if op == "range" else 0
    if op == "range" and first > last:
        raise InvalidNetworkInput("Начало диапазона портов больше конца.")
    return PortCondition(op, first, last)


def _address_member(words):
    if len(words) == 2 and words[0].lower() != "host":
        return AddressCondition(int(ipv4_address(words[0])), int(ipv4_address(words[1])))
    network = _network(" ".join(words))
    return AddressCondition(int(network.network_address), int(network.hostmask))


def parse_group_catalog(value: str) -> GroupCatalog:
    if len(value.encode("utf-8")) > 1_000_000 or len(value.splitlines()) > 10000:
        raise InvalidNetworkInput("Допускается до 10000 строк и 1 МБ текста групп.")
    members: dict[str, list[IPv4Network | tuple[str, int, str]]] = {}
    headers: dict[str, tuple[int, str]] = {}
    nx_members = {}
    nx_headers = {}
    sequences = set()
    current = None
    for line, raw in enumerate(value.splitlines(), 1):
        text = cli_payload(raw)
        if text is None or not text or text.startswith(("!", "#")):
            continue
        if text.lower() in ("exit", "end"):
            current = None
            continue
        try:
            if ref := group_header(text):
                if ref.kind != "object-group":
                    if ref in nx_members:
                        raise InvalidNetworkInput(f"Группа '{ref.name}' объявлена повторно.")
                    current = ref
                    nx_members[ref] = []
                    nx_headers[ref] = (line, text)
                    sequences.clear()
                    continue
                current = ref.name
                if current in members:
                    raise InvalidNetworkInput(f"Группа '{current}' объявлена повторно.")
                members[current] = []
                headers[current] = (line, text)
                continue
            if current is None:
                raise InvalidNetworkInput(
                    "Перед адресами укажите object-group network <имя> или object-group ip address <имя>, перед портами — object-group ip port <имя>."
                )
            if text.lower().startswith("description "):
                continue
            if isinstance(current, GroupRef):
                words = text.split()
                if len(words) > 1 and words[0].isascii() and words[0].isdigit():
                    seq = words.pop(0)
                    if len(seq) > 10 or not 1 <= int(seq) <= 4294967295 or int(seq) in sequences:
                        raise InvalidNetworkInput(
                            "Недопустимый или повторяющийся номер строки группы."
                        )
                    sequences.add(int(seq))
                    if current.kind == "portgroup" and words[0].lower() not in OPERATORS:
                        raise InvalidNetworkInput(
                            "После номера строки укажите оператор, например 10 eq 443."
                        )
                parse = _port_member if current.kind == "portgroup" else _address_member
                nx_members[current].append((parse(words), " ".join(words)))
            elif text.lower().startswith("group-object "):
                words = text.split()
                if len(words) != 2:
                    raise InvalidNetworkInput("Нужен group-object <имя вложенной группы>.")
                members[current].append((words[1], line, text))
            else:
                members[current].append(_network(text))
        except InvalidNetworkInput as error:
            raise ObjectGroupSyntaxError(line, text, str(error)) from None

    nexus = {}
    for ref, entries in nx_members.items():
        if not entries:
            line, text = nx_headers[ref]
            raise ObjectGroupSyntaxError(
                line, text, f"Группа '{ref.name}' пуста. Добавьте её состав."
            )
        group = PortGroup if ref.kind == "portgroup" else AddressGroup
        nexus[ref] = group(ref.name, tuple(entries))
    resolved: dict[str, NetworkGroup] = {}
    total_members = sum(map(len, nx_members.values()))
    # Iterative DFS avoids recursion limits and avoids a source x destination rule expansion.
    for root in members:
        if root in resolved:
            continue
        stack = [(root, 0)]
        active = {root}
        while stack:
            name, index = stack[-1]
            if not members[name]:
                line, text = headers[name]
                raise ObjectGroupSyntaxError(
                    line, text, f"Группа '{name}' пуста; добавьте её состав."
                )
            if index == len(members[name]):
                networks = dict.fromkeys(
                    network
                    for member in members[name]
                    for network in (
                        resolved[member[0]].networks if isinstance(member, tuple) else (member,)
                    )
                )
                if len(networks) > 10000:
                    line, text = headers[name]
                    raise ObjectGroupSyntaxError(
                        line, text, "Группа содержит более 10000 подсетей."
                    )
                resolved[name] = NetworkGroup(name, tuple(networks))
                total_members += len(networks)
                if total_members > 100000:
                    line, text = headers[name]
                    raise ObjectGroupSyntaxError(
                        line,
                        text,
                        "Слишком много объектов после раскрытия вложенных групп (100000).",
                    )
                active.remove(name)
                stack.pop()
                continue
            member = members[name][index]
            stack[-1] = (name, index + 1)
            if isinstance(member, tuple):
                child, line, text = member
                if child not in members:
                    raise ObjectGroupSyntaxError(line, text, f"Не задан состав группы '{child}'.")
                if child in active:
                    raise ObjectGroupSyntaxError(
                        line, text, f"Циклическое вложение группы '{child}'."
                    )
                if child not in resolved:
                    active.add(child)
                    stack.append((child, 0))
    return GroupCatalog(resolved, nexus)


def parse_object_groups(value: str) -> dict[str, NetworkGroup]:
    """Compatibility entry point for callers expecting an IOS network dictionary."""
    return parse_group_catalog(value).networks


def missing_groups(acls, definitions):
    """Offer references from active ACEs and nested IOS groups, even during editing."""
    refs = {}
    for value in acls:
        for line in value.splitlines():
            if not re.match(
                r"^\s*(?:access-list\s+\S+\s+)?(?:\d+\s+)?(?:permit|deny)\s+(?!object-group\b)\S+\s+",
                line,
                re.I,
            ):
                continue
            for kind, name in re.findall(
                r"(?<!\S)(object-group|portgroup|addrgroup)\s+(\S+)", line, re.I
            ):
                refs[GroupRef(kind.lower(), name)] = None
    defined = set()
    for raw in definitions.splitlines():
        line = cli_payload(raw) or ""
        if ref := group_header(line):
            defined.add(ref)
        elif nested := re.fullmatch(r"group-object\s+(\S+)", line, re.I):
            refs[GroupRef("object-group", nested[1])] = None
    return tuple(ref for ref in refs if ref not in defined)


def group_paste(value, ref):
    """Keep labelled blocks intact. Only label a bare list with the selected reference."""
    cleaned = normalize_object_paste(value)
    lines = [line for line in cleaned.splitlines() if not line.startswith(("!", "#"))]
    if not lines:
        raise InvalidNetworkInput("В буфере нет состава группы.")
    if any(group_header(line) for line in lines):
        return cleaned
    if not ref.name or re.search(r"\s", ref.name):
        raise InvalidNetworkInput("Для списка без заголовка укажите имя группы.")
    for raw in value.splitlines():
        command = re.fullmatch(
            r"(?:\S+[>#]\s*)?sh(?:ow)?\s+object-group\s+(\S+)", raw.strip(), re.I
        )
        if command and command[1] != ref.name:
            raise InvalidNetworkInput(f"В выводе имя {command[1]}, выбрана группа {ref.name}.")
    return f"{ref.header}\n{cleaned}"
