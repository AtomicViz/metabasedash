import os

import pytest

from icdkit.model import parse_icd
from icdkit.validate import load_icd_file, validate_icd

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(os.path.dirname(HERE), "examples")
V1 = os.path.join(EXAMPLES, "lumen2_icd_v1.yaml")
V2 = os.path.join(EXAMPLES, "lumen2_icd_v2.yaml")
REQS = os.path.join(EXAMPLES, "lumen2_requirements.yaml")


@pytest.fixture(scope="session")
def icd_v1():
    return load_icd_file(V1)[0]


@pytest.fixture(scope="session")
def icd_v2():
    return load_icd_file(V2)[0]


def make(packets, **head):
    """Build an ICD from a list of packet dicts (no file). Returns (icd, parse_issues)."""
    h = {"name": "T", "version": "1"}
    h.update(head)
    return parse_icd({"icd": h, "packets": packets})


def pkt(fields, id=1, name="P", **kw):
    d = {"id": id, "name": name, "direction": "telemetry", "fields": fields}
    d.update(kw)
    return d


def checked(packets, reqs=None, **head):
    icd, issues = make(packets, **head)
    if not any(i.severity == "error" for i in issues):
        issues = issues + validate_icd(icd, reqs)
    return icd, issues


def codes(issues, severity=None):
    return sorted(i.code for i in issues if severity is None or i.severity == severity)
