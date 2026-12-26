"""主循环：数据源 → 映射引擎 → DSX 客户端；处理热键、断线回正、退出回正。"""
from __future__ import annotations

import logging
import time

from .engine import MappingEngine
from .protocol import OutputFrame

from .i18n import tr

log = logging.getLogger("dsx_flight.app")


class RealClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, dt: float) -> None:
        if dt > 0:
            time.sleep(dt)


class VirtualClock:
    """自测用虚拟时钟：时间只由回放源推进，sleep 不真正等待。"""

    def __init__(self, t: float = 0.0):
        self.t = t

    def now(self) -> float:
        return self.t

    def set(self, t: float) -> None:
        self.t = t

    def sleep(self, dt: float) -> None:
        pass


class App:
    def __init__(self, cfg, source, client, clock, events=None, realtime: bool = True,
                 on_frame=None, sound=None):
        from .sound import NullOutput
        self.cfg = cfg
        self.sound = sound if sound is not None else NullOutput()
        self.source = source
        self.client = client
        self.clock = clock
        self.events = events
        self.realtime = realtime
        self.on_frame = on_frame
        self.engine = MappingEngine(cfg)
        self.paused = False
        self.quit = False
        self.stale = False
        self._t0 = clock.now()
        self._last_data = self._t0
        self._last_desc = ""
        self._closed = False
        self.last_frame: OutputFrame | None = None

    # -- 控制 --
    def handle(self, action: str) -> None:
        if action == "toggle":
            self.paused = not self.paused
            if self.paused:
                self.client.neutral()
                self.sound.silence()
                log.info("⏸  已暂停联动（扳机已回正）")
            else:
                self.client.invalidate()
                log.info("▶  恢复联动")
        elif action == "neutral":
            self.paused = True
            self.client.neutral()
            self.sound.silence()
            log.info("⏹  紧急回正并暂停（再按暂停/恢复热键继续）")
        elif action == "quit":
            log.info("退出")
            self.quit = True
        else:
            log.warning("未知动作: %s", action)

    def step(self) -> OutputFrame | None:
        state = self.source.read()
        now = self.clock.now()
        if state is not None:
            self._last_data = now
        if self.events is not None:
            for a in self.events.poll(now):
                self.handle(a)
        if self.quit:
            return None
        if self.paused:
            self.client.heartbeat()  # 空闲时保持探测 DSX，托盘状态才能及时恢复
            return None
        if state is None:
            if not self.stale and now - self._last_data > self.cfg.loop.stale_timeout_s:
                self.stale = True
                self.client.neutral()
                self.sound.silence()
                log.warning("遥测中断 > %.1fs，扳机已安全回正", self.cfg.loop.stale_timeout_s)
            elif self.stale:
                self.client.heartbeat()
            else:
                self.client.poll_responses()
            return None
        if self.stale:
            self.stale = False
            self.client.invalidate()
            log.info("遥测恢复")
        frame = self.engine.update(state, now)
        if not self.client.apply(frame):
            self.client.poll_responses()
        self.last_frame = frame
        try:
            self.sound.update(state, frame, now)
        except Exception as e:  # noqa: BLE001  音效出错绝不影响扳机
            log.warning("手柄音效出错，已停用：%s", e)
            from .sound import NullOutput
            self.sound.close()
            self.sound = NullOutput()
        desc = f"{frame.phase} {'+'.join(frame.overlays)}".strip()
        if desc != self._last_desc:
            log.info("[%8.2f] %-28s L2=%-40s R2=%-40s RGB=%s%s", now - self._t0, desc, frame.left.describe(),
                     frame.right.describe(), frame.rgb,
                     tr("  (防疲劳降级: {names})", names=",".join(frame.relieved)) if frame.relieved else "")
            self._last_desc = desc
        if self.on_frame:
            self.on_frame(now, state, frame)
        return frame

    def run(self) -> None:
        period = 1.0 / self.cfg.loop.poll_hz
        try:
            while not self.quit:
                t0 = self.clock.now()
                self.step()
                if getattr(self.source, "finished", False):
                    break
                if self.realtime:
                    self.clock.sleep(period - (self.clock.now() - t0))
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.client.neutral()
            log.info("已安全回正（DSX 恢复用户配置）。发送 %d 包，去重跳过 %d 次",
                     self.client.sent, self.client.skipped)
        finally:
            self.sound.close()
            if self.events is not None:
                self.events.stop()
            self.source.close()
