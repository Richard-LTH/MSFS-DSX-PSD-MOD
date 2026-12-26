"""界面语言（中文 / English）。

源码里直接写中文模板，英文放在下面的 EN 表里：
    tr("配置错误：{e}", e=err)          → 按当前语言取模板再 format
    log.info("DSX 已响应 %s:%d", ...)   → LogTranslator 在写日志时按同一张表翻译模板
EN 里漏掉的条目会原样显示中文；tests/test_i18n.py 会检查有没有遗漏、占位符是否一致。
"""
from __future__ import annotations

import logging
import sys
import tomllib
from pathlib import Path

LANGUAGES = ("auto", "zh", "en")
_current = "zh"

EN = {
    # ---- 托盘状态
    "启动中…": "Starting…",
    "已暂停（扳机已回正）": "Paused (triggers released)",
    "DSX 未响应：确认 DSX 已运行并开启 UDP（端口 {port}）":
        "DSX not responding: check that DSX is running with UDP on (port {port})",
    "等待 MSFS 启动…": "Waiting for MSFS…",
    "遥测中断，已回正": "Flight data lost, triggers released",
    "等待飞行数据…": "Waiting for flight data…",
    "联动中：": "Active: ",
    "、": ", ",
    "；": "; ",
    "停机": "parked", "滑行": "taxi", "起飞滑跑": "takeoff roll", "爬升": "climb",
    "巡航": "cruise", "下降": "descent", "进近": "approach", "着陆滑跑": "landing roll",
    "失速": "stall", "超速": "overspeed", "过载": "high G", "接地": "touchdown",
    "防抱死": "ABS", "失速预警": "near stall", "起落架收放": "gear moving",
    "出错已停止：{e}（见日志）": "Stopped by an error: {e} (see log)",
    "联动未运行（请检查配置后“重新加载配置”）": "Not running (fix the config, then choose Reload config)",
    # ---- 托盘菜单
    "恢复联动": "Resume",
    "暂停联动": "Pause",
    "紧急回正": "Release triggers now",
    "手柄扬声器音效": "Controller speaker sounds",
    "测试手柄扬声器": "Test controller speaker",
    "语言 (Language)": "Language",
    "自动（跟随系统）": "Auto (system language)",
    "打开配置文件": "Open config file",
    "重新加载配置": "Reload config",
    "打开日志": "Open log",
    "退出（v{v}）": "Quit (v{v})",
    # ---- 托盘通知 / 消息框
    "配置已重新加载": "Config reloaded",
    "配置错误，联动已停止：{e}": "Config error, effects stopped: {e}",
    "无法写入配置文件：{e}": "Cannot write the config file: {e}",
    "界面语言已切换为中文": "Language set to English",
    "手柄扬声器音效已关闭": "Controller speaker sounds are off",
    "手柄扬声器音效已开启（刚才那声“咔-咚”就是从手柄发出的）":
        "Controller speaker sounds are on (the clunk you just heard came from the controller)",
    "已开启，但手柄扬声器不可用：{err}": "Turned on, but the controller speaker is not available: {err}",
    "未知原因，见日志": "unknown reason, see log",
    "手柄音效未启用（config.toml 的 [sound] enabled）": "sounds are off ([sound] enabled in config.toml)",
    "手柄扬声器不可用：{err}": "Controller speaker not available: {err}",
    "已在手柄扬声器播放测试音：{names}": "Test sound played on: {names}",
    "MSFS-DSX 已经在运行了，请看右下角托盘图标。": "MSFS-DSX is already running. Look for its icon in the system tray.",
    "配置文件有错误，请修改后重新启动：\n\n{e}": "The config file has an error. Fix it and start again:\n\n{e}",
    "启动失败：{e}\n\n日志：{path}": "Failed to start: {e}\n\nLog: {path}",
    # ---- 配置校验
    "{p}: 角色只能是 brake / throttle": "{p}: role must be brake / throttle",
    "{p}: 应为内联表 {{ mode = ... }}": "{p}: must be an inline table {{ mode = ... }}",
    "未知配置项: {p}": "unknown setting: {p}",
    "{p}: 应为表": "{p}: must be a table",
    "{p}: 类型应为 {want}，实际是 {got}": "{p}: must be of type {want}, got {got}",
    "triggers.{side} 只能是 brake / throttle / none": "triggers.{side} must be brake / throttle / none",
    "ui.language 只能是 auto / zh / en": "ui.language must be auto / zh / en",
    "triggers.intensity 应在 0.0~1.0": "triggers.intensity must be 0.0 to 1.0",
    "triggers.max_force 应在 0~8": "triggers.max_force must be 0 to 8",
    "loop.poll_hz 必须 > 0": "loop.poll_hz must be > 0",
    "colors.{name} 应为 [r,g,b]，0~255": "colors.{name} must be [r,g,b], 0 to 255",
    "lighting.brightness 应在 0.0~1.0": "lighting.brightness must be 0.0 to 1.0",
    "sound.volume 应在 0.0~1.0": "sound.volume must be 0.0 to 1.0",
    "sound.cues.{name}.volume 应在 0.0~1.0": "sound.cues.{name}.volume must be 0.0 to 1.0",
    "配置文件不存在: {p}": "config file not found: {p}",
    "{p}: TOML 语法错误: {e}": "{p}: TOML syntax error: {e}",
    "effects.{name} 必须同时配置 brake 与 throttle": "effects.{name} needs both brake and throttle",
    "effects.{name}: 未知阶段/告警（可选 {names}）": "effects.{name}: unknown phase/alert (choose from {names})",
    "{where}.mode 无效: {mode}": "{where}.mode is not valid: {mode}",
    "{where}: 模式 {mode} 不支持 {names}": "{where}: mode {mode} does not accept {names}",
    "{where}: 缺少参数 {pname}": "{where}: missing parameter {pname}",
    "{where}.{pname}: 区间应为 [低, 高]": "{where}.{pname}: a range must be [low, high]",
    "{where}.{pname}={x} 超出范围 {lo}~{hi}": "{where}.{pname}={x} is outside {lo} to {hi}",
    "{where}.scale_by 应为 {names} 之一": "{where}.scale_by must be one of {names}",
    "{where}.scale_range 应为 [低, 高]": "{where}.scale_range must be [low, high]",
    "空热键": "empty hotkey",
    "未知修饰键: {p}": "unknown modifier key: {p}",
    "热键必须以普通键结尾": "a hotkey must end with a normal key",
    "未知按键: {key}": "unknown key: {key}",
    # ---- 手柄扬声器
    "没有找到名称含“{match}”的音频设备（手柄需用 USB 线连接）":
        "no audio device with \"{match}\" in its name (connect the controller by USB)",
    "匹配的音频设备都无法打开": "none of the matching audio devices could be opened",
    "初始化失败，详见日志": "could not start, see log",
    "不支持的 wav 位深: {bits}": "unsupported wav bit depth: {bits}",
    "缺少 SimConnect 库：pip install -r requirements.txt":
        "SimConnect library missing: pip install -r requirements.txt",
    "回放数据为空": "the replay has no data",
    # ---- 日志模板（% 格式）
    "联动线程异常": "Effect thread failed",
    "联动已启动 v%s  配置=%s  DSX=%s:%d": "Started v%s  config=%s  DSX=%s:%d",
    "配置错误: %s": "Config error: %s",
    "手柄扬声器音效：开启": "Controller speaker sounds: on",
    "手柄扬声器音效：关闭": "Controller speaker sounds: off",
    "界面语言：%s": "Language: %s",
    "启动失败": "Failed to start",
    "⏸  已暂停联动（扳机已回正）": "⏸  Paused (triggers released)",
    "▶  恢复联动": "▶  Resumed",
    "⏹  紧急回正并暂停（再按暂停/恢复热键继续）": "⏹  Triggers released and paused (use the pause/resume hotkey to continue)",
    "退出": "Quit",
    "  (防疲劳降级: {names})": "  (eased off to rest your fingers: {names})",
    "未知动作: %s": "Unknown action: %s",
    "遥测中断 > %.1fs，扳机已安全回正": "No flight data for > %.1fs, triggers released",
    "遥测恢复": "Flight data is back",
    "手柄音效出错，已停用：%s": "Controller sound failed and was turned off: %s",
    "已安全回正（DSX 恢复用户配置）。发送 %d 包，去重跳过 %d 次":
        "Triggers released (DSX is back on your own profile). Sent %d packets, skipped %d duplicates",
    "UDP 发送失败: %s": "UDP send failed: %s",
    "DSX 未在 %s:%d 监听（检查 DSX 是否运行、UDP 端口是否一致）":
        "DSX is not listening on %s:%d (check that DSX is running and the UDP port matches)",
    "DSX 已响应 %s:%d": "DSX replied from %s:%d",
    "非 Windows 平台，全局热键不可用（可用 Ctrl+C 退出）": "Not Windows: global hotkeys are off (use Ctrl+C to quit)",
    "热键注册失败（可能被占用）: %s": "Could not register hotkey (maybe in use): %s",
    "音效 %s 使用自定义文件 %s": "Sound %s uses custom file %s",
    "音效 %s 读取 %s 失败（%s），改用内置音": "Sound %s: cannot read %s (%s), using the built-in one",
    "手柄扬声器：%s": "Controller speaker: %s",
    "手柄扬声器：打开 %s 失败：%s": "Controller speaker: cannot open %s: %s",
    "手柄扬声器已就绪：%s": "Controller speaker ready: %s",
    "手柄扬声器不可用（缺少依赖 %s），已跳过": "Controller speaker not available (missing %s), skipped",
    "手柄扬声器初始化失败：%s": "Controller speaker could not start: %s",
    "SimConnect 已连接": "SimConnect connected",
    "无法连接 MSFS（%s），%.0fs 后重试…": "Cannot connect to MSFS (%s), retrying in %.0fs…",
    "MSFS 已退出，等待重连": "MSFS closed, waiting to reconnect",
    "SimConnect 读取失败（%s），断开重连": "SimConnect read failed (%s), reconnecting",
    "自绘菜单不可用，使用系统菜单：%s": "Custom menu not available, using the system menu: %s",
    "菜单测量失败": "Menu measuring failed",
    "菜单绘制失败": "Menu drawing failed",
}


def system_language() -> str:
    """Windows 显示语言是中文（含繁体）→ zh，其余 → en。"""
    if sys.platform == "win32":
        import ctypes
        return "zh" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04 else "en"
    import locale
    return "zh" if (locale.getlocale()[0] or "").lower().startswith(("zh", "chinese")) else "en"


def set_language(setting: str) -> str:
    """setting 为 auto / zh / en，返回实际使用的语言。"""
    global _current
    _current = setting if setting in ("zh", "en") else system_language()
    return _current


def language() -> str:
    return _current


def read_setting(path: Path) -> str:
    """只读出 [ui] language，不校验其余内容：配置有错时，错误提示也要用对语言。"""
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8")).get("ui", {}).get("language")
    except (OSError, ValueError, AttributeError):
        return "auto"
    return value if value in LANGUAGES else "auto"


def tr(zh: str, **kw) -> str:
    s = EN.get(zh, zh) if _current == "en" else zh
    return s.format(**kw) if kw else s


class LogTranslator(logging.Filter):
    """挂在日志 handler 上，按当前语言翻译日志模板。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if _current == "en" and isinstance(record.msg, str):
            record.msg = EN.get(record.msg, record.msg)
        return True
