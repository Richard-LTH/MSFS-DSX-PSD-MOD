import unittest

from dsx_flight.app import App, VirtualClock
from dsx_flight.hotkeys import ScheduledEvents
from dsx_flight.telemetry import FlightState

from .helpers import cfg


class FakeClient:
    def __init__(self):
        self.calls = []
        self.sent = self.skipped = self.heartbeats = 0

    def apply(self, f):
        self.calls.append(("frame", f))
        return True

    def heartbeat(self):
        self.heartbeats += 1
        return True

    def poll_responses(self):
        pass

    def neutral(self):
        self.calls.append(("neutral", None))

    def invalidate(self):
        self.calls.append(("invalidate", None))


class ScriptSource:
    """按虚拟时间给出数据；None 表示该时刻无数据（断线）。"""

    def __init__(self, clock, items):
        self.clock, self.items, self.i = clock, items, 0
        self.finished = False
        self.closed = False

    def read(self):
        t, s = self.items[self.i]
        self.clock.set(t)
        self.i += 1
        self.finished = self.i >= len(self.items)
        return s

    def close(self):
        self.closed = True


def kinds(calls):
    return [k for k, _ in calls]


class AppTest(unittest.TestCase):
    def make(self, items, schedule=()):
        c = VirtualClock()
        src = ScriptSource(c, items)
        cl = FakeClient()
        app = App(cfg(), src, cl, c, events=ScheduledEvents(list(schedule)), realtime=False)
        return app, src, cl

    def test_shutdown_always_neutral(self):
        app, src, cl = self.make([(0.0, FlightState()), (0.05, FlightState())])
        app.run()
        self.assertEqual(kinds(cl.calls), ["frame", "frame", "neutral"])
        self.assertTrue(src.closed)
        app.shutdown()  # 幂等
        self.assertEqual(kinds(cl.calls).count("neutral"), 1)

    def test_shutdown_on_exception(self):
        app, src, cl = self.make([(0.0, FlightState())])
        app.engine.update = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
        with self.assertRaises(RuntimeError):
            app.run()
        self.assertEqual(kinds(cl.calls), ["neutral"])

    def test_pause_resume_and_panic(self):
        items = [(i * 0.5, FlightState()) for i in range(12)]
        app, _, cl = self.make(items, [(1.0, "toggle"), (2.0, "toggle"), (3.0, "neutral"), (4.0, "toggle")])
        app.run()
        k = kinds(cl.calls)
        # t=0,0.5 帧 | 1.0 暂停→回正 | 1.0,1.5 无帧 | 2.0 恢复→invalidate | 2.0,2.5 帧 | 3.0 紧急回正 | 4.0 恢复
        self.assertEqual(k, ["frame", "frame", "neutral", "invalidate", "frame", "frame", "neutral",
                             "invalidate", "frame", "frame", "frame", "frame", "neutral"])

    def test_quit_hotkey(self):
        items = [(i * 0.5, FlightState()) for i in range(10)]
        app, _, cl = self.make(items, [(1.0, "quit")])
        app.run()
        self.assertEqual(kinds(cl.calls), ["frame", "frame", "neutral"])

    def test_stale_telemetry_neutral_then_recover(self):
        items = [(0.0, FlightState()), (0.5, None), (1.5, None), (2.6, None), (3.0, None), (3.5, FlightState())]
        app, _, cl = self.make(items)
        app.run()
        self.assertEqual(kinds(cl.calls), ["frame", "neutral", "invalidate", "frame", "neutral"])
        self.assertEqual(cl.heartbeats, 1)  # 中断期间（2.6→3.0）保持心跳探测 DSX
