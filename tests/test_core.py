import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lagdetective.core import (RawSample, ProcessCounters, Sample, ProcessEvidence,
                                compare, Recorder, History, finite_delta, collect)
from lagdetective.cli import save_report, summary


def proc(pid=11,created=100.,name="test.exe",cpu=1.,rss=20,io=100):
    return ProcessCounters(pid,created,name,cpu,rss,io)


def raw(t,**kw):
    d=dict(monotonic=t,utc=f"t{t}",cpu_total=100+4*t,cpu_idle=50+2*t,
           memory_total=1000,memory_available=200,disk_bytes=1000+100*t,
           disk_busy_ms=10+50*t,processes=(proc(cpu=1+.8*t,io=100+20*t),),inaccessible_processes=2)
    d.update(kw)
    return RawSample(**d)


class CompareTests(unittest.TestCase):
    def test_rates(self):
        s=compare(raw(0),raw(2),4)
        self.assertAlmostEqual(s.cpu_percent,50)
        self.assertAlmostEqual(s.ram_percent,80)
        self.assertAlmostEqual(s.disk_bytes_per_sec,100)
        self.assertAlmostEqual(s.disk_busy_ms_per_sec,50)
        self.assertAlmostEqual(s.processes[0].cpu_percent,20)
        self.assertAlmostEqual(s.processes[0].io_bytes_per_sec,20)
        self.assertEqual(s.processes[0].rss_bytes,20)
    def test_missing_disk(self):
        s=compare(raw(0),raw(1,disk_bytes=None,disk_busy_ms=None),4)
        self.assertIsNone(s.disk_bytes_per_sec)
        self.assertIsNone(s.disk_busy_ms_per_sec)
    def test_reused_pid_has_no_rate(self):
        s=compare(raw(0),raw(2,processes=(proc(created=101,cpu=999),)),4)
        self.assertIsNone(s.processes[0].cpu_percent)
        self.assertIsNone(s.processes[0].io_bytes_per_sec)
    def test_new_process_has_rss(self):
        s=compare(raw(0,processes=()),raw(1),4)
        self.assertEqual(s.processes[0].rss_bytes,20)
        self.assertIsNone(s.processes[0].cpu_percent)
    def test_exited_process_not_listed(self):
        self.assertEqual(compare(raw(0),raw(2,processes=()),4).processes,())
    def test_reset_counters(self):
        s=compare(raw(0),raw(1,cpu_total=10,disk_bytes=10,processes=(proc(cpu=0,io=0),)),4)
        self.assertIsNone(s.cpu_percent)
        self.assertIsNone(s.disk_bytes_per_sec)
        self.assertIsNone(s.processes[0].cpu_percent)
        self.assertIsNone(s.processes[0].io_bytes_per_sec)
    def test_missing_process_io(self):
        s=compare(raw(0),raw(2,processes=(proc(io=None),)),4)
        self.assertIsNone(s.processes[0].io_bytes_per_sec)
    def test_bad_interval(self):
        for a,b,n in [(raw(1),raw(1),4),(raw(2),raw(1),4),(raw(0),raw(1),0)]:
            with self.assertRaises(ValueError): compare(a,b,n)
    def test_nonfinite_delta(self):
        self.assertIsNone(finite_delta(float("nan"),10))
        self.assertIsNone(finite_delta(float("inf"),1))


class HistoryTests(unittest.TestCase):
    def test_expiry(self):
        h=History(60)
        h.add(compare(raw(0),raw(1),4))
        h.add(compare(raw(60),raw(61),4))
        self.assertEqual(h.report(61)["sample_count"],1)
    def test_old_marker_excluded(self):
        h=History(60); h.add(compare(raw(0),raw(1),4))
        self.assertEqual(h.report(62)["sample_count"],0)
    def test_explicit_marker_does_not_add_future(self):
        h=History(); h.add(compare(raw(0),raw(1),4)); h.add(compare(raw(1),raw(2),4))
        self.assertEqual(h.report(1.5)["sample_count"],1)
    def test_order(self):
        h=History(); h.add(compare(raw(0),raw(2),4))
        with self.assertRaises(ValueError): h.add(compare(raw(0),raw(1),4))
    def test_ranked_and_gaps(self):
        h=History()
        h.add(compare(raw(0,processes=(proc(pid=1),proc(pid=2))),
                      raw(3,processes=(proc(pid=1,cpu=2,rss=40,io=100),proc(pid=2,cpu=10,rss=20,io=1000))),4))
        m=h.report(3,expected_interval=1)
        self.assertEqual(m["ranked"]["cpu"][0]["pid"],2)
        self.assertEqual(m["ranked"]["ram"][0]["pid"],1)
        self.assertEqual(m["ranked"]["io"][0]["pid"],2)
        self.assertEqual(len(m["sampling_gaps"]),1)
        self.assertIn("not prove",m["notes"][0])
    def test_different_identities(self):
        h=History()
        h.add(compare(raw(0),raw(1),4))
        h.add(compare(raw(1),raw(2,processes=(proc(created=999),)),4))
        self.assertEqual(len(h.report(2)["ranked"]["ram"]),2)
    def test_empty(self):
        r=History().report(0)
        self.assertIsNone(r["system_peaks"]["cpu_percent"])
        self.assertIn("none available",summary(r))
        self.assertEqual(r["coverage_seconds"],0)
    def test_bad_parameters(self):
        for seconds in (0,-1,float("nan")):
            with self.assertRaises(ValueError): History(seconds)
        with self.assertRaises(ValueError): History().report(expected_interval=0)
        with self.assertRaises(ValueError): History().report(top=0)
    def test_summary(self):
        h=History();h.add(compare(raw(0),raw(1),4))
        self.assertIn("test.exe [11]",summary(h.report(1)))


class RecorderAndCliTests(unittest.TestCase):
    def test_recorder_two_ticks(self):
        r=Recorder(60,4)
        self.assertIsNone(r.tick(raw(0)))
        self.assertIsNotNone(r.tick(raw(1)))
        self.assertEqual(r.history.report(1)["sample_count"],1)
    def test_report_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"report.json"
            save_report(History().report(0),p)
            data=p.read_bytes()
            with self.assertRaises(FileExistsError): save_report({"x":1},p)
            self.assertEqual(p.read_bytes(),data)
    def test_actual_collection(self):
        r=collect()
        self.assertGreater(r.memory_total,0)
        self.assertGreaterEqual(r.cpu_total,0)
        self.assertTrue(all(not hasattr(p,"cmdline") for p in r.processes))
    def test_cli_smoke(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"sample.json"
            x=subprocess.run([sys.executable,"-m","lagdetective","--interval","0.25",
                              "--duration","0.65","--quiet","--report",str(f)],
                              capture_output=True,text=True,timeout=10)
            self.assertEqual(x.returncode,0,x.stderr)
            r=json.loads(f.read_text())
            self.assertGreaterEqual(r["sample_count"],2)
            self.assertIn("correlated",x.stdout)
            self.assertIn("schema",r)
    def test_cli_bad_input(self):
        x=subprocess.run([sys.executable,"-m","lagdetective","--interval","nan"],capture_output=True,timeout=10)
        self.assertEqual(x.returncode,2)

if __name__=="__main__":
    unittest.main()
