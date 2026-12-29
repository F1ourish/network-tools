import pytest
from mac_converter.mtu import MtuOptions, calculate_mtu
from mac_converter.network import InvalidNetworkInput


def calculate(**kwargs):
    return calculate_mtu(MtuOptions(**kwargs))


@pytest.mark.parametrize(
    "group,client,server",
    [
        ("X25519", 42, 40),
        ("X25519MLKEM768", 1226, 1128),
        ("SecP256r1MLKEM768", 1259, 1161),
        ("SecP384r1MLKEM1024", 1675, 1673),
    ],
)
def test_tls_sizes_are_record_and_handshake_costs_only(group, client, server):
    calc = calculate(tls_group=group, tcp_options=12)
    estimate = calc.tls_estimate()
    assert (calc.inner_mtu, calc.mss, calc.frame) == (1500, 1460, 1518)
    assert (estimate.client_extension, estimate.server_extension) == (client, server)
    assert estimate.client_hello == client + 300
    assert estimate.segments == (1 if group == "X25519" else 2)
    assert estimate.application == 1426
    assert group in calc.copy_text()


def test_tls_segment_boundary_and_jumbo_record_limit():
    assert calculate(tls_group="X25519MLKEM768", hello_base=234).tls_estimate().segments == 1
    assert calculate(tls_group="X25519MLKEM768", hello_base=235).tls_estimate().segments == 2
    assert calculate(tls_group="X25519MLKEM768", size=20000).tls_estimate().application == 16384


def test_geneve_and_mpls_round_trip_with_two_inner_tags():
    result = calculate(profile="geneve", geneve_options=12, inner_tags=2, mpls_labels=2, outer_ip=6)
    assert (result.frame, result.inner_mtu, result.mss) == (1526, 1410, 1370)
    by_frame = calculate(size=1526, basis="frame", mpls_labels=2)
    assert by_frame.inner_mtu == 1500
    assert calculate(size=1500, basis="payload", mpls_labels=2, pppoe=True).inner_mtu == 1484


def test_df_changes_outcome_not_header_size():
    for df, phrase in [(True, "Fragmentation Needed"), (False, "фрагментация возможна")]:
        result = calculate(profile="wireguard", probe=1441, df=df, tcp_options=12, ip_options=4)
        assert result.mss == 1400 and result.tcp_payload == 1384 and result.udp_payload == 1408
        assert phrase in result.packet_outcome()
    assert "запас 0" in calculate(probe=1500).packet_outcome()
    v6 = calculate(inner_ip=6, probe=1501).packet_outcome()
    assert "Packet Too Big" in v6 and "DF" not in v6


@pytest.mark.parametrize(
    "options",
    [
        dict(mpls_labels=-1),
        dict(geneve_options=256),
        dict(tcp_options=41),
        dict(ip_options=1),
        dict(size=60, tcp_options=20),
        dict(probe=19),
        dict(tls_group="unknown"),
        dict(tls_group="X25519", hello_base=16384),
    ],
)
def test_invalid_packet_options(options):
    with pytest.raises(InvalidNetworkInput):
        calculate(**options)


@pytest.mark.gui
def test_packet_mode_and_texture_pair(app):
    app.select_tool(2)
    app.set_theme("scheme")
    app.mtu_packet_toggle.invoke()
    app.mtu_profile.set("WireGuard")
    app.mtu_tls.set("X25519MLKEM768")
    app.root.update()
    assert "1526" in app.briefs[2] and "DF=1" in app.briefs[2]
    app.toggle_theme()
    app.root.update()
    assert app.theme.get() == app.settings.load() == "topology"
    assert app.workspace.header.photo and app.workspace.fill.photo
    assert "1526" in app.briefs[2]
    app.ip_version.set("IPv6")
    app.root.update()
    assert not app.mtu_df_button.winfo_ismapped()
    assert "Packet Too Big" in app.mtu_packet_status.get()
    app.mtu_hello.set("invalid")
    assert not app.mtu_packet_status.get() and not app.briefs[2]
    app.mtu_packet_toggle.invoke()
    assert app.mtu_calculation.mss == 1380 and "ClientHello" not in app.briefs[2]
