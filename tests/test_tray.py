import sys
import tempfile
import types
import unittest
from pathlib import Path

from dsx_flight.protocol import OutputFrame, TriggerEffect
from dsx_flight.config import load_config
from dsx_flight.tray import EventHub, ensure_config, set_sound_enabled, status_of

try:
    import PIL  # noqa: F401
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def fake_app(**kw):
    client = types.SimpleNamespace(unreachable=kw.pop("unreachable", False), addr=("127.0.0.1", 6969))
    source = types.SimpleNamespace(connected=kw.pop("connected", True))
    base = dict(paused=False, stale=False, last_frame=None, client=client, source=source)
    base.update(kw)
    return types.SimpleNamespace(**base)


class StatusTest(unittest.TestCase):
    def test_levels(self):
        f = OutputFrame(TriggerEffect.off(), TriggerEffect.off(), phase="cruise", overlays=("stall",))
        self.assertEqual(status_of(None, True)[0], "waiting")
        self.assertEqual(status_of(fake_app(paused=True, unreachable=True), True)[0], "paused")
        self.assertEqual(status_of(fake_app(unreachable=True), True)[0], "error")
        self.assertEqual(status_of(fake_app(connected=False), True), ("waiting", "等待 MSFS 启动…"))
        self.assertEqual(status_of(fake_app(connected=False, last_frame=f), False)[0], "ok")  # mock 不看连接
        self.assertEqual(status_of(fake_app(stale=True), True)[0], "waiting")
        self.assertEqual(status_of(fake_app(last_frame=f), True), ("ok", "联动中：巡航 · 失速"))


class HubTest(unittest.TestCase):
    def test_merges_hotkeys_and_menu(self):
        hk = types.SimpleNamespace(poll=lambda now: ["toggle"], stop=lambda: None)
        h = EventHub(hk)
        h.put("neutral")
        self.assertEqual(h.poll(), ["toggle", "neutral"])
        h.stop()  # 不应关闭热键


class ConfigBootstrapTest(unittest.TestCase):
    def test_creates_config_once(self):
        with tempfile.TemporaryDirectory() as d:
            p = ensure_config(Path(d))
            self.assertTrue(p.exists())
            p.write_text("# mine", encoding="utf-8")
            ensure_config(Path(d))
            self.assertEqual(p.read_text(encoding="utf-8"), "# mine")  # 不覆盖用户配置


@unittest.skipUnless(HAS_PIL, "Pillow 未安装")
class IconTest(unittest.TestCase):
    def test_icon_colors_differ(self):
        from dsx_flight.tray import make_icon
        imgs = {lvl: make_icon(lvl) for lvl in ("ok", "waiting", "error", "paused")}
        self.assertTrue(all(i.size == (64, 64) for i in imgs.values()))
        dots = {lvl: i.getpixel((51, 49)) for lvl, i in imgs.items()}
        self.assertEqual(len(set(dots.values())), 4)


class SoundToggleConfigTest(unittest.TestCase):
    """托盘“手柄扬声器音效”开关写回 config.toml：保留原内容，结果必须仍是合法配置。"""

    def roundtrip(self, text: str, on: bool) -> tuple[str, bool]:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text(text, encoding="utf-8")
            set_sound_enabled(p, on)
            out = p.read_text(encoding="utf-8")
            return out, load_config(p).sound.enabled

    def test_appends_section_and_keeps_comments(self):
        src = "[dsx]\nport = 6969  # 端口\n\n# [sound]\n# enabled = true\n"
        out, on = self.roundtrip(src, True)
        self.assertTrue(on)
        self.assertTrue(out.startswith(src))           # 原内容（含注释示例）原样保留
        self.assertEqual(out.count("\n[sound]"), 1)

    def test_edits_existing_value_keeping_comment(self):
        src = "[sound]\nvolume = 0.5\nenabled = true   # 我的备注\n\n[triggers]\nintensity = 0.7\n"
        out, on = self.roundtrip(src, False)
        self.assertFalse(on)
        self.assertIn("enabled = false   # 我的备注", out)
        self.assertIn("volume = 0.5", out)
        self.assertIn("intensity = 0.7", out)

    def test_inserts_into_section_without_enabled(self):
        src = "[sound]\nvolume = 0.4\n[sound.cues]\nflaps = { volume = 0.2, file = \"\" }\n"
        out, on = self.roundtrip(src, True)
        self.assertTrue(on)
        self.assertEqual(out.count("enabled"), 1)

    def test_toggle_twice_and_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            set_sound_enabled(p, True)
            set_sound_enabled(p, False)
            set_sound_enabled(p, True)
            self.assertTrue(load_config(p).sound.enabled)
            self.assertEqual(p.read_text(encoding="utf-8").count("[sound]"), 1)


@unittest.skipUnless(sys.platform == "win32", "仅 Windows")
class OwnerDrawMenuTest(unittest.TestCase):
    def test_icon_class_and_measure(self):
        try:
            import pystray  # noqa: F401
        except ImportError:
            self.skipTest("需要 pystray")
        from dsx_flight.tray_menu import MenuPainter, icon_class
        cls = icon_class()
        self.assertEqual(cls.__name__, "OwnerDrawIcon")
        p = MenuPainter()
        w1, h1 = p.measure("紧急回正", False)
        w2, h2 = p.measure("紧急回正紧急回正", True)
        self.assertGreater(w1, 0)
        self.assertGreater(w2, w1)            # 更长、加粗的文字更宽
        self.assertEqual(h1, h2)              # 行高一致

    def test_menu_is_not_rebuilt_while_open(self):
        """菜单打开期间的刷新要推迟到关闭后，否则正在显示的子菜单会被销毁。"""
        try:
            import pystray
        except ImportError:
            self.skipTest("需要 pystray")
        from unittest import mock
        from dsx_flight.tray import make_icon
        from dsx_flight.tray_menu import icon_class
        icon = icon_class()("t", make_icon("ok"), "t", pystray.Menu(pystray.MenuItem("a", lambda: None)))
        icon._update_menu()
        before = icon._menu_handle
        seen = []

        def opened(self_, w, l):          # 代替系统弹出菜单
            icon._update_menu()
            seen.append(icon._menu_handle is before)
        with mock.patch("pystray._win32.Icon._on_notify", opened):
            icon._on_notify(0, 0)
        self.assertEqual(seen, [True])                     # 打开时不动
        self.assertIsNot(icon._menu_handle, before)        # 关闭后补上刷新
