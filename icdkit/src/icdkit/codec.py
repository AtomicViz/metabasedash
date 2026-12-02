"""Bit-level encode/decode of packets. Bit packing is implemented here directly.

A frame is held as one big Python integer of ``frame_bytes * 8`` bits. Bit
offset 0 is the MSB of byte 0, so a field at (offset, bits) occupies
``(value >> (N - offset - bits)) & mask``.
"""

import math
import struct
from dataclasses import dataclass, field as dc_field

from .crc import crc16
from .model import ICDError


class BitFrame:
    """Fixed-size bit buffer addressed MSB-first."""

    def __init__(self, nbytes, data=None):
        self.nbits = nbytes * 8
        self.value = int.from_bytes(data, "big") if data is not None else 0

    def put(self, offset, bits, value):
        if value < 0 or value >> bits:
            raise ValueError("value %d does not fit in %d bits" % (value, bits))
        shift = self.nbits - offset - bits
        mask = ((1 << bits) - 1) << shift
        self.value = (self.value & ~mask) | (value << shift)

    def get(self, offset, bits):
        return (self.value >> (self.nbits - offset - bits)) & ((1 << bits) - 1)

    def to_bytes(self):
        return self.value.to_bytes(self.nbits // 8, "big")


def _swap(value, nbytes):
    """Reverse byte order of an nbytes-wide unsigned value."""
    return int.from_bytes(value.to_bytes(nbytes, "big"), "little")


class EncodeError(ICDError):
    pass


@dataclass
class FieldValue:
    name: str
    type: str
    raw: object
    value: object
    units: str = ""
    flags: list = dc_field(default_factory=list)  # "out_of_range", "unknown_enum", "nonzero_spare"
    display: str = ""

    def to_json(self):
        v = self.value
        if isinstance(v, float) and not math.isfinite(v):
            v = str(v)
        d = {"name": self.name, "value": v, "units": self.units}
        if self.raw != self.value:
            d["raw"] = self.raw if not isinstance(self.raw, (bytes, bytearray)) else self.raw.hex()
        if self.flags:
            d["flags"] = self.flags
        return d


@dataclass
class DecodeResult:
    packet: object
    frame: bytes
    fields: list = dc_field(default_factory=list)
    crc_present: bool = False
    crc_ok: bool = None
    crc_expected: int = None
    crc_actual: int = None
    warnings: list = dc_field(default_factory=list)

    @property
    def flagged(self):
        return [fv for fv in self.fields if fv.flags]

    def values(self):
        return {fv.name: fv.value for fv in self.fields if fv.type != "spare"}

    def to_json(self):
        return {
            "packet": self.packet.name,
            "id": self.packet.id,
            "direction": self.packet.direction,
            "length_bytes": len(self.frame),
            "crc": None if not self.crc_present else {
                "algorithm": self.packet.crc, "ok": self.crc_ok,
                "expected": "0x%04X" % self.crc_expected, "actual": "0x%04X" % self.crc_actual},
            "fields": [fv.to_json() for fv in self.fields if fv.type != "spare"],
            "warnings": self.warnings,
        }


# --------------------------------------------------------------------------
# Encoding
# --------------------------------------------------------------------------

def _parse_bytes_value(v, length):
    if isinstance(v, str):
        s = v.replace(" ", "").replace(":", "")
        if s.lower().startswith("0x"):
            s = s[2:]
        try:
            b = bytes.fromhex(s)
        except ValueError:
            raise ValueError("not a valid hex string: %r" % v)
    elif isinstance(v, list) and all(isinstance(x, int) and 0 <= x < 256 for x in v):
        b = bytes(v)
    else:
        raise ValueError("expected a hex string or list of byte values, got %r" % (v,))
    if len(b) != length:
        raise ValueError("expected %d bytes, got %d" % (length, len(b)))
    return b


def _in_range(f, eng):
    if f.range is None:
        return True
    lo, hi = f.range
    tol = 1e-9 * max(1.0, abs(lo), abs(hi))
    return lo - tol <= eng <= hi + tol  # False for NaN


def encode_field(f, v, packet, force=False):
    """Return the wire integer for field f given engineering value v. Raises ValueError."""
    little = packet.byte_order == "little"
    nbytes = f.bits // 8
    if f.type in ("uint", "int"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("expected a number, got %r" % (v,))
        if not math.isfinite(v):
            raise ValueError("value must be finite")
        if f.range is not None and not force and not _in_range(f, v):
            raise ValueError("value %s is outside valid range [%s, %s] (use --force to encode anyway)" % (v, f.range[0], f.range[1]))
        if f.calibrated:
            raw = int(math.floor((v - f.cal_offset) / f.scale + 0.5))
        else:
            if v != int(v):
                raise ValueError("value %r is not an integer and the field has no calibration" % (v,))
            raw = int(v)
        lo = 0 if f.type == "uint" else -(1 << (f.bits - 1))
        hi = (1 << f.bits) - 1 if f.type == "uint" else (1 << (f.bits - 1)) - 1
        if not lo <= raw <= hi:
            raise ValueError("value %s -> raw %d does not fit %s (raw range %d..%d)" % (v, raw, f.type_label(), lo, hi))
        wire = raw & ((1 << f.bits) - 1)
    elif f.type == "enum":
        by_name = {n: k for k, n in f.values.items()}
        if isinstance(v, str):
            if v not in by_name:
                raise ValueError("%r is not one of: %s" % (v, ", ".join(by_name)))
            wire = by_name[v]
        elif isinstance(v, int) and not isinstance(v, bool):
            if v not in f.values:
                raise ValueError("%d is not a defined enum value (defined: %s)" % (v, ", ".join("%d=%s" % kv for kv in sorted(f.values.items()))))
            wire = v
        else:
            raise ValueError("expected an enum name or integer, got %r" % (v,))
    elif f.type in ("float32", "float64"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("expected a number, got %r" % (v,))
        if f.range is not None and not force and not _in_range(f, v):
            raise ValueError("value %s is outside valid range [%s, %s] (use --force to encode anyway)" % (v, f.range[0], f.range[1]))
        fmt = ("<" if little else ">") + ("f" if f.type == "float32" else "d")
        try:
            packed = struct.pack(fmt, v)
        except OverflowError:
            raise ValueError("value %r does not fit %s" % (v, f.type))
        return int.from_bytes(packed, "big")  # already in wire byte order
    elif f.type == "bytes":
        return int.from_bytes(_parse_bytes_value(v, f.length), "big")
    elif f.type == "string":
        if not isinstance(v, str):
            raise ValueError("expected a string, got %r" % (v,))
        try:
            b = v.encode("ascii")
        except UnicodeEncodeError:
            raise ValueError("string must be ASCII")
        if len(b) > f.length:
            raise ValueError("string is %d bytes, field holds %d" % (len(b), f.length))
        return int.from_bytes(b.ljust(f.length, b"\0"), "big")
    else:
        raise ValueError("cannot encode field type %s" % f.type)
    if little:
        wire = _swap(wire, nbytes)
    return wire


def encode(packet, values, force=False):
    """Encode ``values`` (dict name -> engineering value) into frame bytes."""
    errors = []
    names = {f.name for f in packet.fields if f.type != "spare"}
    for k in values:
        if k not in names:
            errors.append("%s.%s: not a field of this packet" % (packet.name, k))
    nbytes = packet.frame_bytes()
    frame = BitFrame(nbytes)
    frame.put(0, packet.id_bits, packet.id)
    for f in packet.fields:
        if f.type == "spare":
            continue
        if f.name not in values:
            errors.append("%s.%s: missing value" % (packet.name, f.name))
            continue
        try:
            frame.put(f.offset, f.bits, encode_field(f, values[f.name], packet, force))
        except ValueError as e:
            errors.append("%s.%s: %s" % (packet.name, f.name, e))
    if errors:
        raise EncodeError("cannot encode %s:\n%s" % (packet.name, "\n".join("  " + e for e in errors)), errors)
    data = bytearray(frame.to_bytes())
    if packet.crc:
        c = crc16(bytes(data[:-2]), packet.crc)
        data[-2:] = c.to_bytes(2, "little" if packet.byte_order == "little" else "big")
    return bytes(data)


# --------------------------------------------------------------------------
# Decoding
# --------------------------------------------------------------------------

def identify(icd, frame):
    """Return the packet whose id matches the leading bits of ``frame``, or None."""
    if len(frame) * 8 < icd.packet_id_bits:
        return None
    pid = BitFrame(len(frame), frame).get(0, icd.packet_id_bits)
    for p in icd.packets:
        if p.id == pid:
            return p
    return None


def _fmt(v):
    if isinstance(v, float):
        return "%.6g" % v
    return str(v)


def decode_field(f, frame, packet):
    raw_wire = frame.get(f.offset, f.bits)
    little = packet.byte_order == "little"
    nbytes = f.bits // 8
    fv = FieldValue(name=f.name, type=f.type, raw=None, value=None, units=f.units)
    if f.type in ("uint", "int"):
        w = _swap(raw_wire, nbytes) if little else raw_wire
        raw = w - (1 << f.bits) if f.type == "int" and w >> (f.bits - 1) else w
        fv.raw = raw
        fv.value = raw * f.scale + f.cal_offset if f.calibrated else raw
    elif f.type == "enum":
        w = _swap(raw_wire, nbytes) if little else raw_wire
        fv.raw = w
        if w in f.values:
            fv.value = f.values[w]
        else:
            fv.value = "UNKNOWN(%d)" % w
            fv.flags.append("unknown_enum")
    elif f.type in ("float32", "float64"):
        fmt = ("<" if little else ">") + ("f" if f.type == "float32" else "d")
        fv.value = struct.unpack(fmt, raw_wire.to_bytes(f.bits // 8, "big"))[0]
        fv.raw = fv.value
    elif f.type == "bytes":
        fv.raw = fv.value = raw_wire.to_bytes(f.length, "big").hex()
    elif f.type == "string":
        b = raw_wire.to_bytes(f.length, "big")
        fv.raw = fv.value = b.rstrip(b"\0").decode("utf-8", errors="replace")
    elif f.type == "spare":
        fv.raw = fv.value = raw_wire
        if raw_wire:
            fv.flags.append("nonzero_spare")
    if f.range is not None and isinstance(fv.value, (int, float)) and not _in_range(f, fv.value):
        fv.flags.append("out_of_range")
    fv.display = _fmt(fv.value)
    return fv


def decode(icd, frame, packet=None):
    """Decode frame bytes. Raises ICDError for unusable frames (unknown id, wrong length)."""
    if packet is None:
        packet = identify(icd, frame)
        if packet is None:
            pid = BitFrame(len(frame), frame).get(0, icd.packet_id_bits) if len(frame) * 8 >= icd.packet_id_bits else None
            raise ICDError("cannot identify packet: leading id is %s, known ids: %s" % (
                "0x%02X" % pid if pid is not None else "(frame too short)",
                ", ".join("0x%02X=%s" % (p.id, p.name) for p in icd.packets)))
    if len(frame) != packet.frame_bytes():
        raise ICDError("%s frame must be %d bytes, got %d" % (packet.name, packet.frame_bytes(), len(frame)))
    bf = BitFrame(len(frame), frame)
    res = DecodeResult(packet=packet, frame=bytes(frame))
    pid = bf.get(0, packet.id_bits)
    if pid != packet.id:
        raise ICDError("%s expects packet id 0x%02X, frame carries 0x%02X" % (packet.name, packet.id, pid))
    for f in packet.fields:
        fv = decode_field(f, bf, packet)
        res.fields.append(fv)
    if packet.crc:
        res.crc_present = True
        order = "little" if packet.byte_order == "little" else "big"
        res.crc_actual = int.from_bytes(frame[-2:], order)
        res.crc_expected = crc16(bytes(frame[:-2]), packet.crc)
        res.crc_ok = res.crc_actual == res.crc_expected
    # padding bits not covered by any field
    pad = _padding_bits(packet, len(frame))
    if pad and any(bf.get(o, n) for o, n in pad):
        res.warnings.append("nonzero bits in unused padding")
    return res


def _padding_bits(packet, nbytes):
    """(offset, bits) spans not covered by header, fields or CRC."""
    n = nbytes * 8 - (16 if packet.crc else 0)
    spans = sorted([(0, packet.id_bits)] + [(f.offset, f.end) for f in packet.fields])
    out, end = [], 0
    for s, e in spans:
        if s > end:
            out.append((end, s - end))
        end = max(end, e)
    if end < n:
        out.append((end, n - end))
    return out
