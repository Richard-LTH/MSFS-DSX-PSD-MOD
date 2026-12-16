import json
import unittest

from dsx_flight.mock_dsx import validate_packet
from dsx_flight.protocol import OutputFrame, PacketBuilder, TriggerEffect, encode


class TriggerEffectTest(unittest.TestCase):
    def test_make_orders_and_clamps(self):
        e = TriggerEffect.make("vibration", frequency=99, strength=12, start=-3)
        self.assertEqual(e.values, (0, 8, 40))
        self.assertEqual(e.as_dict(), {"start": 0, "strength": 8, "frequency": 40})

    def test_rounding(self):
        self.assertEqual(TriggerEffect.make("resistance", start=2.4, force=3.6).values, (2, 4))

    def test_bad_mode_and_params(self):
        with self.assertRaises(ValueError):
            TriggerEffect.make("laser")
        with self.assertRaises(ValueError):
            TriggerEffect.make("resistance", start=1)
        with self.assertRaises(ValueError):
            TriggerEffect.make("resistance", start=1, force=2, bogus=3)

    def test_load(self):
        self.assertEqual(TriggerEffect.off().load, 0)
        self.assertEqual(TriggerEffect.make("resistance", start=0, force=7).load, 7)
        m = TriggerEffect.make("machine", start=1, end=9, strength_a=2, strength_b=6, frequency=5, period=3)
        self.assertEqual(m.load, 6)

    def test_scale_load_only_touches_load_params(self):
        e = TriggerEffect.make("vibration", start=3, strength=8, frequency=20)
        s = e.scale_load(lambda v, hi: v // 2)
        self.assertEqual(s.as_dict(), {"start": 3, "strength": 4, "frequency": 20})


class PacketTest(unittest.TestCase):
    def setUp(self):
        self.b = PacketBuilder(controller_index=0)

    def test_frame_packet_shape(self):
        f = OutputFrame(TriggerEffect.make("resistance", start=2, force=5),
                        TriggerEffect.make("vibration", start=0, strength=8, frequency=10),
                        (255, 0, 0), player_led=5)
        ins = self.b.frame(f)
        self.assertEqual(ins[0], {"type": 1, "parameters": [0, 1, 13, 2, 5]})
        self.assertEqual(ins[1], {"type": 1, "parameters": [0, 2, 17, 0, 8, 10]})
        self.assertEqual(ins[2], {"type": 2, "parameters": [0, 255, 0, 0]})
        self.assertEqual(ins[3], {"type": 6, "parameters": [0, 5]})
        obj = json.loads(encode(ins))
        self.assertEqual(validate_packet(obj), [])

    def test_neutral(self):
        ins = self.b.neutral()
        self.assertEqual(ins, [{"type": 1, "parameters": [0, 1, 0]},
                               {"type": 1, "parameters": [0, 2, 0]},
                               {"type": 7, "parameters": [0]}])
        self.assertEqual(validate_packet(json.loads(encode(ins))), [])

    def test_mode_id_override(self):
        b = PacketBuilder(1, mode_ids={"resistance": 99})
        p = b.trigger(2, TriggerEffect.make("resistance", start=0, force=1))
        self.assertEqual(p["parameters"], [1, 2, 99, 0, 1])

    def test_all_modes_pass_independent_validator(self):
        effs = [TriggerEffect.off(), TriggerEffect.make("resistance", start=9, force=8),
                TriggerEffect.make("bow", start=1, end=6, force=8, snap_force=8),
                TriggerEffect.make("vibration", start=9, strength=8, frequency=40),
                TriggerEffect.make("machine", start=1, end=9, strength_a=7, strength_b=7, frequency=40, period=9)]
        for e in effs:
            obj = json.loads(encode([self.b.trigger(1, e)]))
            self.assertEqual(validate_packet(obj), [], e)


class ValidatorTest(unittest.TestCase):
    """确认独立校验器本身能抓到错误（否则端到端测试形同虚设）。"""

    def test_catches_errors(self):
        bad = [
            {"instructions": []},
            {"instructions": [{"type": 1, "parameters": [0, 3, 0]}]},
            {"instructions": [{"type": 1, "parameters": [0, 1, 13, 0]}]},
            {"instructions": [{"type": 1, "parameters": [0, 1, 13, 0, 9]}]},
            {"instructions": [{"type": 2, "parameters": [0, 256, 0, 0]}]},
            {"instructions": [{"type": 1, "parameters": [0, 1, 13, 0, "5"]}]},
            {"foo": 1},
        ]
        for b in bad:
            self.assertTrue(validate_packet(b), b)
