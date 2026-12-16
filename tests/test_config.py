import tempfile
import unittest
from pathlib import Path

from dsx_flight.config import ConfigError, load_config


class ConfigTest(unittest.TestCase):
    def test_defaults_load(self):
        c = load_config()
        self.assertEqual(c.dsx.port, 6969)
        self.assertEqual(c.triggers.left_role, "brake")
        self.assertEqual(c.effects.parked.brake["mode"], "resistance")

    def _load_text(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text(text, encoding="utf-8")
            return load_config(p)

    def test_user_merge(self):
        c = self._load_text('[dsx]\nport = 7000\n[thresholds]\nvne_kt = 250\n')
        self.assertEqual(c.dsx.port, 7000)
        self.assertEqual(c.thresholds.vne_kt, 250.0)
        self.assertIsInstance(c.thresholds.vne_kt, float)
        self.assertEqual(c.dsx.host, "127.0.0.1")  # 未覆盖的保持默认

    def test_effect_replaced_wholesale(self):
        c = self._load_text('[effects.cruise]\nthrottle = { mode = "vibration", start = 0, strength = 2, frequency = 5 }\n')
        self.assertEqual(c.effects.cruise.throttle, {"mode": "vibration", "start": 0, "strength": 2, "frequency": 5})
        self.assertEqual(c.effects.cruise.brake["mode"], "resistance")

    def test_typo_rejected(self):
        with self.assertRaises(ConfigError):
            self._load_text("[dsx]\nprot = 7000\n")

    def test_type_rejected(self):
        with self.assertRaises(ConfigError):
            self._load_text('[dsx]\nport = "7000"\n')

    def test_bad_values(self):
        for text in ['[triggers]\nleft_role = "rudder"\n', "[triggers]\nintensity = 1.5\n",
                     "[colors]\nstall = [300, 0, 0]\n",
                     '[effects.cruise]\nthrottle = { mode = "resistance", start = 0, force = 12 }\n',
                     '[effects.cruise]\nthrottle = { mode = "resistance", start = 0 }\n',
                     '[effects.cruise]\nthrottle = { mode = "resistance", start = 0, force = [1, 5] }\n',
                     '[effects.cruise]\nthrottle = { mode = "resistance", start = 0, force = [1, 5], scale_by = "rpm", scale_range = [0, 1] }\n',
                     '[effects.cruise]\nrudder = { mode = "normal" }\n',
                     '[effects.warp]\nbrake = { mode = "normal" }\n',
                     "[dsx\n"]:
            with self.subTest(text=text), self.assertRaises(ConfigError):
                self._load_text(text)

    def test_example_config_valid(self):
        p = Path(__file__).resolve().parent.parent / "config.example.toml"
        load_config(p)
