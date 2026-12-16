"""端到端回环：模拟遥测 → 引擎 → 真实 UDP → Mock DSX（独立协议校验）。"""
import unittest

from dsx_flight.selftest import run_loopback


def trig(p, side):
    """取包里某个扳机的 parameters（side: 1=L2, 2=R2）。"""
    for ins in p["instructions"]:
        if ins["type"] == 1 and ins["parameters"][1] == side:
            return ins["parameters"][2:]
    return None


def rgb(p):
    for ins in p["instructions"]:
        if ins["type"] == 2:
            return tuple(ins["parameters"][1:])
    return None


class FullFlightLoopbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 巡航中按两次暂停热键：t=180 暂停，t=190 恢复
        cls.r = run_loopback("full_flight", schedule=[(180.0, "toggle"), (190.0, "toggle")])

    def test_all_packets_delivered_and_valid(self):
        r = self.r
        self.assertEqual(r.errors, [])
        self.assertEqual(len(r.packets), r.sent)
        self.assertIsNotNone(r.last_response)

    def test_dedup_effective(self):
        # 9600 帧，绝大多数应被去重；但保活保证至少每秒一包
        self.assertGreater(self.r.skipped, 5000)
        self.assertGreater(self.r.sent, 480)
        self.assertLess(self.r.sent, 2500)

    def test_stick_shaker_and_red_light_sent(self):
        shaker = [p for p in self.r.packets if trig(p, 2) == [17, 0, 8, 10]]
        self.assertTrue(shaker)
        self.assertIn((255, 0, 0), {rgb(p) for p in self.r.packets})

    def test_overspeed_wall_then_relief(self):
        walls = [i for i, p in enumerate(self.r.packets) if trig(p, 2) == [13, 0, 8]]
        relief = [i for i, p in enumerate(self.r.packets) if trig(p, 2) == [13, 0, 3]]
        self.assertTrue(walls and relief)
        self.assertGreater(relief[0], walls[0])

    def test_abs_pulse_on_brake(self):
        self.assertTrue(any(trig(p, 1) == [17, 3, 5, 12] for p in self.r.packets))

    def test_pause_sends_neutral_and_silence(self):
        frames_in_pause = [t for t, _ in self.r.frames if 180.0 <= t < 190.0]
        self.assertEqual(frames_in_pause, [])
        neutral = [p for p in self.r.packets if p["instructions"][-1]["type"] == 7]
        self.assertEqual(len(neutral), 2)  # 暂停一次 + 退出一次

    def test_last_packet_is_neutral(self):
        last = self.r.packets[-1]["instructions"]
        self.assertEqual(last, [{"type": 1, "parameters": [0, 1, 0]}, {"type": 1, "parameters": [0, 2, 0]},
                                {"type": 7, "parameters": [0]}])


class OtherScenariosTest(unittest.TestCase):
    def test_every_builtin_scenario_runs_clean(self):
        from dsx_flight.scenarios import SCENARIOS
        for name in SCENARIOS:
            with self.subTest(name=name):
                r = run_loopback(name)
                self.assertEqual(r.errors, [])
                self.assertEqual(len(r.packets), r.sent)
