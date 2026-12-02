import math
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tlmwatch import sim, store, detect, score  # noqa: E402
from tlmwatch.config import load_config  # noqa: E402

PERIOD = 5700
STEP = 60


def make_signal(n=3000, noise=0.1, seed=1, amp=5.0, base=20.0, t0=1_767_225_600):
    """Periodic signal (orbit-synchronous, with a sharp second harmonic) + Gaussian noise."""
    rng = random.Random(seed)
    ts = [t0 + i * STEP for i in range(n)]
    vs = [base + amp * math.sin(2 * math.pi * (t - t0) / PERIOD)
          + 0.4 * amp * math.sin(6 * math.pi * (t - t0) / PERIOD) + rng.gauss(0, noise)
          for t in ts]
    return ts, vs


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def pipeline(tmp_path_factory, cfg):
    """Full seeded pipeline once per test session: simulate -> ingest -> detect."""
    d = tmp_path_factory.mktemp("pipe")
    tpath, lpath, labels, _ = sim.write(str(d), seed=7, hours=72)
    db = str(d / "tlm.db")
    con = store.init_db(db, reset=True)
    stats = store.ingest_file(con, tpath)
    _, incidents = detect.run_detection(con, cfg)
    con.close()
    return {"db": db, "labels": labels, "stats": stats, "incidents": incidents,
            "score": score.score(incidents, labels), "dir": str(d)}
