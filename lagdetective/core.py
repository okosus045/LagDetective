"""Local process/resource evidence, not proof of causal attribution."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional, Iterable
import math
import time

import psutil


def finite_delta(current: Optional[float], previous: Optional[float]) -> Optional[float]:
    if current is None or previous is None:
        return None
    d = current - previous
    return d if math.isfinite(d) and d >= 0 else None


@dataclass(frozen=True)
class ProcessCounters:
    pid: int
    created: float
    name: str
    cpu_seconds: float
    rss_bytes: int
    io_bytes: Optional[int]

    @property
    def identity(self) -> tuple[int, float]:
        return self.pid, self.created


@dataclass(frozen=True)
class RawSample:
    monotonic: float
    utc: str
    cpu_total: float
    cpu_idle: float
    memory_total: int
    memory_available: int
    disk_bytes: Optional[int]
    disk_busy_ms: Optional[float]
    processes: tuple[ProcessCounters, ...]
    inaccessible_processes: int = 0


@dataclass(frozen=True)
class ProcessEvidence:
    pid: int
    created: float
    name: str
    cpu_percent: Optional[float]  # 100% = all logical cores
    rss_bytes: int
    io_bytes_per_sec: Optional[float]


@dataclass(frozen=True)
class Sample:
    monotonic: float
    utc: str
    elapsed: float
    cpu_percent: Optional[float]
    ram_percent: Optional[float]
    disk_bytes_per_sec: Optional[float]
    disk_busy_ms_per_sec: Optional[float]  # aggregated, NOT percent
    processes: tuple[ProcessEvidence, ...]
    inaccessible_processes: int


def collect() -> RawSample:
    """Gather only names/IDs/counters. No paths, commands or content."""
    start = time.monotonic()
    cpu = psutil.cpu_times()
    # Linux guest/guest_nice are already included in user/nice.
    names = cpu._fields
    total = sum(getattr(cpu, name) for name in names if name not in ("guest", "guest_nice"))
    idle = cpu.idle + getattr(cpu, "iowait", 0.0)
    memory = psutil.virtual_memory()
    try:
        disk = psutil.disk_io_counters()
    except (OSError, NotImplementedError, psutil.Error):
        disk = None
    procs: list[ProcessCounters] = []
    skipped = 0
    for p in psutil.process_iter():
        try:
            with p.oneshot():
                # Do not let a reused Process object mix counters across identities.
                if not p.is_running():
                    skipped += 1
                    continue
                created = p.create_time()
                name = p.name()
                cpu_times = p.cpu_times()
                rss = p.memory_info().rss
                io_count = None
                if hasattr(p, "io_counters"):
                    try:
                        io = p.io_counters()
                        io_count = io.read_bytes + io.write_bytes
                        if io.read_bytes < 0 or io.write_bytes < 0:
                            io_count = None
                    except (psutil.Error, OSError, NotImplementedError):
                        pass
                if not p.is_running():
                    skipped += 1
                    continue
                procs.append(ProcessCounters(p.pid, created, str(name)[:160],
                                             cpu_times.user + cpu_times.system,
                                             rss, io_count))
        except (psutil.Error, OSError):
            skipped += 1
    end = time.monotonic()
    return RawSample((start + end) / 2, datetime.now(timezone.utc).isoformat(),
                     total, idle, memory.total, memory.available,
                     (disk.read_bytes + disk.write_bytes) if disk else None,
                     getattr(disk, "busy_time", None) if disk else None,
                     tuple(procs), skipped)


def compare(prev: RawSample, cur: RawSample, logical_cores: int) -> Sample:
    elapsed = cur.monotonic - prev.monotonic
    if elapsed <= 0 or logical_cores <= 0:
        raise ValueError("nonpositive sample interval or core count")
    dt = finite_delta(cur.cpu_total, prev.cpu_total)
    di = finite_delta(cur.cpu_idle, prev.cpu_idle)
    cpu = min(100.0, max(0.0, (dt-di)/dt*100)) if dt and di is not None else None
    ram = min(100.0, max(0.0, (1-cur.memory_available/cur.memory_total)*100)) if cur.memory_total>0 else None
    disk = finite_delta(cur.disk_bytes, prev.disk_bytes)
    busy = finite_delta(cur.disk_busy_ms, prev.disk_busy_ms)
    prior = {p.identity: p for p in prev.processes}
    evidence = []
    for p in cur.processes:
        old = prior.get(p.identity)
        used = finite_delta(p.cpu_seconds, old.cpu_seconds) if old else None
        io = finite_delta(p.io_bytes, old.io_bytes) if old else None
        evidence.append(ProcessEvidence(p.pid,p.created,p.name,
                                        min(100.0, used/elapsed/logical_cores*100) if used is not None else None,
                                        p.rss_bytes, io / elapsed if io is not None else None))
    return Sample(cur.monotonic, cur.utc, elapsed,cpu,ram,
                  disk/elapsed if disk is not None else None,
                  busy/elapsed if busy is not None else None,
                  tuple(evidence), cur.inaccessible_processes)


class History:
    """Bounded sliding window; no disk writes in normal recording."""
    def __init__(self, seconds: float = 60):
        if not math.isfinite(seconds) or seconds<=0: raise ValueError("invalid window")
        self.seconds = seconds
        self._data: deque[Sample] = deque()

    def add(self, sample: Sample) -> None:
        if self._data and sample.monotonic <= self._data[-1].monotonic:
            raise ValueError("samples must be strictly ordered")
        self._data.append(sample)
        while self._data and sample.monotonic - self._data[0].monotonic >= self.seconds:
            self._data.popleft()

    def report(self, marker: float | None = None, expected_interval: float = 1.0,
               top: int = 5) -> dict:
        if not math.isfinite(expected_interval) or expected_interval <= 0:
            raise ValueError("invalid expected interval")
        if not 1 <= top <= 100:
            raise ValueError("top must be 1..100")
        if marker is None:
            marker = self._data[-1].monotonic if self._data else time.monotonic()
        # Explicit marker may occur later than latest sample.
        data = [s for s in self._data if marker-self.seconds < s.monotonic <= marker]
        latest = data[-1] if data else None
        by_identity = {}
        for s in data:
            for p in s.processes:
                v = by_identity.setdefault((p.pid, p.created),
                    dict(pid=p.pid, created=p.created, name=p.name, peak_cpu_percent=None,
                         peak_rss_bytes=0, peak_io_bytes_per_sec=None,
                         samples=0))
                v["name"]=p.name
                v["samples"]+=1
                v["peak_rss_bytes"]=max(v["peak_rss_bytes"],p.rss_bytes)
                for key, value in (("peak_cpu_percent",p.cpu_percent),("peak_io_bytes_per_sec",p.io_bytes_per_sec)):
                    if value is not None:
                        v[key]=max(v[key],value) if v[key] is not None else value

        def ranked(key):
            entries = [v for v in by_identity.values() if v[key] is not None]
            return sorted(entries,key=lambda v: (-v[key],v["pid"],v["created"]))[:top]
        def peak(attr):
            vals=[getattr(s,attr) for s in data if getattr(s,attr) is not None]
            return max(vals) if vals else None

        gaps = [{"utc":s.utc,"elapsed_seconds":s.elapsed} for s in data if s.elapsed > 1.75*expected_interval]
        recent = [s for s in data if s.monotonic > marker-5]
        return {
            "schema": 1,
            "marker_utc": datetime.now(timezone.utc).isoformat(),
            "window_seconds":self.seconds,
            "sample_count":len(data),
            "coverage_seconds": min(self.seconds, marker-data[0].monotonic+data[0].elapsed) if data else 0,
            "sample_age_seconds": marker-latest.monotonic if latest else None,
            "system_peaks":{"cpu_percent":peak("cpu_percent"),"ram_percent":peak("ram_percent"),
                            "disk_bytes_per_sec":peak("disk_bytes_per_sec"),
                            "disk_busy_ms_per_sec":peak("disk_busy_ms_per_sec")},
            "ranked":{"cpu":ranked("peak_cpu_percent"),"ram":ranked("peak_rss_bytes"),"io":ranked("peak_io_bytes_per_sec")},
            "last_5_seconds":[{"utc":s.utc,"cpu_percent":s.cpu_percent,"ram_percent":s.ram_percent,
                               "disk_bytes_per_sec":s.disk_bytes_per_sec,"elapsed_seconds":s.elapsed} for s in recent],
            "sampling_gaps":gaps,
            "peak_inaccessible_processes":max((s.inaccessible_processes for s in data),default=0),
            "notes":[
                "Evidence only. High resource use does not prove a process caused a freeze.",
                "CPU: 100% = machine capacity; RSS may include shared pages.",
                "Per-process I/O is OS-specific; Windows counters may include non-disk I/O.",
                "Disk busy counter is milliseconds per second summed across disks, not a percent; may be unavailable.",
                "Gaps suggest delayed sampling, suspend, or scheduling; they are not proof of a system freeze.",
                "New/vanished, inaccessible and short-lived processes can be missed; null indicates unavailable rate."
            ]
        }


class Recorder:
    def __init__(self, seconds=60, cores=None):
        self.history=History(seconds)
        self.cores = cores or psutil.cpu_count(logical=True) or 1
        self.previous: RawSample | None = None

    def tick(self, raw: RawSample | None = None) -> Sample | None:
        raw = collect() if raw is None else raw
        prev=self.previous
        if prev is None:
            self.previous=raw
            return None
        sample=compare(prev,raw,self.cores)
        self.history.add(sample)
        self.previous=raw
        return sample
