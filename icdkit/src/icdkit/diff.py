"""Classify differences between two versions of an ICD."""

from dataclasses import dataclass

BREAKING = "breaking"
COMPATIBLE = "compatible"


@dataclass
class Change:
    severity: str
    kind: str
    where: str
    message: str

    def to_json(self):
        return {"severity": self.severity, "kind": self.kind, "where": self.where, "message": self.message}


def _pos(bit):
    return "bit %d (byte %d.%d)" % (bit, bit // 8, bit % 8)


def _occupied(p):
    """Set of bit positions in packet p owned by header, non-spare fields, CRC."""
    s = set(range(p.id_bits))
    for f in p.fields:
        if f.type != "spare":
            s.update(range(f.offset, f.end))
    if p.crc:
        c = p.crc_offset_bits()
        s.update(range(c, c + 16))
    return s


def _diff_enum(where, old, new, out):
    on = {n: v for v, n in old.values.items()}
    nn = {n: v for v, n in new.values.items()}
    for v, name in sorted(old.values.items()):
        if name in nn:
            if nn[name] != v:
                out.append(Change(BREAKING, "enum-reassigned", where,
                                  "enum %s reassigned from %d to %d" % (name, v, nn[name])))
        elif v in new.values:
            out.append(Change(BREAKING, "enum-renamed", where,
                              "enum value %d renamed %s -> %s" % (v, name, new.values[v])))
        else:
            out.append(Change(BREAKING, "enum-removed", where, "enum value %d (%s) removed" % (v, name)))
    for v, name in sorted(new.values.items()):
        if v not in old.values and name not in on:
            out.append(Change(COMPATIBLE, "enum-added", where, "enum value %d (%s) added" % (v, name)))


def _diff_field(pname, o, n, out):
    where = "%s.%s" % (pname, o.name)
    if o.type != n.type:
        out.append(Change(BREAKING, "type-changed", where, "type changed %s -> %s" % (o.type_label(), n.type_label())))
    if o.offset != n.offset:
        out.append(Change(BREAKING, "field-moved", where, "moved from %s to %s" % (_pos(o.offset), _pos(n.offset))))
    if o.bits != n.bits:
        out.append(Change(BREAKING, "field-resized", where, "resized from %d to %d bits" % (o.bits, n.bits)))
    if o.type == n.type:
        if (o.scale, o.cal_offset) != (n.scale, n.cal_offset):
            def cal(f):
                return "none" if not f.calibrated else "scale %g offset %g" % (f.scale, f.cal_offset)
            out.append(Change(BREAKING, "calibration-changed", where, "calibration changed: %s -> %s" % (cal(o), cal(n))))
        if o.type == "enum":
            _diff_enum(where, o, n, out)
    if o.units != n.units:
        out.append(Change(BREAKING, "units-changed", where, "units changed %r -> %r" % (o.units, n.units)))
    if o.range != n.range:
        out.append(Change(COMPATIBLE, "range-changed", where, "valid range changed %s -> %s" % (o.range, n.range)))
    if o.description != n.description:
        out.append(Change(COMPATIBLE, "description-changed", where, "description changed"))
    if sorted(o.requirements) != sorted(n.requirements):
        out.append(Change(COMPATIBLE, "requirements-changed", where, "requirement trace changed %s -> %s" % (o.requirements, n.requirements)))


def diff_icds(old, new):
    out = []
    if old.packet_id_bits != new.packet_id_bits:
        out.append(Change(BREAKING, "packet-id-resized", "icd", "packet_id_bits changed %d -> %d" % (old.packet_id_bits, new.packet_id_bits)))
    oldp = {p.id: p for p in old.packets}
    newp = {p.id: p for p in new.packets}
    for pid, op in sorted(oldp.items()):
        if pid not in newp:
            out.append(Change(BREAKING, "packet-removed", op.name, "packet 0x%02X removed" % pid))
    for pid, np_ in sorted(newp.items()):
        if pid not in oldp:
            out.append(Change(COMPATIBLE, "packet-added", np_.name, "packet 0x%02X added" % pid))
    for pid, op in sorted(oldp.items()):
        if pid not in newp:
            continue
        npk = newp[pid]
        w = npk.name
        if op.name != npk.name:
            out.append(Change(COMPATIBLE, "packet-renamed", w, "packet 0x%02X renamed %s -> %s" % (pid, op.name, npk.name)))
        if op.direction != npk.direction:
            out.append(Change(BREAKING, "direction-changed", w, "direction changed %s -> %s" % (op.direction, npk.direction)))
        if op.byte_order != npk.byte_order:
            out.append(Change(BREAKING, "byte-order-changed", w, "byte order changed %s -> %s" % (op.byte_order, npk.byte_order)))
        if op.crc != npk.crc:
            out.append(Change(BREAKING, "crc-changed", w, "CRC changed %s -> %s" % (op.crc or "none", npk.crc or "none")))
        if op.frame_bytes() != npk.frame_bytes():
            out.append(Change(BREAKING, "length-changed", w, "frame length changed %d -> %d bytes" % (op.frame_bytes(), npk.frame_bytes())))
        if op.description != npk.description:
            out.append(Change(COMPATIBLE, "description-changed", w, "packet description changed"))
        if sorted(op.requirements) != sorted(npk.requirements):
            out.append(Change(COMPATIBLE, "requirements-changed", w, "packet requirement trace changed"))

        of = {f.name: f for f in op.fields if f.type != "spare"}
        nf = {f.name: f for f in npk.fields if f.type != "spare"}
        for name, f in of.items():
            if name not in nf:
                out.append(Change(BREAKING, "field-removed", "%s.%s" % (w, name), "field removed (was at %s, width %d)" % (_pos(f.offset), f.bits)))
        occupied = _occupied(op)
        old_bits = op.frame_bytes() * 8
        for name, f in nf.items():
            if name in of:
                _diff_field(w, of[name], f, out)
                continue
            span = set(range(f.offset, f.end))
            where = "%s.%s" % (w, name)
            if span & occupied:
                out.append(Change(BREAKING, "field-added-overlapping", where,
                                  "new field occupies bits used by existing fields (%s)" % _pos(f.offset)))
            elif f.end > old_bits:
                out.append(Change(BREAKING, "field-added-beyond-length", where, "new field extends past the old frame length"))
            else:
                out.append(Change(COMPATIBLE, "field-added-in-spare", where,
                                  "new field added in previously spare bits (%s, %d bits)" % (_pos(f.offset), f.bits)))
    return out


def has_breaking(changes):
    return any(c.severity == BREAKING for c in changes)
