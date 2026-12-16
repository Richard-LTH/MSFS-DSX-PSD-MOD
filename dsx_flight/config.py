"""配置加载：内置默认值 + 用户 config.toml 深度合并 + 严格校验（拼错的键直接报错）。"""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).with_name("default_config.toml")


class ConfigError(ValueError):
    pass


class Section(dict):
    """dict + 属性访问：cfg.thresholds.vne_kt"""

    def __getattr__(self, k: str) -> Any:
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e


def _wrap(d: Any) -> Any:
    if isinstance(d, dict):
        return Section({k: _wrap(v) for k, v in d.items()})
    return d


def _type_ok(default: Any, value: Any) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, type(default))


def _merge(base: dict, over: dict, path: str) -> None:
    for k, v in over.items():
        p = f"{path}.{k}" if path else k
        # effects.<name>.<role> 整体替换（换模式时不能残留旧参数）；允许新增角色
        if path.startswith("effects.") and path.count(".") == 1:
            if k not in ("brake", "throttle"):
                raise ConfigError(f"{p}: 角色只能是 brake / throttle")
            if not isinstance(v, dict):
                raise ConfigError(f"{p}: 应为内联表 {{ mode = ... }}")
            base[k] = copy.deepcopy(v)
            continue
        if k not in base:
            raise ConfigError(f"未知配置项: {p}")
        if isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise ConfigError(f"{p}: 应为表")
            _merge(base[k], v, p)
        else:
            if not _type_ok(base[k], v):
                raise ConfigError(f"{p}: 类型应为 {type(base[k]).__name__}，实际是 {v!r}")
            base[k] = float(v) if isinstance(base[k], float) else v


def _validate(cfg: dict) -> None:
    t = cfg["triggers"]
    for side in ("left_role", "right_role"):
        if t[side] not in ("brake", "throttle", "none"):
            raise ConfigError(f"triggers.{side} 只能是 brake / throttle / none")
    if not 0.0 <= t["intensity"] <= 1.0:
        raise ConfigError("triggers.intensity 应在 0.0~1.0")
    if not 0 <= t["max_force"] <= 8:
        raise ConfigError("triggers.max_force 应在 0~8")
    if cfg["loop"]["poll_hz"] <= 0:
        raise ConfigError("loop.poll_hz 必须 > 0")
    for name, rgb in cfg["colors"].items():
        if len(rgb) != 3 or not all(isinstance(c, int) and 0 <= c <= 255 for c in rgb):
            raise ConfigError(f"colors.{name} 应为 [r,g,b]，0~255")
    if not 0.0 <= cfg["lighting"]["brightness"] <= 1.0:
        raise ConfigError("lighting.brightness 应在 0.0~1.0")
    snd = cfg["sound"]
    if not 0.0 <= snd["volume"] <= 1.0:
        raise ConfigError("sound.volume 应在 0.0~1.0")
    for name, cue in snd["cues"].items():
        if not 0.0 <= cue["volume"] <= 1.0:
            raise ConfigError(f"sound.cues.{name}.volume 应在 0.0~1.0")


def load_config(user_path: str | Path | None = None, overrides: dict | None = None) -> Section:
    with open(DEFAULT_PATH, "rb") as f:
        cfg = tomllib.load(f)
    if user_path:
        p = Path(user_path)
        if not p.exists():
            raise ConfigError(f"配置文件不存在: {p}")
        with open(p, "rb") as f:
            try:
                _merge(cfg, tomllib.load(f), "")
            except tomllib.TOMLDecodeError as e:
                raise ConfigError(f"{p}: TOML 语法错误: {e}") from e
    if overrides:
        _merge(cfg, overrides, "")
    _validate(cfg)
    wrapped = _wrap(cfg)
    # 提前校验扳机效果配置，坏配置启动即报错
    from .engine import validate_effects
    validate_effects(wrapped)
    return wrapped
