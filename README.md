# SleepScope

[中文版](README_zh.md)

Desktop PSG / HSAT sleep study viewer and manual scoring tool: standard EDF/EDF+ and extensible external sleep/breathing device data import, multi-channel waveform viewing, manual scoring, PDF report generation, and a standard plugin interface for automatic scoring algorithms.

A built-in basic analyzer (published standard methods: SpO2 ODI definition, simple heart-rate estimation) runs the full flow — open data → auto analysis → report — out of the box. For higher-accuracy scoring algorithms (respiratory event detection, sleep staging, etc.), plug in an extension analyzer that follows the same interface (see "Analysis plugin interface" below).

![Overview and multi-channel waveform viewing](docs/screenshot_overview_waveform.png)

## Installation & running

Windows / macOS / Linux supported (GUI built on PySide6/Qt, cross-platform).

```bash
git clone https://github.com/svensun0610/sleepscope.git
cd sleepscope
python -m venv .venv
# Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

```bash
python run.py --demo         # Open the UI with demo data
python run.py <file>.edf     # Open real data
```

Build a Windows exe: `pip install pyinstaller` → `pyinstaller -w -n SleepScope run.py`

Run the tests before developing or contributing:
```bash
pip install -e ".[dev]"
pytest tests/ -v
```

## Features

| Module | What it does |
|---|---|
| Data | EDF/EDF+ read/write (pure NumPy, EDF+ annotations supported), automatic channel-role detection with manual mapping; reads Nox (T3/A1) recording folders directly and converts them to EDF+ |
| Waveform | Multi-channel synchronized viewing, 10 s–30 min window, min/max downsampling keeps large files smooth, display filters (band-pass + 50 Hz notch), gain control, 30 s epoch separators |
| Overview | Whole-night hypnogram (color-coded stages), event raster, SpO2, heart rate — click to jump, current window highlighted |
| Event editing | Drag on the waveform to add events, right-click to delete or change type, double-click an event in the list to jump to it; metrics recompute live after edits |
| Manual staging | Score epoch by epoch with W/1/2/3/R keys, auto-advancing |
| Report | PDF: sleep architecture, respiration, oxygen, position, arousal/PLM/snoring/heart-rate, trend overview charts, event list, physician comments; scoring results saved/loaded as JSON; event CSV export |

## Supported Formats & Devices

| Format / device | Status | Notes |
|---|---|---|
| EDF / EDF+ (international standard) | ✅ Supported | Pure NumPy read/write, compatible with most PSG/HSAT exports |
| Nox (T3 / A1) | ✅ Supported | Third-party data import & export to standard EDF+ |
| ResMed CPAP (EDF+) | 🚧 Planned | Home CPAP SD-card import with multi-night trends |
| Pulse oximeter / wearables (CSV) | 🚧 Planned | Generic CSV SpO2 / heart-rate overlay |
| Compumedics / Philips / SOMNOmedics / Embla / BMC | 🙋 PRs welcome | Plugin interfaces for the first four are reserved in `sleepscope/io/devices.py`; BMC contributions equally welcome |

## Analysis plugin interface

Scoring algorithms (respiratory event detection, sleep staging, SpO2 analysis, arousal / leg movement / snoring / heart-rate / position detection, etc.) load through the plugin interface defined in `sleepscope/analysis/backend.py`. The interface is stable with a clear boundary, so extension analyzers can iterate and release independently without touching this repository.

Without an extension analyzer installed, the UI, data I/O, manual scoring, report generation and everything else work normally; running "Auto analysis" uses the built-in basic analyzer (below), or prompts you to install an extension for higher-accuracy scoring.

## Built-in basic analyzer

`sleepscope/basic_analyzer.py` implements baseline scoring with no external plugins:
- SpO2: mean/min statistics, standard ODI definition (≥3% dip followed by recovery, lasting ≥10 s)
- Heart rate: R-R intervals from simple peak detection on ECG; Pulse channels (already numeric heart rate) use in-range statistics directly

These are published standard methods, suitable for quick validation, teaching demos and framework self-tests — not detection accuracy tuned or validated on manually scored data.

## Validation suggestions

1. Validate staging / event detection on your own PSG/HSAT data or standard datasets (e.g. PhysioNet Sleep-EDF, UCDDB).
2. Compare against manual scoring, looking at Bland–Altman agreement and event-level F1.

> This software is under development, for personal reference and research use only. **It is not a medical device and must not be used for clinical diagnosis.**
> Clinical use requires medical-device registration (NMPA/FDA) and the corresponding clinical validation.
>
> "Nox" and "Noxturnal" are trademarks of Nox Medical. This project's reading of Nox recording formats is an independently implemented third-party data-interoperability tool, with no official association with or authorization from Nox Medical.

## License

See [LICENSE](LICENSE).
