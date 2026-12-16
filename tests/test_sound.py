import os
import tempfile
import unittest
import wave

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from dsx_flight.config import ConfigError, load_config
from dsx_flight.protocol import OutputFrame, TriggerEffect
from dsx_flight.telemetry import FlightState


def fr(*overlays):
    return OutputFrame(TriggerEffect.off(), TriggerEffect.off(), (0, 0, 0), overlays=tuple(overlays))


@unittest.skipIf(np is None, "需要 numpy")
class SynthMixerTest(unittest.TestCase):
    def test_all_cues_render(self):
        from dsx_flight.sound import ALL_CUES, synth
        for n in ALL_CUES:
            b = synth(n)
            self.assertEqual(b.dtype, np.float32, n)
            self.assertTrue(np.isfinite(b).all(), n)
            self.assertAlmostEqual(float(np.abs(b).max()), 0.7, places=3)

    def make(self, **gains):
        from dsx_flight.sound import Mixer
        sounds = {"loop": np.full(100, 0.5, np.float32), "shot": np.full(150, 0.25, np.float32)}
        return Mixer(sounds, {"loop": 1.0, "shot": 1.0, **gains}, master=1.0, fade_s=100 / 48000)

    def test_loop_fades_in_and_out(self):
        m = self.make()
        m.set_loops({"loop"})
        a = m.render(100)
        self.assertAlmostEqual(float(a[0]), 0.0, places=3)       # 淡入起点
        self.assertAlmostEqual(float(a[-1]), 0.5, places=3)
        b = m.render(100)
        self.assertTrue(np.allclose(b, 0.5))
        m.set_loops(set())
        c = m.render(100)
        self.assertAlmostEqual(float(c[-1]), 0.0, places=3)      # 淡出
        self.assertFalse(m.active)
        self.assertTrue(np.allclose(m.render(50), 0))

    def test_oneshot_plays_once_and_mixes(self):
        m = self.make()
        m.play("shot", 2.0)
        out = np.concatenate([m.render(100), m.render(100)])
        self.assertTrue(np.allclose(out[:150], 0.5))
        self.assertTrue(np.allclose(out[150:], 0))
        self.assertFalse(m.active)

    def test_zero_volume_cue_is_silent(self):
        m = self.make(loop=0.0, shot=0.0)
        m.set_loops({"loop"})
        m.play("shot")
        self.assertTrue(np.allclose(m.render(200), 0))

    def test_clipping_and_silence(self):
        m = self.make()
        for _ in range(10):
            m.play("shot", 1.0)
        self.assertLessEqual(float(m.render(100).max()), 1.0)
        m.set_loops({"loop"})
        m.silence()
        m.render(200)
        self.assertFalse(m.active)

    def test_custom_wav_and_fallback(self):
        from dsx_flight.sound import build_mixer, synth
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "click.wav")
            with wave.open(p, "wb") as w:       # 22.05 kHz 立体声 16 位
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(22050)
                w.writeframes((np.full((2205, 2), 16384, "<i2")).tobytes())
            cfg = load_config(None, {"sound": {"cues": {
                "flaps": {"volume": 0.5, "file": p},
                "touchdown": {"volume": 1.0, "file": os.path.join(d, "missing.wav")}}}})
            m = build_mixer(cfg.sound)
        self.assertEqual(len(m.sounds["flaps"]), 4800)           # 0.1 s 重采样到 48 kHz
        self.assertAlmostEqual(float(m.sounds["flaps"][100]), 0.5, places=3)
        self.assertTrue(np.array_equal(m.sounds["touchdown"], synth("touchdown")))  # 读失败回退
        self.assertNotIn("stall", m.sounds)                       # 默认音量 0 不加载


class CueTrackerTest(unittest.TestCase):
    def setUp(self):
        from dsx_flight.sound import CueTracker
        self.t = CueTracker()

    def test_loops_follow_overlays(self):
        s = FlightState()
        self.assertEqual(self.t.update(s, fr("stall", "pre_stall"), 0)[0], {"stall"})
        self.assertEqual(self.t.update(s, fr("pre_stall"), 0.1)[0], {"pre_stall"})
        self.assertEqual(self.t.update(s, fr("overspeed", "gear_transit"), 0.2)[0], {"overspeed", "gear_motor"})

    def test_gear_locked_after_transit(self):
        s = FlightState()
        self.t.update(s, fr("gear_transit"), 0)
        _, shots = self.t.update(s, fr(), 0.1)
        self.assertEqual(shots, [("gear_locked", 1.0)])

    def test_touchdown_gain_from_last_air_vs(self):
        self.t.update(FlightState(on_ground=False, vs_fpm=-600), fr(), 0)
        _, shots = self.t.update(FlightState(on_ground=True, vs_fpm=0), fr("touchdown"), 0.1)
        self.assertEqual(shots, [("touchdown", 1.0)])
        _, shots = self.t.update(FlightState(on_ground=True), fr("touchdown"), 0.2)
        self.assertEqual(shots, [])                               # 持续期间不重复
        self.t.update(FlightState(on_ground=False, vs_fpm=-50), fr(), 1)
        _, shots = self.t.update(FlightState(on_ground=True), fr("touchdown"), 1.1)
        self.assertEqual(shots, [("touchdown", 0.35)])            # 轻接地有最低音量

    def test_flaps_and_parking_brake_clicks(self):
        self.assertEqual(self.t.update(FlightState(flaps=0, parking_brake=True), fr(), 0)[1], [])  # 首帧不响
        self.assertEqual(self.t.update(FlightState(flaps=0.25, parking_brake=True), fr(), 1)[1], [("flaps", 1.0)])
        self.assertEqual(self.t.update(FlightState(flaps=0.5, parking_brake=True), fr(), 1.05)[1], [])  # 限频
        self.assertEqual(self.t.update(FlightState(flaps=0.5, parking_brake=False), fr(), 2)[1],
                         [("parking_brake", 1.0)])


class SoundConfigTest(unittest.TestCase):
    def test_defaults_and_validation(self):
        cfg = load_config(None)
        self.assertFalse(cfg.sound.enabled)  # 默认关闭，需用户手动开启
        self.assertEqual(cfg.sound.device, "DualSense")
        self.assertEqual(cfg.sound.cues.stall.volume, 0.0)
        with self.assertRaises(ConfigError):
            load_config(None, {"sound": {"cues": {"stall": {"loud": 1}}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"sound": {"volume": 1.5}})

    def test_disabled_gives_null_output(self):
        from dsx_flight.sound import NullOutput, from_config
        out = from_config(load_config(None, {"sound": {"enabled": False}}))
        self.assertIsInstance(out, NullOutput)
        self.assertEqual(out.devices, [])


class AppSoundTest(unittest.TestCase):
    def test_app_drives_and_silences_sound(self):
        from dsx_flight.app import App, VirtualClock
        from dsx_flight.hotkeys import ScheduledEvents
        from tests.test_app import FakeClient, ScriptSource

        class FakeSound:
            def __init__(self):
                self.updates = self.silences = self.closed = 0

            def update(self, s, f, now):
                self.updates += 1

            def silence(self):
                self.silences += 1

            def close(self):
                self.closed += 1

        clock = VirtualClock()
        items = [(0.0, FlightState()), (0.5, FlightState()), (1.0, FlightState())]
        snd = FakeSound()
        app = App(load_config(None), ScriptSource(clock, items), FakeClient(), clock,
                  events=ScheduledEvents([(0.7, "toggle")]), realtime=False, sound=snd)
        app.run()
        self.assertEqual(snd.updates, 2)   # 0.0 / 0.5；0.7 暂停后不再驱动
        self.assertEqual(snd.silences, 1)
        self.assertEqual(snd.closed, 1)

    def test_sound_error_never_breaks_triggers(self):
        from dsx_flight.app import App, VirtualClock
        from dsx_flight.sound import NullOutput
        from tests.test_app import FakeClient, ScriptSource

        class Boom(NullOutput):
            def update(self, *a):
                raise RuntimeError("device unplugged")

        clock = VirtualClock()
        cl = FakeClient()
        app = App(load_config(None), ScriptSource(clock, [(0.0, FlightState()), (0.5, FlightState())]), cl,
                  clock, realtime=False, sound=Boom())
        app.run()
        self.assertEqual([k for k, _ in cl.calls].count("frame"), 2)
        self.assertIsInstance(app.sound, NullOutput)
        self.assertNotIsInstance(app.sound, Boom)
