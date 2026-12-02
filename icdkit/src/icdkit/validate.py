"""Semantic validation of a parsed ICD, and file loading helpers."""

import math
import os

import yaml

from .model import ICDError, Issue, INT_TYPES, load_requirements, parse_icd


def raw_limits(f):
    if f.type == "uint" or f.type == "enum":
        return 0, (1 << f.bits) - 1
    if f.type == "int":
        return -(1 << (f.bits - 1)), (1 << (f.bits - 1)) - 1
    return None


def eng_limits(f):
    """Representable engineering-unit interval for a field, or None."""
    if f.type in INT_TYPES:
        lo, hi = raw_limits(f)
        if f.calibrated:
            a, b = lo * f.scale + f.cal_offset, hi * f.scale + f.cal_offset
            return min(a, b), max(a, b)
        return lo, hi
    if f.type == "float32":
        return -3.4028234663852886e38, 3.4028234663852886e38
    if f.type == "float64":
        return -1.7976931348623157e308, 1.7976931348623157e308
    return None


def validate_icd(icd, requirements=None):
    """Return a list of Issues. ``requirements`` is {id: info} or None if unavailable."""
    issues = []
    seen_ids, seen_names = {}, {}
    refs_seen = False
    id_max = (1 << icd.packet_id_bits) - 1

    for p in icd.packets:
        if p.id in seen_ids:
            issues.append(Issue("error", "E-DUP-PACKET", p.name,
                                "packet id 0x%02X already used by %s" % (p.id, seen_ids[p.id])))
        seen_ids.setdefault(p.id, p.name)
        if p.name in seen_names:
            issues.append(Issue("error", "E-DUP-PACKET", p.name, "duplicate packet name"))
        seen_names[p.name] = True
        if not 0 <= p.id <= id_max:
            issues.append(Issue("error", "E-PACKET-ID", p.name,
                                "id %d does not fit in packet_id_bits=%d (max %d)" % (p.id, icd.packet_id_bits, id_max)))

        # ---- per-field checks
        names = {}
        for f in p.fields:
            where = "%s.%s" % (p.name, f.name)
            if f.name in names:
                issues.append(Issue("error", "E-DUP-FIELD", where, "duplicate field name in packet %s" % p.name))
            names[f.name] = True

            if f.type in INT_TYPES + ("enum",) and f.bits > 64:
                issues.append(Issue("error", "E-BITS", where, "%s width %d exceeds the 64-bit maximum" % (f.type, f.bits)))
            if f.type == "int" and f.bits < 2:
                issues.append(Issue("error", "E-BITS", where, "signed int needs at least 2 bits"))
            if f.calibrated and f.scale == 0:
                issues.append(Issue("error", "E-CAL", where, "calibration scale must not be 0"))

            if f.type == "enum" and f.values is not None:
                limit = (1 << f.bits) - 1 if f.bits <= 64 else None
                by_name = {}
                for val, nm in f.values.items():
                    if val < 0 or (limit is not None and val > limit):
                        issues.append(Issue("error", "E-ENUM-VALUE", where,
                                            "enum value %d (%s) does not fit in %d bits (0..%d)" % (val, nm, f.bits, limit)))
                    if nm in by_name:
                        issues.append(Issue("error", "E-ENUM-DUP", where,
                                            "enum name %s used for both %d and %d" % (nm, by_name[nm], val)))
                    by_name[nm] = val

            if f.range is not None:
                lo, hi = f.range
                if lo > hi:
                    issues.append(Issue("error", "E-RANGE-ORDER", where, "range min %s is greater than max %s" % (lo, hi)))
                else:
                    lim = eng_limits(f)
                    if lim and f.bits <= 64 and (lo < lim[0] - 1e-9 * max(1, abs(lim[0])) or hi > lim[1] + 1e-9 * max(1, abs(lim[1]))):
                        issues.append(Issue("error", "E-RANGE-TYPE", where,
                                            "range [%s, %s] exceeds what %s can represent [%s, %s]"
                                            % (lo, hi, f.type_label(), _g(lim[0]), _g(lim[1]))))

            if p.byte_order == "little" and f.type in INT_TYPES + ("enum", "float32", "float64"):
                if f.bits % 8 or f.offset % 8:
                    issues.append(Issue("error", "E-BYTEORDER", where,
                                        "little-endian packet: %s must be byte-aligned and a whole number of bytes "
                                        "(offset %d, %d bits)" % (f.type, f.offset, f.bits)))

        # ---- layout checks
        spans = [("<packet_id>", 0, p.id_bits)]
        spans += [(f.name, f.offset, f.end) for f in p.fields]
        min_bytes = p.min_bytes()
        if p.length_bytes is not None and p.length_bytes < min_bytes:
            issues.append(Issue("error", "E-LENGTH", p.name,
                                "length_bytes=%d is smaller than the %d bytes needed for the fields%s"
                                % (p.length_bytes, min_bytes, " plus CRC" if p.crc else "")))
        if p.crc:
            cb = p.crc_offset_bits()
            spans.append(("<crc16>", cb, cb + 16))
        for i in range(len(spans)):
            for j in range(i + 1, len(spans)):
                a, b = spans[i], spans[j]
                if a[1] < b[2] and b[1] < a[2]:
                    lo, hi = max(a[1], b[1]), min(a[2], b[2]) - 1
                    target = b[0] if not b[0].startswith("<") else a[0]
                    issues.append(Issue("error", "E-OVERLAP", "%s.%s" % (p.name, target),
                                        "overlap in bits %d-%d: %s occupies %d-%d, %s occupies %d-%d"
                                        % (lo, hi, a[0], a[1], a[2] - 1, b[0], b[1], b[2] - 1)))
        ordered = sorted((s for s in spans if s[0] != "<crc16>"), key=lambda s: s[1])
        end = 0
        for nm, s, e in ordered:
            if s > end:
                issues.append(Issue("warning", "W-GAP", p.name,
                                    "bits %d-%d are not covered by any field (add a spare field to make this explicit)" % (end, s - 1)))
            end = max(end, e)

        # ---- requirement references
        refs = [(p.name, r) for r in p.requirements] + [("%s.%s" % (p.name, f.name), r) for f in p.fields for r in f.requirements]
        refs_seen = refs_seen or bool(refs)
        if requirements is not None:
            for where, r in refs:
                if r not in requirements:
                    issues.append(Issue("error", "E-REQ-UNKNOWN", where, "unknown requirement id %s" % r))
        if not refs:
            issues.append(Issue("warning", "W-NO-TRACE", p.name, "packet and its fields trace to no requirement"))

    if requirements is None and refs_seen:
        issues.append(Issue("warning", "W-REQ-UNCHECKED", "icd",
                            "requirement ids are referenced but no requirements file is available; ids not checked"))
    return issues


def _g(x):
    return "%.10g" % x


def has_errors(issues):
    return any(i.severity == "error" for i in issues)


def load_icd_file(path, requirements_path=None, check=True):
    """Load an ICD YAML file. Returns (icd, requirements_or_None, issues).

    With check=True raises ICDError if there are errors.
    """
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        raise ICDError("cannot read %s: %s" % (path, e))
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise ICDError("%s is not valid YAML: %s" % (path, e))
    icd, issues = parse_icd(data, source_path=path)
    icd.source_bytes = raw
    reqs = None
    rpath = requirements_path
    if rpath is None and icd.requirements_file:
        rpath = os.path.join(os.path.dirname(os.path.abspath(path)), icd.requirements_file)
    if rpath is not None:
        reqs = load_requirements(rpath)
    if not has_errors(issues):
        issues = issues + validate_icd(icd, reqs)
    if check and has_errors(issues):
        errs = [i for i in issues if i.severity == "error"]
        raise ICDError("%s has %d error(s):\n%s" % (path, len(errs), "\n".join("  " + str(i) for i in errs)), errs)
    return icd, reqs, issues
