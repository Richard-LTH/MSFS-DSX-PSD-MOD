"""DSX (DualSenseX) 本地 UDP mod 接口协议：枚举、效果对象、数据包构建。

数据包格式（DSX v2 / v3 mod API，UDP JSON，默认 127.0.0.1:6969）::

    {"instructions": [
        {"type": 1, "parameters": [controllerIndex, trigger, triggerMode, ...modeParams]},
        {"type": 2, "parameters": [controllerIndex, r, g, b]},
        {"type": 6, "parameters": [controllerIndex, playerLedNewRevision]},
        {"type": 7, "parameters": [controllerIndex]}          # ResetToUserSettings
    ]}

枚举数值来自 DSX 官方 C# 示例。若你的 DSX 版本数值不同，可在 config.toml 的
[dsx.mode_ids] / [dsx.instruction_ids] 中覆盖，无需改代码。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

# ---- 枚举 -----------------------------------------------------------------

DEFAULT_INSTRUCTION_IDS: dict[str, int] = {
    "trigger_update": 1,
    "rgb_update": 2,
    "player_led": 3,
    "trigger_threshold": 4,
    "mic_led": 5,
    "player_led_new_revision": 6,
    "reset_to_user_settings": 7,
}

TRIGGER_LEFT = 1
TRIGGER_RIGHT = 2

# DSX TriggerMode：Normal=0 ... Resistance=13, Bow=14, AutomaticGun=17, Machine=18
DEFAULT_MODE_IDS: dict[str, int] = {
    "normal": 0,
    "resistance": 13,
    "bow": 14,
    "vibration": 17,  # AutomaticGun：按过 start 位置后以 strength/frequency 振动
    "machine": 18,
}

# 每种模式的参数：(名字, 最小, 最大)。顺序即发送顺序。
MODE_PARAMS: dict[str, list[tuple[str, int, int]]] = {
    "normal": [],
    "resistance": [("start", 0, 9), ("force", 0, 8)],
    "bow": [("start", 0, 8), ("end", 1, 9), ("force", 0, 8), ("snap_force", 0, 8)],
    "vibration": [("start", 0, 9), ("strength", 0, 8), ("frequency", 0, 40)],
    "machine": [
        ("start", 0, 9), ("end", 0, 9), ("strength_a", 0, 7), ("strength_b", 0, 7),
        ("frequency", 0, 40), ("period", 0, 9),
    ],
}

# “负载”参数：用于舒适度保护（缩放/上限/防疲劳）
LOAD_PARAMS: dict[str, tuple[str, ...]] = {
    "normal": (),
    "resistance": ("force",),
    "bow": ("force", "snap_force"),
    "vibration": ("strength",),
    "machine": ("strength_a", "strength_b"),
}

VIBRATING_MODES = frozenset({"vibration", "machine"})

# PlayerLEDNewRevision：One..Five = 0..4，AllOff = 5
PLAYER_LED_ALL_OFF = 5


def _clamp(v: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(round(v))))


@dataclass(frozen=True)
class TriggerEffect:
    """单个扳机的效果：模式 + 有序参数值（已裁剪到合法范围）。"""

    mode: str = "normal"
    values: tuple[int, ...] = ()

    @staticmethod
    def make(mode: str, **params: float) -> "TriggerEffect":
        if mode not in MODE_PARAMS:
            raise ValueError(f"未知扳机模式: {mode!r}（可选: {sorted(MODE_PARAMS)}）")
        spec = MODE_PARAMS[mode]
        names = {n for n, _, _ in spec}
        extra = set(params) - names
        if extra:
            raise ValueError(f"模式 {mode} 不支持参数 {sorted(extra)}")
        missing = names - set(params)
        if missing:
            raise ValueError(f"模式 {mode} 缺少参数 {sorted(missing)}")
        return TriggerEffect(mode, tuple(_clamp(params[n], lo, hi) for n, lo, hi in spec))

    @staticmethod
    def off() -> "TriggerEffect":
        return TriggerEffect("normal", ())

    def get(self, name: str) -> int:
        for (n, _, _), v in zip(MODE_PARAMS[self.mode], self.values):
            if n == name:
                return v
        raise KeyError(name)

    def as_dict(self) -> dict[str, int]:
        return {n: v for (n, _, _), v in zip(MODE_PARAMS[self.mode], self.values)}

    def with_params(self, **params: float) -> "TriggerEffect":
        d: dict[str, float] = dict(self.as_dict())
        d.update(params)
        return TriggerEffect.make(self.mode, **d)

    @property
    def load(self) -> int:
        """当前效果的“用力程度”0..8（振动强度或阻力）。"""
        names = LOAD_PARAMS[self.mode]
        return max((self.get(n) for n in names), default=0)

    def scale_load(self, fn) -> "TriggerEffect":
        """对负载参数应用函数 fn(value, hi) -> value。"""
        if not LOAD_PARAMS[self.mode]:
            return self
        bounds = {n: hi for n, _, hi in MODE_PARAMS[self.mode]}
        return self.with_params(**{n: fn(self.get(n), bounds[n]) for n in LOAD_PARAMS[self.mode]})

    def describe(self) -> str:
        if self.mode == "normal":
            return "normal"
        return f"{self.mode}(" + ",".join(f"{k}={v}" for k, v in self.as_dict().items()) + ")"


@dataclass(frozen=True)
class OutputFrame:
    """映射引擎的一帧输出。"""

    left: TriggerEffect
    right: TriggerEffect
    rgb: tuple[int, int, int] | None = None
    player_led: int | None = None
    phase: str = ""
    overlays: tuple[str, ...] = ()
    relieved: tuple[str, ...] = field(default=(), compare=False)


# ---- 指令构建 ---------------------------------------------------------------

class PacketBuilder:
    def __init__(self, controller_index: int = 0,
                 mode_ids: dict[str, int] | None = None,
                 instruction_ids: dict[str, int] | None = None):
        self.idx = controller_index
        self.mode_ids = {**DEFAULT_MODE_IDS, **(mode_ids or {})}
        self.itype = {**DEFAULT_INSTRUCTION_IDS, **(instruction_ids or {})}

    def trigger(self, trigger: int, eff: TriggerEffect) -> dict:
        return {"type": self.itype["trigger_update"],
                "parameters": [self.idx, trigger, self.mode_ids[eff.mode], *eff.values]}

    def rgb(self, r: int, g: int, b: int) -> dict:
        return {"type": self.itype["rgb_update"],
                "parameters": [self.idx, _clamp(r, 0, 255), _clamp(g, 0, 255), _clamp(b, 0, 255)]}

    def player_led(self, value: int) -> dict:
        return {"type": self.itype["player_led_new_revision"],
                "parameters": [self.idx, _clamp(value, 0, 5)]}

    def reset(self) -> dict:
        return {"type": self.itype["reset_to_user_settings"], "parameters": [self.idx]}

    def frame(self, f: OutputFrame) -> list[dict]:
        out = [self.trigger(TRIGGER_LEFT, f.left), self.trigger(TRIGGER_RIGHT, f.right)]
        if f.rgb is not None:
            out.append(self.rgb(*f.rgb))
        if f.player_led is not None:
            out.append(self.player_led(f.player_led))
        return out

    def neutral(self) -> list[dict]:
        """安全回正：两扳机 Normal，然后交还 DSX 用户配置。"""
        off = TriggerEffect.off()
        return [self.trigger(TRIGGER_LEFT, off), self.trigger(TRIGGER_RIGHT, off), self.reset()]


def encode(instructions: list[dict]) -> bytes:
    return json.dumps({"instructions": instructions}, separators=(",", ":")).encode("utf-8")
