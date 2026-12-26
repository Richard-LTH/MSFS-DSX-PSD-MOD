"""映射引擎：飞行状态 → 飞行阶段（带滞回/去抖的状态机）→ 告警叠加 → 扳机效果/灯效 → 舒适度保护。

纯逻辑、时间由调用方注入（now），因此可以用虚拟时钟做确定性测试。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .protocol import MODE_PARAMS, PLAYER_LED_ALL_OFF, VIBRATING_MODES, OutputFrame, TriggerEffect
from .telemetry import FlightState

PARKED, TAXI, TAKEOFF_ROLL = "parked", "taxi", "takeoff_roll"
CLIMB, CRUISE, DESCENT, APPROACH = "climb", "cruise", "descent", "approach"
LANDING_ROLL = "landing_roll"
PHASES = (PARKED, TAXI, TAKEOFF_ROLL, CLIMB, CRUISE, DESCENT, APPROACH, LANDING_ROLL)
GROUND_PHASES = frozenset({PARKED, TAXI, TAKEOFF_ROLL, LANDING_ROLL})

# 优先级从高到低
OVERLAYS = ("stall", "overspeed", "high_g", "touchdown", "abs", "pre_stall", "gear_transit")
SCALE_VARS = ("gs", "ias", "agl", "brake", "g", "touchdown_vs")
ROLES = ("brake", "throttle")


# ---------------------------------------------------------------------------
def _resolve(spec: dict, vars_: dict[str, float]) -> TriggerEffect:
    frac = 0.0
    if "scale_by" in spec:
        lo, hi = spec["scale_range"]
        x = vars_.get(spec["scale_by"], 0.0)
        frac = 0.0 if hi == lo else max(0.0, min(1.0, (x - lo) / (hi - lo)))
    params = {}
    for name, _lo, _hi in MODE_PARAMS[spec["mode"]]:
        v = spec[name]
        params[name] = v[0] + (v[1] - v[0]) * frac if isinstance(v, list) else v
    return TriggerEffect.make(spec["mode"], **params)


def validate_effects(cfg) -> None:
    from .config import ConfigError
    from .i18n import tr

    effects = cfg["effects"]
    for name in PHASES:
        if name not in effects or any(r not in effects[name] for r in ROLES):
            raise ConfigError(tr("effects.{name} 必须同时配置 brake 与 throttle", name=name))
    for name, roles in effects.items():
        if name not in PHASES and name not in OVERLAYS:
            raise ConfigError(tr("effects.{name}: 未知阶段/告警（可选 {names}）",
                                 name=name, names=PHASES + OVERLAYS))
        for role, spec in roles.items():
            where = f"effects.{name}.{role}"
            mode = spec.get("mode")
            if mode not in MODE_PARAMS:
                raise ConfigError(tr("{where}.mode 无效: {mode}", where=where, mode=repr(mode)))
            allowed = {n for n, _, _ in MODE_PARAMS[mode]} | {"mode", "scale_by", "scale_range"}
            unknown = set(spec) - allowed
            if unknown:
                raise ConfigError(tr("{where}: 模式 {mode} 不支持 {names}",
                                     where=where, mode=mode, names=sorted(unknown)))
            has_range = False
            for pname, lo, hi in MODE_PARAMS[mode]:
                if pname not in spec:
                    raise ConfigError(tr("{where}: 缺少参数 {pname}", where=where, pname=pname))
                v = spec[pname]
                vals = v if isinstance(v, list) else [v]
                if isinstance(v, list):
                    has_range = True
                    if len(v) != 2:
                        raise ConfigError(tr("{where}.{pname}: 区间应为 [低, 高]", where=where, pname=pname))
                for x in vals:
                    if not isinstance(x, (int, float)) or not lo <= x <= hi:
                        raise ConfigError(tr("{where}.{pname}={x} 超出范围 {lo}~{hi}",
                                             where=where, pname=pname, x=repr(x), lo=lo, hi=hi))
            if has_range or "scale_by" in spec:
                if spec.get("scale_by") not in SCALE_VARS:
                    raise ConfigError(tr("{where}.scale_by 应为 {names} 之一", where=where, names=SCALE_VARS))
                sr = spec.get("scale_range")
                if not (isinstance(sr, list) and len(sr) == 2):
                    raise ConfigError(tr("{where}.scale_range 应为 [低, 高]", where=where))
            _resolve(spec, {})  # 试构建一次


# ---------------------------------------------------------------------------
class PhaseTracker:
    """飞行阶段状态机。

    - SIM ON GROUND 去抖（ground_debounce_s），弹跳着陆不会让阶段乱跳；
    - 地面速度阈值带滞回；空中阶段有最短停留时间；
    - 接地事件用原始 on_ground 立即触发（不等去抖），且每次离地只触发一次。
    """

    def __init__(self, th):
        self.th = th
        self.phase: str | None = None
        self.phase_since = 0.0
        self.ground: bool | None = None
        self._pending_since: float | None = None
        self.has_flown = False
        self.air_since: float | None = None
        self.last_air_vs = 0.0
        self._td_armed = False

    def update(self, s: FlightState, now: float) -> tuple[str, list[tuple[str, float]]]:
        th = self.th
        events: list[tuple[str, float]] = []
        raw = bool(s.on_ground)
        if self.ground is None:
            self.ground = raw
            if not raw:
                self.air_since, self.has_flown, self._td_armed = now, True, True

        if not raw:
            self.last_air_vs = s.vs_fpm
        elif (not self.ground and self._td_armed and self.air_since is not None
              and now - self.air_since >= th.touchdown_min_air_s):
            events.append(("touchdown", abs(self.last_air_vs)))
            self._td_armed = False

        if raw != self.ground:
            if self._pending_since is None:
                self._pending_since = now
            if now - self._pending_since >= th.ground_debounce_s:
                self.ground = raw
                self._pending_since = None
                if not raw:
                    self.air_since, self.has_flown, self._td_armed = now, True, True
        else:
            self._pending_since = None

        new = self._ground_phase(s) if self.ground else self._air_phase(s, now)
        if new != self.phase:
            self.phase, self.phase_since = new, now
            if new in (TAXI, PARKED):
                self.has_flown = False
        return self.phase, events

    def _ground_phase(self, s: FlightState) -> str:
        th, cur, gs = self.th, self.phase, s.gs_kt
        if cur in (TAKEOFF_ROLL, LANDING_ROLL):
            rolling = gs >= th.taxi_max_gs_kt - th.roll_hysteresis_kt
        else:
            rolling = gs >= th.taxi_max_gs_kt
        if rolling:
            if cur in (TAKEOFF_ROLL, LANDING_ROLL):
                return cur
            return LANDING_ROLL if self.has_flown else TAKEOFF_ROLL
        if cur == PARKED:
            return PARKED if gs < th.parked_gs_kt + th.parked_hysteresis_kt else TAXI
        return PARKED if gs < th.parked_gs_kt else TAXI

    def _air_phase(self, s: FlightState, now: float) -> str:
        th = self.th
        gear_down = s.gear_retractable and s.gear_pct >= th.gear_transit_hi
        if s.alt_agl_ft < th.approach_agl_ft and (gear_down or s.flaps >= th.approach_flaps) \
                and s.vs_fpm < th.climb_vs_fpm:
            cand = APPROACH
        elif s.vs_fpm >= th.climb_vs_fpm:
            cand = CLIMB
        elif s.vs_fpm <= th.descent_vs_fpm:
            cand = DESCENT
        else:
            cand = CRUISE
        if self.phase is None or self.phase in GROUND_PHASES:
            return CLIMB if cand != APPROACH or s.vs_fpm > 0 else cand
        if cand != self.phase and now - self.phase_since < th.air_phase_min_dwell_s:
            return self.phase
        return cand


# ---------------------------------------------------------------------------
@dataclass
class _HoldState:
    heavy_since: float | None = None
    light_since: float | None = None
    relieved: bool = False


class ComfortGuard:
    """全局强度缩放 + 上限 + 防疲劳（重阻力/强振动长时间保持后自动降级）。"""

    def __init__(self, comfort, triggers):
        self.c = comfort
        self.intensity = float(triggers.intensity)
        self.max_force = int(triggers.max_force)
        self._st: dict[str, _HoldState] = {}

    def scale(self, eff: TriggerEffect) -> TriggerEffect:
        def f(v: int, hi: int) -> int:
            if v <= 0:
                return 0
            return max(1, min(self.max_force, hi, math.floor(v * self.intensity + 0.5)))
        return eff.scale_load(f)

    def apply(self, side: str, eff: TriggerEffect, now: float) -> tuple[TriggerEffect, bool]:
        st = self._st.setdefault(side, _HoldState())
        vib = eff.mode in VIBRATING_MODES
        heavy = eff.load >= self.c.strong_load
        if heavy:
            st.light_since = None
            if st.heavy_since is None:
                st.heavy_since = now
            limit = self.c.max_vibration_hold_s if vib else self.c.max_strong_hold_s
            if now - st.heavy_since >= limit:
                st.relieved = True
        else:
            if st.light_since is None:
                st.light_since = now
            if now - st.light_since >= self.c.reset_after_s:
                st.heavy_since, st.relieved = None, False
        if st.relieved and heavy:
            relief = self.c.relief_vibration_strength if vib else self.c.relief_force
            return eff.scale_load(lambda v, hi: min(v, relief)), True
        return eff, False


# ---------------------------------------------------------------------------
class MappingEngine:
    def __init__(self, cfg):
        validate_effects(cfg)
        self.cfg = cfg
        self.th = cfg.thresholds
        self.tracker = PhaseTracker(cfg.thresholds)
        self.guard = ComfortGuard(cfg.comfort, cfg.triggers)
        self._td_until = -math.inf
        self._td_vs = 0.0

    # -- 告警判定 --
    def overlays(self, s: FlightState, now: float) -> list[str]:
        th = self.th
        air = not self.tracker.ground
        stall_spd = s.stall_speed_kt if th.auto_vspeeds and s.stall_speed_kt > 0 else th.stall_ias_kt
        vne = s.vmo_kt if th.auto_vspeeds and s.vmo_kt > 0 else th.vne_kt
        act: set[str] = set()
        if air and s.alt_agl_ft >= th.stall_min_agl_ft:
            if s.stall_warning or (th.stall_ias_fallback and s.ias_kt < stall_spd):
                act.add("stall")
            elif s.ias_kt < stall_spd * th.pre_stall_margin:
                act.add("pre_stall")
        if air and (s.overspeed_warning or s.ias_kt > vne):
            act.add("overspeed")
        if s.g_force > th.g_limit_pos or s.g_force < th.g_limit_neg:
            act.add("high_g")
        if now < self._td_until:
            act.add("touchdown")
        if not air and s.gs_kt >= th.abs_min_gs_kt and s.brake >= th.abs_brake_threshold:
            act.add("abs")
        if s.gear_retractable and th.gear_transit_lo < s.gear_pct < th.gear_transit_hi:
            act.add("gear_transit")
        return [o for o in OVERLAYS if o in act]

    def update(self, s: FlightState, now: float) -> OutputFrame:
        phase, events = self.tracker.update(s, now)
        for name, val in events:
            if name == "touchdown":
                self._td_until = now + self.th.touchdown_duration_s
                self._td_vs = val
        ovs = self.overlays(s, now)
        vars_ = {"gs": s.gs_kt, "ias": s.ias_kt, "agl": s.alt_agl_ft, "brake": s.brake,
                 "g": s.g_force, "touchdown_vs": self._td_vs}
        effects = self.cfg.effects
        role_eff: dict[str, TriggerEffect] = {}
        for role in ROLES:
            spec = effects[phase][role]
            for o in ovs:  # 按优先级取第一个定义了该角色的告警
                if o in effects and role in effects[o]:
                    spec = effects[o][role]
                    break
            role_eff[role] = self.guard.scale(_resolve(spec, vars_))

        relieved = []
        out = {}
        tcfg = self.cfg.triggers
        for side, role in (("left", tcfg.left_role), ("right", tcfg.right_role)):
            eff = role_eff.get(role, TriggerEffect.off())
            eff, r = self.guard.apply(side, eff, now)
            if r:
                relieved.append(side)
            out[side] = eff

        return OutputFrame(left=out["left"], right=out["right"], rgb=self._color(phase, ovs, now),
                           player_led=self._player_led(s), phase=phase, overlays=tuple(ovs),
                           relieved=tuple(relieved))

    def _color(self, phase: str, ovs: list[str], now: float) -> tuple[int, int, int] | None:
        lc = self.cfg.lighting
        if not lc.enabled:
            return None
        colors = self.cfg.colors
        name = next((o for o in ovs if o in colors), phase)
        rgb = colors.get(name, (0, 0, 0))
        if name in lc.blink_overlays and int(now * lc.blink_hz * 2) % 2 == 1:
            return (0, 0, 0)
        b = lc.brightness
        return (round(rgb[0] * b), round(rgb[1] * b), round(rgb[2] * b))

    def _player_led(self, s: FlightState) -> int | None:
        if not self.cfg.lighting.player_led_flaps:
            return None
        if s.flaps <= 0.01:
            return PLAYER_LED_ALL_OFF
        return min(4, math.ceil(s.flaps * 5) - 1)
