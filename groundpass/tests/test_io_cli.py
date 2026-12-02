"""Input parsing and end-to-end CLI runs on the bundled sample data."""
import json
import xml.etree.ElementTree as ET
import re

import pytest

from groundpass.cli import main
from groundpass.model import InputError, load_structured, parse_mission, parse_tles, tle_checksum

from conftest import sample

L1 = "1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753"
L2 = "2 00005  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413667"


def test_tle_checksum_known_lines():
    assert tle_checksum(L1) == 3
    assert tle_checksum(L2) == 7


def test_parse_two_and_three_line_forms():
    assert parse_tles(f"{L1}\n{L2}\n")[0].name == "SAT-00005"
    assert parse_tles(f"# comment\nVANGUARD\n{L1}\n{L2}\n")[0].name == "VANGUARD"


def test_bad_checksum_rejected():
    bad = L2[:68] + "0"
    with pytest.raises(InputError, match="checksum"):
        parse_tles(f"{L1}\n{bad}\n")


def test_sample_tles_are_labelled_synthetic(sats):
    assert len(sats) == 8
    assert all(s.name.startswith("SYNTH-") for s in sats)
    text = open(sample("sample.tle")).read()
    assert "SYNTHETIC" in text


def test_yaml_and_json_station_files_agree():
    pytest.importorskip("yaml")
    y = load_structured(sample("stations.yaml"))
    j = load_structured(sample("stations.json"))
    j.pop("_comment", None)
    assert y == j


def test_mission_rejects_unknown_satellite():
    with pytest.raises(InputError):
        parse_mission({"satellites": {"NOPE": {"priority": 1}}}, ["A"])


def test_cli_passes(tmp_path, capsys):
    out = tmp_path / "p.json"
    assert main(["passes", "--hours", "6", "--json", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["passes"] and {"aos", "los", "max_elevation_deg"} <= set(data["passes"][0])
    assert "SYNTH-" in capsys.readouterr().out


def test_cli_schedule_outputs(tmp_path, capsys):
    j, h = tmp_path / "s.json", tmp_path / "s.html"
    assert main(["schedule", "--json", str(j), "--html", str(h)]) == 0
    data = json.loads(j.read_text())
    assert data["constraint_violations"] == []
    assert data["contacts"]
    html = h.read_text()
    assert html.startswith("<!doctype html>") and html.rstrip().endswith("</html>")
    assert not re.search(r'(src|href)="(https?:)?//', html), "HTML must not load external assets"
    svgs = re.findall(r"<svg.*?</svg>", html, re.S)
    assert len(svgs) == 2
    for s in svgs:
        ET.fromstring(s)  # well-formed XML
    assert "CONSTRAINT CHECK  OK" in capsys.readouterr().out


def test_cli_whatif(tmp_path, capsys):
    j = tmp_path / "w.json"
    assert main(["whatif", "--drop-station", "GS-EQUATOR", "--json", str(j)]) == 0
    data = json.loads(j.read_text())
    eq = next(r for r in data["satellites"] if r["satellite"] == "SYNTH-EQ-A")
    assert eq["lost_all_visibility"] is True
    assert data["unmet_minutes_after"] > data["unmet_minutes_before"]
    assert "WHAT-IF" in capsys.readouterr().out


def test_cli_unknown_station_is_a_clean_error(capsys):
    assert main(["whatif", "--drop-station", "NOWHERE"]) == 2
    assert "unknown station" in capsys.readouterr().err
