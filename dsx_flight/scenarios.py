"""模拟遥测场景：关键帧 → 20Hz 采样序列。数值线性插值，布尔量阶跃保持。

关键帧只写变化的字段，其余字段沿用上一关键帧。也可以把场景导出为 JSON 再改、或加载 JSON/JSONL。
"""
from __future__ import annotations

import json
from dataclasses import asdict, fields
from pathlib import Path

from .telemetry import FlightState, load_jsonl

_NUMERIC = {f.name for f in fields(FlightState) if f.type in ("float", float)} - {"t"}


def K(t: float, **kw) -> dict:
    return {"t": t, **kw}


def build(keyframes: list[dict], rate_hz: float = 20.0) -> list[FlightState]:
    kfs = sorted(keyframes, key=lambda k: k["t"])
    full: list[dict] = []
    cur = asdict(FlightState())
    for k in kfs:
        unknown = set(k) - set(cur)
        if unknown:
            raise ValueError(f"关键帧 t={k['t']} 含未知字段 {sorted(unknown)}")
        cur = {**cur, **k}
        full.append(dict(cur))
    out: list[FlightState] = []
    dt = 1.0 / rate_hz
    n = int(round((full[-1]["t"] - full[0]["t"]) * rate_hz))
    j = 0
    for i in range(n + 1):
        t = round(full[0]["t"] + i * dt, 6)
        while j + 1 < len(full) and full[j + 1]["t"] <= t:
            j += 1
        a = full[j]
        b = full[j + 1] if j + 1 < len(full) else a
        span = b["t"] - a["t"]
        f = 0.0 if span <= 0 else (t - a["t"]) / span
        d = dict(a)
        for name in _NUMERIC:
            d[name] = a[name] + (b[name] - a[name]) * f
        d["t"] = t
        out.append(FlightState(**d))
    return out


AIRCRAFT = dict(gear_retractable=True, stall_speed_kt=55.0, vmo_kt=200.0)


def full_flight() -> list[dict]:
    """完整一次飞行：停机→滑行(点刹)→等待→起飞滑跑→离地收轮→爬升→巡航→俯冲超速→拉起高G
    →失速练习→下降→放轮放襟翼进近→接地→重刹(ABS)→滑行→停机。"""
    B = lambda v: dict(brake_left=v, brake_right=v)  # noqa: E731
    return [
        K(0, on_ground=True, gs_kt=0, ias_kt=0, alt_agl_ft=0, alt_msl_ft=500, vs_fpm=0, flaps=0,
          gear_handle_down=True, gear_pct=1, parking_brake=True, g_force=1, throttle=0, **AIRCRAFT),
        K(5, parking_brake=False, throttle=0.3),
        K(8, gs_kt=12, ias_kt=12),
        K(20, gs_kt=14, ias_kt=14, **B(0)),
        K(20.5, **B(0.5)),
        K(22, gs_kt=8, ias_kt=8, **B(0.5)),
        K(22.5, **B(0)),
        K(25, gs_kt=12, ias_kt=12),
        K(38, gs_kt=12, ias_kt=12, throttle=0.3, **B(0)),
        K(41, gs_kt=0, ias_kt=0, throttle=0, **B(0.3)),            # 跑道外等待
        K(44, gs_kt=0, ias_kt=0, **B(0.3)),
        K(45, throttle=1, flaps=0.1, **B(0)),
        K(68, gs_kt=72, ias_kt=72),
        K(70, gs_kt=75, ias_kt=75, vs_fpm=0, alt_agl_ft=0, on_ground=True),
        K(70.05, on_ground=False, vs_fpm=800, alt_agl_ft=1),       # 离地
        K(75, alt_agl_ft=70, ias_kt=85, gs_kt=85, gear_handle_down=False, gear_pct=1),
        K(80, gear_pct=0, alt_agl_ft=140, flaps=0),
        K(160, alt_agl_ft=3000, vs_fpm=1500, ias_kt=95, gs_kt=95),
        K(165, vs_fpm=0, ias_kt=120, throttle=0.7),
        K(220, alt_agl_ft=3000, vs_fpm=0, ias_kt=130, gs_kt=130),
        K(222, vs_fpm=-2500, ias_kt=150, throttle=1),               # 俯冲
        K(226, ias_kt=205, alt_agl_ft=2800, overspeed_warning=True),
        K(238, ias_kt=210, alt_agl_ft=2300, vs_fpm=-2500, overspeed_warning=True),
        K(239, ias_kt=195, vs_fpm=-500, g_force=4.3, overspeed_warning=False, throttle=0.2),
        K(241, ias_kt=170, vs_fpm=1500, g_force=4.3),               # 拉起
        K(242, g_force=1.2, vs_fpm=500),
        K(250, ias_kt=130, vs_fpm=0, alt_agl_ft=2500, g_force=1),
        K(255, throttle=0),
        K(280, ias_kt=62, vs_fpm=0),                                # 慢车减速 → 失速预警
        K(286, ias_kt=56, stall_warning=False),
        K(287, ias_kt=54, stall_warning=True),                      # 失速
        K(292, ias_kt=50, vs_fpm=-800, g_force=0.8),
        K(296, ias_kt=70, vs_fpm=-1500, stall_warning=False, throttle=1, g_force=1),
        K(300, ias_kt=100, vs_fpm=-300, alt_agl_ft=2200),
        K(305, vs_fpm=-700, ias_kt=110, throttle=0.4),
        K(360, alt_agl_ft=1800, vs_fpm=-700),
        K(365, gear_handle_down=True, gear_pct=0, flaps=0),
        K(371, gear_pct=1, flaps=0.5, ias_kt=85, gs_kt=85, vs_fpm=-500, alt_agl_ft=1400),
        K(425, alt_agl_ft=10, vs_fpm=-400, ias_kt=65, gs_kt=65, throttle=0),
        K(429.95, alt_agl_ft=0, vs_fpm=-350, ias_kt=62, gs_kt=62, on_ground=False),
        K(430, on_ground=True, alt_agl_ft=0, vs_fpm=0),             # 接地
        K(432, gs_kt=58, ias_kt=58, **B(0)),
        K(432.5, **B(0.9)),                                         # 重刹
        K(442, gs_kt=28, ias_kt=28, **B(0.9)),
        K(443, **B(0.2)),
        K(450, gs_kt=15, ias_kt=15, flaps=0, **B(0)),
        K(468, gs_kt=10, ias_kt=10),
        K(471, gs_kt=0, ias_kt=0, **B(0.5)),
        K(473, parking_brake=True, **B(0)),
        K(480),
    ]


def taxi_brake() -> list[dict]:
    return [
        K(0, on_ground=True, gs_kt=0, parking_brake=True),
        K(2, parking_brake=False),
        K(6, gs_kt=20, ias_kt=20),
        K(10, gs_kt=20, brake_left=0), K(10.5, brake_left=0.8, brake_right=0.8),
        K(13, gs_kt=0, ias_kt=0), K(15, brake_left=0, brake_right=0),
    ]


def stall_recovery() -> list[dict]:
    return [
        K(0, on_ground=False, alt_agl_ft=4000, ias_kt=100, vs_fpm=0, gear_pct=1, **AIRCRAFT),
        K(20, ias_kt=60), K(25, ias_kt=53, stall_warning=True),
        K(30, ias_kt=50, vs_fpm=-1000), K(34, ias_kt=80, stall_warning=False, vs_fpm=-1500),
        K(40, ias_kt=100, vs_fpm=0),
    ]


def bounce_landing() -> list[dict]:
    """弹跳着陆：SIM ON GROUND 短暂抖动，验证去抖与只触发一次接地事件。"""
    return [
        K(0, on_ground=False, alt_agl_ft=200, ias_kt=70, gs_kt=70, vs_fpm=-500, flaps=0.5, **AIRCRAFT),
        K(9.95, alt_agl_ft=0, vs_fpm=-600, on_ground=False),
        K(10, on_ground=True, vs_fpm=0),
        K(10.1, on_ground=False, vs_fpm=200, alt_agl_ft=2),
        K(10.6, on_ground=True, vs_fpm=0, alt_agl_ft=0),
        K(20, gs_kt=30, ias_kt=30),
    ]


def overspeed_hold() -> list[dict]:
    """长时间超速：验证防疲劳降级。"""
    return [
        K(0, on_ground=False, alt_agl_ft=5000, ias_kt=150, **AIRCRAFT),
        K(2, ias_kt=210, overspeed_warning=True),
        K(20, ias_kt=210, overspeed_warning=True),
        K(21, ias_kt=150, overspeed_warning=False),
        K(30),
    ]


SCENARIOS = {
    "full_flight": full_flight,
    "taxi_brake": taxi_brake,
    "stall_recovery": stall_recovery,
    "bounce_landing": bounce_landing,
    "overspeed_hold": overspeed_hold,
}


def load(name_or_path: str, rate_hz: float = 20.0) -> list[FlightState]:
    if name_or_path in SCENARIOS:
        return build(SCENARIOS[name_or_path](), rate_hz)
    p = Path(name_or_path)
    if not p.exists():
        raise ValueError(f"未知场景 {name_or_path!r}，内置: {', '.join(SCENARIOS)}")
    if p.suffix == ".jsonl":
        return load_jsonl(p)
    data = json.loads(p.read_text(encoding="utf-8"))
    return build(data["keyframes"], data.get("rate_hz", rate_hz))


def dump(name: str, path: str | Path) -> None:
    Path(path).write_text(json.dumps({"name": name, "rate_hz": 20, "keyframes": SCENARIOS[name]()},
                                     indent=1, ensure_ascii=False), encoding="utf-8")
