"""系统托盘版：双击 exe 即运行，右下角图标显示状态，右键菜单控制。

图标颜色：绿 = 联动中 · 黄 = 等待 MSFS / 遥测中断 · 红 = DSX 未响应 · 灰 = 已暂停
"""
from __future__ import annotations

import argparse
import logging
import os
import queue
import re
import shutil
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__, i18n
from .i18n import tr

APP_NAME = "MSFS-DSX"
log = logging.getLogger("dsx_flight.tray")

PHASE_CN = {"parked": "停机", "taxi": "滑行", "takeoff_roll": "起飞滑跑", "climb": "爬升",
            "cruise": "巡航", "descent": "下降", "approach": "进近", "landing_roll": "着陆滑跑"}
OVERLAY_CN = {"stall": "失速", "overspeed": "超速", "high_g": "过载", "touchdown": "接地",
              "abs": "防抱死", "pre_stall": "失速预警", "gear_transit": "起落架收放"}

LEVEL_COLORS = {"ok": (46, 204, 113), "waiting": (241, 196, 15), "error": (231, 76, 60),
                "paused": (149, 165, 166)}


# ---- 路径 ---------------------------------------------------------------------
def app_dir() -> Path:
    """exe 所在目录（打包后）或项目根目录（源码运行）。config.toml 放这里。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundled(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / name


def log_dir() -> Path:
    d = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def set_config_value(path: Path, section: str, key: str, value: str) -> None:
    """把 [section] key = value 写回 config.toml，尽量保留用户原有内容和注释。value 是 TOML 字面量。
    已有该段：改它的 key 行（没有就插在段首）；没有该段：在文件末尾追加一段。"""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines()
    head = next((i for i, l in enumerate(lines)
                 if re.match(rf"\s*\[{re.escape(section)}\]\s*(#.*)?$", l)), None)
    if head is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [f"[{section}]", f"{key} = {value}"]
    else:
        end = next((i for i in range(head + 1, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
        for i in range(head + 1, end):
            m = re.match(rf"""(\s*{re.escape(key)}\s*=\s*)("[^"]*"|'[^']*'|[^\s#]+)(.*)$""", lines[i])
            if m:
                lines[i] = m.group(1) + value + m.group(3)
                break
        else:
            lines.insert(head + 1, f"{key} = {value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def set_sound_enabled(path: Path, on: bool) -> None:
    set_config_value(path, "sound", "enabled", "true" if on else "false")


def ensure_config(directory: Path) -> Path:
    """首次运行时在 exe 旁边生成 config.toml。"""
    p = directory / "config.toml"
    if not p.exists():
        src = bundled("config.example.toml")
        if src.exists():
            shutil.copyfile(src, p)
    return p


# ---- 状态与图标 -----------------------------------------------------------------
def status_of(app, live: bool) -> tuple[str, str]:
    """根据主循环状态返回 (级别, 文字)。纯函数，便于测试。"""
    if app is None:
        return "waiting", tr("启动中…")
    if app.paused:
        return "paused", tr("已暂停（扳机已回正）")
    if getattr(app.client, "unreachable", False):
        return "error", tr("DSX 未响应：确认 DSX 已运行并开启 UDP（端口 {port}）", port=app.client.addr[1])
    if live and not getattr(app.source, "connected", True):
        return "waiting", tr("等待 MSFS 启动…")
    if app.stale:
        return "waiting", tr("遥测中断，已回正")
    f = app.last_frame
    if f is None:
        return "waiting", tr("等待飞行数据…")
    text = tr("联动中：") + tr(PHASE_CN.get(f.phase, f.phase))
    if f.overlays:
        text += " · " + tr("、").join(tr(OVERLAY_CN.get(o, o)) for o in f.overlays)
    return "ok", text


def make_icon(level: str, size: int = 64):
    """画一个手柄扳机样式的图标，右下角圆点表示状态。"""
    from PIL import Image, ImageDraw

    s = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2 * s, 6 * s, 62 * s, 58 * s], radius=14 * s, fill=(30, 39, 56, 255))
    # 两个扳机
    d.rounded_rectangle([10 * s, 14 * s, 24 * s, 40 * s], radius=5 * s, fill=(236, 240, 241, 255))
    d.rounded_rectangle([40 * s, 14 * s, 54 * s, 40 * s], radius=5 * s, fill=(236, 240, 241, 255))
    # 飞机剪影（简化成十字）
    d.rectangle([30 * s, 16 * s, 34 * s, 46 * s], fill=(52, 152, 219, 255))
    d.rectangle([24 * s, 26 * s, 40 * s, 30 * s], fill=(52, 152, 219, 255))
    c = LEVEL_COLORS.get(level, LEVEL_COLORS["waiting"])
    d.ellipse([40 * s, 38 * s, 62 * s, 60 * s], fill=(*c, 255), outline=(30, 39, 56, 255), width=max(1, int(3 * s)))
    return img


# ---- 事件 -----------------------------------------------------------------------
class EventHub:
    """合并托盘菜单与全局热键的动作。stop() 不关闭热键（热键归托盘整体管理）。"""

    def __init__(self, hotkeys=None):
        self.q: queue.Queue[str] = queue.Queue()
        self.hotkeys = hotkeys

    def put(self, action: str) -> None:
        self.q.put(action)

    def poll(self, now: float = 0.0) -> list[str]:
        out = self.hotkeys.poll(now) if self.hotkeys else []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def stop(self) -> None:
        pass


# ---- 托盘程序 -------------------------------------------------------------------
class TrayController:
    def __init__(self, args):
        self.args = args
        self.config_path = Path(args.config) if args.config else ensure_config(app_dir())
        self.live = args.mock is None
        self.hotkeys = None
        self.lang = "auto"
        self.hub = EventHub()
        self.app = None
        self.worker: threading.Thread | None = None
        self.reloading = False
        self.exiting = False
        self.icon = None
        self._last_level = None
        self._worker_error: str | None = None

    # 后台联动线程
    def _build_app(self):
        from .app import App, RealClock
        from .config import load_config
        from .dsx_client import DSXClient
        from .telemetry import ReplaySource, SimConnectSource

        i18n.set_language(i18n.read_setting(self.config_path))  # 先定语言，配置报错才能用对语言
        cfg = load_config(self.config_path if self.config_path.exists() else None)
        self.lang = cfg.ui.language
        clock = RealClock()
        client = DSXClient.from_config(cfg, clock=clock.now, port=self.args.port)
        if self.live:
            source = SimConnectSource(cfg.loop.reconnect_s)
        else:
            from .scenarios import load
            source = ReplaySource(load(self.args.mock), clock=clock, realtime=True,
                                  speed=self.args.speed, loop=True)
        from . import sound
        snd = sound.from_config(cfg)
        return cfg, App(cfg, source, client, clock, events=self.hub, realtime=True, sound=snd)

    def _run_worker(self) -> None:
        try:
            self.app.run()
        except Exception as e:  # 记录并在托盘显示，不让线程静默死掉
            log.exception("联动线程异常")
            self._worker_error = str(e)

    def start_worker(self) -> None:
        cfg, self.app = self._build_app()
        self._worker_error = None
        self.worker = threading.Thread(target=self._run_worker, name="dsx-loop", daemon=True)
        self.worker.start()
        log.info("联动已启动 v%s  配置=%s  DSX=%s:%d", __version__, self.config_path,
                 cfg.dsx.host, self.app.client.addr[1])
        return cfg

    def stop_worker(self) -> None:
        if self.worker and self.worker.is_alive():
            self.hub.put("quit")
            self.worker.join(5)
        if self.app is not None:
            self.app.shutdown()  # 幂等：确保回正

    # 菜单动作
    def reload(self, *_, message: bool = True):
        from .config import ConfigError
        self.reloading = True
        try:
            self.stop_worker()
            try:
                self.start_worker()
                if message:
                    self.notify(tr("配置已重新加载"))
            except ConfigError as e:
                log.error("配置错误: %s", e)
                self.notify(tr("配置错误，联动已停止：{e}", e=e))
                self.app = None
        finally:
            self.reloading = False

    def sound_on(self) -> bool:
        return bool(self.app is not None and self.app.cfg.sound.enabled)

    def toggle_sound(self, *_):
        """托盘开关：写回 config.toml 并重新加载（扳机会短暂回正一下）。"""
        on = not self.sound_on()
        try:
            set_sound_enabled(self.config_path, on)
        except OSError as e:
            self.notify(tr("无法写入配置文件：{e}", e=e))
            return
        log.info("手柄扬声器音效：开启" if on else "手柄扬声器音效：关闭")
        self.reload(message=False)
        if not on:
            self.notify(tr("手柄扬声器音效已关闭"))
            return
        snd = getattr(self.app, "sound", None)
        if snd is not None and getattr(snd, "devices", None):
            snd.test()
            self.notify(tr("手柄扬声器音效已开启（刚才那声“咔-咚”就是从手柄发出的）"))
        else:
            err = getattr(snd, "error", None) or tr("未知原因，见日志")
            self.notify(tr("已开启，但手柄扬声器不可用：{err}", err=err))

    def set_language(self, setting: str) -> None:
        """切换界面语言：立即生效并写回 config.toml，不打断联动。"""
        if setting == self.lang:
            return
        self.lang = setting
        i18n.set_language(setting)
        log.info("界面语言：%s", setting)
        try:
            set_config_value(self.config_path, "ui", "language", f'"{setting}"')
        except OSError as e:  # 本次运行仍然生效，只是记不住
            self.notify(tr("无法写入配置文件：{e}", e=e))
            return
        self.notify(tr("界面语言已切换为中文"))

    def test_sound(self, *_):
        snd = getattr(self.app, "sound", None)
        if snd is None or not getattr(snd, "devices", None):
            err = getattr(snd, "error", None) or tr("手柄音效未启用（config.toml 的 [sound] enabled）")
            self.notify(tr("手柄扬声器不可用：{err}", err=err))
            return
        snd.test()
        self.notify(tr("已在手柄扬声器播放测试音：{names}", names=tr("；").join(snd.devices)))

    def quit(self, *_):
        self.exiting = True
        self.stop_worker()
        if self.hotkeys:
            self.hotkeys.stop()
        if self.icon:
            self.icon.stop()

    def notify(self, msg: str) -> None:
        try:
            if self.icon:
                self.icon.notify(msg, APP_NAME)
        except Exception:
            pass

    def status(self) -> tuple[str, str]:
        if self._worker_error:
            return "error", tr("出错已停止：{e}（见日志）", e=self._worker_error)
        if self.app is None:
            return "error", tr("联动未运行（请检查配置后“重新加载配置”）")
        return status_of(self.app, self.live)

    def _watch(self) -> None:
        """刷新图标；联动线程因热键退出时关闭托盘。"""
        while not self.exiting:
            level, text = self.status()
            if self.icon is not None:
                if level != self._last_level:
                    self.icon.icon = make_icon(level)
                    if level == "error" and self._last_level is not None:
                        self.notify(text)
                    self._last_level = level
                title = f"{APP_NAME} — {text}"
                self.icon.title = title[:127]  # Windows 托盘提示最长 127 字
                self.icon.update_menu()
            if (self.worker and not self.worker.is_alive() and not self.reloading
                    and self.app is not None and self.app.quit and not self.exiting):
                self.quit()
                return
            if self.args.quit_after and time.monotonic() - self._t_start > self.args.quit_after:
                self.quit()
                return
            time.sleep(0.5)

    def build_menu(self):
        """文字都用函数返回，切换语言后刷新菜单即可生效。"""
        from pystray import Menu, MenuItem as Item

        def text(zh, **kw):
            return lambda _: tr(zh, **kw)

        def lang_item(label, setting):
            return Item(label, lambda *_: self.set_language(setting),
                        checked=lambda _: self.lang == setting, radio=True)

        return Menu(
            Item(lambda _: self.status()[1], None, enabled=False),
            Menu.SEPARATOR,
            Item(lambda _: tr("恢复联动") if self.app and self.app.paused else tr("暂停联动"),
                 lambda *_: self.hub.put("toggle"), default=True),
            Item(text("紧急回正"), lambda *_: self.hub.put("neutral")),
            Item(text("手柄扬声器音效"), self.toggle_sound, checked=lambda _: self.sound_on()),
            Item(text("测试手柄扬声器"), self.test_sound, visible=lambda _: self.sound_on()),
            Menu.SEPARATOR,
            Item(text("语言 (Language)"), Menu(
                lang_item(text("自动（跟随系统）"), "auto"),
                lang_item("中文", "zh"),          # 语言名始终用它自己的文字
                lang_item("English", "en"),
            )),
            Item(text("打开配置文件"), lambda *_: os.startfile(self.config_path)),
            Item(text("重新加载配置"), self.reload),
            Item(text("打开日志"), lambda *_: os.startfile(log_dir() / "msfs-dsx.log")),
            Menu.SEPARATOR,
            Item(text("退出（v{v}）", v=__version__), self.quit),
        )

    def run(self) -> int:
        cfg = self.start_worker()
        if cfg.hotkeys.enabled:
            from .hotkeys import HotkeyListener
            h = cfg.hotkeys
            self.hotkeys = HotkeyListener({"toggle": h.toggle, "neutral": h.neutral, "quit": h.quit}).start()
            self.hub.hotkeys = self.hotkeys

        from .tray_menu import icon_class
        self.icon = icon_class()(APP_NAME, make_icon("waiting"), APP_NAME, self.build_menu())
        self._t_start = time.monotonic()
        threading.Thread(target=self._watch, name="tray-watch", daemon=True).start()
        try:
            self.icon.run()
        finally:
            self.exiting = True
            self.stop_worker()
            if self.hotkeys:
                self.hotkeys.stop()
        return 0


# ---- 单实例 / 消息框 -------------------------------------------------------------
def _message_box(text: str, title: str = APP_NAME, error: bool = False) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)
    else:
        print(text, file=sys.stderr)


def _single_instance(port: int | None = None) -> object | None:
    """同一个 DSX 端口只允许一个实例，避免两个程序抢着发指令。"""
    if sys.platform != "win32":
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k32.CreateMutexW(None, False, "Local\\MSFS-DSX-Triggers" + (f"-{port}" if port else ""))
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return h


def setup_logging() -> Path:
    path = log_dir() / "msfs-dsx.log"
    i18n_filter = i18n.LogTranslator()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
    fh.addFilter(i18n_filter)
    root.addHandler(fh)
    if sys.stderr is not None:  # 打包成无控制台 exe 时 stderr 为 None
        sh = logging.StreamHandler()
        sh.addFilter(i18n_filter)
        root.addHandler(sh)
    return path


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog=APP_NAME)
    p.add_argument("--config", help="配置文件（默认：exe 旁边的 config.toml）")
    p.add_argument("--mock", metavar="SCENARIO", help="用模拟场景代替 MSFS（演示/测试）")
    p.add_argument("--speed", type=float, default=1.0)
    p.add_argument("--port", type=int, help="覆盖 DSX 端口")
    p.add_argument("--quit-after", type=float, default=0, help=argparse.SUPPRESS)
    args = p.parse_args(argv)

    i18n.set_language(i18n.read_setting(Path(args.config) if args.config else app_dir() / "config.toml"))
    setup_logging()
    if _single_instance(args.port) is None:
        _message_box(tr("MSFS-DSX 已经在运行了，请看右下角托盘图标。"))
        return 1
    from .config import ConfigError
    try:
        return TrayController(args).run()
    except ConfigError as e:
        log.error("配置错误: %s", e)
        _message_box(tr("配置文件有错误，请修改后重新启动：\n\n{e}", e=e), error=True)
        return 2
    except Exception as e:
        log.exception("启动失败")
        _message_box(tr("启动失败：{e}\n\n日志：{path}", e=e, path=log_dir() / "msfs-dsx.log"), error=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
