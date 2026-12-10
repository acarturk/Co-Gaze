"""Run with:  python -m pytest"""

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

import eyelink_data_quality as edq   # noqa: E402
import make_demo_data                # noqa: E402


@pytest.fixture()
def demo(tmp_path):
    return make_demo_data.make(tmp_path / "demo")


def summary_of(path):
    s = pd.read_excel(path, sheet_name="Summary")
    return dict(zip(s["Item"], s["Value"]))


def test_folder_mode(demo):
    assert edq.main([str(demo), "--target", "960", "540"]) == 0
    out = demo / "results" / "data_quality_report_DEMO_FIXATION.xlsx"
    s = summary_of(out)
    assert s["Sessions"] == 2 and s["Trials"] == 6
    assert s["Blink samples (removed)"] == 240          # 2 participants x 120
    assert s["Blink events"] == 2
    assert s["Tracking-loss samples, not blink (removed)"] == 30
    assert s["Trials matched with sample report"] == 6

    part = pd.read_excel(out, sheet_name="Per_Participant").set_index(edq.PART)
    # simulated offsets: p01 (0.3, -0.2) deg, p02 (-0.6, 0.4) deg
    assert part.loc["p01", "mean_Accuracy_deg"] == pytest.approx(0.36, abs=0.02)
    assert part.loc["p02", "mean_Accuracy_deg"] == pytest.approx(0.72, abs=0.02)
    # noise SD 0.05 deg per axis -> SD ~0.071, RMS-S2S ~0.1
    assert part.loc["p01", "mean_Prec_SD_deg"] == pytest.approx(0.0707, abs=0.005)
    assert part.loc["p01", "mean_Prec_RMS_S2S_deg"] == pytest.approx(0.1, abs=0.01)

    loss = pd.read_excel(out, sheet_name="DataLoss_Trial").set_index([edq.PART, edq.TRIAL])
    assert loss.loc[("p01", 2), "B_data_loss_pct"] == pytest.approx(8.0)
    assert loss.loc[("p01", 2), "blink_pct"] == pytest.approx(8.0)
    assert (demo / "results" / "data_quality_overview.xlsx").exists()


def test_single_file_and_missing_target(demo, tmp_path):
    sample = demo / "sample_report" / "260101_DEMO_FIXATION_V01.xls"
    assert edq.main([str(sample)]) == 2                 # no target given -> clear error
    out = tmp_path / "one.xlsx"
    assert edq.main([str(sample), "-o", str(out), "--target", "960", "540",
                     "--filter", "RECORDING_SESSION_LABEL=p01"]) == 0
    assert summary_of(out)["Sessions"] == 1


def test_category_name():
    assert edq.category_name("260911_SACCADE_ANTI_SIMPLE_FOVEAL_V01.xls") == "SACCADE_ANTI_SIMPLE_FOVEAL"
    assert edq.category_name("x_PRO_COMPLEX_y.txt", r"(PRO|ANTI)_(SIMPLE|COMPLEX)") == "PRO_COMPLEX"
