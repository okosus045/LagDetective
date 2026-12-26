# LagDetective — native C++17
[Русский](README.ru.md)

Explicit local, in-memory resource recorder. Mark a freeze to inspect preceding sampled CPU/RAM, disk throughput and process CPU/RSS/I/O candidates, sampling gaps and access limits. **Evidence, not proof of cause.** No stress tests, process control, command lines, environment, paths, content, keylogging or auto-start.

Linux: `g++ -std=c++17 -O2 -pthread src/main.cpp -o LagDetective`.
CMake: `cmake -S . -B build && cmake --build build --config Release`.
MSVC: `cl /std:c++17 /EHsc /O2 /DUNICODE /D_UNICODE /DNOMINMAX src\main.cpp psapi.lib pdh.lib user32.lib gdi32.lib comdlg32.lib /Fe:LagDetective.exe`.

- `LagDetective --gui` native Win32 Start/Stop, CPU/RAM GDI plot, Mark freeze and explicit export.
- `LagDetective --interval 1 --window 60 --duration 10 --report new.json`
- Enter marks; q/Ctrl-C stops console recorder. `--quiet` hides periodic counters.
- `LagDetective --self-test`

Interval 0.25–10s, window 5–300s, default 60s; at most 2048 processes and ~2s process sampling budget/pass, 1200 samples/200k observed process rows in ring. Old samples may be evicted early, partial reported. PID + OS-specific creation counter prevents mixed rates across reused PID; creation counter is not portable wallclock time. CPU percent 100% whole machine; RSS includes shared pages; Windows process I/O includes non-disk I/O. Windows uses Toolhelp basename, query-limited counters, GlobalMemoryStatusEx, GetSystemTimes (system CPU unknown on multi-group systems), optional English PDH disk throughput; disk busy time unavailable. Linux /proc/stat, meminfo, diskstats for eligible whole disks, per-process stat/io (name is process-controlled); device layers may affect coverage. No attribution from missing rates. Sampling gaps may mean scheduling or suspend, not necessarily freezes. Local export includes process names/PIDs; explicit new JSON only, no deletion. Cloud Linux short bounded sample and synthetic tests verified; Windows x64 cross-build verified, real Windows GUI/collector untested. MIT.

**Native 0.2.0 migration**: the prior Python 0.1.0 implementation remains available for rollback. The new build does not use Python at runtime. Windows runtime and visual GUI testing remain unverified.

[Native 0.2.0 source archive](LagDetective-0.2.0-native-source.zip)
