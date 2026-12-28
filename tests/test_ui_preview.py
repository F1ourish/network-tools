"""Regression cases for short reports, display state and navigation."""

import pytest

from mac_converter.acl import interface_report, make_flow
from mac_converter.cme import lookup_results, parse_config
from mac_converter.cme_gui import EXAMPLE_CONFIG


def test_separate_direction_answers_and_context():
    flow = make_flow("192.0.2.1", "198.51.100.1", "TCP", "50100", "443")
    report = interface_report(
        "20 deny ip any any", "10 permit ip any any", flow, interface_at_source=False
    )
    assert report.overview() == [
        ("Запрос  ·  ACL out  ·  seq 10", "Разрешён", "good"),
        ("Ответ  ·  ACL in  ·  seq 20", "Заблокирован", "bad"),
    ]
    assert "стороны назначения" in report.brief()
    assert "seq 20 — заблокирован" in report.brief()


def test_absent_unchecked_implicit_and_indeterminate_are_distinct():
    flow = make_flow("192.0.2.1", "198.51.100.1", "TCP", "", "443")
    blank = interface_report("", "", flow, inbound_absent=True)
    assert [r[1] for r in blank.overview()] == ["Без ACL", "Не проверен"]
    neither = interface_report("permit tcp any eq 49999 any", "permit udp any any", flow)
    assert [r[1] for r in neither.overview()] == ["Не хватает данных", "Неявный deny"]
    assert "Неизвестен порт источника" in neither.brief()


def test_cme_shortreport_follows_button_not_section_id():
    full, pages, brief = lookup_results(parse_config(EXAMPLE_CONFIG), "585")
    assert pages == 1 and "31085" in full
    assert "ephone 585 · MAC 0011.2233.4455 — DN 85 · номер 31085" in brief
    assert "DN 585" not in brief


@pytest.mark.gui
def test_layout_preserves_state_and_theme(app):
    app.input_value.set("aabb.ccdd.eeff")
    # Tk's default maximum size may be smaller than the wide layout on CI.
    scale = max(1, app.root.winfo_fpixels("1i") / 96)
    width, height = round(1200 * scale), round(830 * scale)
    app.root.maxsize(width + 100, height + 100)
    app.root.geometry(f"{width}x{height}")
    app.root.update()
    assert app.root.winfo_width() >= 1090 * scale
    assert app.workspace.rail.winfo_ismapped()
    app.workspace.buttons[1][1].invoke()
    app.root.update()
    assert app.notebook.index("current") == 1
    app.toggle_theme()
    app.root.update()
    assert app.workspace.rail.cget("bg") == "#142239"
    app.root.geometry("820x610")
    app.root.update()
    assert not app.workspace.rail.winfo_ismapped()
    assert app.workspace.switcher.winfo_ismapped()
    app.workspace.switcher.current(0)
    app.workspace.switcher.event_generate("<<ComboboxSelected>>")
    app.root.update()
    assert app.result.get() == "aa:bb:cc:dd:ee:ff"
    assert not app.workspace.brief.winfo_ismapped()


@pytest.mark.gui
def test_mac_alternatives_and_focus(app):
    app.input_value.set("0011.2233.aabb")
    assert app.input_entry.tk_focusNext() == app.format_buttons["cisco"]
    app.mac_copies["hyphen"].invoke()
    assert app.root.clipboard_get() == "00-11-22-33-aa-bb"
    assert app.result.get() == "00:11:22:33:aa:bb"
    app.uppercase.set(True)
    assert app.mac_values["plain"].get() == "00112233AABB"
    app.input_value.set("bad")
    assert all(not v.get() for v in app.mac_values.values())
    assert all(b.instate(["disabled"]) for b in app.mac_copies.values())


@pytest.mark.gui
def test_copy_brief_and_clear_on_invalid_input(app):
    app.select_tool(1)
    app.root.update()
    app.ipv4_address.set("203.0.113.91/31")
    app.root.focus_force()
    app.root.event_generate("<Control-Shift-B>")
    app.root.update()
    assert "203.0.113.90/31" in app.root.clipboard_get()
    assert "Двоичная" not in app.root.clipboard_get()
    assert len(app.bits.find_all()) == 34
    app.ipv4_address.set("1234")
    assert not app.bits.find_all()
    assert app.workspace.brief.instate(["disabled"])
    app.root.clipboard_clear()
    app.root.clipboard_append("sentinel")
    app.copy_brief()
    assert app.root.clipboard_get() == "sentinel"
    app.ipv4_address.set("0.0.0.0/0")
    assert "Весь IPv4" in app.briefs[1]


@pytest.mark.gui
def test_acl_highlight_and_link_follow_side_and_clear(app):
    app.select_tool(4)
    app.root.update()
    app._set_acl_text(0, "permit ip any any")
    app._set_acl_text(1, "10 deny ip any any")
    app._acl_flow_update()
    app.root.update()
    assert app.acl_inputs[1].tag_ranges("deny_line")
    app.acl_interface.set("Со стороны назначения")
    assert app.acl_stats.rows[0][1] == "Заблокирован"
    app.root.focus_force()
    app.acl_stats.cells[0][2].event_generate("<Button-1>")
    app.root.update()
    assert app.root.focus_get() == app.acl_inputs[1]
    app.acl_inputs[1].insert("end", "\ninvalid")
    app.root.update()
    assert not app.acl_matches
    assert not app.briefs[4]
    assert not app.acl_inputs[1].tag_ranges("deny_line")


@pytest.mark.gui
def test_routes_highlight_ties_and_limit_summary(app):
    app.routes_input.delete("1.0", "end")
    app.routes_input.insert(
        "1.0", "\n".join(f"10.20.30.0/24 via {i}" for i in range(7)) + "\n0.0.0.0/0 default"
    )
    app.root.update()
    assert len(app.routes_output.tag_ranges("win")) == 14
    assert "Ещё 2" in app.briefs[3] and "default" not in app.briefs[3]
    assert "default" in app.routes_output.get("1.0", "end")
    app.routes_expand_button.invoke()
    app.root.update()
    assert len(app._text_windows[app.routes_output].text.tag_ranges("win")) == 14
    app.route_address.set("x")
    assert not app.briefs[3]


@pytest.mark.gui
def test_mtu_and_arp_summaries_do_not_reuse_previous_answers(app):
    app.mtu_profile.set("WireGuard")
    assert "1440" in app.briefs[2] and "1400" in app.briefs[2]
    app.mtu_value.set("abc")
    assert not app.briefs[2]
    app.free_ip_example()
    app._free_ip_update()
    assert "250" in app.briefs[6] and "192.0.2.3" in app.briefs[6]
    app.free_ip_check_value.set("192.0.2.33")
    assert "Исключён" in app.briefs[6]
    app.free_ip_check_value.set("bad")
    assert "Исключён" not in app.briefs[6]
    app.free_ip_exclusions.set(".5")
    assert not app.briefs[6]


@pytest.mark.gui
def test_no_stale_cme_or_secret_and_callback_cleanup(app):
    app.cme_example()
    app._cme_parse()
    assert "31085" in app.briefs[7]
    app.cme_query.set("")
    assert not app.briefs[7]
    app.select_tool(5)
    app.root.update()
    app.generate_password()
    assert app.password_result.get()
    assert 5 not in app.briefs and not app.workspace.brief.winfo_ismapped()
    app.root.report_callback_exception(RuntimeError, RuntimeError("details"), None)
    assert not any(app.briefs.values())
    assert not app.password_result.get()


def test_windows_icon_contains_all_declared_sizes(tmp_path):
    from PIL import Image
    from mac_converter.appearance import ICON_SIZES, write_ico

    target = tmp_path / "NetworkTools.ico"
    write_ico(target)
    with Image.open(target) as ico:
        assert ico.ico.sizes() == {(n, n) for n in ICON_SIZES}
        for size in ico.ico.sizes():
            frame = ico.ico.getimage(size)
            assert frame.size == size
            assert frame.getpixel((0, 0))[3] < 60
            assert frame.getextrema()[1][1] > 170


@pytest.mark.gui
def test_texture_switch_keeps_inputs_and_results(app):
    app.select_tool(4)
    app.root.update()
    before = app.briefs[4]
    assert before
    for theme, label in (("linen", "Лён"), ("graphite", "Графит"), ("day", "Дневная")):
        app.theme_selector.set(label)
        app.theme_selector.event_generate("<<ComboboxSelected>>")
        app.root.update()
        assert app.theme.get() == app.settings.load() == theme
        header = app.workspace.header
        assert (header.photo is not None) == (theme != "day")
        if header.photo:
            assert header.photo.width() == header.winfo_width()
            assert len({header.photo.get(x, 0) for x in range(24)}) >= 2
        assert app.briefs[4] == before
    app.set_theme("linen")
    app.toggle_theme()
    assert app.theme.get() == "graphite"
    app.toggle_theme()
    assert app.theme.get() == "linen"


@pytest.mark.gui
def test_nexus_paste_pending_and_return_highlighting(app):
    app.select_tool(4)
    app.root.update()
    app.root.clipboard_clear()
    app.root.clipboard_append(
        "edge# sh ip access-lists\nIPV4 ACL WEB\n  10 permit tcp any any portgroup WEBPORTS\n  20 deny ip any any"
    )
    app._paste(app.acl_inputs[0], replace=True)
    app._set_acl_text(1, "IPV4 ACL RETURN\n10 permit tcp 198.51.100.0/24 any established")
    app.root.update()
    app._acl_flow_update()
    assert app.acl_stats.rows[0][1] == "Не хватает данных"
    assert app.acl_inputs[0].tag_ranges("pending_line")
    assert app.acl_stats.rows[1][1] == "Разрешён"
    assert "portgroup WEBPORTS" in app.briefs[4]
    app.acl_protocol.set("UDP")
    assert app.acl_stats.rows[0][1] == "Заблокирован"
    assert app.acl_stats.rows[1][1] == "Неявный deny"
    assert not app.acl_inputs[0].tag_ranges("pending_line")
