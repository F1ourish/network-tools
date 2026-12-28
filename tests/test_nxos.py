"""Public fixtures use documentation networks only."""

import pytest

from mac_converter.acl import (
    AclSyntaxError,
    evaluate_acl,
    interface_report,
    make_flow,
    normalize_acl_paste,
    parse_acl,
)


def decide(text, proto="TCP", port="443", src="192.0.2.1", ack=False):
    flow = make_flow(src, "198.51.100.10", proto, "52000", port, ack)
    d = evaluate_acl(parse_acl(text), flow)
    return d.allowed, d.rule.sequence if d.rule else None


@pytest.mark.parametrize(
    "src,port,expected",
    [
        ("192.0.2.0", "8000", (True, 10)),
        ("192.0.2.3", "8099", (True, 10)),
        ("192.0.2.4", "8099", (False, 20)),
        ("192.0.2.1", "7999", (False, 20)),
        ("192.0.2.1", "8100", (False, 20)),
    ],
)
def test_nexus_prefix_and_range(src, port, expected):
    text = normalize_acl_paste(
        "sw# sh ip access-lists\nIPV4 ACL 42\n"
        "  10 permit udp 192.0.2.0/30 198.51.100.10/32 range 8000 8099\n"
        "  20 deny ip 0.0.0.0/0 any log"
    )
    assert decide(text, "UDP", port, src) == expected


def test_unresolved_portgroup_blocks_only_a_possible_first_match():
    text = (
        "IPV4 ACL EXAMPLE\n10 permit tcp any any established\n"
        "20 permit tcp 192.0.2.0/24 any portgroup Web\n30 deny ip any any"
    )
    assert decide(text) == (None, 20)
    assert decide(text, ack=True) == (True, 10)
    assert decide(text, "UDP") == (False, 30)
    assert decide(text, src="203.0.113.1") == (False, 30)
    assert decide("IPV4 ACL A\n10 deny tcp any portgroup Clients any eq 22") == (False, None)
    flow = make_flow("192.0.2.1", "198.51.100.10", "TCP", "52000", "443")
    report = interface_report(text, text, flow)
    assert "portgroup Web" in report.brief()
    assert report.overview()[0][1] == "Не хватает данных"
    assert report.response.allowed is True


@pytest.mark.parametrize(
    "rule",
    [
        "permit ip 192.0.2.0/33 any",
        "permit ip 192.0.2.0/255.255.0.0 any",
        "permit ip 192.0.2.0/-1 any",
        "permit ip 192.0.2.0/24 any fragments",
        "permit tcp any any portgroup",
        "IPV4 ACL SECOND\npermit ip any any",
        "access-list 101 permit ip any any",
        "ip access-list extended EXAMPLE\npermit ip any any",
    ],
)
def test_nexus_invalid_and_mixed_syntax(rule):
    with pytest.raises(AclSyntaxError):
        parse_acl("IPV4 ACL EXAMPLE\n" + rule)


def test_nexus_wildcard_and_implicit_deny():
    acl = "IPV4 ACL SAMPLE\n10 permit ip 192.0.2.0 0.1.0.255 any"
    assert decide(acl, src="192.1.2.25") == (True, 10)
    assert decide(acl, src="192.0.3.25") == (False, None)
