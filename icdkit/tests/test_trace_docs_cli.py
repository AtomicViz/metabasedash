import json
import os
import subprocess
import sys

import pytest

from icdkit import cli
from icdkit.docgen import rows_for, to_html, to_markdown
from icdkit.trace import build_trace
from icdkit.validate import load_icd_file
from conftest import V1, V2, REQS


def test_trace_example(icd_v1):
    from icdkit.model import load_requirements
    t = build_trace(icd_v1, load_requirements(REQS))
    assert t["uncovered"] == ["HEO-IF-060", "HEO-IF-061"]
    assert len(t["covered"]) == 16
    assert t["coverage"]["HEO-IF-002"] == ["HK_TLM.bus_voltage"]
    assert "CMD_SET_MODE.arm_key" in t["coverage"]["HEO-IF-022"]


def test_trace_unknown_ref_is_collected(icd_v1):
    reqs = {"HEO-IF-001": {"text": "t"}}
    t = build_trace(icd_v1, reqs)
    assert "HEO-IF-002" in t["unknown"] and t["covered"] == ["HEO-IF-001"]


def test_layout_rows_cover_every_bit(icd_v1):
    for p in icd_v1.packets:
        rows = rows_for(p)
        pos = 0
        for r in rows:
            assert r["start"] == pos, (p.name, r)
            pos += r["bits"]
        assert pos == p.frame_bytes() * 8


def test_markdown_and_html_content():
    icd, reqs, _ = load_icd_file(V1)
    md = to_markdown(icd, reqs)
    assert "## 3.1 HK_TLM" in md and "| 40-51 | 5.0 | 12 | bus_voltage | uint12 | V |" in md
    assert "POWER_OFF" in md and "HEO-IF-060" in md and "not covered" in md
    html = to_html(icd, reqs)
    assert html.startswith("<!doctype html>") and "<style>" in html
    assert "http://" not in html and "https://" not in html and "<script" not in html and "<link" not in html
    assert "bus_voltage" in html and "STANDBY" in html


def run(argv, capsys):
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_validate_ok_and_failure(capsys, tmp_path):
    code, out, _ = run(["validate", V1], capsys)
    assert code == 0 and "0 error(s)" in out
    bad = tmp_path / "bad.yaml"
    bad.write_text("icd: {name: X, version: '1'}\npackets:\n  - id: 1\n    name: P\n    direction: telemetry\n"
                   "    fields:\n      - {name: a, type: uint, bits: 8, range: [0, 999]}\n")
    code, out, _ = run(["validate", str(bad)], capsys)
    assert code == 1 and "E-RANGE-TYPE" in out and "P.a" in out


def test_cli_diff_exit_codes(capsys):
    code, out, _ = run(["diff", V1, V2], capsys)
    assert code == 1 and "BREAKING (5)" in out and "COMPATIBLE (8)" in out
    code, out, _ = run(["diff", V1, V1], capsys)
    assert code == 0 and "No interface changes" in out
    code, out, _ = run(["diff", V1, V2, "--json"], capsys)
    assert len(json.loads(out)["breaking"]) == 5


def test_cli_trace(capsys):
    code, out, _ = run(["trace", V1], capsys)
    assert code == 0 and "Uncovered: HEO-IF-060, HEO-IF-061" in out
    assert run(["trace", V1, "--fail-on-uncovered"], capsys)[0] == 1
    code, out, _ = run(["trace", V1, "--format", "json"], capsys)
    assert json.loads(out)["uncovered"] == ["HEO-IF-060", "HEO-IF-061"]


def test_cli_doc(capsys, tmp_path):
    code, out, _ = run(["doc", V1, "-o", str(tmp_path)], capsys)
    assert code == 0
    names = sorted(os.listdir(tmp_path))
    assert names == ["lumen_2_payload_icd_v1.0.html", "lumen_2_payload_icd_v1.0.md"]


def test_cli_encode_decode_roundtrip(capsys):
    vals = {"uptime_s": 3600, "bus_voltage": 28.05, "temp_detector": -12.5, "temp_electronics": 41.25,
            "power_state": "OPERATE", "heater_on": "HEATER_ON", "cmd_count": 17, "cmd_reject_count": 2, "fault_flags": 0}
    code, hexs, _ = run(["encode", V1, "--packet", "HK_TLM", "--json", json.dumps(vals)], capsys)
    assert code == 0 and hexs.strip() == "01" + "00000e10af50f38a5711020000" + "00" + "04c2"
    code, out, _ = run(["decode", V1, "--hex", hexs.strip(), "--json"], capsys)
    d = json.loads(out)
    assert code == 0 and d["crc"]["ok"] is True
    byname = {f["name"]: f["value"] for f in d["fields"]}
    assert byname["bus_voltage"] == pytest.approx(28.05) and byname["power_state"] == "OPERATE"


def test_cli_decode_flags_and_crc(capsys):
    vals = {"uptime_s": 1, "bus_voltage": 28.0, "temp_detector": 0, "temp_electronics": 0, "power_state": 3,
            "heater_on": 0, "cmd_count": 0, "cmd_reject_count": 0, "fault_flags": 0}
    _, hexs, _ = run(["encode", V1, "--packet", "1", "--json", json.dumps(vals)], capsys)
    # out of range bus voltage: encode refuses, --force builds it, decode flags it with exit 1
    vals["bus_voltage"] = 39.0
    assert run(["encode", V1, "--packet", "1", "--json", json.dumps(vals)], capsys)[0] == 1
    _, bad, _ = run(["encode", V1, "--packet", "1", "--json", json.dumps(vals), "--force"], capsys)
    code, out, _ = run(["decode", V1, "--hex", bad.strip()], capsys)
    assert code == 1 and "out of range" in out
    # corrupt a byte: CRC mismatch, exit 2
    corrupt = bad.strip()[:6] + "ff" + bad.strip()[8:]
    code, out, _ = run(["decode", V1, "--hex", corrupt], capsys)
    assert code == 2 and "MISMATCH" in out


def test_cli_decode_errors(capsys):
    code, _, err = run(["decode", V1, "--hex", "ff00"], capsys)
    assert code == 2 and "cannot identify" in err
    code, _, err = run(["decode", V1, "--hex", "zz"], capsys)
    assert code == 2


def test_module_entrypoint():
    r = subprocess.run([sys.executable, "-m", "icdkit", "validate", V1], capture_output=True, text=True)
    assert r.returncode == 0 and "0 error(s)" in r.stdout
