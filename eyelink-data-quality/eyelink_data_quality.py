#!/usr/bin/env python
r"""
eyelink_data_quality.py
=======================

Accuracy, precision (SD and RMS sample-to-sample) and data loss for SR Research
EyeLink recordings, computed from Data Viewer Sample Reports and (optionally)
Trial Reports. Results are written to Excel workbooks.

Metrics are reported per fixation, per trial and per participant/session:

  Accuracy    mean offset between gaze and the fixation target (deg)
  Precision   SD of gaze around its mean, and RMS of sample-to-sample
              differences within a fixation (deg)
  Data loss   A: from samples  -> blink samples + tracking-loss samples
              B: from the Trial Report -> BLINK_COUNT * AVERAGE_BLINK_DURATION
                 / DURATION * 100

Usage
-----
  One file:
    python eyelink_data_quality.py sample_report.xls --target 960 540
    python eyelink_data_quality.py sample_report.xls --trial-report trial_report.xls --target 960 540

  A whole folder (sample reports and trial reports in sub-folders, matched by
  file name):
    python eyelink_data_quality.py path/to/quality_report --target 960 540

Run with --help for all options. See README.md for the folder layout, the
required Sample Report columns and the formulas.
@mlkcglyn
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

__version__ = "1.0.0"

PART, TRIAL, FIX = "RECORDING_SESSION_LABEL", "TRIAL_INDEX", "FIX_INDEX"
DATA_EXT = {".xls", ".xlsx", ".txt", ".csv", ".tsv"}

NUMERIC_COLS = [
    "RIGHT_FIX_INDEX", "LEFT_FIX_INDEX",
    "RIGHT_GAZE_X", "LEFT_GAZE_X", "RIGHT_GAZE_Y", "LEFT_GAZE_Y",
    "RESOLUTION_X", "RESOLUTION_Y", "LEFT_IN_BLINK", "RIGHT_IN_BLINK",
]


class DataError(Exception):
    """Raised for problems in an input file (missing columns etc.)."""


# =============================================================================
# Reading files
# =============================================================================
def load_table(path, sheet=0) -> pd.DataFrame:
    """Read a real Excel file, or a Data Viewer export.

    Data Viewer writes its reports as tab-separated text, often with an .xls
    extension, and uses '.' for missing values. The file type is detected from
    the first bytes, not the extension.
    """
    path = Path(path)
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"PK"):                                   # .xlsx
        return pd.read_excel(path, sheet_name=sheet, na_values=["."], engine="openpyxl")
    if head.startswith(b"\xd0\xcf\x11\xe0"):                     # binary .xls
        try:
            return pd.read_excel(path, sheet_name=sheet, na_values=["."], engine="xlrd")
        except ImportError as e:
            raise DataError(f"{path.name} is an old binary .xls file; "
                            "install xlrd (pip install xlrd) to read it") from e

    enc = "utf-16" if head.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    with open(path, encoding=enc, errors="replace") as f:
        first_line = f.readline()
    sep = "\t" if "\t" in first_line else ("," if "," in first_line else ";")
    kw = dict(sep=sep, na_values=["."], low_memory=False)
    try:
        return pd.read_csv(path, encoding=enc, **kw)
    except UnicodeDecodeError:
        return pd.read_csv(path, encoding="latin-1", **kw)


def to_num(df, cols):
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def clean_keys(df, label):
    """Participant label as text, trial index as integer where possible, so that
    sample and trial reports always match."""
    df[PART] = df[PART].astype(str).str.strip()
    df[TRIAL] = pd.to_numeric(df[TRIAL], errors="coerce")
    bad = df[TRIAL].isna().sum()
    if bad:
        print(f"  note: {bad} rows in the {label} without a numeric trial index were dropped")
        df = df[df[TRIAL].notna()].copy()
    if (df[TRIAL] % 1 == 0).all():
        df[TRIAL] = df[TRIAL].astype("int64")
    return df


# =============================================================================
# Preparing the sample report
# =============================================================================
def apply_filters(df, filters):
    """Keep only rows where COLUMN == VALUE for every --filter given."""
    for flt in filters or []:
        col, _, val = flt.partition("=")
        col, val = col.strip(), val.strip()
        if col not in df.columns:
            raise DataError(f"--filter column '{col}' is not in the sample report")
        before = len(df)
        df = df[df[col].astype(str).str.strip() == val]
        print(f"  filter {col} == {val!r}: kept {len(df):,} of {before:,} samples")
    if df.empty:
        raise DataError("no samples left after --filter")
    return df


def prepare(df, cfg) -> pd.DataFrame:
    """Add gaze, fixation index, blink/missing flags and offsets from target."""
    missing = [c for c in (PART, TRIAL) if c not in df.columns]
    if missing:
        raise DataError(f"sample report is missing column(s): {', '.join(missing)}")

    df = df.dropna(how="all").copy()
    df = clean_keys(df, "sample report")
    # Row order of the export = time order. Kept before filtering so that gaps
    # left by a filter are not treated as consecutive samples.
    df["SAMPLE_ORDER"] = np.arange(len(df))
    df = to_num(df, NUMERIC_COLS + [cfg.target_x_col, cfg.target_y_col])
    df = apply_filters(df, cfg.filter)

    for c in NUMERIC_COLS:                       # monocular exports lack one eye
        if c not in df.columns:
            df[c] = np.nan
    for c in ("RESOLUTION_X", "RESOLUTION_Y"):
        if df[c].isna().all():
            raise DataError(f"column {c} is missing or empty; add it to the Sample Report "
                            "(it converts pixels to degrees)")

    # ---- which eye ----
    rx, ry, lx, ly = (df["RIGHT_GAZE_X"], df["RIGHT_GAZE_Y"],
                      df["LEFT_GAZE_X"], df["LEFT_GAZE_Y"])
    if cfg.eye == "right":
        use_right = pd.Series(True, index=df.index)
    elif cfg.eye == "left":
        use_right = pd.Series(False, index=df.index)
    else:                                        # auto: right if available, else left
        use_right = rx.notna()
    df["GAZE_X"] = np.where(use_right, rx, lx)
    df["GAZE_Y"] = np.where(use_right, ry, ly)
    df[FIX] = np.where(use_right, df["RIGHT_FIX_INDEX"], df["LEFT_FIX_INDEX"])
    has_gaze = df["GAZE_X"].notna()
    df["EYE_USED"] = np.where(~has_gaze, "", np.where(use_right, "R", "L"))
    if df["GAZE_X"].isna().all():
        raise DataError(f"no gaze data for eye='{cfg.eye}' "
                        "(check RIGHT_/LEFT_GAZE_X columns or the --eye option)")

    # ---- blink / tracking loss ----
    rb, lb = df["RIGHT_IN_BLINK"].eq(1), df["LEFT_IN_BLINK"].eq(1)
    df["IS_BLINK"] = rb if cfg.eye == "right" else lb if cfg.eye == "left" else (rb | lb)
    df["IS_MISSING"] = ~df["IS_BLINK"] & (df["GAZE_X"].isna() | df["GAZE_Y"].isna())
    df["IS_VALID"] = ~df["IS_BLINK"] & ~df["IS_MISSING"]

    # ---- offset from target in degrees ----
    if cfg.target_x_col in df.columns and cfg.target_y_col in df.columns:
        tx, ty = df[cfg.target_x_col], df[cfg.target_y_col]
        cfg.target_source = f"columns {cfg.target_x_col}/{cfg.target_y_col}"
    elif cfg.target is not None:
        tx, ty = cfg.target
        cfg.target_source = f"{tx:g}, {ty:g} px (--target)"
    else:
        raise DataError(f"no target position: the sample report has no "
                        f"{cfg.target_x_col}/{cfg.target_y_col} columns, so pass "
                        "--target X Y (pixels), e.g. --target 960 540")
    # RESOLUTION_X/Y in the Sample Report = pixels per degree at that gaze position
    df["Degs_from_TargX"] = (df["GAZE_X"] - tx) / df["RESOLUTION_X"]
    df["Degs_from_TargY"] = (df["GAZE_Y"] - ty) / df["RESOLUTION_Y"]
    df["Degs_from_Targ_dist"] = np.hypot(df["Degs_from_TargX"], df["Degs_from_TargY"])
    return df


# =============================================================================
# Metrics
# =============================================================================
def add_s2s(clean):
    """Sample-to-sample differences (deg) within each fixation. Only truly
    consecutive samples are used, so removed samples are never bridged."""
    clean = clean.sort_values("SAMPLE_ORDER")
    g = clean.groupby([PART, TRIAL, FIX], sort=False)
    consecutive = g["SAMPLE_ORDER"].diff().eq(1)
    res_x = (clean["RESOLUTION_X"] + g["RESOLUTION_X"].shift()) / 2
    res_y = (clean["RESOLUTION_Y"] + g["RESOLUTION_Y"].shift()) / 2
    clean["Degs_S2S_X"] = (g["GAZE_X"].diff() / res_x).where(consecutive)
    clean["Degs_S2S_Y"] = (g["GAZE_Y"].diff() / res_y).where(consecutive)
    clean["SqrDegs_S2SX"] = clean["Degs_S2S_X"] ** 2
    clean["SqrDegs_S2SY"] = clean["Degs_S2S_Y"] ** 2
    return clean


def quality_metrics(clean, keys):
    """Accuracy and precision for each group defined by keys."""
    g = clean.groupby(keys)
    out = pd.DataFrame({
        "n_samples": g.size(),
        "eye": g["EYE_USED"].agg(lambda s: "".join(sorted(set(s)))),
        "Acc_X_deg": g["Degs_from_TargX"].mean(),
        "Acc_Y_deg": g["Degs_from_TargY"].mean(),
        "Acc_mean_dist_deg": g["Degs_from_Targ_dist"].mean(),
        "Prec_SD_X_deg": g["Degs_from_TargX"].std(ddof=1),
        "Prec_SD_Y_deg": g["Degs_from_TargY"].std(ddof=1),
    })
    out.insert(4, "Accuracy_deg", np.hypot(out["Acc_X_deg"], out["Acc_Y_deg"]))
    out["Prec_SD_deg"] = np.hypot(out["Prec_SD_X_deg"], out["Prec_SD_Y_deg"])
    out["Prec_RMS_X_deg"] = np.sqrt(g["SqrDegs_S2SX"].mean())
    out["Prec_RMS_Y_deg"] = np.sqrt(g["SqrDegs_S2SY"].mean())
    out["Prec_RMS_S2S_deg"] = np.hypot(out["Prec_RMS_X_deg"], out["Prec_RMS_Y_deg"])
    return out


def sample_counts(df, keys):
    g = df.groupby(keys)
    out = pd.DataFrame({
        "total_samples": g.size(),
        "blink_samples": g["IS_BLINK"].sum(),
        "missing_samples": g["IS_MISSING"].sum(),
        "valid_samples": g["IS_VALID"].sum(),
    })
    out["deleted_samples"] = out["blink_samples"] + out["missing_samples"]
    out["blink_pct"] = 100 * out["blink_samples"] / out["total_samples"]
    out["data_loss_pct"] = 100 * out["deleted_samples"] / out["total_samples"]
    return out


def blink_events(df, keys):
    """Number of separate blinks (runs of consecutive blink samples)."""
    d = df.sort_values("SAMPLE_ORDER")
    prev_order = d.groupby([PART, TRIAL])["SAMPLE_ORDER"].shift()
    prev_blink = d.groupby([PART, TRIAL])["IS_BLINK"].shift(fill_value=False).astype(bool)
    continues = prev_blink & (d["SAMPLE_ORDER"] - prev_order).eq(1)
    start = d["IS_BLINK"] & ~continues
    return start.groupby([d[k] for k in keys]).sum().rename("blink_events")


def trial_report_loss(path, sheet=0):
    """Data loss method B from a Data Viewer Trial Report, per trial and per
    participant. AVERAGE_BLINK_DURATION is '.' for trials without blinks and is
    counted as 0."""
    tr = load_table(path, sheet)
    if TRIAL not in tr.columns and "INDEX" in tr.columns:
        tr = tr.rename(columns={"INDEX": TRIAL})
    need = [PART, TRIAL, "BLINK_COUNT", "AVERAGE_BLINK_DURATION", "DURATION"]
    missing = [c for c in need if c not in tr.columns]
    if missing:
        raise DataError(f"trial report {Path(path).name} is missing column(s): "
                        f"{', '.join(missing)}")
    tr = tr.dropna(subset=[PART]).copy()
    tr = clean_keys(tr, "trial report")
    tr = to_num(tr, ["BLINK_COUNT", "AVERAGE_BLINK_DURATION", "DURATION"])
    tr["B_blink_count"] = tr["BLINK_COUNT"].fillna(0)
    tr["B_avg_blink_dur_ms"] = tr["AVERAGE_BLINK_DURATION"].fillna(0)
    tr["B_duration_ms"] = tr["DURATION"].where(tr["DURATION"] > 0)
    tr["B_blink_time_ms"] = tr["B_blink_count"] * tr["B_avg_blink_dur_ms"]
    tr["B_data_loss_pct"] = 100 * tr["B_blink_time_ms"] / tr["B_duration_ms"]
    per_trial = tr.set_index([PART, TRIAL])[["B_blink_count", "B_avg_blink_dur_ms",
                                             "B_duration_ms", "B_blink_time_ms",
                                             "B_data_loss_pct"]]
    g = per_trial.groupby(level=PART)
    per_part = pd.DataFrame({
        "B_n_trials": g.size(),
        "B_blink_count": g["B_blink_count"].sum(),
        "B_blink_time_ms": g["B_blink_time_ms"].sum(),
        "B_duration_ms": g["B_duration_ms"].sum(),
        "B_data_loss_mean_of_trials_pct": g["B_data_loss_pct"].mean(),
    })
    per_part["B_data_loss_pooled_pct"] = 100 * per_part["B_blink_time_ms"] / per_part["B_duration_ms"]
    return per_trial, per_part


# =============================================================================
# One analysis = one sample report (+ optional trial report)
# =============================================================================
METHODS = [
    ("GAZE_X / GAZE_Y",
     "Gaze of the eye chosen with --eye. 'auto' = right eye where it has data, otherwise left eye."),
    ("FIX_INDEX", "RIGHT_FIX_INDEX or LEFT_FIX_INDEX, from the same eye as the gaze sample."),
    ("Degs_from_Targ", "(GAZE - TARGET) / RESOLUTION, RESOLUTION = pixels per degree."),
    ("Accuracy_deg", "SQRT(mean(Degs_X)^2 + mean(Degs_Y)^2). Positive and negative offsets cancel."),
    ("Acc_mean_dist_deg", "Mean of SQRT(Degs_X^2 + Degs_Y^2) per sample. Offsets do not cancel."),
    ("Prec_SD_deg", "SQRT(SD(Degs_X)^2 + SD(Degs_Y)^2), sample SD (ddof = 1)."),
    ("Prec_RMS_S2S_deg",
     "SQRT(RMS_X^2 + RMS_Y^2), RMS = SQRT(mean(((GAZE_n - GAZE_n-1) / mean RESOLUTION)^2)), "
     "consecutive samples within one fixation only. Depends on sampling rate and filter settings."),
    ("blink_samples", "Samples with IN_BLINK = 1 (either eye with --eye auto). Removed."),
    ("missing_samples", "Samples with no gaze that are not blinks (tracking loss). Removed."),
    ("data_loss_pct", "Method A: (blink + missing samples) / total samples * 100."),
    ("blink_events", "Number of separate runs of blink samples."),
    ("enough_samples", "Fixation has >= --min-samples valid samples. Participant means use only these."),
    ("Per_Trial metrics", "All valid fixation samples of the trial pooled; RMS from within-fixation S2S."),
    ("Per_Participant metrics", "Mean of per-fixation values (fixations with enough samples)."),
    ("B_data_loss_pct",
     "Method B (Trial Report): BLINK_COUNT * AVERAGE_BLINK_DURATION / DURATION * 100. "
     "No blinks ('.') counts as 0. Blinks only, no tracking loss."),
    ("B_data_loss_pooled_pct", "Per participant: total blink time / total trial duration * 100."),
    ("B_data_loss_mean_of_trials_pct", "Per participant: mean of the per-trial B percentages."),
    ("blink_pct_A_minus_B",
     "Per trial: sample-based blink % minus B %. Differences arise when the sample report covers "
     "only part of the trial (e.g. an interest period) and from Data Viewer's blink definition."),
]


def analyse(sample_file, trial_file, output_file, name, cfg):
    print(f"Reading {sample_file} ...")
    df = prepare(load_table(sample_file, cfg.sheet), cfg)
    print(f"  {len(df):,} samples, {df[PART].nunique()} sessions, "
          f"{df.groupby(PART)[TRIAL].nunique().sum()} trials")

    # ---- data loss from samples (method A) ----
    loss_trial = sample_counts(df, [PART, TRIAL]).join(blink_events(df, [PART, TRIAL]))
    loss_part = sample_counts(df, [PART]).join(blink_events(df, [PART]))
    loss_part["n_trials"] = df.groupby(PART)[TRIAL].nunique()
    total = sample_counts(df.assign(_ALL="ALL"), ["_ALL"]).iloc[0]

    # ---- accuracy and precision on valid fixation samples ----
    clean = df[df["IS_VALID"]]
    no_fix = int(clean[FIX].isna().sum())
    clean_fix = add_s2s(clean.dropna(subset=[FIX]).copy())
    if clean_fix.empty:
        raise DataError("no valid samples inside fixations (check *_FIX_INDEX columns)")

    per_fix = quality_metrics(clean_fix, [PART, TRIAL, FIX])
    per_fix["enough_samples"] = per_fix["n_samples"] >= cfg.min_samples

    per_trial = quality_metrics(clean_fix, [PART, TRIAL])
    per_trial.insert(1, "n_fixations", clean_fix.groupby([PART, TRIAL])[FIX].nunique())
    per_trial = per_trial.join(loss_trial[["total_samples", "blink_samples", "blink_events",
                                           "missing_samples", "data_loss_pct"]], how="outer")

    metric_cols = [c for c in per_fix.columns if c.endswith("_deg")]
    good = per_fix[per_fix["enough_samples"]]
    per_part = good.groupby(PART)[metric_cols].mean().add_prefix("mean_")
    per_part = per_part.reindex(loss_part.index)
    per_part.insert(0, "n_fixations_used", good.groupby(PART).size())
    per_part.insert(1, "n_fixations_total", per_fix.groupby(PART).size())
    per_part[["n_fixations_used", "n_fixations_total"]] = \
        per_part[["n_fixations_used", "n_fixations_total"]].fillna(0).astype(int)
    per_part = per_part.join(loss_part[["n_trials", "total_samples", "blink_samples",
                                        "blink_events", "missing_samples", "deleted_samples",
                                        "blink_pct", "data_loss_pct"]])

    # ---- data loss from the trial report (method B) ----
    n_trials = len(loss_trial)
    trial_rep = part_rep = None
    if trial_file:
        print(f"Reading trial report {trial_file} ...")
        trial_rep, part_rep = trial_report_loss(trial_file, cfg.sheet)
        matched = trial_rep.index.intersection(loss_trial.index)
        only_tr, only_samp = len(trial_rep) - len(matched), n_trials - len(matched)
        if len(matched) == 0:
            print("  WARNING: no trial in the trial report matches the sample report "
                  "(compare RECORDING_SESSION_LABEL and TRIAL_INDEX/INDEX)")
        elif only_tr or only_samp:
            print(f"  note: {only_tr} trials only in trial report, {only_samp} only in sample report")

        loss_trial = loss_trial.join(trial_rep, how="outer")
        loss_trial["blink_pct_A_minus_B"] = loss_trial["blink_pct"] - loss_trial["B_data_loss_pct"]
        per_trial = per_trial.join(trial_rep[["B_blink_count", "B_duration_ms",
                                              "B_data_loss_pct"]], how="outer")
        per_part = per_part.join(part_rep, how="outer")
        b_rows = [
            ("--- Data loss method B (Trial Report) ---", ""),
            ("Trial report file", str(trial_file)),
            ("Trials in trial report", len(trial_rep)),
            ("Trials matched with sample report", len(matched)),
            ("Trials only in trial report / only in sample report", f"{only_tr} / {only_samp}"),
            ("Blinks (BLINK_COUNT total)", int(part_rep["B_blink_count"].sum())),
            ("Data loss B % (pooled: total blink time / total duration)",
             _r(100 * part_rep["B_blink_time_ms"].sum() / part_rep["B_duration_ms"].sum())),
            ("Data loss B % (mean of trials)", _r(trial_rep["B_data_loss_pct"].mean())),
        ]
    else:
        b_rows = [("Data loss method B (Trial Report)", "skipped: no trial report")]

    summary = pd.DataFrame([
        ("Name", name),
        ("Sample report", str(sample_file)),
        ("Script version", __version__),
        ("Eye", cfg.eye),
        ("Filters", "; ".join(cfg.filter) if cfg.filter else "none"),
        ("Target", cfg.target_source),
        ("Sessions", df[PART].nunique()),
        ("Trials", n_trials),
        ("Fixations analysed", len(per_fix)),
        (f"Fixations with >= {cfg.min_samples} samples", int(per_fix["enough_samples"].sum())),
        ("Total samples", int(total.total_samples)),
        ("Blink samples (removed)", int(total.blink_samples)),
        ("Blink events", int(loss_part["blink_events"].sum())),
        ("Tracking-loss samples, not blink (removed)", int(total.missing_samples)),
        ("Total removed samples", int(total.deleted_samples)),
        ("Blink %", _r(total.blink_pct)),
        ("Data loss % (blink + missing)", _r(total.data_loss_pct)),
        ("Valid samples kept", int(total.valid_samples)),
        ("Valid samples outside fixations (not in metrics)", no_fix),
        ("Grand mean accuracy (deg)", _r(good["Accuracy_deg"].mean())),
        ("Grand mean precision SD (deg)", _r(good["Prec_SD_deg"].mean())),
        ("Grand mean precision RMS-S2S (deg)", _r(good["Prec_RMS_S2S_deg"].mean())),
    ] + b_rows, columns=["Item", "Value"])

    print(f"Writing {output_file} ...")
    sheets = {
        "Summary": summary,
        "Per_Participant": per_part.round(4).reset_index(),
        "Per_Trial": per_trial.round(4).reset_index(),
        "Per_Fixation": per_fix.round(4).reset_index(),
        "DataLoss_Trial": loss_trial.round(4).reset_index(),
    }
    if trial_rep is not None:
        sheets["DataLoss_B_Trial"] = trial_rep.round(4).reset_index()
        sheets["DataLoss_B_Participant"] = part_rep.round(4).reset_index()
    sheets["Methods"] = pd.DataFrame(METHODS, columns=["Column", "Definition"])
    write_workbook(output_file, sheets, freeze="B2", max_width=60)
    return summary, per_part


def _r(x, nd=3):
    return round(float(x), nd) if pd.notna(x) else ""


def write_workbook(path, sheets, freeze="B2", max_width=60):
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, table in sheets.items():
            table.to_excel(xw, sheet_name=name, index=False)
        for ws in xw.book.worksheets:
            ws.freeze_panes = freeze
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = \
                    min(max_width, max(10, len(str(col[0].value)) + 2))


# =============================================================================
# Folder mode
# =============================================================================
def category_name(path, pattern=None):
    """Name used to match a sample report with its trial report.

    Default: file name without a leading date/number prefix ('260911_') and
    without a trailing version ('_V01'), in upper case.
    With --category-pattern, the first regex match in the file name is used.
    """
    stem = Path(path).stem
    if pattern:
        m = re.search(pattern, stem, flags=re.I)
        if m:
            return m.group(0).upper()
    name = re.sub(r"^\d+[_-]", "", stem)
    name = re.sub(r"[_-]v\d+$", "", name, flags=re.I)
    return name.upper()


def data_files(folder):
    if folder is None or not folder.exists():
        return []
    return sorted(p for p in folder.rglob("*")
                  if p.is_file() and p.suffix.lower() in DATA_EXT
                  and not p.name.startswith(("~$", "."))
                  and not p.name.lower().startswith("data_quality_"))


def find_subfolder(root, keywords):
    for p in sorted(root.iterdir()):
        if p.is_dir() and any(k in p.name.lower() for k in keywords):
            return p
    return None


def find_jobs(root, cfg):
    """Return a list of (name, group, sample_file, trial_file or None)."""
    sample_dir = find_subfolder(root, cfg.sample_keywords)
    trial_dir = find_subfolder(root, cfg.trial_keywords)
    if sample_dir is None:
        raise DataError(f"no sub-folder of {root} has any of {cfg.sample_keywords} in its name")
    print(f"Sample reports: {sample_dir}")
    print(f"Trial reports : {trial_dir or 'none found -> data loss method B skipped'}")

    def group_of(f, base):
        return f.parent.relative_to(base).as_posix() if f.parent != base else ""

    trials = {}
    for f in data_files(trial_dir):
        trials.setdefault(category_name(f, cfg.category_pattern), []).append((group_of(f, trial_dir), f))

    jobs = []
    for f in data_files(sample_dir):
        cat = category_name(f, cfg.category_pattern)
        group = group_of(f, sample_dir)
        cands = trials.get(cat, [])
        same_group = [t for g, t in cands if g == group]
        trial_file = (same_group or [t for _, t in cands] or [None])[0]
        jobs.append((cat, group, f, trial_file))
    return jobs


def unique_output(out_dir, cat, group, used):
    base = cat if not group else f"{cat}_{re.sub(r'[^A-Za-z0-9]+', '-', group)}"
    name, i = base, 2
    while name.lower() in used:
        name, i = f"{base}_{i}", i + 1
    used.add(name.lower())
    return out_dir / f"data_quality_report_{name}.xlsx"


OVERVIEW_KEYS = {
    "Name": "Name", "Sessions": "Sessions", "Trials": "Trials",
    "Fixations analysed": "Fixations", "Total samples": "Total samples",
    "Blink %": "Blink % (A)", "Data loss % (blink + missing)": "Data loss % (A)",
    "Grand mean accuracy (deg)": "Accuracy (deg)",
    "Grand mean precision SD (deg)": "Precision SD (deg)",
    "Grand mean precision RMS-S2S (deg)": "Precision RMS-S2S (deg)",
    "Data loss B % (pooled: total blink time / total duration)": "Data loss % (B, pooled)",
    "Data loss B % (mean of trials)": "Data loss % (B, mean of trials)",
    "Trials matched with sample report": "B trials matched",
}


def run_folder(root, cfg):
    jobs = find_jobs(root, cfg)
    if not jobs:
        raise DataError(f"no sample report files ({', '.join(sorted(DATA_EXT))}) found")
    out_dir = Path(cfg.output) if cfg.output else root / "results"
    out_dir.mkdir(parents=True, exist_ok=True)

    rows, parts, problems, used = [], [], [], set()
    for i, (cat, group, sample, trial) in enumerate(jobs, 1):
        print(f"\n===== [{i}/{len(jobs)}] {cat} ({group or '-'}) =====")
        out = unique_output(out_dir, cat, group, used)
        try:
            summary, per_part = analyse(sample, trial, out, cat, cfg)
        except Exception as e:                    # one bad file does not stop the rest
            print(f"ERROR in {sample.name}: {e}")
            problems.append((cat, str(sample), f"{type(e).__name__}: {e}"))
            continue
        s = dict(zip(summary["Item"], summary["Value"]))
        row = {new: s.get(old, "") for old, new in OVERVIEW_KEYS.items()}
        row.update(Group=group, **{"Sample report": sample.name,
                                   "Trial report": trial.name if trial else "none"})
        rows.append(row)
        parts.append(per_part.reset_index().assign(Name=cat, Group=group))

    sheets = {}
    if rows:
        ov = pd.DataFrame(rows)
        sheets["Overview"] = ov[["Name", "Group"] + [c for c in ov.columns if c not in ("Name", "Group")]]
        allp = pd.concat(parts, ignore_index=True)
        front = ["Name", "Group", PART]
        sheets["Per_Participant_all"] = allp[front + [c for c in allp.columns if c not in front]].round(4)
    if problems:
        sheets["Errors"] = pd.DataFrame(problems, columns=["Name", "File", "Error"])
    out = out_dir / "data_quality_overview.xlsx"
    write_workbook(out, sheets, freeze="C2", max_width=45)

    if rows:
        print("\n" + sheets["Overview"].drop(columns=["Sample report", "Trial report"]).to_string(index=False))
    print(f"\nResults in {out_dir}")
    if problems:
        print(f"{len(problems)} file(s) failed; see the Errors sheet in {out.name}.")
    return 1 if problems and not rows else 0


# =============================================================================
# Command line
# =============================================================================
def build_parser():
    p = argparse.ArgumentParser(
        prog="eyelink_data_quality",
        description="Accuracy, precision and data loss from EyeLink Data Viewer reports.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="examples:\n"
               "  %(prog)s sample_report.xls --target 960 540\n"
               "  %(prog)s sample_report.xls --trial-report trial_report.xls --target 960 540\n"
               "  %(prog)s quality_report_folder --target 960 540\n"
               "  %(prog)s sample_report.xls --filter IP_LABEL=fixation_check --target 960 540")
    p.add_argument("input", type=Path,
                   help="a Sample Report file, or a folder with sample/trial report sub-folders")
    p.add_argument("-t", "--trial-report", type=Path,
                   help="Trial Report for data loss method B (single-file mode)")
    p.add_argument("-o", "--output", type=Path,
                   help="output .xlsx (single-file mode) or output folder (folder mode; "
                        "default: <folder>/results)")
    p.add_argument("--target", nargs=2, type=float, metavar=("X", "Y"),
                   help="fixation target in pixels; used when the sample report has no "
                        "target columns")
    p.add_argument("--target-x-col", default="TARGET_X",
                   help="sample report column with the target x position (default: TARGET_X)")
    p.add_argument("--target-y-col", default="TARGET_Y",
                   help="sample report column with the target y position (default: TARGET_Y)")
    p.add_argument("--eye", choices=["auto", "right", "left"], default="auto",
                   help="eye to analyse; auto = right eye where available, else left (default)")
    p.add_argument("--min-samples", type=int, default=100,
                   help="minimum valid samples for a fixation to enter participant means "
                        "(default: 100, i.e. 100 ms at 1000 Hz)")
    p.add_argument("--filter", action="append", metavar="COLUMN=VALUE",
                   help="analyse only samples where COLUMN equals VALUE; repeatable "
                        "(e.g. --filter IP_LABEL=fixation)")
    p.add_argument("--sheet", default=0,
                   help="sheet name or number for real Excel input (default: first sheet)")
    g = p.add_argument_group("folder mode")
    g.add_argument("--sample-keywords", default="sample",
                   help="comma-separated words that identify the sample report sub-folder "
                        "(default: sample)")
    g.add_argument("--trial-keywords", default="trial,trail",
                   help="comma-separated words that identify the trial report sub-folder "
                        "(default: trial,trail)")
    g.add_argument("--category-pattern",
                   help="regex that extracts the matching name from file names, e.g. "
                        r"'(PRO|ANTI)_(SIMPLE|COMPLEX)'. Default: file name without date "
                        "prefix and _V01 suffix")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv=None):
    cfg = build_parser().parse_args(argv)
    cfg.sample_keywords = [k.strip().lower() for k in cfg.sample_keywords.split(",") if k.strip()]
    cfg.trial_keywords = [k.strip().lower() for k in cfg.trial_keywords.split(",") if k.strip()]
    if isinstance(cfg.sheet, str) and cfg.sheet.isdigit():
        cfg.sheet = int(cfg.sheet)
    cfg.target_source = ""

    try:
        if cfg.input.is_dir():
            return run_folder(cfg.input, cfg)
        if not cfg.input.is_file():
            raise DataError(f"not found: {cfg.input}")
        if cfg.trial_report and not cfg.trial_report.is_file():
            raise DataError(f"trial report not found: {cfg.trial_report}")
        name = category_name(cfg.input, cfg.category_pattern)
        out = cfg.output or cfg.input.with_name(f"data_quality_report_{name}.xlsx")
        summary, _ = analyse(cfg.input, cfg.trial_report, out, name, cfg)
        print("\n" + summary.to_string(index=False))
        return 0
    except DataError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
