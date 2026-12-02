import copy

from icdkit.diff import diff_icds, has_breaking
from conftest import checked, codes, pkt


def icd_of(fields, **kw):
    icd, issues = checked([pkt(fields, **kw)])
    assert codes(issues, "error") == [], issues
    return icd


def kinds(changes, severity=None):
    return sorted(c.kind for c in changes if severity is None or c.severity == severity)


BASE = [
    {"name": "a", "type": "uint", "bits": 8, "units": "V", "description": "first"},
    {"name": "e", "type": "enum", "bits": 3, "values": {0: "X", 1: "Y", 2: "Z"}},
    {"type": "spare", "bits": 5},
    {"name": "w", "type": "uint", "bits": 16},
    {"type": "spare", "bits": 8},
]


def variant(fn, **kw):
    fields = copy.deepcopy(BASE)
    fn(fields)
    return diff_icds(icd_of(BASE), icd_of(fields, **kw))


def test_identical_has_no_changes():
    assert diff_icds(icd_of(BASE), icd_of(copy.deepcopy(BASE))) == []


def test_field_removed_breaking():
    def f(fs):
        fs[3] = {"type": "spare", "bits": 16}
    ch = variant(f)
    assert kinds(ch) == ["field-removed"] and has_breaking(ch)
    assert ch[0].where == "P.w"


def test_field_moved_breaking():
    def f(fs):
        fs[3]["offset"] = 8 + 8 + 8 + 8  # shift 'w' 8 bits later
        fs.pop()
    ch = variant(f, length_bytes=6)
    assert "field-moved" in kinds(ch, "breaking")


def test_field_resized_breaking():
    def f(fs):
        fs[0]["bits"] = 6
        fs.insert(1, {"type": "spare", "bits": 2})
    ch = variant(f)
    assert kinds(ch) == ["field-resized"] and has_breaking(ch)


def test_type_changed_breaking():
    def f(fs):
        fs[0]["type"] = "int"
    assert kinds(variant(f)) == ["type-changed"]


def test_enum_reassigned_breaking():
    def f(fs):
        fs[1]["values"] = {0: "X", 1: "Z", 2: "Y"}
    ch = variant(f)
    assert kinds(ch) == ["enum-reassigned", "enum-reassigned"] and has_breaking(ch)


def test_enum_removed_and_renamed_breaking():
    def f(fs):
        fs[1]["values"] = {0: "X", 1: "Y2"}
    assert kinds(variant(f), "breaking") == ["enum-removed", "enum-renamed"]


def test_enum_value_added_compatible():
    def f(fs):
        fs[1]["values"] = {0: "X", 1: "Y", 2: "Z", 3: "W"}
    ch = variant(f)
    assert kinds(ch) == ["enum-added"] and not has_breaking(ch)


def test_description_change_compatible():
    def f(fs):
        fs[0]["description"] = "reworded"
    ch = variant(f)
    assert kinds(ch) == ["description-changed"] and not has_breaking(ch)


def test_field_added_in_spare_compatible():
    def f(fs):
        fs[4] = {"name": "n", "type": "uint", "bits": 8}
    ch = variant(f)
    assert kinds(ch) == ["field-added-in-spare"] and not has_breaking(ch)


def test_field_added_in_spare_inside_byte():
    def f(fs):
        fs[2] = {"name": "n", "type": "uint", "bits": 5}
    assert kinds(variant(f)) == ["field-added-in-spare"]


def test_field_added_overlapping_is_breaking():
    def f(fs):
        fs[3] = {"name": "n", "type": "uint", "bits": 16}  # reuses the bits of removed field w
    assert kinds(variant(f), "breaking") == ["field-added-overlapping", "field-removed"]


def test_field_appended_past_length_is_breaking():
    def f(fs):
        fs.append({"name": "n", "type": "uint", "bits": 8})
    ch = variant(f)
    assert kinds(ch, "breaking") == ["field-added-beyond-length", "length-changed"]


def test_calibration_and_units_breaking_range_compatible():
    def f(fs):
        fs[0]["calibration"] = {"scale": 2}
        fs[0]["units"] = "mV"
        fs[0]["range"] = [0, 10]
    ch = variant(f)
    assert kinds(ch, "breaking") == ["calibration-changed", "units-changed"]
    assert kinds(ch, "compatible") == ["range-changed"]


def test_packet_level_changes():
    old = icd_of(BASE)
    assert kinds(diff_icds(old, icd_of(BASE, crc16=True)), "breaking") == ["crc-changed", "length-changed"]
    assert "direction-changed" in kinds(diff_icds(old, icd_of(BASE, direction="command")))
    assert kinds(diff_icds(old, icd_of(BASE, name="Q"))) == ["packet-renamed"]


def test_packet_added_and_removed():
    a, _ = checked([pkt(BASE, id=1, name="A")])
    b, _ = checked([pkt(BASE, id=1, name="A"), pkt(BASE, id=2, name="B")])
    assert kinds(diff_icds(a, b)) == ["packet-added"]
    assert kinds(diff_icds(b, a)) == ["packet-removed"] and has_breaking(diff_icds(b, a))


def test_example_v1_to_v2(icd_v1, icd_v2):
    ch = diff_icds(icd_v1, icd_v2)
    assert kinds(ch, "breaking") == ["calibration-changed", "enum-reassigned", "field-removed", "field-resized", "type-changed"]
    assert kinds(ch, "compatible") == sorted(["description-changed"] * 3 + ["enum-added"] * 3 + ["field-added-in-spare", "packet-added"])
    assert diff_icds(icd_v1, icd_v1) == []
