import pytest

pytestmark = pytest.mark.gui


def load(app):
    app.select_tool(7)
    app.cme_example()
    app.cme_mode.set("free")
    app.cme_first.set("78")
    app.cme_last.set("85")
    app.root.update()


def click(app, table, column, tag=78, state=0):
    item = next(i for i in table.get_children() if str(table.item(i, "values")[0]) == str(tag))
    table.see(item)
    app.root.update()
    x, y, w, h = table.bbox(item, column)
    table.event_generate("<ButtonPress-1>", x=x + w // 2, y=y + h // 2, state=state)
    table.event_generate("<ButtonRelease-1>", x=x + w // 2, y=y + h // 2, state=state)
    app.root.update()
    return app.cme_dialog


def test_new_phone_from_table_and_copy(app):
    load(app)
    assert click(app, app.cme_table, "number", state=4) is None
    d = click(app, app.cme_table, "mac")
    v = d.fields
    assert v["phone"].get() == v["dn"].get() == "78"
    assert d.copy_button.instate(["disabled"])
    assert not d.forward.winfo_ismapped() and not d.speed.winfo_ismapped()
    v["number"].set("31086")
    v["mac"].set("02-00-00-00-00-01")
    v["name"].set("Test User")
    assert v["label"].get() == "31086" and v["description"].get() == "Test User"
    v["label"].set("Desk")
    v["number"].set("31087")
    assert v["label"].get() == "Desk" and v["dn_description"].get() == "31087"
    v["dn"].set("92")
    d.flags["forward"].set(True)
    d.flags["speed"].set(True)
    v["model"].set("7962")
    v["count"].set("2")
    app.root.update()
    assert d.forward.winfo_ismapped() and d.controls["dest2"].winfo_ismapped()
    v["no_answer"].set("31088")
    v["dest1"].set("31001")
    v["dest2"].set("31002")
    d.copy_button.invoke()
    text = app.root.clipboard_get()
    assert text == d.preview.get("1.0", "end-1c")
    assert "button 1:92" in text and "speed-dial 2 31002" in text
    assert "call-forward noan 31088 timeout 15" in text and "telephony-service" not in text
    d.flags["always"].set(True)
    v["always"].set("31089")
    assert "call-forward all 31089" in d.refresh() and "noan" not in d.refresh()
    d.flags["forward"].set(False)
    d.flags["speed"].set(False)
    assert "speed-dial" not in d.refresh() and "call-forward" not in d.refresh()
    v["dn"].set("85")
    d.copy()
    assert not d.preview.get("1.0", "end-1c") and app.root.clipboard_get() == text
    d.destroy()
    assert app.cme_dialog is None and d.preview not in app._plain_text_widgets


def test_partial_pair_expanded_and_stale_snapshot(app):
    load(app)
    app.open_cme_report()
    app.root.update()
    d = click(app, app.cme_expanded_view.table, "dn", 85)
    assert d.fields["phone"].get() == "85" and d.fields["dn"].get() == ""
    d._next("dn")
    assert d.fields["dn"].get() == "78"
    d.fields["number"].set("31090")
    d.fields["mac"].set("020000000012")
    assert d.refresh()
    app.clear_cme_config()
    assert not d.refresh() and d.copy_button.instate(["disabled"])
    d.destroy()
    app.close_cme_report()
