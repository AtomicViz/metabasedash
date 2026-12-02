from tlmwatch.incidents import group_detections, classify

S = 60


def det(detector, start, end, sev="yellow", sc="A", ch="x", score=1.0, at=None):
    return {"sc": sc, "ch": ch, "detector": detector, "severity": sev, "start": start, "end": end,
            "detected_at": at if at is not None else start, "score": score, "detail": detector}


def test_debounce_merges_one_fault_into_one_incident():
    dets = [det("zscore", 1000, 1200), det("cusum", 900, 1500), det("limits", 1300, 1320, "red"),
            det("zscore", 2000, 2100)]            # 500 s after the last end: inside a 1800 s debounce
    inc = group_detections(dets, 1800, S)
    assert len(inc) == 1
    i = inc[0]
    assert (i["start"], i["end"]) == (900, 2100)
    assert i["severity"] == "red" and i["n_detections"] == 4
    assert i["detectors"] == ["cusum", "limits", "zscore"]


def test_separate_incidents_when_gap_exceeds_debounce():
    inc = group_detections([det("zscore", 0, 100), det("zscore", 5000, 5100)], 1800, S)
    assert len(inc) == 2 and inc[0]["id"] == "INC-0001" and inc[1]["id"] == "INC-0002"


def test_different_channels_and_spacecraft_never_merge():
    dets = [det("zscore", 0, 100, ch="a"), det("zscore", 0, 100, ch="b"), det("zscore", 0, 100, sc="B", ch="a")]
    assert len(group_detections(dets, 1800, S)) == 3


def test_detected_at_is_earliest_alarm():
    inc = group_detections([det("limits", 500, 600, at=900), det("zscore", 450, 700, at=520)], 1800, S)
    assert inc[0]["detected_at"] == 520


def test_incident_ids_ordered_by_start():
    inc = group_detections([det("zscore", 9000, 9100, sc="B"), det("zscore", 100, 200, sc="C")], 1800, S)
    assert [i["sc"] for i in inc] == ["C", "B"]


def test_classification_rules():
    assert classify([det("staleness", 0, 600), det("zscore", 700, 700)], S) == "dropout"
    assert classify([det("flatline", 0, 600), det("zscore", 0, 600)], S) == "stuck"
    assert classify([det("zscore", 0, 0)], S) == "spike"
    assert classify([det("zscore", 0, 3000), det("cusum", 0, 3000)], S) == "step"
    assert classify([det("zscore", 3000, 4000), det("cusum", 0, 4000)], S) == "drift"
    assert classify([det("cusum", 0, 4000)], S) == "drift"
    assert classify([det("limits", 0, 100, "red")], S) == "limit"
