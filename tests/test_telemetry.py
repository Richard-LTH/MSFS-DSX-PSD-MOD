import json
import tempfile
import types
import unittest
from pathlib import Path

from dsx_flight.app import VirtualClock
from dsx_flight.telemetry import (SIMVARS, FlightState, RecordingSource, ReplaySource, SimConnectSource,
                                  load_jsonl, normalize)


class NormalizeTest(unittest.TestCase):
    def test_all_none(self):
        self.assertIsNone(normalize({}, 0))

    def test_units_and_bools(self):
        s = normalize({"ias_kt": 120.5, "on_ground": 0.0, "flaps": 50.0, "gear_pct": 0.5,
                       "gear_retractable": 1, "brake_left": 16384.0, "stall_warning": 1.0,
                       "stall_speed_kt": 9999.0, "vmo_kt": 180.0}, 3.0)
        self.assertEqual(s.t, 3.0)
        self.assertEqual(s.ias_kt, 120.5)
        self.assertFalse(s.on_ground)
        self.assertAlmostEqual(s.flaps, 0.5)
        self.assertAlmostEqual(s.gear_pct, 0.5)
        self.assertAlmostEqual(s.brake_left, 1.0)
        self.assertTrue(s.stall_warning)
        self.assertEqual(s.stall_speed_kt, 0.0)  # 不合理值被丢弃
        self.assertEqual(s.vmo_kt, 180.0)

    def test_fixed_gear_forces_down(self):
        s = normalize({"gear_retractable": 0, "gear_pct": 0.0, "ias_kt": 1}, 0)
        self.assertEqual(s.gear_pct, 1.0)

    def test_nan_uses_default(self):
        s = normalize({"ias_kt": float("nan"), "gs_kt": 5}, 0)
        self.assertEqual(s.ias_kt, 0.0)


class FakeSimConnectModule:
    """模拟 `SimConnect` 包：SimConnect() 连接对象 + Request(deff, sm, _time=)。"""

    def __init__(self, values, fail_connects=0):
        self.values = values
        self.fail_connects = fail_connects
        self.connects = 0
        mod = self

        class SimConnect:
            def __init__(self):
                mod.connects += 1
                if mod.connects <= mod.fail_connects:
                    raise ConnectionError("Could not find MSFS running")
                self.quit = 0
                self.exited = False

            def exit(self):
                self.exited = True

        class Request:
            def __init__(self, deff, sm, _time=10):
                assert isinstance(deff[0], bytes) and isinstance(deff[1], bytes)
                self.name = deff[0].decode()

            @property
            def value(self):
                return mod.values.get(self.name)

        self.SimConnect, self.Request = SimConnect, Request


class SimConnectSourceTest(unittest.TestCase):
    def test_reads_and_reconnects(self):
        t = [0.0]
        fake = FakeSimConnectModule({"AIRSPEED INDICATED": 88.0, "SIM ON GROUND": 0.0,
                                     "FLAPS HANDLE PERCENT": 0.25}, fail_connects=1)
        src = SimConnectSource(reconnect_s=5, clock=lambda: t[0], module=fake)
        self.assertIsNone(src.read())       # 第一次连接失败
        t[0] = 1.0
        self.assertIsNone(src.read())       # 未到重连时间
        self.assertEqual(fake.connects, 1)
        t[0] = 5.0
        s = src.read()
        self.assertEqual(fake.connects, 2)
        self.assertEqual(s.ias_kt, 88.0)
        self.assertFalse(s.on_ground)
        self.assertAlmostEqual(s.flaps, 0.25)
        self.assertEqual(len(src._reqs), len(SIMVARS))
        src._sm.quit = 1                    # 模拟器退出
        self.assertIsNone(src.read())
        self.assertIsNone(src._sm)
        src.close()

    def test_read_exception_disconnects(self):
        fake = FakeSimConnectModule({})
        src = SimConnectSource(clock=lambda: 0.0, module=fake)

        class Boom:
            @property
            def value(self):
                raise OSError("pipe broken")
        self.assertIsNone(src.read())  # 全部 None → None
        src._reqs["ias_kt"] = Boom()
        self.assertIsNone(src.read())
        self.assertIsNone(src._sm)


class ReplayRecordTest(unittest.TestCase):
    def test_fast_replay_drives_clock(self):
        c = VirtualClock()
        src = ReplaySource([FlightState(t=0.5), FlightState(t=1.0)], clock=c)
        src.read()
        self.assertEqual(c.now(), 0.5)
        src.read()
        self.assertTrue(src.finished)
        self.assertIsNone(src.read())

    def test_realtime_replay(self):
        c = VirtualClock(100.0)
        src = ReplaySource([FlightState(t=0, ias_kt=0), FlightState(t=1, ias_kt=10), FlightState(t=2, ias_kt=20)],
                           clock=c, realtime=True, speed=2.0)
        self.assertEqual(src.read().ias_kt, 0)
        c.set(100.5)   # 回放时间 1.0
        self.assertEqual(src.read().ias_kt, 10)
        c.set(102.0)
        self.assertEqual(src.read().ias_kt, 20)
        self.assertTrue(src.finished)

    def test_record_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "rec.jsonl"
            src = RecordingSource(ReplaySource([FlightState(t=1, ias_kt=50), FlightState(t=2, on_ground=False)]), p)
            while not src.finished:
                src.read()
            src.close()
            back = load_jsonl(p)
            self.assertEqual(back, [FlightState(t=1, ias_kt=50), FlightState(t=2, on_ground=False)])
            json.loads(p.read_text().splitlines()[0])
