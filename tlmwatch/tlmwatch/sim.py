"""Deterministic synthetic telemetry for a small fictional constellation.

Writes newline-delimited JSON records {"sc","ch","ts","v"} and, separately, the
ground-truth fault labels. Nothing here is imported by the detectors.
"""
import json
import math
import os
import random

EPOCH = 1767225600  # 2026-01-01T00:00:00Z
PERIOD = 5700       # seconds, ~95 min orbit
STEP = 60
SPACECRAFT = ["AURORA-1", "AURORA-2", "AURORA-3", "BOREAS-1", "BOREAS-2", "BOREAS-3"]
FAULT_TYPES = ["stuck", "drift", "step", "spike", "dropout"]

# Generative parameters (independent of the detector config on purpose).
# kind selects the periodic shape; sigma is the sample noise std.
CHANNELS = {
    "batt_v": {"sigma": 0.03, "kind": "batt"},
    "bus_i": {"sigma": 0.08, "kind": "bus"},
    "panel_temp_a": {"sigma": 0.40, "kind": "tempa"},
    "panel_temp_b": {"sigma": 0.40, "kind": "tempb"},
    "wheel_rpm": {"sigma": 6.0, "kind": "wheel"},
    "link_snr": {"sigma": 0.35, "kind": "snr"},
}


def _illum(phi):
    """Sunlit fraction vs orbit phase: smooth edges, ~38% eclipse."""
    def ramp(x):
        x = min(1.0, max(0.0, x))
        return 0.5 - 0.5 * math.cos(math.pi * x)
    return ramp(phi / 0.04) * (1.0 - ramp((phi - 0.58) / 0.04))


def _lowpass(xs, tau_steps, init):
    a = 1.0 / tau_steps
    y = init
    out = []
    for x in xs:
        y += a * (x - y)
        out.append(y)
    return out


def _baseline(kind, ts_list, offset, gain):
    """Noise-free periodic signal for the given timestamps."""
    warm = int(2 * PERIOD / STEP)
    t_all = [ts_list[0] - (warm - i) * STEP for i in range(warm)] + list(ts_list)
    phis = [((t + offset) % PERIOD) / PERIOD for t in t_all]
    ill = [_illum(p) for p in phis]
    if kind == "batt":
        lp = _lowpass(ill, 25, 0.5)
        y = [27.2 + 1.7 * gain * v for v in lp]
    elif kind == "bus":
        y = [4.5 + 2.0 * gain * v + 0.35 * math.sin(4 * math.pi * p + 1.0)
             for v, p in zip(ill, phis)]
    elif kind == "tempa":
        lp = _lowpass(ill, 22, 0.5)
        y = [-18.0 + 62.0 * gain * v for v in lp]
    elif kind == "tempb":
        lp = _lowpass(ill, 30, 0.5)
        y = [-24.0 + 50.0 * gain * v for v in lp]
    elif kind == "wheel":
        y = [2400 + 120 * gain * math.sin(2 * math.pi * p)
             + 40 * math.sin(4 * math.pi * p + 0.5) for p in phis]
    elif kind == "snr":
        def bump(p):
            x = (p - 0.30) / 0.09
            return max(0.0, 1 - x * x) ** 2
        y = [8.0 + 6.0 * gain * bump(p) for p in phis]
    else:
        raise ValueError(kind)
    return y[warm:]


def _noise(rng, n, sigma, phi=0.4):
    """AR(1) noise with marginal std sigma."""
    out = []
    e = 0.0
    inn = sigma * math.sqrt(1 - phi * phi)
    for _ in range(n):
        e = phi * e + rng.gauss(0, inn)
        out.append(e)
    return out


def _plan_faults(rng, n_per_type, n_samples, series):
    """Choose non-overlapping fault intervals (sample indices) per channel."""
    faults = []
    taken = {}  # (sc,ch) -> list of (lo, hi)
    dur = {  # (min, max) duration in samples
        "stuck": (60, 180), "drift": (120, 240), "step": (90, 200),
        "spike": (1, 2), "dropout": (20, 90),
    }
    lo_edge, hi_edge = min(360, n_samples // 4), n_samples - 90
    for ftype in FAULT_TYPES:
        placed = 0
        tries = 0
        while placed < n_per_type and tries < 2000:
            tries += 1
            sc, ch = rng.choice(series)
            d = rng.randint(*dur[ftype])
            if hi_edge - d < lo_edge:
                continue
            s = rng.randint(lo_edge, hi_edge - d)
            e = s + d
            if any(s < b + 180 and e > a - 180 for a, b in taken.get((sc, ch), [])):
                continue
            taken.setdefault((sc, ch), []).append((s, e))
            faults.append({"type": ftype, "sc": sc, "ch": ch, "i0": s, "i1": e})
            placed += 1
    return faults


def _apply_fault(f, vals, sigma, rng):
    """Mutate vals in place; return list of indices to drop (dropout)."""
    s, e = f["i0"], f["i1"]
    t = f["type"]
    if t == "stuck":
        frozen = vals[s]
        for i in range(s, e):
            vals[i] = frozen
        f["params"] = {"value": round(frozen, 4)}
    elif t == "step":
        mag = rng.uniform(3, 12) * sigma * rng.choice([-1, 1])
        for i in range(s, e):
            vals[i] += mag
        f["params"] = {"offset": round(mag, 4), "offset_sigma": round(mag / sigma, 1)}
    elif t == "drift":
        mag = rng.uniform(6, 20) * sigma * rng.choice([-1, 1])
        for i in range(s, e):
            vals[i] += mag * (i - s + 1) / (e - s)
        f["params"] = {"total": round(mag, 4), "total_sigma": round(mag / sigma, 1)}
    elif t == "spike":
        mag = rng.uniform(5, 20) * sigma * rng.choice([-1, 1])
        for i in range(s, e):
            vals[i] += mag
        f["params"] = {"offset": round(mag, 4), "offset_sigma": round(mag / sigma, 1)}
    elif t == "dropout":
        f["params"] = {}
        return list(range(s, e))
    return []


def generate(seed=7, hours=72, per_type=6, messiness=0.002, n_spacecraft=6):
    """Return (lines, labels). lines are NDJSON strings, possibly messy."""
    n = int(hours * 3600 / STEP)
    t0 = EPOCH
    ts_list = [t0 + i * STEP for i in range(n)]
    rng = random.Random(f"tlmwatch:{seed}")
    scs = SPACECRAFT[:n_spacecraft]
    series = [(sc, ch) for sc in scs for ch in CHANNELS]
    faults = _plan_faults(rng, per_type, n, series)
    # Two faults still in progress when the data ends (what an operator sees at
    # shift change): a step on one channel and a dropout on another.
    if per_type > 0:
        for ftype, (sc, ch), back in (("step", rng.choice(series), 45),
                                      ("dropout", rng.choice(series), 40)):
            if not any((f["sc"], f["ch"]) == (sc, ch) and f["i1"] > n - 400 for f in faults):
                faults.append({"type": ftype, "sc": sc, "ch": ch, "i0": n - back, "i1": n})
    by_series = {}
    for f in faults:
        by_series.setdefault((f["sc"], f["ch"]), []).append(f)

    records = []  # (ts, order, sc, ch, v)
    for si, (sc, ch) in enumerate(series):
        srng = random.Random(f"tlmwatch:{seed}:{sc}:{ch}")
        spec = CHANNELS[ch]
        offset = (SPACECRAFT.index(sc) * 937) % PERIOD
        gain = 1.0 + srng.uniform(-0.05, 0.05)
        base = _baseline(spec["kind"], ts_list, offset, gain)
        noise = _noise(srng, n, spec["sigma"])
        # slow orbit-to-orbit modulation (beta-angle-like), ~0.5% of the swing
        mod_amp = 0.005 * (max(base) - min(base))
        mod_ph = srng.uniform(0, 6.28)
        vals = [b + e + mod_amp * math.sin(2 * math.pi * i * STEP / 86400.0 + mod_ph)
                for i, (b, e) in enumerate(zip(base, noise))]
        vals = [round(v, 4) for v in vals]
        drop = set()
        frng = random.Random(f"tlmwatch:{seed}:{sc}:{ch}:faults")
        for f in by_series.get((sc, ch), []):
            drop.update(_apply_fault(f, vals, spec["sigma"], frng))
        # a few unlabelled single-sample losses (benign; must not alarm)
        for i in range(n):
            if srng.random() < 0.0005:
                drop.add(i)
        for i in range(n):
            if i not in drop:
                records.append((ts_list[i], si, sc, ch, round(vals[i], 4)))
    records.sort(key=lambda r: (r[0], r[1]))
    lines = [json.dumps({"sc": r[2], "ch": r[3], "ts": r[0], "v": r[4]},
                        separators=(",", ":")) for r in records]

    noise_counts = {"duplicates": 0, "delayed": 0, "malformed": 0}
    if messiness > 0:
        mrng = random.Random(f"tlmwatch:{seed}:messy")
        out = []
        pending = []  # (release_index, line)
        for idx, line in enumerate(lines):
            for item in [p for p in pending if p[0] <= idx]:
                out.append(item[1])
            pending = [p for p in pending if p[0] > idx]
            x = mrng.random()
            if x < messiness:                       # duplicate (immediately)
                out.append(line)
                out.append(line)
                noise_counts["duplicates"] += 1
            elif x < 2 * messiness:                 # delivered late: out of order
                pending.append((idx + mrng.randint(300, 900), line))
                noise_counts["delayed"] += 1
            elif x < 3 * messiness:                 # malformed
                kind = mrng.randint(0, 3)
                if kind == 0:
                    out.append(line[:max(5, len(line) // 2)])
                elif kind == 1:
                    out.append(line.replace('"v":', '"value":'))
                elif kind == 2:
                    rec = json.loads(line)
                    rec["v"] = "n/a"
                    out.append(json.dumps(rec))
                else:
                    out.append("#### CORRUPT FRAME ####")
                noise_counts["malformed"] += 1
            else:
                out.append(line)
        out.extend(p[1] for p in pending)
        lines = out

    labels = {
        "seed": seed, "epoch": t0, "interval_s": STEP, "period_s": PERIOD,
        "hours": hours, "spacecraft": scs, "channels": list(CHANNELS),
        "record_noise_injected": noise_counts,
        "faults": [],
    }
    for k, f in enumerate(sorted(faults, key=lambda f: (f["i0"], f["sc"], f["ch"])), 1):
        labels["faults"].append({
            "id": f"F{k:03d}", "type": f["type"], "sc": f["sc"], "ch": f["ch"],
            "start": t0 + f["i0"] * STEP, "end": t0 + (f["i1"] - 1) * STEP,
            "params": f.get("params", {}),
        })
    return lines, labels


def write(outdir, seed=7, hours=72, per_type=6, messiness=0.002):
    os.makedirs(outdir, exist_ok=True)
    lines, labels = generate(seed, hours, per_type, messiness)
    tpath = os.path.join(outdir, "telemetry.ndjson")
    lpath = os.path.join(outdir, "labels.json")
    with open(tpath, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(lpath, "w") as fh:
        json.dump(labels, fh, indent=1)
    return tpath, lpath, labels, len(lines)
