import pytest

from icdkit.crc import crc16

CHECK = b"123456789"


@pytest.mark.parametrize("alg,expected", [
    ("ccitt-false", 0x29B1),
    ("xmodem", 0x31C3),
    ("arc", 0xBB3D),
    ("modbus", 0x4B37),
])
def test_known_answers(alg, expected):
    assert crc16(CHECK, alg) == expected


def test_empty_input_returns_init():
    assert crc16(b"", "ccitt-false") == 0xFFFF
    assert crc16(b"", "arc") == 0


def test_unknown_algorithm():
    with pytest.raises(ValueError):
        crc16(b"x", "nope")
