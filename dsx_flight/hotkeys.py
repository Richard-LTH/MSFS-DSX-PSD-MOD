"""全局热键：Windows RegisterHotKey + 独立消息循环线程（零第三方依赖，全屏游戏中也有效）。"""
from __future__ import annotations

import logging
import queue
import sys
import threading

from .i18n import tr

log = logging.getLogger("dsx_flight.hotkeys")

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}
_NAMED = {"pause": 0x13, "scrolllock": 0x91, "insert": 0x2D, "home": 0x24, "end": 0x23,
          "pageup": 0x21, "pagedown": 0x22, "space": 0x20, "backspace": 0x08, "delete": 0x2E}


def parse_hotkey(text: str) -> tuple[int, int]:
    """'ctrl+alt+f9' -> (modifiers, virtual-key)。"""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        raise ValueError(tr("空热键"))
    mods, key = 0, parts[-1]
    for p in parts[:-1]:
        if p not in _MODS:
            raise ValueError(tr("未知修饰键: {p}", p=p))
        mods |= _MODS[p]
    if key in _MODS:
        raise ValueError(tr("热键必须以普通键结尾"))
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    elif key.startswith("numpad") and key[6:].isdigit() and len(key) == 7:
        vk = 0x60 + int(key[6:])
    elif len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in _NAMED:
        vk = _NAMED[key]
    else:
        raise ValueError(tr("未知按键: {key}", key=key))
    return mods, vk


class HotkeyListener:
    """注册热键，在后台线程跑消息循环，把触发的动作名放进队列；主循环调用 poll() 取出。"""

    def __init__(self, bindings: dict[str, str]):
        self.bindings = {action: parse_hotkey(k) for action, k in bindings.items()}
        self.queue: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._tid: int | None = None
        self._ready = threading.Event()
        self.registered: list[str] = []

    def start(self) -> "HotkeyListener":
        if sys.platform != "win32":
            log.warning("非 Windows 平台，全局热键不可用（可用 Ctrl+C 退出）")
            return self
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(2)
        return self

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._tid = kernel32.GetCurrentThreadId()
        ids: dict[int, str] = {}
        for i, (action, (mods, vk)) in enumerate(self.bindings.items(), start=1):
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                ids[i] = action
                self.registered.append(action)
            else:
                log.warning("热键注册失败（可能被占用）: %s", action)
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam in ids:
                    self.queue.put(ids[msg.wParam])
        finally:
            for i in ids:
                user32.UnregisterHotKey(None, i)

    def inject(self, action: str) -> None:
        """测试用：通过真实消息循环投递一个 WM_HOTKEY。"""
        import ctypes
        action_id = list(self.bindings).index(action) + 1
        ctypes.windll.user32.PostThreadMessageW(self._tid, WM_HOTKEY, action_id, 0)

    def poll(self, now: float = 0.0) -> list[str]:
        out = []
        while True:
            try:
                out.append(self.queue.get_nowait())
            except queue.Empty:
                return out

    def stop(self) -> None:
        if self._thread and self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._thread.join(2)


class ScheduledEvents:
    """测试用：在指定（虚拟）时间触发动作，接口同 HotkeyListener.poll。"""

    def __init__(self, schedule: list[tuple[float, str]]):
        self.pending = sorted(schedule)

    def poll(self, now: float) -> list[str]:
        out = []
        while self.pending and self.pending[0][0] <= now:
            out.append(self.pending.pop(0)[1])
        return out

    def stop(self) -> None:
        pass
