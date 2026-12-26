import ast
import logging
import re
import string
import tempfile
import types
import unittest
from pathlib import Path

from dsx_flight import i18n
from dsx_flight.config import ConfigError, load_config
from dsx_flight.i18n import EN, tr
from dsx_flight.tray import OVERLAY_CN, PHASE_CN, TrayController, set_config_value, status_of

PKG = Path(i18n.__file__).parent
CJK = re.compile("[一-鿿]")
# 命令行工具和 Mock 不属于托盘界面，保持中文
UI_MODULES = ["app", "config", "dsx_client", "engine", "hotkeys", "sound", "telemetry", "tray", "tray_menu"]


def ui_strings():
    """源码里所有传给 tr()/text() 和 log.xxx() 的中文模板。"""
    for m in UI_MODULES:
        for n in ast.walk(ast.parse((PKG / f"{m}.py").read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call) or not n.args:
                continue
            f = n.func
            is_tr = isinstance(f, ast.Name) and f.id in ("tr", "text")
            is_log = isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "log"
            if is_tr or is_log:
                for c in (x for a in n.args for x in ast.walk(a)):   # 日志参数里的文字也要翻译
                    if isinstance(c, ast.Constant) and isinstance(c.value, str) and CJK.search(c.value):
                        yield f"{m}.py:{n.lineno}", c.value


class I18nTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_language, "zh")
        i18n.set_language("zh")

    def test_every_ui_string_is_translated(self):
        found = list(ui_strings())
        self.assertGreater(len(found), 60)
        self.assertEqual([x for x in found if x[1] not in EN], [])
        for name in [*PHASE_CN.values(), *OVERLAY_CN.values()]:
            self.assertIn(name, EN)

    def test_no_untranslated_messages_in_raise_or_notify(self):
        bad = []
        for m in UI_MODULES:
            for n in ast.walk(ast.parse((PKG / f"{m}.py").read_text(encoding="utf-8"))):
                if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in (
                        "ConfigError", "ValueError", "RuntimeError", "notify", "_message_box"):
                    for a in n.args:
                        if isinstance(a, (ast.Constant, ast.JoinedStr)) and CJK.search(ast.unparse(a)):
                            bad.append(f"{m}.py:{n.lineno}")
        self.assertEqual(bad, [])

    def test_translations_are_english_with_same_placeholders(self):
        fields = lambda s: sorted(f for _, f, _, _ in string.Formatter().parse(s) if f)  # noqa: E731
        percent = lambda s: re.findall(r"%[.\d]*[sdf]", s)  # noqa: E731
        for zh, en in EN.items():
            self.assertIsNone(CJK.search(en), en)
            self.assertEqual(fields(zh), fields(en), zh)
            self.assertEqual(percent(zh), percent(en), zh)   # % 参数靠位置对应，顺序也要一致

    def test_status_and_config_errors_follow_language(self):
        app = types.SimpleNamespace(paused=True)
        self.assertEqual(status_of(app, True)[1], "已暂停（扳机已回正）")
        i18n.set_language("en")
        self.assertEqual(status_of(app, True)[1], "Paused (triggers released)")
        with self.assertRaisesRegex(ConfigError, "unknown setting: triggers.nope"):
            load_config(None, {"triggers": {"nope": 1}})

    def test_auto_uses_system_language(self):
        self.assertEqual(i18n.set_language("auto"), i18n.system_language())
        self.assertIn(i18n.language(), ("zh", "en"))

    def test_log_messages_are_translated(self):
        i18n.set_language("en")
        r = logging.LogRecord("x", logging.INFO, "", 0, "DSX 已响应 %s:%d", ("127.0.0.1", 6969), None)
        i18n.LogTranslator().filter(r)
        self.assertEqual(r.getMessage(), "DSX replied from 127.0.0.1:6969")


class LanguageSettingTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_language, "zh")
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "config.toml"

    def test_config_validates_language(self):
        self.assertEqual(load_config().ui.language, "auto")
        with self.assertRaises(ConfigError):
            load_config(None, {"ui": {"language": "fr"}})

    def test_read_setting_survives_broken_config(self):
        self.assertEqual(i18n.read_setting(self.path), "auto")              # 文件不存在
        self.path.write_text("[ui\n", encoding="utf-8")
        self.assertEqual(i18n.read_setting(self.path), "auto")              # 语法错误
        self.path.write_text('ui = 3\n', encoding="utf-8")
        self.assertEqual(i18n.read_setting(self.path), "auto")
        self.path.write_text('[ui]\nlanguage = "en"\n[bad]\nx = 1\n', encoding="utf-8")
        self.assertEqual(i18n.read_setting(self.path), "en")                # 其他项有错也读得到

    def test_set_config_value_replaces_string_and_keeps_comment(self):
        self.path.write_text('[dsx]\nport = 6969\n\n[ui]\nlanguage = "auto"   # 备注\n', encoding="utf-8")
        set_config_value(self.path, "ui", "language", '"en"')
        self.assertIn('language = "en"   # 备注', self.path.read_text(encoding="utf-8"))
        self.assertEqual(load_config(self.path).ui.language, "en")

    def test_tray_switch_applies_and_saves(self):
        self.path.write_text("[dsx]\nport = 6969  # keep\n", encoding="utf-8")
        t = TrayController(types.SimpleNamespace(config=str(self.path), mock=None))
        t.set_language("en")
        self.assertEqual(tr("打开日志"), "Open log")
        self.assertEqual(load_config(self.path).ui.language, "en")
        self.assertIn("# keep", self.path.read_text(encoding="utf-8"))
        t.set_language("zh")
        self.assertEqual(tr("打开日志"), "打开日志")

    def test_menu_text_follows_language(self):
        try:
            import pystray  # noqa: F401
        except ImportError:
            self.skipTest("需要 pystray")
        t = TrayController(types.SimpleNamespace(config=str(self.path), mock=None))
        menu = t.build_menu()

        def labels(m):
            for item in m:
                if item is not pystray.Menu.SEPARATOR:
                    yield item.text
                    if item.submenu:
                        yield from labels(item.submenu)
        i18n.set_language("en")
        en = list(labels(menu))
        self.assertIn("Language", en)
        self.assertEqual([x for x in en if CJK.search(x)], ["中文"])
        i18n.set_language("zh")
        self.assertIn("语言 (Language)", list(labels(menu)))


if __name__ == "__main__":
    unittest.main()
