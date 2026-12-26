"""遥测抽象层：FlightState 数据模型 + SimConnect 实时源 + 回放源 + 录制。

所有数据源都实现同一接口::

    read() -> FlightState | None     # None = 本轮没有可用数据
    finished: bool                   # 回放结束
    close()
"""
from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Callable, Iterable

from .i18n import tr

log = logging.getLogger("dsx_flight.telemetry")


@dataclass
class FlightState:
    t: float = 0.0
    ias_kt: float = 0.0
    gs_kt: float = 0.0
    alt_msl_ft: float = 0.0
    alt_agl_ft: float = 0.0
    on_ground: bool = True
    vs_fpm: float = 0.0
    flaps: float = 0.0             # 襟翼手柄 0..1
    gear_handle_down: bool = True
    gear_pct: float = 1.0          # 起落架伸出 0..1
    gear_retractable: bool = False
    stall_warning: bool = False
    overspeed_warning: bool = False
    g_force: float = 1.0
    parking_brake: bool = False
    brake_left: float = 0.0        # 0..1
    brake_right: float = 0.0
    throttle: float = 0.0          # 0..1
    stall_speed_kt: float = 0.0    # 0 = 未知
    vmo_kt: float = 0.0            # 0 = 未知

    @property
    def brake(self) -> float:
        return max(self.brake_left, self.brake_right)

    @classmethod
    def from_dict(cls, d: dict) -> "FlightState":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


# (字段, SimVar 名, 单位, 类型)  类型: f=数值 b=布尔 pct=比例 0..1
SIMVARS: list[tuple[str, str, str, str]] = [
    ("ias_kt", "AIRSPEED INDICATED", "knots", "f"),
    ("gs_kt", "GROUND VELOCITY", "knots", "f"),
    ("alt_msl_ft", "PLANE ALTITUDE", "feet", "f"),
    ("alt_agl_ft", "PLANE ALT ABOVE GROUND", "feet", "f"),
    ("on_ground", "SIM ON GROUND", "bool", "b"),
    ("vs_fpm", "VERTICAL SPEED", "feet per minute", "f"),
    ("flaps", "FLAPS HANDLE PERCENT", "percent over 100", "pct"),
    ("gear_handle_down", "GEAR HANDLE POSITION", "bool", "b"),
    ("gear_pct", "GEAR TOTAL PCT EXTENDED", "percent over 100", "pct"),
    ("gear_retractable", "IS GEAR RETRACTABLE", "bool", "b"),
    ("stall_warning", "STALL WARNING", "bool", "b"),
    ("overspeed_warning", "OVERSPEED WARNING", "bool", "b"),
    ("g_force", "G FORCE", "gforce", "f"),
    ("parking_brake", "BRAKE PARKING POSITION", "bool", "b"),
    ("brake_left", "BRAKE LEFT POSITION", "percent over 100", "pct"),
    ("brake_right", "BRAKE RIGHT POSITION", "percent over 100", "pct"),
    ("throttle", "GENERAL ENG THROTTLE LEVER POSITION:1", "percent over 100", "pct"),
    ("stall_speed_kt", "DESIGN SPEED VS1", "knots", "f"),
    ("vmo_kt", "AIRSPEED BARBER POLE", "knots", "f"),
]

# 合理范围（超出视为该机型不提供，置 0）
_PLAUSIBLE = {"stall_speed_kt": (20.0, 250.0), "vmo_kt": (40.0, 1000.0)}


def _fraction(v: float) -> float:
    """兼容 0..1 / 0..100 / 0..16384 三种刻度。"""
    v = abs(v)
    if v > 100.5:
        v /= 16384.0
    elif v > 1.5:
        v /= 100.0
    return max(0.0, min(1.0, v))


def normalize(raw: dict[str, object], t: float) -> FlightState | None:
    """把 SimConnect 原始值（字段名 -> 值/None）规范化为 FlightState。全部为空返回 None。"""
    if all(raw.get(f) is None for f, *_ in SIMVARS):
        return None
    defaults = FlightState()
    out: dict[str, object] = {"t": t}
    for name, _var, _unit, kind in SIMVARS:
        v = raw.get(name)
        if v is None or (isinstance(v, float) and math.isnan(v)):
            out[name] = getattr(defaults, name)
            continue
        if kind == "b":
            out[name] = bool(round(float(v)))
        elif kind == "pct":
            out[name] = _fraction(float(v))
        else:
            out[name] = float(v)
    for name, (lo, hi) in _PLAUSIBLE.items():
        if not lo <= float(out[name]) <= hi:
            out[name] = 0.0
    s = FlightState(**out)
    if not s.gear_retractable:
        s.gear_pct = 1.0
    return s


# ---------------------------------------------------------------------------
class SimConnectSource:
    """MSFS 2020/2024 实时数据源（依赖 `pip install SimConnect`，仅 Windows）。

    断线/模拟器未启动时 read() 返回 None 并按 reconnect_s 自动重连，主循环会因此自动回正。
    """

    finished = False

    @property
    def connected(self) -> bool:
        return self._sm is not None

    def __init__(self, reconnect_s: float = 5.0, cache_ms: int = 30,
                 clock: Callable[[], float] = time.monotonic, module=None):
        self.reconnect_s = reconnect_s
        self.cache_ms = cache_ms
        self.clock = clock
        self._module = module
        self._sm = None
        self._reqs: dict[str, object] = {}
        self._next_try = 0.0
        self._warned = False

    def _import(self):
        if self._module is None:
            import SimConnect  # type: ignore  # noqa: N813
            self._module = SimConnect
        return self._module

    def _connect(self) -> bool:
        now = self.clock()
        if now < self._next_try:
            return False
        self._next_try = now + self.reconnect_s
        try:
            mod = self._import()
            self._sm = mod.SimConnect()
            Request = getattr(mod, "Request", None)
            if Request is None:
                from SimConnect.RequestList import Request  # type: ignore
            self._reqs = {}
            for name, var, unit, _k in SIMVARS:
                deff = (var.encode(), unit.encode())
                try:
                    self._reqs[name] = Request(deff, self._sm, _time=self.cache_ms)
                except TypeError:
                    self._reqs[name] = Request(deff, self._sm, self.cache_ms)
            log.info("SimConnect 已连接")
            self._warned = False
            return True
        except ImportError:
            raise RuntimeError(tr("缺少 SimConnect 库：pip install -r requirements.txt")) from None
        except Exception as e:  # 模拟器未运行时 SimConnect() 会抛异常
            if not self._warned:
                log.warning("无法连接 MSFS（%s），%.0fs 后重试…", e, self.reconnect_s)
                self._warned = True
            self._sm = None
            return False

    def read(self) -> FlightState | None:
        if self._sm is None and not self._connect():
            return None
        if getattr(self._sm, "quit", 0):
            log.warning("MSFS 已退出，等待重连")
            self.close()
            return None
        raw: dict[str, object] = {}
        try:
            for name, req in self._reqs.items():
                raw[name] = req.value  # type: ignore[attr-defined]
        except Exception as e:
            log.warning("SimConnect 读取失败（%s），断开重连", e)
            self.close()
            return None
        return normalize(raw, self.clock())

    def close(self) -> None:
        if self._sm is not None:
            try:
                self._sm.exit()
            except Exception:
                pass
        self._sm = None
        self._reqs = {}


# ---------------------------------------------------------------------------
class ReplaySource:
    """回放一组 FlightState。

    realtime=False：每次 read() 推进一帧并把虚拟时钟拨到该帧时间（自测用，零等待）。
    realtime=True ：按真实时间 × speed 播放。
    """

    def __init__(self, samples: Iterable[FlightState], clock=None, realtime: bool = False,
                 speed: float = 1.0, loop: bool = False):
        self.samples = list(samples)
        if not self.samples:
            raise ValueError(tr("回放数据为空"))
        self.clock = clock
        self.realtime = realtime
        self.speed = speed
        self.loop = loop
        self._i = 0
        self._t0: float | None = None
        self.finished = False

    def read(self) -> FlightState | None:
        if self.finished:
            return None
        if not self.realtime:
            s = self.samples[self._i]
            if self.clock is not None and hasattr(self.clock, "set"):
                self.clock.set(s.t)
            self._i += 1
            if self._i >= len(self.samples):
                if self.loop:
                    self._i = 0
                else:
                    self.finished = True
            return s
        now = self.clock.now()
        if self._t0 is None:
            self._t0 = now
        first = self.samples[0].t
        span = self.samples[-1].t - first
        st = first + (now - self._t0) * self.speed
        if st > self.samples[-1].t:
            if not self.loop:
                self.finished = True
                return self.samples[-1]
            st = first + ((st - first) % max(span, 1e-6))
        while self._i + 1 < len(self.samples) and self.samples[self._i + 1].t <= st:
            self._i += 1
        if st < self.samples[self._i].t:
            self._i = 0
        s = self.samples[self._i]
        return FlightState(**{**asdict(s), "t": now})

    def close(self) -> None:
        pass


class RecordingSource:
    """包装任意数据源，把读到的 FlightState 写入 JSONL，便于以后离线回放实机数据。"""

    def __init__(self, inner, path: str | Path):
        self.inner = inner
        self._f = open(path, "a", encoding="utf-8")

    @property
    def finished(self) -> bool:
        return self.inner.finished

    def read(self) -> FlightState | None:
        s = self.inner.read()
        if s is not None:
            self._f.write(json.dumps(asdict(s)) + "\n")
        return s

    def close(self) -> None:
        self.inner.close()
        self._f.close()


def load_jsonl(path: str | Path) -> list[FlightState]:
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(FlightState.from_dict(json.loads(line)))
    return out
