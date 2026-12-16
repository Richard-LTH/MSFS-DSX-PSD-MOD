import tempfile
import types
import unittest
from pathlib import Path

from dsx_flight.protocol import OutputFrame, TriggerEffect
from dsx_flight.tray import EventHub, ensure_config, status_of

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
