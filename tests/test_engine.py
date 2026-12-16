import unittest

from dsx_flight.engine import (APPROACH, CLIMB, CRUISE, DESCENT, LANDING_ROLL, PARKED, TAKEOFF_ROLL, TAXI,
                               ComfortGuard, MappingEngine)
from dsx_flight.protocol import TriggerEffect
from dsx_flight.scenarios import build, load

from .helpers import cfg, is_subsequence, phase_sequence, run_states, st


def frames_for(name, **ov):
    e = MappingEngine(cfg(**ov))
    return e, run_states(e, load(name))


class PhaseTest(unittest.TestCase):
    def test_full_flight_phase_order(self):
        _, frames = frames_for("full_flight")
        seq = phase_sequence(frames)
        self.assertTrue(is_subsequence(
            [PARKED, TAXI, PARKED, TAKEOFF_ROLL, CLIMB, CRUISE, DESCENT, APPROACH, LANDING_ROLL, TAXI, PARKED],
            seq), seq)
        self.assertEqual(seq[0], PARKED)
        self.assertEqual(seq[-1], PARKED)

    def test_no_flapping(self):
        """阶段切换次数应有限（滞回/最短停留生效）。"""
        _, frames = frames_for("full_flight")
        self.assertLess(len(phase_sequence(frames)), 20)

    def test_takeoff_vs_landing_roll(self):
        _, frames = frames_for("full_flight")  # 20Hz，从 t=0 开始：frames[i] 对应 t=i/20
        self.assertEqual(frames[60 * 20].phase, TAKEOFF_ROLL)
        self.assertEqual(frames[435 * 20].phase, LANDING_ROLL)

    def test_roll_hysteresis(self):
        e = MappingEngine(cfg())
        th = e.th
        seq = [st(0, gs_kt=0), st(1, gs_kt=th.taxi_max_gs_kt + 1), st(2, gs_kt=th.taxi_max_gs_kt - 2),
               st(3, gs_kt=th.taxi_max_gs_kt - th.roll_hysteresis_kt - 1)]
        self.assertEqual([f.phase for f in run_states(e, seq)], [PARKED, TAKEOFF_ROLL, TAKEOFF_ROLL, TAXI])

    def test_ground_debounce(self):
        e = MappingEngine(cfg())
        frames = [e.update(st(0, gs_kt=50), 0), e.update(st(0.1, gs_kt=50, on_ground=False, alt_agl_ft=2), 0.1),
                  e.update(st(0.2, gs_kt=50), 0.2)]
        self.assertTrue(all(f.phase == TAKEOFF_ROLL for f in frames))

    def test_bounce_landing_single_touchdown(self):
        _, frames = frames_for("bounce_landing")
        starts = [i for i, f in enumerate(frames)
                  if "touchdown" in f.overlays and (i == 0 or "touchdown" not in frames[i - 1].overlays)]
        self.assertEqual(len(starts), 1)
        first_ground = next(i for i, f in enumerate(frames) if f.phase in (LANDING_ROLL, TAXI))
        self.assertTrue(all(f.phase in (LANDING_ROLL, TAXI) for f in frames[first_ground:]))

    def test_start_airborne(self):
        e = MappingEngine(cfg())
        f = e.update(st(0, on_ground=False, alt_agl_ft=5000, ias_kt=120), 0)
        self.assertEqual(f.phase, CLIMB)  # 空中启动先进 CLIMB，再按停留时间收敛
        f = None
        for i in range(1, 60):
            f = e.update(st(i * 0.1, on_ground=False, alt_agl_ft=5000, ias_kt=120), i * 0.1)
        self.assertEqual(f.phase, CRUISE)


class OverlayTest(unittest.TestCase):
    def overlays_seen(self, name):
        _, frames = frames_for(name)
        return {o for f in frames for o in f.overlays}, frames

    def test_full_flight_overlays(self):
        seen, _ = self.overlays_seen("full_flight")
        self.assertEqual(seen, {"stall", "pre_stall", "overspeed", "high_g", "touchdown", "abs", "gear_transit"})

    def test_stall_effect_is_stick_shaker(self):
        _, frames = frames_for("stall_recovery")
        st_frames = [f for f in frames if f.overlays and f.overlays[0] == "stall"]
        self.assertTrue(st_frames)
        f = st_frames[0]
        self.assertEqual(f.right.mode, "vibration")   # R2 = throttle
        self.assertEqual(f.right.get("strength"), 8)
        self.assertEqual(f.left.mode, "vibration")
        self.assertEqual(f.rgb in ((255, 0, 0), (0, 0, 0)), True)

    def test_overlay_priority(self):
        e = MappingEngine(cfg())
        # 同时失速告警 + 超速告警（构造），stall 优先
        f = e.update(st(0, on_ground=False, alt_agl_ft=3000, ias_kt=210, vmo_kt=200, stall_speed_kt=55,
                        stall_warning=True), 0.0)
        self.assertEqual(f.overlays[:2], ("stall", "overspeed"))
        self.assertEqual(f.right.mode, "vibration")

    def test_overlay_without_role_keeps_phase_effect(self):
        e = MappingEngine(cfg())
        f = e.update(st(0, on_ground=False, alt_agl_ft=3000, ias_kt=210, vmo_kt=200), 0.0)
        self.assertEqual(f.overlays, ("overspeed",))
        self.assertEqual(f.right.as_dict(), {"start": 0, "force": 8})
        self.assertEqual(f.left.as_dict(), {"start": 0, "force": 1})  # climb 阶段 brake

    def test_no_stall_near_ground(self):
        e = MappingEngine(cfg())
        f = e.update(st(0, on_ground=False, alt_agl_ft=10, ias_kt=40, stall_warning=True), 0.0)
        self.assertNotIn("stall", f.overlays)

    def test_fallback_thresholds_without_aircraft_data(self):
        e = MappingEngine(cfg())
        f = e.update(st(0, on_ground=False, alt_agl_ft=3000, ias_kt=170), 0.0)  # vne_kt 默认 163
        self.assertIn("overspeed", f.overlays)
        e2 = MappingEngine(cfg(thresholds={"auto_vspeeds": False}))
        f = e2.update(st(0, on_ground=False, alt_agl_ft=3000, ias_kt=170, vmo_kt=250), 0.0)
        self.assertIn("overspeed", f.overlays)

    def test_abs_only_fast_and_hard_braking(self):
        e = MappingEngine(cfg())
        self.assertIn("abs", e.update(st(0, gs_kt=50, brake_left=0.9), 0).overlays)
        self.assertNotIn("abs", e.update(st(1, gs_kt=20, brake_left=0.9), 1).overlays)
        self.assertNotIn("abs", e.update(st(2, gs_kt=50, brake_left=0.3), 2).overlays)

    def test_touchdown_strength_scales_with_vs(self):
        def td_strength(vs):
            e = MappingEngine(cfg())
            e.update(st(0, on_ground=False, alt_agl_ft=100, ias_kt=70, gs_kt=70), 0)
            e.update(st(5, on_ground=False, alt_agl_ft=1, vs_fpm=vs, ias_kt=70, gs_kt=70), 5)
            f = e.update(st(5.05, on_ground=True, ias_kt=70, gs_kt=70), 5.05)
            self.assertIn("touchdown", f.overlays)
            return f.left.get("strength")
        self.assertLess(td_strength(-100), td_strength(-700))
        self.assertEqual(td_strength(-700), 8)

    def test_touchdown_expires(self):
        e = MappingEngine(cfg())
        e.update(st(0, on_ground=False, alt_agl_ft=100), 0)
        e.update(st(5, on_ground=False, vs_fpm=-300), 5)
        self.assertIn("touchdown", e.update(st(5.1), 5.1).overlays)
        self.assertNotIn("touchdown", e.update(st(5.7), 5.7).overlays)


class ScalingTest(unittest.TestCase):
    def test_taxi_brake_scales_with_gs(self):
        e = MappingEngine(cfg())
        e.update(st(0, gs_kt=0), 0)
        slow = e.update(st(1, gs_kt=3), 1)
        fast = e.update(st(2, gs_kt=34), 2)
        self.assertEqual(slow.phase, TAXI)
        self.assertLess(slow.left.get("force"), fast.left.get("force"))

    def test_roles_swap(self):
        e = MappingEngine(cfg(triggers={"left_role": "throttle", "right_role": "none"}))
        f = e.update(st(0, gs_kt=0), 0)
        self.assertEqual(f.left.as_dict(), {"start": 0, "force": 1})  # parked throttle
        self.assertEqual(f.right, TriggerEffect.off())

    def test_intensity(self):
        e = MappingEngine(cfg(triggers={"intensity": 0.5}))
        f = e.update(st(0, gs_kt=0), 0)
        self.assertEqual(f.left.get("force"), 3)   # 5 * 0.5 -> 3（四舍五入）
        self.assertEqual(f.right.get("force"), 1)  # 1 * 0.5 不会被抹成 0

    def test_max_force_cap(self):
        e = MappingEngine(cfg(triggers={"max_force": 4}))
        f = e.update(st(0, on_ground=False, alt_agl_ft=3000, ias_kt=250), 0)
        self.assertEqual(f.right.get("force"), 4)


class ComfortTest(unittest.TestCase):
    def setUp(self):
        c = cfg()
        self.g = ComfortGuard(c.comfort, c.triggers)
        self.heavy = TriggerEffect.make("resistance", start=0, force=8)
        self.light = TriggerEffect.make("resistance", start=0, force=1)

    def test_relief_after_hold_then_reset(self):
        g = self.g
        self.assertEqual(g.apply("r", self.heavy, 0)[0].get("force"), 8)
        self.assertEqual(g.apply("r", self.heavy, 7.9)[0].get("force"), 8)
        eff, relieved = g.apply("r", self.heavy, 8.0)
        self.assertTrue(relieved)
        self.assertEqual(eff.get("force"), 3)
        g.apply("r", self.light, 9.0)
        self.assertEqual(g.apply("r", self.heavy, 9.5)[0].get("force"), 3)  # 刚松开 0.5s，仍降级
        g.apply("r", self.light, 10.0)
        g.apply("r", self.light, 12.1)  # 轻负载 >= 2s，计时清零
        self.assertEqual(g.apply("r", self.heavy, 12.2)[0].get("force"), 8)

    def test_vibration_relief(self):
        v = TriggerEffect.make("vibration", start=0, strength=8, frequency=10)
        self.g.apply("l", v, 0)
        eff, relieved = self.g.apply("l", v, 6.0)
        self.assertTrue(relieved)
        self.assertEqual(eff.as_dict(), {"start": 0, "strength": 2, "frequency": 10})

    def test_overspeed_hold_scenario(self):
        _, frames = frames_for("overspeed_hold")
        forces = [f.right.get("force") for f in frames if "overspeed" in f.overlays]
        self.assertEqual(forces[0], 8)
        self.assertEqual(forces[-1], 3)
        self.assertTrue(any("right" in f.relieved for f in frames))


class LightingTest(unittest.TestCase):
    def test_phase_color_and_blink(self):
        e = MappingEngine(cfg())
        self.assertEqual(e.update(st(0, gs_kt=0), 0).rgb, (0, 40, 160))
        e = MappingEngine(cfg())  # 新引擎直接从空中开始（避免地面去抖）
        cols = {e.update(st(t, on_ground=False, alt_agl_ft=3000, ias_kt=250), t).rgb
                for t in (1.0, 1.125, 1.25, 1.375)}
        self.assertEqual(cols, {(255, 0, 160), (0, 0, 0)})

    def test_brightness_and_disable(self):
        e = MappingEngine(cfg(lighting={"brightness": 0.5}))
        self.assertEqual(e.update(st(0), 0).rgb, (0, 20, 80))
        e = MappingEngine(cfg(lighting={"enabled": False}))
        self.assertIsNone(e.update(st(0), 0).rgb)

    def test_player_led_flaps(self):
        e = MappingEngine(cfg())
        self.assertEqual(e.update(st(0, flaps=0), 0).player_led, 5)
        self.assertEqual(e.update(st(1, flaps=0.1), 1).player_led, 0)
        self.assertEqual(e.update(st(2, flaps=1.0), 2).player_led, 4)


class ScenarioBuildTest(unittest.TestCase):
    def test_interpolation_and_step(self):
        s = build([{"t": 0, "ias_kt": 0, "stall_warning": False}, {"t": 1, "ias_kt": 100, "stall_warning": True}], 10)
        self.assertEqual(len(s), 11)
        self.assertAlmostEqual(s[5].ias_kt, 50)
        self.assertFalse(s[9].stall_warning)
        self.assertTrue(s[10].stall_warning)

    def test_unknown_field(self):
        with self.assertRaises(ValueError):
            build([{"t": 0, "airspeed": 1}])
