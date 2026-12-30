"""Loopback only. No router, workstation keys or real credentials needed."""

from contextlib import contextmanager
import json
import socket
import threading

import paramiko
import pytest

from mac_converter.cme_profiles import Profile, Profiles
from mac_converter.cme_ssh import ImportErrorCME, LIMITS, PAGING, SECTIONS, read_cme, snapshot

PHONES = """ephone-dn  2  dual-line
 number 31002
 name Test Phone
!
ephone 585
 mac-address 0200.0000.0001
 username example password REDACT
 type 7942
 button 1:2
!"""
BOUNDS = """voice register global
 max-dn 999
telephony-service
 max-ephones 50
 max-dn 200 dual-line"""
PIN = "SHA256:" + "a" * 43


@pytest.mark.parametrize(
    "host",
    ["", "https://example.test", "x y", "1.2.3.999", "user@host", "-test", "test\nname", "host:22"],
)
def test_profile_invalid_hosts(host):
    with pytest.raises(ValueError):
        Profile.from_fields(host, "22", "user")


@pytest.mark.parametrize("port", ["", "0", "65536", "22.0", "-22"])
def test_port(port):
    with pytest.raises(ValueError):
        Profile.from_fields("example.test", port, "user")


def test_profiles_rename_edit_pin_and_delete(tmp_path):
    p = Profile.from_fields("CME.Example.test.", "22", "user")
    q = Profile.from_fields("192.0.2.1", "2222", "admin", "Office")
    db = Profiles(tmp_path / "cme-ssh.json")
    db.replace(None, p, pin=PIN)
    assert not db.path.exists()
    db.replace(None, p, persist=True)
    db = Profiles(db.path)
    assert db.entries["cme.example.test"] == p
    assert db.pins[p.endpoint] == PIN
    assert set(json.loads(db.path.read_text())["profiles"][0]) == {
        "host",
        "port",
        "name",
        "username",
    }
    with pytest.raises(ValueError):
        db.replace(None, p, persist=True)
    with pytest.raises(ValueError):
        db.replace(p.title, p, persist=True, pin="changed")
    db.replace(p.title, q, persist=True)
    db = Profiles(db.path)
    assert db.entries == {"Office": q} and not db.pins
    db.delete("Office")
    assert Profiles(db.path).entries == {}


def test_snapshot_does_not_invent_limits_or_keep_secrets():
    result = snapshot(PHONES, "")
    assert result.max_dn is result.max_ephones is None
    assert "REDACT" not in result.text
    for partial in ("", "ephone 10", "ephone-dn 20", PHONES + "\n% Invalid input"):
        with pytest.raises(ImportErrorCME):
            snapshot(partial, BOUNDS)


class IOS(paramiko.ServerInterface):
    def __init__(self, mode):
        self.mode = mode
        self.commands = []
        self.auth = []
        self.ready = threading.Event()
        self.key = paramiko.ECDSAKey.generate()
        self.user_key = paramiko.ECDSAKey.generate()

    def get_allowed_auths(self, username):
        return "keyboard-interactive" if self.mode == "interactive" else "password,publickey"

    def check_auth_password(self, username, password):
        if self.mode == "interactive":
            return paramiko.AUTH_FAILED
        self.auth.append("password")
        return paramiko.AUTH_SUCCESSFUL if password == "sample-password" else paramiko.AUTH_FAILED

    def check_auth_interactive(self, username, submethods):
        return paramiko.InteractiveQuery("TACACS+", "", ("Password:", False))

    def check_auth_interactive_response(self, responses):
        self.auth.append("interactive")
        return (
            paramiko.AUTH_SUCCESSFUL if responses == ["sample-password"] else paramiko.AUTH_FAILED
        )

    def check_auth_publickey(self, username, key):
        self.auth.append("publickey")
        return paramiko.AUTH_SUCCESSFUL if key == self.user_key else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return (
            paramiko.OPEN_SUCCEEDED
            if kind == "session"
            else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        )

    def check_channel_pty_request(self, *args):
        return True

    def check_channel_shell_request(self, channel):
        self.ready.set()
        return True

    def serve(self, listener):
        try:
            sock, _ = listener.accept()
            with sock, paramiko.Transport(sock) as session:
                session.add_server_key(self.key)
                session.start_server(server=self)
                ch = session.accept(4)
                if ch is None or not self.ready.wait(3):
                    return
                ch.settimeout(4)
                ch.sendall(
                    b"Authorized access only\r\nR-CME>"
                    if self.mode == "user"
                    else b"Welcome\r\nR-CME#"
                )
                with ch.makefile("rb") as stream:
                    for raw in stream:
                        cmd = raw.decode().strip()
                        self.commands.append(cmd)
                        if self.mode == "eof":
                            ch.sendall(b"ephone 100\r\n")
                            return
                        response = {PAGING: "", SECTIONS: PHONES, LIMITS: BOUNDS}[cmd]
                        if self.mode == "denied" and cmd == SECTIONS:
                            response = "% Authorization failed."
                        if self.mode == "paged":
                            response = "--More--"
                        ch.sendall(
                            (cmd + "\r\n" + response.replace("\n", "\r\n") + "\r\nR-").encode()
                        )
                        ch.sendall(b"CME#")
        except (EOFError, OSError, paramiko.SSHException):
            pass


@contextmanager
def local_ios(mode):
    ios = IOS(mode)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        thread = threading.Thread(target=ios.serve, args=(listener,), daemon=True)
        thread.start()
        try:
            yield ios, Profile("127.0.0.1", listener.getsockname()[1], "test")
        finally:
            thread.join(6)
            assert not thread.is_alive()


@pytest.mark.parametrize("mode", ["normal", "interactive", "key", "test"])
def test_read_only_session(mode, tmp_path):
    with local_ios(mode) as (ios, p):

        def confirm(algorithm, pin):
            assert not ios.auth and pin == ios.key.fingerprint
            return True

        key = ""
        password = "sample-password"
        if mode == "key":
            key = str(tmp_path / "test-key")
            ios.user_key.write_private_key_file(key, password=password)
        pin, result = read_cme(
            p, password, key, None, confirm, threading.Event(), test=mode == "test"
        )
        assert pin == ios.key.fingerprint and len(ios.auth) == 1
        if mode == "test":
            assert not ios.commands and result is None
        else:
            assert ios.commands == [PAGING, SECTIONS, LIMITS]
            assert result.max_dn == 200 and result.max_ephones == 50
            assert "REDACT" not in result.text
            assert "ephone 585" in result.text


@pytest.mark.parametrize(
    "mode,match",
    [
        ("user", "Router#"),
        ("denied", "TACACS"),
        ("eof", "прервал|Ошибка SSH"),
        ("paged", "листания|отклонил"),
        ("reject", "не подтверждён"),
        ("changed", "изменился"),
        ("bad", "Вход отклонён"),
    ],
)
def test_fail_closed(mode, match):
    with local_ios(mode) as (ios, p):
        with pytest.raises(ImportErrorCME, match=match):
            read_cme(
                p,
                "wrong" if mode == "bad" else "sample-password",
                "",
                PIN if mode == "changed" else None,
                lambda *_: mode != "reject",
                threading.Event(),
            )
        assert len(ios.auth) == (0 if mode in ("reject", "changed") else 1)
        assert not ios.commands or ios.commands == [PAGING, SECTIONS, LIMITS][: len(ios.commands)]
