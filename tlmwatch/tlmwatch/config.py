"""Default monitoring configuration.

Everything an operator would tune at a customer site lives here: per-channel
hard limits and sensor resolution, plus detector thresholds. A JSON file passed
with --config is deep-merged over these defaults.
"""
import copy
import json

DEFAULT_CONFIG = {
    "interval_s": 60,          # nominal sample interval
    "period_s": 5700,          # orbital period used for the periodic baseline
    "channels": {
        # min_sigma: floor for the noise scale (about the sensor resolution).
        "batt_v": {"unit": "V", "min_sigma": 0.01,
                   "limits": {"red_low": 26.0, "yellow_low": 26.6,
                              "yellow_high": 29.6, "red_high": 30.0}},
        "bus_i": {"unit": "A", "min_sigma": 0.03,
                  "limits": {"red_low": 2.0, "yellow_low": 3.0,
                             "yellow_high": 8.0, "red_high": 9.0}},
        "panel_temp_a": {"unit": "degC", "min_sigma": 0.15,
                         "limits": {"red_low": -50.0, "yellow_low": -40.0,
                                    "yellow_high": 70.0, "red_high": 80.0}},
        "panel_temp_b": {"unit": "degC", "min_sigma": 0.15,
                         "limits": {"red_low": -50.0, "yellow_low": -40.0,
                                    "yellow_high": 70.0, "red_high": 80.0}},
        "wheel_rpm": {"unit": "rpm", "min_sigma": 2.0,
                      "limits": {"red_low": 300.0, "yellow_low": 800.0,
                                 "yellow_high": 4000.0, "red_high": 5000.0}},
        "link_snr": {"unit": "dB", "min_sigma": 0.15,
                     "limits": {"red_low": 2.0, "yellow_low": 4.0}},
    },
    "detectors": {
        "limits": {"enabled": True},
        "zscore": {"enabled": True, "window": 120, "z_low": 5.0, "z_high": 9.0,
                   "min_run": 3, "max_freeze": 360, "z_red": 30.0},
        "flatline": {"enabled": True, "min_run": 8, "eps_sigma": 0.02,
                     "red_run": 90},
        "staleness": {"enabled": True, "gap_factor": 5, "red_factor": 15},
        "cusum": {"enabled": True, "k": 1.0, "h": 16.0, "cap_factor": 3.0},
    },
    "incidents": {"debounce_s": 1800},
}

# Channel order used by the console and the simulator.
CHANNEL_ORDER = ["batt_v", "bus_i", "panel_temp_a", "panel_temp_b",
                 "wheel_rpm", "link_snr"]


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path=None):
    if not path:
        return copy.deepcopy(DEFAULT_CONFIG)
    with open(path) as fh:
        return deep_merge(DEFAULT_CONFIG, json.load(fh))


def channel_cfg(cfg, ch):
    """Config for a channel; unknown channels get no limits and a tiny floor."""
    return cfg["channels"].get(ch) or {"unit": "", "min_sigma": 1e-6, "limits": {}}
