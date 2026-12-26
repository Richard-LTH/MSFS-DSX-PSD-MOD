"""配置加载：内置默认值 + 用户 config.toml 深度合并 + 严格校验（拼错的键直接报错）。"""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

from .i18n import LANGUAGES, tr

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
                raise ConfigError(tr("{p}: 角色只能是 brake / throttle", p=p))
            if not isinstance(v, dict):
                raise ConfigError(tr("{p}: 应为内联表 {{ mode = ... }}", p=p))
            base[k] = copy.deepcopy(v)
            continue
        if k not in base:
            raise ConfigError(tr("未知配置项: {p}", p=p))
        if isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise ConfigError(tr("{p}: 应为表", p=p))
            _merge(base[k], v, p)
        else:
            if not _type_ok(base[k], v):
                raise ConfigError(tr("{p}: 类型应为 {want}，实际是 {got}",
                                     p=p, want=type(base[k]).__name__, got=repr(v)))
            base[k] = float(v) if isinstance(base[k], float) else v


def _validate(cfg: dict) -> None:
    if cfg["ui"]["language"] not in LANGUAGES:
        raise ConfigError(tr("ui.language 只能是 auto / zh / en"))
    t = cfg["triggers"]
    for side in ("left_role", "right_role"):
        if t[side] not in ("brake", "throttle", "none"):
            raise ConfigError(tr("triggers.{side} 只能是 brake / throttle / none", side=side))
    if not 0.0 <= t["intensity"] <= 1.0:
        raise ConfigError(tr("triggers.intensity 应在 0.0~1.0"))
    if not 0 <= t["max_force"] <= 8:
        raise ConfigError(tr("triggers.max_force 应在 0~8"))
    if cfg["loop"]["poll_hz"] <= 0:
        raise ConfigError(tr("loop.poll_hz 必须 > 0"))
    for name, rgb in cfg["colors"].items():
        if len(rgb) != 3 or not all(isinstance(c, int) and 0 <= c <= 255 for c in rgb):
            raise ConfigError(tr("colors.{name} 应为 [r,g,b]，0~255", name=name))
    if not 0.0 <= cfg["lighting"]["brightness"] <= 1.0:
        raise ConfigError(tr("lighting.brightness 应在 0.0~1.0"))
    snd = cfg["sound"]
    if not 0.0 <= snd["volume"] <= 1.0:
        raise ConfigError(tr("sound.volume 应在 0.0~1.0"))
    for name, cue in snd["cues"].items():
        if not 0.0 <= cue["volume"] <= 1.0:
            raise ConfigError(tr("sound.cues.{name}.volume 应在 0.0~1.0", name=name))


def load_config(user_path: str | Path | None = None, overrides: dict | None = None) -> Section:
    with open(DEFAULT_PATH, "rb") as f:
        cfg = tomllib.load(f)
    if user_path:
        p = Path(user_path)
        if not p.exists():
            raise ConfigError(tr("配置文件不存在: {p}", p=p))
        with open(p, "rb") as f:
            try:
                _merge(cfg, tomllib.load(f), "")
            except tomllib.TOMLDecodeError as e:
                raise ConfigError(tr("{p}: TOML 语法错误: {e}", p=p, e=e)) from e
    if overrides:
        _merge(cfg, overrides, "")
    _validate(cfg)
    wrapped = _wrap(cfg)
    # 提前校验扳机效果配置，坏配置启动即报错
    from .engine import validate_effects
    validate_effects(wrapped)
    return wrapped
