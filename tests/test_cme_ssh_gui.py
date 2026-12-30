import time
from threading import Event

import pytest

from mac_converter import cme_ssh_dialog as dialog
from mac_converter.cme_ssh import ImportErrorCME, snapshot

pytestmark = pytest.mark.gui

SAMPLE = snapshot(
    "ephone-dn 10 dual-line\n number 1234\nephone 301\n button 1:10\n",
    "telephony-service\n max-ephones 40\n max-dn 200",
)
PIN = "SHA256:" + "a" * 43


def fill(d, **fields):
    for field, value in fields.items():
        d.entries[field].delete(0, "end")
        d.entries[field].insert(0, value)


def wait(app, d):
    deadline = time.monotonic() + 5
    while d.cancel is not None and time.monotonic() < deadline:
        app.root.update()
        time.sleep(0.01)
    assert d.cancel is None
    app.root.update()


def open_form(app):
    app.select_tool(7)
    app.root.update()
    app.cme_ssh_button.invoke()
    app.root.update()
    return app.cme_ssh_dialog


def test_profile_ssh_update_clear_and_manual_edit(app, monkeypatch):
    def success(profile, password, key_path, expected, confirm, cancel, *, test):
        assert password == "test-only"
        assert expected == PIN or confirm("ecdsa", PIN)
        return PIN, None if test else SAMPLE

    monkeypatch.setattr(dialog, "read_cme", success)
    monkeypatch.setattr(dialog.messagebox, "askyesno", lambda *a, **kw: True)
    d = open_form(app)
    assert d.entries["port"].get() == "22"
    fill(d, host="cme.test", username="test", password="test-only")
    d.persist.set(True)
    d.cache.set(True)
    d.test_button.invoke()
    wait(app, d)
    assert "Вход выполнен" in d.status.cget("text")
    assert app.cme_config is None and d.selected == "cme.test"
    assert "test-only" not in app.cme_profiles.path.read_text()
    d.load_button.invoke()
    wait(app, d)
    assert app.cme_ssh_dialog is None
    assert app.cme_config.max_ephones == 40
    assert (app.cme_first.get(), app.cme_last.get()) == ("1", "200")
    assert "cme.test" in app.cme_notice.get()
    app.cme_refresh_button.invoke()
    wait(app, app.cme_ssh_dialog)
    d = open_form(app)
    assert d.entries["password"].get() == "test-only"
    fill(d, host="new.test", name="Office", port="2222")
    assert not d.entries["password"].get()
    d.save_button.invoke()
    assert list(app.cme_profiles.entries) == ["Office"]
    d.remove.invoke()
    assert not app.cme_profiles.entries
    d.destroy()
    app.cme_config_input.insert("end", "\n!")
    app.root.update()
    assert app.cme_source is None and not app.cme_refresh_button.winfo_ismapped()


def test_auth_error_and_cancel_preserve_previous_input(app, monkeypatch):
    def fail(*args, **kw):
        raise ImportErrorCME("Отказ")

    monkeypatch.setattr(dialog, "read_cme", fail)
    monkeypatch.setattr(dialog.messagebox, "askyesno", lambda *a, **kw: True)
    app.cme_example()
    d = open_form(app)
    old = app.cme_config
    fill(d, host="cme.test", username="user", password="sample")
    d.load_button.invoke()
    wait(app, d)
    assert d.status.cget("text") == "Отказ" and app.cme_config is old
    assert d.entries["password"].get() == ""
    assert not app.cme_profiles.path.exists()
    done = Event()

    def slow(*args, **kw):
        args[5].wait(2)
        done.set()
        return PIN, SAMPLE

    monkeypatch.setattr(dialog, "read_cme", slow)
    fill(d, password="changed")
    d.load_button.invoke()
    d.destroy()
    assert done.wait(3)
    app.root.update()
    assert app.cme_config is old


def test_ssh_limits_and_extension_ranges_are_independent(app):
    from mac_converter.cme import PAIR_RESOURCE
    from mac_converter.cme_profiles import Profile

    app.select_tool(7)
    app.cme_mode.set("free")
    app.cme_free_kind.set("Телефонные номера")
    app.cme_first.set("31001")
    app.cme_last.set("31050")
    app.apply_cme_snapshot(Profile("cme.test", 22, "test"), SAMPLE)
    app.root.update()
    assert (app.cme_first.get(), app.cme_last.get()) == ("31001", "31050")
    app.cme_free_kind.set(PAIR_RESOURCE)
    assert (app.cme_first.get(), app.cme_last.get()) == ("1", "200")
    assert app.cme_config.max_ephones == 40
    app.cme_first.set("100")
    app.cme_free_kind.set("Телефонные номера")
    assert (app.cme_first.get(), app.cme_last.get()) == ("31001", "31050")
    app.cme_free_kind.set(PAIR_RESOURCE)
    assert (app.cme_first.get(), app.cme_last.get()) == ("100", "200")
