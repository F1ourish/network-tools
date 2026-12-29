"""Address and transport predicates shared by rules and object groups."""

from dataclasses import dataclass
from ipaddress import IPv4Address
import re

from .network import InvalidNetworkInput

PORTS = {
    "ftp-data": 20,
    "ftp": 21,
    "ssh": 22,
    "telnet": 23,
    "smtp": 25,
    "domain": 53,
    "bootps": 67,
    "bootpc": 68,
    "tftp": 69,
    "www": 80,
    "http": 80,
    "pop3": 110,
    "ntp": 123,
    "imap": 143,
    "snmp": 161,
    "snmptrap": 162,
    "bgp": 179,
    "https": 443,
    "isakmp": 500,
    "syslog": 514,
    "ldaps": 636,
    "non500-isakmp": 4500,
}
OPERATORS = {"eq", "neq", "lt", "gt", "range"}


def port_number(text: str) -> int:
    if text.lower() in PORTS:
        return PORTS[text.lower()]
    if re.fullmatch(r"[0-9]{1,5}", text) and int(text) <= 65535:
        return int(text)
    raise InvalidNetworkInput(f"Порт '{text}': нужен номер 0-65535 или поддерживаемое имя сервиса.")


@dataclass(frozen=True)
class AddressCondition:
    base: int = 0
    wildcard: int = 0xFFFFFFFF

    def matches(self, address: IPv4Address) -> bool:
        return not ((int(address) ^ self.base) & (self.wildcard ^ 0xFFFFFFFF))


@dataclass(frozen=True)
class PortCondition:
    operator: str
    first: int
    last: int = 0
    additional: tuple[int, ...] = ()

    def matches(self, port: int) -> bool:
        if self.operator == "eq":
            return port == self.first or port in self.additional
        if self.operator == "neq":
            return port != self.first and port not in self.additional
        if self.operator == "lt":
            return port < self.first
        if self.operator == "gt":
            return port > self.first
        return self.first <= port <= self.last
