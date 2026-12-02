"""Data model and YAML parsing for ICD files.

Bit numbering: bit offset 0 is the most significant bit of byte 0. All offsets
in the model are absolute from the start of the frame.
"""

import math
import re
from dataclasses import dataclass, field as dc_field

import yaml

from .crc import ALGORITHMS, DEFAULT_ALGORITHM

TYPES = ("uint", "int", "float32", "float64", "enum", "bytes", "string", "spare")
INT_TYPES = ("uint", "int")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ICDError(Exception):
    """Raised when an ICD (or related input) cannot be used. ``issues`` holds details."""

    def __init__(self, message, issues=None):
        super().__init__(message)
        self.issues = issues or []


@dataclass
class Issue:
    severity: str  # "error" | "warning"
    code: str
    where: str  # e.g. "HK_TLM.bus_voltage"
    message: str

    def __str__(self):
        return "%-7s %-14s %s: %s" % (self.severity.upper(), self.code, self.where, self.message)


@dataclass
class Field:
    name: str
    type: str
    bits: int
    offset: int
    units: str = ""
    scale: float = None  # None means no calibration
    cal_offset: float = 0.0
    range: tuple = None  # (min, max) in engineering units
    description: str = ""
    requirements: list = dc_field(default_factory=list)
    values: dict = None  # enum: int -> name
    length: int = None  # bytes/string: length in bytes
    auto_named: bool = False

    @property
    def end(self):
        return self.offset + self.bits

    @property
    def calibrated(self):
        return self.scale is not None

    def type_label(self):
        if self.type in ("uint", "int", "enum"):
            return "%s%d" % (self.type, self.bits)
        if self.type in ("bytes", "string"):
            return "%s[%d]" % (self.type, self.length)
        if self.type == "spare":
            return "spare%d" % self.bits
        return self.type


@dataclass
class Packet:
    id: int
    name: str
    direction: str
    byte_order: str
    fields: list
    crc: str = None  # algorithm name or None
    length_bytes: int = None
    requirements: list = dc_field(default_factory=list)
    description: str = ""
    id_bits: int = 8

    def payload_bits(self):
        end = self.id_bits
        for f in self.fields:
            end = max(end, f.end)
        return end

    def frame_bytes(self):
        minimum = (self.payload_bits() + 7) // 8 + (2 if self.crc else 0)
        return self.length_bytes if self.length_bytes is not None else minimum

    def min_bytes(self):
        return (self.payload_bits() + 7) // 8 + (2 if self.crc else 0)

    def crc_offset_bits(self):
        return (self.frame_bytes() - 2) * 8

    def field(self, name):
        for f in self.fields:
            if f.name == name:
                return f
        return None


@dataclass
class ICD:
    name: str
    version: str
    customer: str = ""
    description: str = ""
    packet_id_bits: int = 8
    byte_order: str = "big"
    requirements_file: str = None
    packets: list = dc_field(default_factory=list)
    source_path: str = None
    source_bytes: bytes = None

    def packet(self, key):
        """Find a packet by name or by numeric id (int, or string like '0x01')."""
        for p in self.packets:
            if p.name == key:
                return p
        try:
            num = int(key, 0) if isinstance(key, str) else int(key)
        except (TypeError, ValueError):
            num = None
        for p in self.packets:
            if num is not None and p.id == num:
                return p
        return None


# --------------------------------------------------------------------------
# Parsing (schema-level checks)
# --------------------------------------------------------------------------

ICD_KEYS = {"name", "version", "customer", "description", "packet_id_bits", "byte_order", "requirements_file"}
PACKET_KEYS = {"id", "name", "direction", "byte_order", "length_bytes", "crc16", "requirements",
               "description", "fields"}
FIELD_KEYS = {"name", "type", "bits", "offset", "units", "calibration", "range", "description",
              "requirements", "values", "length"}
SPARE_KEYS = {"name", "type", "bits", "offset", "description"}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _unknown_keys(obj, allowed, where, issues):
    for k in obj:
        if k not in allowed:
            issues.append(Issue("error", "E-SCHEMA", where,
                                "unknown key %r (allowed: %s)" % (k, ", ".join(sorted(allowed)))))


def _str_list(value, where, key, issues):
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        issues.append(Issue("error", "E-SCHEMA", where, "%s must be a list of strings" % key))
        return []
    return list(value)


def parse_field(raw, pkt, cursor, spare_counter, issues):
    """Parse one field mapping. Returns a Field or None if unusable."""
    if not isinstance(raw, dict):
        issues.append(Issue("error", "E-SCHEMA", pkt, "each field must be a mapping, got %r" % (raw,)))
        return None
    name = raw.get("name")
    ftype = raw.get("type")
    auto = False
    if name is None and ftype == "spare":
        spare_counter[0] += 1
        name = "_spare%d" % spare_counter[0]
        auto = True
    where = "%s.%s" % (pkt, name)
    if not isinstance(name, str) or not NAME_RE.match(name):
        issues.append(Issue("error", "E-SCHEMA", pkt, "field name missing or not an identifier: %r" % (name,)))
        return None
    if ftype not in TYPES:
        issues.append(Issue("error", "E-SCHEMA", where,
                            "unknown type %r (allowed: %s)" % (ftype, ", ".join(TYPES))))
        return None
    _unknown_keys(raw, SPARE_KEYS if ftype == "spare" else FIELD_KEYS, where, issues)

    bits = raw.get("bits")
    length = None
    if ftype == "float32" or ftype == "float64":
        want = 32 if ftype == "float32" else 64
        if bits is not None and bits != want:
            issues.append(Issue("error", "E-BITS", where, "%s is %d bits wide, bits: %r given" % (ftype, want, bits)))
        bits = want
    elif ftype in ("bytes", "string"):
        length = raw.get("length")
        if not _is_int(length) or length < 1:
            issues.append(Issue("error", "E-BITS", where, "%s requires 'length' (bytes), a positive integer" % ftype))
            return None
        if bits is not None and bits != length * 8:
            issues.append(Issue("error", "E-BITS", where, "bits %r does not match length %d bytes" % (bits, length)))
        bits = length * 8
    else:
        if not _is_int(bits) or bits < 1:
            issues.append(Issue("error", "E-BITS", where, "'bits' must be a positive integer, got %r" % (bits,)))
            return None
        if "length" in raw:
            issues.append(Issue("error", "E-SCHEMA", where, "'length' only applies to bytes/string"))

    offset = raw.get("offset", cursor)
    if not _is_int(offset) or offset < 0:
        issues.append(Issue("error", "E-SCHEMA", where, "'offset' must be a non-negative integer of bits"))
        return None

    f = Field(name=name, type=ftype, bits=bits, offset=offset, length=length, auto_named=auto)
    f.units = str(raw.get("units", "") or "")
    f.description = str(raw.get("description", "") or "")
    f.requirements = _str_list(raw.get("requirements"), where, "requirements", issues)

    cal = raw.get("calibration")
    if cal is not None:
        if not isinstance(cal, dict) or not set(cal) <= {"scale", "offset"} or not all(_is_num(v) for v in cal.values()):
            issues.append(Issue("error", "E-SCHEMA", where, "calibration must be a mapping with numeric 'scale' and/or 'offset'"))
        elif ftype not in INT_TYPES:
            issues.append(Issue("error", "E-CAL", where, "calibration is only supported on uint/int fields, not %s" % ftype))
        else:
            f.scale = float(cal.get("scale", 1.0))
            f.cal_offset = float(cal.get("offset", 0.0))

    rng = raw.get("range")
    if rng is not None:
        if not (isinstance(rng, list) and len(rng) == 2 and all(_is_num(v) for v in rng)):
            issues.append(Issue("error", "E-SCHEMA", where, "range must be a two-element list [min, max] of numbers"))
        elif ftype not in ("uint", "int", "float32", "float64"):
            issues.append(Issue("error", "E-SCHEMA", where, "range is not allowed on %s fields" % ftype))
        else:
            f.range = (rng[0], rng[1])

    vals = raw.get("values")
    if ftype == "enum":
        if not isinstance(vals, dict) or not vals:
            issues.append(Issue("error", "E-SCHEMA", where, "enum requires a non-empty 'values' mapping of integer: NAME"))
            vals = {}
        clean = {}
        for k, v in vals.items():
            if not _is_int(k):
                issues.append(Issue("error", "E-SCHEMA", where, "enum value key %r is not an integer" % (k,)))
            elif not isinstance(v, str):
                hint = " (YAML reads bare ON/OFF/YES/NO as booleans: quote the name)" if isinstance(v, bool) else ""
                issues.append(Issue("error", "E-SCHEMA", where, "enum name for value %s must be a string, got %r%s" % (k, v, hint)))
            else:
                clean[k] = v
        f.values = clean
    elif vals is not None:
        issues.append(Issue("error", "E-SCHEMA", where, "'values' only applies to enum fields"))
    return f


def _parse_crc(raw, where, issues):
    if raw is None or raw is False:
        return None
    if raw is True:
        return DEFAULT_ALGORITHM
    if isinstance(raw, str):
        alg = raw
    elif isinstance(raw, dict) and set(raw) <= {"algorithm"}:
        alg = raw.get("algorithm", DEFAULT_ALGORITHM)
    else:
        issues.append(Issue("error", "E-SCHEMA", where, "crc16 must be true, an algorithm name, or {algorithm: name}"))
        return None
    if alg not in ALGORITHMS:
        issues.append(Issue("error", "E-SCHEMA", where, "unknown crc16 algorithm %r (known: %s)" % (alg, ", ".join(sorted(ALGORITHMS)))))
        return None
    return alg


def parse_icd(data, source_path=None):
    """Build an ICD from a loaded YAML structure. Returns (icd, issues)."""
    issues = []
    if not isinstance(data, dict) or "icd" not in data or "packets" not in data:
        issues.append(Issue("error", "E-SCHEMA", "<file>", "top level must be a mapping with 'icd' and 'packets' keys"))
        return ICD(name="?", version="?"), issues
    _unknown_keys(data, {"icd", "packets"}, "<file>", issues)
    head = data["icd"]
    if not isinstance(head, dict):
        issues.append(Issue("error", "E-SCHEMA", "icd", "'icd' must be a mapping"))
        head = {}
    _unknown_keys(head, ICD_KEYS, "icd", issues)
    icd = ICD(name=str(head.get("name", "?")), version=str(head.get("version", "?")),
              customer=str(head.get("customer", "") or ""), description=str(head.get("description", "") or ""),
              requirements_file=head.get("requirements_file"), source_path=source_path)
    for req in ("name", "version"):
        if req not in head:
            issues.append(Issue("error", "E-SCHEMA", "icd", "missing required key %r" % req))
    pib = head.get("packet_id_bits", 8)
    if not _is_int(pib) or not 1 <= pib <= 32:
        issues.append(Issue("error", "E-SCHEMA", "icd", "packet_id_bits must be an integer 1..32"))
        pib = 8
    icd.packet_id_bits = pib
    bo = head.get("byte_order", "big")
    if bo not in ("big", "little"):
        issues.append(Issue("error", "E-SCHEMA", "icd", "byte_order must be 'big' or 'little', got %r" % (bo,)))
        bo = "big"
    icd.byte_order = bo

    pkts = data["packets"]
    if not isinstance(pkts, list) or not pkts:
        issues.append(Issue("error", "E-SCHEMA", "packets", "'packets' must be a non-empty list"))
        return icd, issues
    for i, rp in enumerate(pkts):
        if not isinstance(rp, dict):
            issues.append(Issue("error", "E-SCHEMA", "packets[%d]" % i, "packet must be a mapping"))
            continue
        pname = rp.get("name")
        where = pname if isinstance(pname, str) else "packets[%d]" % i
        _unknown_keys(rp, PACKET_KEYS, where, issues)
        for req in ("id", "name", "direction", "fields"):
            if req not in rp:
                issues.append(Issue("error", "E-SCHEMA", where, "missing required key %r" % req))
        if "id" not in rp or "name" not in rp or "fields" not in rp:
            continue
        if not isinstance(pname, str) or not NAME_RE.match(pname):
            issues.append(Issue("error", "E-SCHEMA", where, "packet name must be an identifier"))
            continue
        if not _is_int(rp["id"]):
            issues.append(Issue("error", "E-SCHEMA", where, "packet id must be an integer"))
            continue
        direction = rp.get("direction")
        if direction not in ("telemetry", "command"):
            issues.append(Issue("error", "E-SCHEMA", where, "direction must be 'telemetry' or 'command', got %r" % (direction,)))
            direction = "telemetry"
        pbo = rp.get("byte_order", icd.byte_order)
        if pbo not in ("big", "little"):
            issues.append(Issue("error", "E-SCHEMA", where, "byte_order must be 'big' or 'little', got %r" % (pbo,)))
            pbo = "big"
        lb = rp.get("length_bytes")
        if lb is not None and (not _is_int(lb) or lb < 1):
            issues.append(Issue("error", "E-SCHEMA", where, "length_bytes must be a positive integer"))
            lb = None
        pkt = Packet(id=rp["id"], name=pname, direction=direction, byte_order=pbo, fields=[],
                     crc=_parse_crc(rp.get("crc16"), where, issues), length_bytes=lb,
                     requirements=_str_list(rp.get("requirements"), where, "requirements", issues),
                     description=str(rp.get("description", "") or ""), id_bits=icd.packet_id_bits)
        if not isinstance(rp["fields"], list) or not rp["fields"]:
            issues.append(Issue("error", "E-SCHEMA", where, "'fields' must be a non-empty list"))
        else:
            cursor = icd.packet_id_bits
            counter = [0]
            for rf in rp["fields"]:
                f = parse_field(rf, pname, cursor, counter, issues)
                if f is not None:
                    pkt.fields.append(f)
                    cursor = f.end
        icd.packets.append(pkt)
    return icd, issues


def load_requirements(path):
    """Load a requirements YAML file. Returns {id: {"text":..., ...}}."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except OSError as e:
        raise ICDError("cannot read requirements file %s: %s" % (path, e))
    except yaml.YAMLError as e:
        raise ICDError("requirements file %s is not valid YAML: %s" % (path, e))
    if not isinstance(data, dict) or not isinstance(data.get("requirements"), list):
        raise ICDError("requirements file %s: expected a mapping with a 'requirements' list" % path)
    out = {}
    for i, r in enumerate(data["requirements"]):
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r.get("text"):
            raise ICDError("requirements file %s: entry %d needs string 'id' and 'text'" % (path, i))
        if r["id"] in out:
            raise ICDError("requirements file %s: duplicate requirement id %s" % (path, r["id"]))
        out[r["id"]] = {"text": str(r["text"]), "category": str(r.get("category", "") or ""),
                        "source": str(r.get("source", "") or "")}
    return out
