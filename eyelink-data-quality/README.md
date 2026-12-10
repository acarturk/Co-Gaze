# eyelink-data-quality

A Python script that computes eye-tracking data quality measures from SR Research EyeLink recordings, using the Sample Report and Trial Report exported from Data Viewer. It reports:

- accuracy: how far gaze lies from the fixation target, in degrees
- precision: SD of gaze, and RMS of sample-to-sample differences (RMS-S2S), in degrees
- data loss: the share of samples lost to blinks and tracking loss, computed from the samples (method A) and, if you supply a Trial Report, from Data Viewer's blink counts and durations (method B)

Results go into Excel workbooks with per-fixation, per-trial and per-participant tables, plus a sheet that defines every column.

## Installation

Python 3.9 or newer.

```
git clone https://github.com/<your-account>/eyelink-data-quality.git
cd eyelink-data-quality
pip install -r requirements.txt
```

`xlrd` is only needed if your input files are real binary `.xls` workbooks. Data Viewer's own `.xls` exports are tab-separated text and are read without it.

## Quick start

Try it on the bundled synthetic data first:

```
python examples/make_demo_data.py
python eyelink_data_quality.py examples/demo --target 960 540
```

On your own data:

```
# one sample report
python eyelink_data_quality.py my_sample_report.xls --target 960 540

# with the matching trial report (adds data loss method B)
python eyelink_data_quality.py my_sample_report.xls --trial-report my_trial_report.xls --target 960 540

# a folder with many reports
python eyelink_data_quality.py path/to/quality_report --target 960 540
```

`--target X Y` is the position of the fixation target in screen pixels. If the target moves between trials, add its position to the Sample Report as columns named `TARGET_X` and `TARGET_Y` (or pass other names with `--target-x-col` / `--target-y-col`) and leave out `--target`.

## Exporting from Data Viewer

### Sample Report

Required columns:

| Column | Purpose |
|---|---|
| `RECORDING_SESSION_LABEL` | participant / session |
| `TRIAL_INDEX` | trial |
| `RIGHT_GAZE_X`, `RIGHT_GAZE_Y` and/or `LEFT_GAZE_X`, `LEFT_GAZE_Y` | gaze position (px) |
| `RIGHT_FIX_INDEX` and/or `LEFT_FIX_INDEX` | which fixation a sample belongs to |
| `RESOLUTION_X`, `RESOLUTION_Y` | pixels per degree, used to convert to degrees |

Recommended: `RIGHT_IN_BLINK`, `LEFT_IN_BLINK`. Without them, every sample with no gaze counts as tracking loss.

Optional: `TARGET_X`, `TARGET_Y`, and any column you want to filter on (for example an interest-period label).

Monocular recordings work; columns for the eye that was not recorded can be left out.

### Trial Report (optional)

`RECORDING_SESSION_LABEL`, `INDEX` (or `TRIAL_INDEX`), `BLINK_COUNT`, `AVERAGE_BLINK_DURATION`, `DURATION`.

Export both reports as text or Excel. Files ending in `.xls`, `.xlsx`, `.txt`, `.csv` and `.tsv` are accepted; the script detects the actual format from the file contents, and `.` is read as a missing value.

## Folder mode

When the input is a folder, the script looks for one sub-folder whose name contains "sample" and one whose name contains "trial" (or "trail"). Files in them, including in deeper sub-folders, are paired by name:

```
quality_report/
    sample_report/
        simple/   260911_SACCADE_ANTI_SIMPLE_FOVEAL_V01.xls
        complex/  260911_SACCADE_ANTI_COMPLEX_FOVEAL_V01.xls
    trial_report/
        simple/   260911_SACCADE_ANTI_SIMPLE_FOVEAL_V02.xls
        complex/  260911_SACCADE_ANTI_COMPLEX_FOVEAL_V01.xls
    results/      <- created by the script
```

For pairing, a leading number prefix (`260911_`) and a trailing version (`_V01`) are ignored, so the two `ANTI_SIMPLE_FOVEAL` files above are treated as one condition. If your file names carry extra text, give a regular expression that picks out the part to match on:

```
python eyelink_data_quality.py quality_report --target 960 540 --category-pattern "(PRO|ANTI)_(SIMPLE|COMPLEX)_(FOVEAL|PERIPHERAL)"
```

Sample reports with no matching trial report are still analysed; method B is skipped for them. A file that fails is listed in an `Errors` sheet and the others still run.

The sub-folder keywords can be changed with `--sample-keywords` and `--trial-keywords`.

## Options

| Option | Default | Meaning |
|---|---|---|
| `--target X Y` | none | target position in pixels, if there are no target columns |
| `--eye auto/right/left` | `auto` | `auto` takes the right eye where it has data, otherwise the left |
| `--min-samples N` | 100 | fixations with fewer valid samples are left out of participant means |
| `--filter COL=VALUE` | none | keep only samples where `COL` equals `VALUE`; can be repeated |
| `-t`, `--trial-report FILE` | none | trial report in single-file mode |
| `-o`, `--output PATH` | next to input | output file (single file) or folder (folder mode) |
| `--sheet NAME` | first sheet | sheet to read from real Excel files |

`--min-samples` counts samples, so its meaning in milliseconds depends on the sampling rate: 100 samples is 100 ms at 1000 Hz and 200 ms at 500 Hz.

## Output

Single-file mode writes `data_quality_report_<NAME>.xlsx`. Folder mode writes one such workbook per sample report into `results/`, plus `data_quality_overview.xlsx` with one row per condition and all participants in one table.

| Sheet | Content |
|---|---|
| Summary | settings used and totals |
| Per_Participant | means of fixation-level metrics, data loss A and B |
| Per_Trial | metrics on all fixation samples of a trial, data loss |
| Per_Fixation | metrics per fixation, with `enough_samples` flag |
| DataLoss_Trial | sample counts per trial, method A next to method B |
| DataLoss_B_Trial / DataLoss_B_Participant | method B only (if a trial report was given) |
| Methods | definition of every column |

## How the measures are computed

Gaze is first converted to degrees of offset from the target:

```
Degs_X = (GAZE_X - TARGET_X) / RESOLUTION_X
Degs_Y = (GAZE_Y - TARGET_Y) / RESOLUTION_Y
```

Blink samples and samples without gaze are removed. Accuracy and precision then use only the remaining samples that fall inside a fixation.

- `Accuracy_deg = sqrt(mean(Degs_X)^2 + mean(Degs_Y)^2)`, the offset of the mean gaze position. Offsets in opposite directions cancel out.
- `Acc_mean_dist_deg` = mean Euclidean distance of each sample from the target. Offsets do not cancel, so this is always at least as large as `Accuracy_deg`.
- `Prec_SD_deg = sqrt(SD(Degs_X)^2 + SD(Degs_Y)^2)`
- `Prec_RMS_S2S_deg = sqrt(RMS_X^2 + RMS_Y^2)`, where `RMS_X = sqrt(mean(dX^2))` and `dX` is the difference between consecutive samples in degrees. Only pairs of samples that are adjacent in the recording and belong to the same fixation are used, so gaps left by removed blinks are never bridged.
- Data loss A = (blink samples + tracking-loss samples) / all samples x 100.
- Data loss B = `BLINK_COUNT * AVERAGE_BLINK_DURATION / DURATION * 100` per trial. A trial without blinks has `AVERAGE_BLINK_DURATION` = `.` and counts as 0. Per participant both a pooled value (total blink time / total duration) and the mean of trial values are given.

## Things to keep in mind

- Accuracy is only meaningful for samples where the participant was actually looking at the target, such as a fixation-check period or a central fixation cross. If the Sample Report covers a whole trial with saccades to other locations, restrict it, for example with an interest period in Data Viewer and `--filter IP_LABEL=<your period>`, or export only that period.
- RMS-S2S depends on the sampling rate and on the EyeLink heuristic filter setting. Compare it only between recordings made with the same settings.
- Method A and method B rarely agree exactly. B covers the whole trial and uses Data Viewer's blink events; A covers whatever period the Sample Report contains and counts samples flagged as in a blink. The `blink_pct_A_minus_B` column shows the difference per trial.
- With `--eye auto` on binocular data, fixation indices from the right and left eye can be mixed within a trial whenever the right eye drops out. If that matters for your data, run once with `--eye right` and once with `--eye left`.

## Tests

```
pip install pytest
python -m pytest
```

The tests build the synthetic data set, run the script and check the results against the values used to generate the data.
