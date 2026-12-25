"""Command line recorder. Press Enter to mark a freeze."""
import argparse
import json
import math
from pathlib import Path
import queue
import sys
import threading
import time
from .core import Recorder


def human_bytes(v):
    if v is None:
        return "n/a"
    return f"{v/(1024**2):.2f} MiB"


def percent(v):
    return "n/a" if v is None else f"{v:.1f}%"


def summary(report):
    p=report["system_peaks"]
    lines=[f'Window: {report["sample_count"]} samples / {report["coverage_seconds"]:.1f}s',
           f'Peak CPU {percent(p["cpu_percent"])} | RAM {percent(p["ram_percent"])} | disk {human_bytes(p["disk_bytes_per_sec"])}/s',
           f'Sampling gaps: {len(report["sampling_gaps"])} | inaccessible process maximum: {report["peak_inaccessible_processes"]}']
    for label,key,fmt in (("CPU","peak_cpu_percent",percent),("RAM","peak_rss_bytes",human_bytes),("I/O","peak_io_bytes_per_sec",lambda v:human_bytes(v)+"/s")):
        lines.append(label+" candidates: "+(", ".join(f'{v["name"]} [{v["pid"]}] {fmt(v[key])}' for v in report["ranked"][label.lower().replace("/","")]) or "none available"))
    lines.append("These are correlated resource observations, not proof of cause.")
    return "\n".join(lines)


def save_report(report,path):
    # Exclusive creation prevents accidental replacement of existing files.
    with Path(path).open("x",encoding="utf-8") as f:
        json.dump(report,f,indent=2,ensure_ascii=False,allow_nan=False)
        f.write("\n")


def inputs(q):
    for line in sys.stdin:
        if line.strip().lower() in ("q","quit","exit"):
            q.put(("quit",time.monotonic()))
            return
        q.put(("mark",time.monotonic()))


def main(argv=None):
    p=argparse.ArgumentParser(description="Local 60-second lag evidence recorder.")
    p.add_argument("--interval",type=float,default=1.0,help="sampling seconds (0.25–10)")
    p.add_argument("--window",type=float,default=60,help="retain 5–300 seconds")
    p.add_argument("--duration",type=float,default=0,help="stop after N seconds, 0=until q/Ctrl-C")
    p.add_argument("--report",type=Path,help="save final report JSON to a NEW local file")
    p.add_argument("--quiet",action="store_true",help="hide periodic counters")
    p.add_argument("--gui",action="store_true",help="open lightweight desktop recorder")
    args=p.parse_args(argv)
    if not math.isfinite(args.interval) or not 0.25<=args.interval<=10: p.error("interval must be 0.25..10")
    if not math.isfinite(args.window) or not 5<=args.window<=300: p.error("window must be 5..300")
    if not math.isfinite(args.duration) or args.duration<0: p.error("duration must be nonnegative")
    if args.gui:
        from .gui import launch
        return launch(args.interval,args.window)
    r=Recorder(args.window)
    q=queue.Queue()
    if sys.stdin.isatty():
        threading.Thread(target=inputs,args=(q,),daemon=True).start()
    print("Recording locally. Press ENTER after a freeze, q to finish. No file is written unless --report is set.",flush=True)
    start=time.monotonic()
    try:
        r.tick()
        next_sample=time.monotonic()+args.interval
        while not args.duration or time.monotonic()-start<args.duration:
            remaining=next_sample-time.monotonic()
            if args.duration:
                remaining=min(remaining,args.duration-(time.monotonic()-start))
            try:
                cmd,marker=q.get(timeout=max(0,remaining))
                if cmd=="quit": break
                print("\n"+summary(r.history.report(marker,args.interval)),flush=True)
                continue
            except queue.Empty:
                pass
            if args.duration and time.monotonic()-start>=args.duration:
                # Take one final sample even when duration is an exact interval.
                r.tick()
                break
            sample=r.tick()
            if sample and not args.quiet:
                print(f'CPU {percent(sample.cpu_percent)} | RAM {percent(sample.ram_percent)} | disk {human_bytes(sample.disk_bytes_per_sec)}/s',flush=True)
            next_sample=max(next_sample+args.interval,time.monotonic()+.01)
    except KeyboardInterrupt:
        pass
    report=r.history.report(time.monotonic(),args.interval)
    print(summary(report))
    if args.report:
        try: save_report(report,args.report)
        except (OSError,ValueError) as e:
            print(f"Could not save report: {e}",file=sys.stderr)
            return 2
        print(f"Saved: {args.report}")
    return 0
