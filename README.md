# LagDetective

**Preview 0.1.0** — [Download the complete source tree (ZIP)](LagDetective-0.1.0-source.zip). Extract the archive before running the instructions below. The package includes tests and all nested files.


A lightweight, local-first freeze evidence recorder for ordinary computer users. Open it **before** a game or application starts stuttering. Mark the freeze when the computer responds again and inspect recent resource evidence instead of guessing.

[Русский README](README.ru.md)

**Version 0.1.0 — early preview.** This is a working process/resource recorder, not a driver-level profiler or guaranteed root-cause detector.

## Install

Python 3.10+ and psutil (Windows/Linux; Tkinter for optional GUI).

```bash
python -m pip install .
lagdetective --gui
```

Without installation (after installing requirements):

```bash
python -m pip install -r requirements.txt
python -m lagdetective --gui
```

If Tkinter is absent, use the terminal mode.

```bash
python -m lagdetective
```

Press Enter after a freeze to show a report; type q and Enter or Ctrl+C to stop.
A limited recording for testing:

```bash
python -m lagdetective --interval 0.5 --duration 10 --report lag-report.json
```

The report destination must be a **new file**; it will never overwrite a file. GUI users click **Mark freeze**, then **Save report** to keep a local JSON report.

## What it records

* A sliding time window of 60 seconds by default (5–300 configurable).
* Machine CPU, memory pressure proxy (percentage not available for immediate use), disk throughput and aggregate disk busy time where OS counters allow.
* Process PID + creation timestamp, short executable name, CPU usage normalized to total logical cores, resident memory and process I/O.
* Peaks and ranked process candidates, last five seconds of system samples, long sampling intervals, inaccessible process counts.
* No file contents, arguments, full executable paths, screen capture, audio, telemetry, admin elevation, or network activity initiated by the program.

## Interpret the data correctly

A high number establishes correlation, **not causation**. A process using 100% CPU means it consumed all logical cores in the observed interval. RSS can include shared pages, and process I/O may include cached or non-disk I/O (especially Windows). Disk busy time is summed across devices in milliseconds per second where available; it is not a percentage and can exceed 1000. Missing/reset counters are represented by null rather than guessed values. Process creation timestamp separates reused PIDs. New processes have no rate until a second observation.

A long sampling interval may indicate scheduler delays, overload, suspend, or sampling overhead. It is not proof of a machine-wide freeze. Sampling cannot capture every short-lived or protected process; GPU/VRAM, DPC and detailed I/O latency are not measured yet. OS or container counter scope may differ from the visible process list. Do not compare counters across machines without context. Review any exported report before sharing, because process names and timestamps may disclose which software was open.

## Tests

```bash
python -m unittest discover -s tests -v
```

Real CLI sampling and synthetic counter tests run on Linux. Windows support is designed around the portable psutil APIs but has not yet been verified on physical Windows, including Tk GUI. This is free software under MIT.
