import tkinter as tk

import pytest

from mac_converter.acl import interface_report, make_flow
from mac_converter.acl_objects import (
    GroupRef,
    ObjectGroupSyntaxError,
    group_paste,
    missing_groups,
    parse_group_catalog,
)
from mac_converter.network import InvalidNetworkInput

IN = "IPV4 ACL IN\n10 permit tcp addrgroup Clients any portgroup WEB\n20 deny ip any any"
OUT = "ip access-list OUT\n10 permit tcp any portgroup WEB addrgroup Clients established"
CLIENTS = "object-group ip address Clients\n10 192.0.2.0 0.1.0.255"
WEB = "object-group ip port WEB\n10 eq https\n20 range 8000 8099"
FLOW = make_flow("192.0.2.10", "198.51.100.20", "TCP", "53000", "443")


@pytest.mark.parametrize(
    "source,port,expected",
    [
        ("192.0.2.10", 443, True),
        ("192.1.2.10", 8000, True),
        ("192.0.2.10", 8099, True),
        ("192.0.2.10", 7999, False),
        ("192.0.2.10", 8100, False),
        ("192.0.3.10", 443, False),
    ],
)
def test_named_nexus_groups_both_directions(source, port, expected):
    flow = make_flow(source, "198.51.100.20", "TCP", "53000", str(port))
    report = interface_report(IN, OUT, flow, object_group_value=WEB + "\n" + CLIENTS)
    assert report.request.allowed is report.response.allowed is expected
    assert report.request.rule.sequence == (10 if expected else 20)
    if expected:
        assert "addrgroup Clients источника" in report.request.reason
        assert "portgroup WEB источника" in report.response.reason
        assert str(port) in report.response.reason
    else:
        assert report.response.rule is None


@pytest.mark.parametrize(
    "member,expected",
    [
        ("443", True),
        ("eq 443", True),
        ("lt 443", False),
        ("gt 442", True),
        ("neq 443", False),
        ("neq 80", True),
        ("range 443 443", True),
    ],
)
def test_groups_are_typed_and_case_sensitive(member, expected):
    refs = "object-group network WEB\nany\nobject-group ip address WEB\n10 host 192.0.2.10\n"
    for name in ("web", "WEB"):
        definitions = refs + f"object-group ip port {name}\n{member}"
        result = interface_report(
            IN.replace("Clients", "WEB"), "", FLOW, object_group_value=definitions
        )
        assert result.request.allowed is (expected if name == "WEB" else None)


@pytest.mark.parametrize(
    "member",
    [
        "",
        "eq 65536",
        "eq -1",
        "eq 22 extra",
        "range 4 3",
        "10 eq 80\n10 eq 443",
        "80 443",
        "10 gt 443 1",
        "10 eq 443\nbad",
        "20 eq http\nobject-group ip port WEB\n80",
    ],
)
def test_bad_definition_is_never_partially_applied(member):
    with pytest.raises(ObjectGroupSyntaxError):
        parse_group_catalog("object-group ip port WEB\n" + member)


def test_missing_groups_respect_other_conditions_and_known_missing_port():
    assert (
        interface_report(
            IN, "", FLOW, object_group_value=WEB.replace("https", "22")
        ).request.allowed
        is False
    )
    assert (
        interface_report(
            IN, "", FLOW, object_group_value=CLIENTS.replace("192.", "198.")
        ).request.allowed
        is False
    )
    assert interface_report(IN, "", FLOW, object_group_value=CLIENTS).request.allowed is None
    flow = make_flow("192.0.2.10", "198.51.100.20", "UDP", "", "53")
    result = interface_report(
        "IPV4 ACL X\npermit udp any portgroup WEB any eq 53", "", flow, object_group_value=WEB
    )
    assert result.request.allowed is None and "порт источника" in result.request.reason


def test_catalog_paste_by_name_and_nested_references():
    ref = GroupRef("portgroup", "WEB")
    assert (
        group_paste("edge# show object-group WEB\n10 eq 443\nedge#", ref)
        == ref.header + "\n10 eq 443"
    )
    assert group_paste(WEB + "\n" + CLIENTS, ref) == WEB + "\n" + CLIENTS
    with pytest.raises(InvalidNetworkInput):
        group_paste("edge#show object-group different\n10 eq 22", ref)
    refs = missing_groups(
        [IN, OUT, "10 remark portgroup IGNORE\n! addrgroup X"],
        CLIENTS + "\nobject-group network A\ngroup-object B",
    )
    assert refs == (ref, GroupRef("object-group", "B"))


def wait_prompt(app):
    done = tk.BooleanVar(app.root, False)
    app.root.after(650, done.set, True)
    app.root.wait_variable(done)
    app.root.update()


@pytest.mark.gui
def test_prompt_append_multiple_named_groups_and_recalculate(app):
    app.select_tool(4)
    app._set_acl_text(0, IN)
    app._set_acl_text(1, OUT)
    app._acl_flow_update()
    wait_prompt(app)
    assert app.acl_objects_window is not None
    assert app.acl_object_name.get() == "Clients"
    assert len(app.acl_missing) == 2
    for raw, remaining in [(CLIENTS, 1), ("10 eq 443\n20 eq 8443", 0)]:
        app.root.clipboard_clear()
        app.root.clipboard_append(raw)
        app.acl_paste_group_button.invoke()
        app.root.update()
        assert len(app.acl_missing) == remaining
    assert not app.acl_objects_error.get()
    assert "запрос и ответ разрешены" in app.acl_conclusion.get()
    assert "portgroup WEB" in app.acl_output.get("1.0", "end-1c")


@pytest.mark.gui
def test_prompt_dismissal_and_unrelated_ace_do_not_steal_focus(app):
    app.select_tool(4)
    app._set_acl_text(0, IN)
    app._set_acl_text(1, "")
    app.acl_protocol.set("UDP")
    assert app._acl_prompt_job is None
    app.acl_protocol.set("TCP")
    wait_prompt(app)
    # Synthetic key events follow the desktop's actual keyboard focus on Windows.
    field = app.acl_objects_editor.text
    field.focus_force()
    app.root.update()
    assert field.focus_get() is field
    field.event_generate("<Escape>")
    app.root.update()
    app.acl_destination_port.set("80")
    assert app._acl_prompt_job is None and app.acl_objects_window is None
    app.acl_absent[0].set(True)
    assert not app.acl_missing
    app.acl_objects_button.invoke()
    assert app.acl_objects_window is not None


def test_standalone_port_reference_and_source_group_mismatch():
    rule = "permit tcp any portgroup Source any portgroup WEB"
    result = interface_report(
        rule, "", FLOW, object_group_value="object-group ip port Source\n10 eq 123"
    )
    assert result.request.allowed is False
    result = interface_report(
        rule,
        "",
        FLOW,
        object_group_value=WEB + "\nobject-group ip port Source\n10 range 1024 65535",
    )
    assert result.request.allowed is True
