"""
Create a small synthetic data set in the same format as Data Viewer exports
(tab-separated text, '.' for missing values), so the script can be tried
without real recordings.

    python examples/make_demo_data.py            -> writes examples/demo/
    python eyelink_data_quality.py examples/demo --target 960 540
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd


def make(out_root, seed=1):
    rng = np.random.default_rng(seed)
    res = 35.0                                        # pixels per degree
    target = (960, 540)
    sample_rows, trial_rows = [], []

    for p, offset_deg in (("p01", (0.3, -0.2)), ("p02", (-0.6, 0.4))):
        for trial in (1, 2, 3):
            n = 1500                                  # 1.5 s at 1000 Hz
            x = np.full(n, target[0] + offset_deg[0] * res) + rng.normal(0, 0.05 * res, n)
            y = np.full(n, target[1] + offset_deg[1] * res) + rng.normal(0, 0.05 * res, n)
            fix = np.ones(n)
            fix[700:740] = np.nan                     # short saccade between fixations
            fix[740:] = 2
            blink = np.zeros(n, dtype=int)
            n_blinks = 0
            if trial == 2:                            # one 120 ms blink
                blink[300:420] = 1
                n_blinks = 1
            lost = np.zeros(n, dtype=bool)
            if p == "p02" and trial == 3:             # 30 samples of tracking loss
                lost[1000:1030] = True
            nogaze = (blink == 1) | lost
            x[nogaze] = np.nan
            y[nogaze] = np.nan
            fix[nogaze] = np.nan
            for i in range(n):
                sample_rows.append({
                    "RECORDING_SESSION_LABEL": p, "TRIAL_INDEX": trial,
                    "RIGHT_FIX_INDEX": fix[i], "RIGHT_GAZE_X": x[i], "LEFT_GAZE_X": np.nan,
                    "RIGHT_GAZE_Y": y[i], "LEFT_GAZE_Y": np.nan,
                    "RESOLUTION_X": res, "RESOLUTION_Y": res,
                    "LEFT_IN_BLINK": 0, "RIGHT_IN_BLINK": blink[i],
                })
            trial_rows.append({
                "RECORDING_SESSION_LABEL": p, "INDEX": trial, "BLINK_COUNT": n_blinks,
                "AVERAGE_BLINK_DURATION": 120 if n_blinks else np.nan, "DURATION": n,
            })

    for sub, rows in (("sample_report", sample_rows), ("trial_report", trial_rows)):
        d = Path(out_root) / sub
        d.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(d / "260101_DEMO_FIXATION_V01.xls", sep="\t",
                                  index=False, na_rep=".", float_format="%.1f")
    return Path(out_root)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "demo"
    print(f"Demo data written to {make(out)}")
