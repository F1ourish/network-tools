from dataclasses import replace

import pytest

from mac_converter.cme import parse_config, section_availability
from mac_converter.cme_generator import Handset, generate

SOURCE = """telephony-service
 max-dn 100
 max-ephones 5
!
ephone-dn 4 dual-line
 number 3100 secondary 3101
 description 3120
!
ephone-dn 5
 number 32..
!
ephone 3
 mac-address 0011.2233.4455
 button 1:4 2:6
!
"""
VIEW = section_availability(parse_config(SOURCE), "2", "6")
DATA = Handset("78", "92", "0100", "02:ab:cd:ef:12:34", "7962", name="Example User", label="0100")


def test_complete_fragment_roundtrip():
    data = replace(
        DATA,
        description="Example User",
        dn_description="0100",
        busy="1100",
        no_answer="1101",
        pickup="08",
        speed=(("1200", "Reception"), ("1201", "")),
    )
    result = generate(VIEW, data)
    assert not result.warnings
    assert (
        result.text
        == """configure terminal
ephone-dn 92 dual-line
 number 0100
 label 0100
 description 0100
 name Example User
 pickup-group 08
 call-forward busy 1100
 call-forward noan 1101 timeout 15
 exit
ephone 78
 description Example User
 mac-address 02AB.CDEF.1234
 max-calls-per-button 2
 type 7962
 button 1:92
 speed-dial 1 1200 label Reception
 speed-dial 2 1201
 exit
end
"""
    )
    config = parse_config(SOURCE + result.text)
    assert config.phones[78].buttons[1].targets == (92,)
    assert config.dns[92].number == "0100"
    assert config.max_dn == 100 and config.max_ephones == 5


def test_defaults_and_optional_commands():
    text = generate(VIEW, DATA).text
    for token in (
        "telephony-service",
        "cnf-files",
        "write",
        "reload",
        "reset",
        "speed-dial",
        "pickup-group",
        "call-forward",
        "device-security-mode",
    ):
        assert token not in text
    text = generate(VIEW, replace(DATA, line="single-line", calls="", always="1101")).text
    assert "ephone-dn 92\n" in text
    assert "max-calls" not in text
    assert "call-forward all 1101\n" in text


@pytest.mark.parametrize(
    "changes,match",
    [
        ({"phone": "03"}, "ephone 3"),
        ({"dn": "4"}, "ephone-dn 4"),
        ({"dn": "6"}, "button"),
        ({"dn": "101"}, "max-dn"),
        ({"phone": "0"}, "ephone"),
        ({"number": "3100"}, "ephone-dn 4"),
        ({"number": "3101"}, "ephone-dn 4"),
        ({"number": "3120"}, "description"),
        ({"number": "3299"}, "шаблон"),
        ({"number": ""}, "Номер"),
        ({"mac": "00-11-22-33-44-55"}, "ephone 3"),
        ({"mac": "0100.0000.0000"}, "MAC"),
        ({"mac": "0000.0000.0000"}, "MAC"),
        ({"mac": "bad"}, "MAC"),
        ({"name": "Someone\n exit\ntelephony-service"}, "Name"),
        ({"description": "X\rreload"}, "Description"),
        ({"model": "7962\nexit"}, "модель"),
        ({"speed": (("1200", "?"),)}, "Подпись"),
        ({"no_answer": "2300", "timeout": "2"}, "Таймаут"),
        ({"busy": "0100"}, "собственный"),
        ({"always": "2300", "busy": "2300"}, "условия"),
        ({"pickup": ""}, "перехвата"),
        ({"calls": "9"}, "max-calls"),
    ],
)
def test_conflicts_and_invalid_input(changes, match):
    with pytest.raises(ValueError, match=match):
        generate(VIEW, replace(DATA, **changes))


def test_capacity_is_a_count_and_next_free_wraps():
    assert VIEW.next_free(2, dn=False) == 4
    assert VIEW.next_free(3, dn=True) == 2
    assert VIEW.next_free(2, dn=True) == 3
    view = section_availability(
        parse_config(SOURCE.replace("max-ephones 5", "max-ephones 1")), "4", "6"
    )
    assert view.next_free(4, dn=True) is None
    with pytest.raises(ValueError, match="max-ephones"):
        generate(view, DATA)


def test_extra_speed_dials_warn_but_do_not_discard_entries():
    result = generate(VIEW, replace(DATA, model="7942", speed=(("3100", "A"), ("3101", "B"))))
    assert result.warnings and "speed-dial 2 3101 label B" in result.text
