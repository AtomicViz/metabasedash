import copy

import yaml

from icdkit.validate import validate_icd, load_icd_file
from conftest import V1, V2, REQS, checked, codes, make, pkt

U8 = {"name": "a", "type": "uint", "bits": 8}


def one(fields, **kw):
    return checked([pkt(fields, **kw)])[1]


def msg(issues, code):
    return [i for i in issues if i.code == code]


def test_examples_are_clean():
    for path in (V1, V2):
        _icd, _reqs, issues = load_icd_file(path)
        assert issues == []


def test_missing_top_level():
    _icd, issues = make([])
    assert "E-SCHEMA" in codes(issues)


def test_unknown_key_reported_with_location():
    issues = one([dict(U8, bogus=1)])
    (i,) = msg(issues, "E-SCHEMA")
    assert i.where == "P.a" and "bogus" in i.message


def test_unknown_type():
    issues = one([{"name": "a", "type": "uint9000"}])
    assert "E-SCHEMA" in codes(issues) and "uint9000" in msg(issues, "E-SCHEMA")[0].message


def test_duplicate_field():
    issues = one([U8, dict(U8)])
    assert msg(issues, "E-DUP-FIELD")[0].where == "P.a"


def test_duplicate_packet_id_and_name():
    _i, issues = checked([pkt([U8], id=1, name="A"), pkt([U8], id=1, name="B"), pkt([U8], id=2, name="A")])
    assert codes(issues, "error").count("E-DUP-PACKET") == 2


def test_packet_id_does_not_fit():
    _i, issues = checked([pkt([U8], id=300)])
    assert codes(issues, "error") == ["E-PACKET-ID"]


def test_bit_width_errors():
    assert "E-BITS" in codes(one([{"name": "a", "type": "uint", "bits": 0}]))
    assert "E-BITS" in codes(one([{"name": "a", "type": "uint", "bits": 65}]))
    assert "E-BITS" in codes(one([{"name": "a", "type": "int", "bits": 1}]))
    i = msg(one([{"name": "a", "type": "float32", "bits": 16}]), "E-BITS")
    assert i and "32" in i[0].message
    assert "E-BITS" in codes(one([{"name": "a", "type": "bytes"}]))


def test_overlapping_fields():
    issues = one([{"name": "a", "type": "uint", "bits": 8}, {"name": "b", "type": "uint", "bits": 8, "offset": 12}])
    (i,) = msg(issues, "E-OVERLAP")
    assert i.where == "P.b" and "12-15" in i.message


def test_field_overlapping_packet_id():
    issues = one([{"name": "a", "type": "uint", "bits": 8, "offset": 4}])
    assert "E-OVERLAP" in codes(issues) and "<packet_id>" in msg(issues, "E-OVERLAP")[0].message


def test_field_overlapping_crc():
    issues = one([U8, {"name": "b", "type": "uint", "bits": 8}], crc16=True, length_bytes=3)
    assert "E-LENGTH" in codes(issues)
    issues = one([U8, {"name": "b", "type": "uint", "bits": 8, "offset": 16}], crc16=True, length_bytes=5)
    assert "E-OVERLAP" not in codes(issues)


def test_length_too_small():
    (i,) = msg(one([U8], length_bytes=1), "E-LENGTH")
    assert i.where == "P" and "2 bytes" in i.message


def test_enum_value_does_not_fit():
    issues = one([{"name": "e", "type": "enum", "bits": 2, "values": {0: "A", 4: "B"}}])
    (i,) = msg(issues, "E-ENUM-VALUE")
    assert i.where == "P.e" and "4" in i.message and "2 bits" in i.message


def test_enum_negative_and_duplicate_name():
    issues = one([{"name": "e", "type": "enum", "bits": 3, "values": {-1: "A", 1: "B", 2: "B"}}])
    assert codes(issues, "error") == ["E-ENUM-DUP", "E-ENUM-VALUE"]


def test_enum_yaml_boolean_name_hint():
    data = yaml.safe_load("values: {0: OFF, 1: ON}")
    issues = one([{"name": "e", "type": "enum", "bits": 1, "values": data["values"]}])
    assert "E-SCHEMA" in codes(issues) and "quote" in msg(issues, "E-SCHEMA")[0].message


def test_range_exceeds_type():
    (i,) = msg(one([{"name": "a", "type": "uint", "bits": 8, "range": [0, 300]}]), "E-RANGE-TYPE")
    assert "255" in i.message
    assert "E-RANGE-TYPE" in codes(one([{"name": "a", "type": "int", "bits": 8, "range": [-129, 0]}]))
    # calibrated: raw 12-bit * 0.01 tops out at 40.95
    assert "E-RANGE-TYPE" in codes(one([{"name": "a", "type": "uint", "bits": 12, "calibration": {"scale": 0.01}, "range": [0, 41]}]))
    assert codes(one([{"name": "a", "type": "uint", "bits": 12, "calibration": {"scale": 0.01}, "range": [0, 40.95]}]), "error") == []


def test_range_order_and_float_limit():
    assert "E-RANGE-ORDER" in codes(one([{"name": "a", "type": "uint", "bits": 8, "range": [5, 1]}]))
    assert "E-RANGE-TYPE" in codes(one([{"name": "a", "type": "float32", "range": [0, 1e39]}]))


def test_calibration_errors():
    assert "E-CAL" in codes(one([{"name": "a", "type": "uint", "bits": 8, "calibration": {"scale": 0}}]))
    assert "E-CAL" in codes(one([{"name": "a", "type": "float32", "calibration": {"scale": 2}}]))


def test_little_endian_requires_alignment():
    issues = one([{"name": "a", "type": "uint", "bits": 12}], byte_order="little")
    assert "E-BYTEORDER" in codes(issues)
    issues = one([{"name": "a", "type": "uint", "bits": 8, "offset": 12}], byte_order="little")
    assert "E-BYTEORDER" in codes(issues)


def test_unknown_requirement():
    reqs = {"R-1": {"text": "x"}}
    _i, issues = checked([pkt([dict(U8, requirements=["R-1", "R-9"])], requirements=["R-2"])], reqs)
    unk = msg(issues, "E-REQ-UNKNOWN")
    assert sorted((i.where, i.message.split()[-1]) for i in unk) == [("P", "R-2"), ("P.a", "R-9")]


def test_requirements_without_file_warns():
    _i, issues = checked([pkt([dict(U8, requirements=["R-1"])])], None)
    assert codes(issues) == ["W-REQ-UNCHECKED"]


def test_warnings_gap_and_untraced():
    issues = one([U8, {"name": "b", "type": "uint", "bits": 8, "offset": 24}])
    assert codes(issues, "warning") == ["W-GAP", "W-NO-TRACE"]
    assert "bits 16-23" in msg(issues, "W-GAP")[0].message


def test_broken_example_reports_each_problem():
    import os
    from conftest import EXAMPLES
    from icdkit.validate import load_icd_file
    _icd, _reqs, issues = load_icd_file(os.path.join(EXAMPLES, "broken_example.yaml"), check=False)
    assert codes(issues, "error") == ["E-ENUM-VALUE", "E-OVERLAP", "E-OVERLAP", "E-RANGE-TYPE", "E-REQ-UNKNOWN"]
