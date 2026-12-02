import math
import random
import struct

import pytest

from icdkit.codec import BitFrame, EncodeError, decode, encode
from icdkit.crc import crc16
from icdkit.model import ICDError

from conftest import checked, codes, pkt


def build(fields, **kw):
    icd, issues = checked([pkt(fields, **kw)])
    assert codes(issues, "error") == [], issues
    return icd, icd.packets[0]


def test_bitframe_put_get():
    f = BitFrame(3)
    f.put(4, 12, 0xABC)
    f.put(0, 4, 0xF)
    assert f.to_bytes() == bytes([0xFA, 0xBC, 0x00])
    assert f.get(4, 12) == 0xABC
    with pytest.raises(ValueError):
        f.put(0, 4, 16)


def test_known_frame_bytes():
    # id 0x05, uint4 0xA, uint12 0x123, int8 -2
    icd, p = build([{"name": "a", "type": "uint", "bits": 4},
                    {"name": "b", "type": "uint", "bits": 12},
                    {"name": "c", "type": "int", "bits": 8}], id=5)
    frame = encode(p, {"a": 0xA, "b": 0x123, "c": -2})
    assert frame == bytes([0x05, 0xA1, 0x23, 0xFE])
    res = decode(icd, frame)
    assert res.values() == {"a": 10, "b": 0x123, "c": -2}


def test_nonaligned_straddling_fields():
    icd, p = build([{"name": "a", "type": "uint", "bits": 3},
                    {"name": "b", "type": "uint", "bits": 11},
                    {"name": "c", "type": "int", "bits": 5}])
    frame = encode(p, {"a": 5, "b": 1500, "c": -9})
    assert decode(icd, frame).values() == {"a": 5, "b": 1500, "c": -9}
    # 8 id bits, then 101 | 10111011100 | 10111 -> 1011 0111 | 0111 0010 | 111x
    assert frame.hex() == "01b772e0"


def test_calibration_roundtrip_and_rounding():
    icd, p = build([{"name": "t", "type": "int", "bits": 10, "units": "degC",
                     "calibration": {"scale": 0.25, "offset": 10}}])
    frame = encode(p, {"t": -12.4})  # nearest raw: (-12.4-10)/0.25 = -89.6 -> -90
    r = decode(icd, frame)
    assert r.fields[0].raw == -90
    assert r.values()["t"] == pytest.approx(-12.5)


def test_float_little_endian_and_crc():
    icd, p = build([{"name": "x", "type": "float32"}, {"name": "g", "type": "uint", "bits": 16}],
                   byte_order="little", crc16="ccitt-false")
    frame = encode(p, {"x": 1.5, "g": 0x1234})
    assert frame[1:5] == struct.pack("<f", 1.5)
    assert frame[5:7] == bytes([0x34, 0x12])
    assert frame[-2:] == crc16(frame[:-2]).to_bytes(2, "little")
    r = decode(icd, frame)
    assert r.crc_ok and r.values() == {"x": 1.5, "g": 0x1234}


def test_crc_mismatch_detected():
    icd, p = build([{"name": "a", "type": "uint", "bits": 8}], crc16=True)
    frame = bytearray(encode(p, {"a": 7}))
    frame[1] ^= 0x01
    r = decode(icd, bytes(frame))
    assert r.crc_present and r.crc_ok is False and r.crc_actual != r.crc_expected


def test_out_of_range_flagged_on_decode_and_rejected_on_encode():
    icd, p = build([{"name": "v", "type": "uint", "bits": 8, "range": [10, 20]}])
    with pytest.raises(EncodeError, match="outside valid range"):
        encode(p, {"v": 25})
    frame = encode(p, {"v": 25}, force=True)
    r = decode(icd, frame)
    assert r.fields[0].flags == ["out_of_range"]
    assert decode(icd, encode(p, {"v": 15})).fields[0].flags == []


def test_enum_unknown_value_flagged():
    icd, p = build([{"name": "e", "type": "enum", "bits": 3, "values": {0: "A", 1: "B"}}])
    r = decode(icd, bytes([1, 0b11100000]))
    assert r.fields[0].value == "UNKNOWN(7)" and r.fields[0].flags == ["unknown_enum"]
    assert decode(icd, encode(p, {"e": "B"})).fields[0].value == "B"
    assert decode(icd, encode(p, {"e": 1})).fields[0].value == "B"
    with pytest.raises(EncodeError):
        encode(p, {"e": "C"})
    with pytest.raises(EncodeError):
        encode(p, {"e": 2})


def test_encode_errors_are_collected():
    icd, p = build([{"name": "a", "type": "uint", "bits": 4}, {"name": "b", "type": "uint", "bits": 4}])
    with pytest.raises(EncodeError) as ei:
        encode(p, {"a": 99, "zzz": 1})
    msgs = "\n".join(ei.value.issues)
    assert "P.a" in msgs and "does not fit" in msgs and "P.zzz" in msgs and "P.b: missing" in msgs


def test_bytes_and_string_fields():
    icd, p = build([{"name": "k", "type": "bytes", "length": 2}, {"name": "s", "type": "string", "length": 5}])
    frame = encode(p, {"k": "0xA55A", "s": "ab"})
    assert frame == bytes([1, 0xA5, 0x5A]) + b"ab\0\0\0"
    assert decode(icd, frame).values() == {"k": "a55a", "s": "ab"}
    with pytest.raises(EncodeError):
        encode(p, {"k": "A5", "s": "ab"})
    with pytest.raises(EncodeError):
        encode(p, {"k": "A55A", "s": "toolong"})


def test_spare_nonzero_flagged_and_padding_warned():
    icd, p = build([{"name": "a", "type": "uint", "bits": 4}, {"type": "spare", "bits": 4}])
    r = decode(icd, bytes([1, 0x1F]))
    assert any("nonzero_spare" in fv.flags for fv in r.fields)
    icd, p = build([{"name": "a", "type": "uint", "bits": 4}])  # 4 padding bits
    assert decode(icd, bytes([1, 0x1F])).warnings == ["nonzero bits in unused padding"]


def test_decode_wrong_length_and_unknown_id():
    icd, p = build([{"name": "a", "type": "uint", "bits": 8}])
    with pytest.raises(ICDError, match="must be 2 bytes"):
        decode(icd, bytes([1, 2, 3]))
    with pytest.raises(ICDError, match="cannot identify"):
        decode(icd, bytes([9, 2]))


# ---------------------------------------------------------------------------
# Property-style round trip over random layouts
# ---------------------------------------------------------------------------

def _random_packet(rng):
    little = rng.random() < 0.3
    fields, expected_gen = [], {}
    n = rng.randint(1, 10)
    for i in range(n):
        kinds = ["uint", "int", "enum", "float32", "float64", "bytes", "string", "spare"]
        kind = rng.choice(kinds)
        if little:
            # keep every non-byte-oriented field byte aligned
            pad = (-sum_bits(fields)) % 8
            if pad:
                fields.append({"type": "spare", "bits": pad})
        f = {"name": "f%d" % i, "type": kind}
        if kind in ("uint", "int"):
            f["bits"] = rng.choice([8, 16, 24, 32, 40, 64]) if little else rng.randint(2 if kind == "int" else 1, 64)
            if rng.random() < 0.4:
                f["bits"] = min(f["bits"], 32)  # calibrated values go through float64; keep raw exactly representable
                if little:
                    f["bits"] = (f["bits"] // 8) * 8 or 8
                f["calibration"] = {"scale": rng.choice([0.5, 0.25, 2, 0.01, -0.1, 3]), "offset": rng.choice([0, -40, 10.5])}
        elif kind == "enum":
            bits = rng.choice([8, 16]) if little else rng.randint(1, 16)
            f["bits"] = bits
            vals = rng.sample(range(1 << bits), min(1 << bits, rng.randint(1, 6)))
            f["values"] = {v: "E%d_%d" % (i, v) for v in vals}
        elif kind in ("bytes", "string"):
            f["length"] = rng.randint(1, 9)
        elif kind == "spare":
            f["bits"] = rng.randint(1, 20)
            f.pop("name")
        fields.append(f)
    return little, fields


def sum_bits(fields):
    total = 0
    for f in fields:
        if f["type"] in ("bytes", "string"):
            total += f["length"] * 8
        elif f["type"] == "float32":
            total += 32
        elif f["type"] == "float64":
            total += 64
        else:
            total += f["bits"]
    return total


def _random_value(rng, f):
    t = f["type"]
    if t in ("uint", "int"):
        bits = f["bits"]
        lo, hi = (0, (1 << bits) - 1) if t == "uint" else (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
        raw = rng.choice([lo, hi, rng.randint(lo, hi), rng.randint(lo, hi)])
        cal = f.get("calibration")
        return raw, (raw * cal["scale"] + cal["offset"] if cal else raw)
    if t == "enum":
        v = rng.choice(list(f["values"]))
        return v, f["values"][v]
    if t == "float32":
        x = struct.unpack(">f", struct.pack(">f", rng.uniform(-1e6, 1e6)))[0]
        return x, x
    if t == "float64":
        x = rng.uniform(-1e12, 1e12)
        return x, x
    if t == "bytes":
        b = bytes(rng.randrange(256) for _ in range(f["length"]))
        return b.hex(), b.hex()
    if t == "string":
        s = "".join(rng.choice("abcXYZ019 _-") for _ in range(rng.randint(0, f["length"]))).rstrip()
        return s, s
    raise AssertionError(t)


@pytest.mark.parametrize("seed", range(400))
def test_random_roundtrip(seed):
    rng = random.Random(seed)
    little, fields = _random_packet(rng)
    crc = rng.random() < 0.6
    icd, issues = checked([pkt(fields, id=rng.randint(0, 255), byte_order="little" if little else "big",
                               **({"crc16": rng.choice(["ccitt-false", "arc", "modbus", "xmodem"])} if crc else {}))])
    assert codes(issues, "error") == [], (seed, fields, issues)
    p = icd.packets[0]
    values, expect = {}, {}
    for f in fields:
        if f["type"] == "spare":
            continue
        raw, eng = _random_value(rng, f)
        # feed the engineering value; encoder re-derives raw
        values[f["name"]] = eng
        expect[f["name"]] = (raw, eng)
    frame = encode(p, values)
    assert len(frame) == p.frame_bytes()
    res = decode(icd, frame)
    assert res.crc_ok in (True, None) and res.crc_present == crc
    assert not res.flagged and not res.warnings
    got = res.values()
    for name, (raw, eng) in expect.items():
        if isinstance(eng, float):
            assert math.isclose(got[name], eng, rel_tol=1e-12, abs_tol=1e-9), (seed, name, got[name], eng)
        else:
            assert got[name] == eng, (seed, name)
    # re-encoding decoded values must reproduce the same bytes
    assert encode(p, got) == frame


def test_every_single_bit_flip_is_caught_by_crc():
    icd, p = build([{"name": "a", "type": "uint", "bits": 16}, {"name": "b", "type": "float32"}], crc16=True)
    frame = encode(p, {"a": 0xBEEF, "b": 3.25})
    for bit in range(len(frame) * 8):
        bad = bytearray(frame)
        bad[bit // 8] ^= 0x80 >> (bit % 8)
        try:
            r = decode(icd, bytes(bad))
        except ICDError:
            continue  # id bits flipped: rejected earlier
        assert r.crc_ok is False
