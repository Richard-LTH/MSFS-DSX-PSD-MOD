"""命令行入口：python -m dsx_flight <命令>

  run          运行联动（--source live 连 MSFS；--source mock 回放模拟场景）
  probe        不开 MSFS，直接给手柄发一组测试手感，确认 DSX 链路
  neutral      立即回正（另开终端的“急停”）
  mock-server  启动 Mock DSX，打印收到的指令
  scenarios    列出 / 导出内置模拟场景
  selftest     离线全自动自测（单元测试 + 回环端到端）
"""
from __future__ import annotations

import argparse
import atexit
import json
import logging
import signal
import sys
import time

from . import __version__


def _setup_logging(verbose: bool) -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")  # Windows 控制台中文
        except Exception:
            pass
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")


def cmd_run(a) -> int:
    from .app import App, RealClock, VirtualClock
    from .config import load_config
    from .dsx_client import DSXClient
    from .hotkeys import HotkeyListener
    from .telemetry import RecordingSource, ReplaySource, SimConnectSource

    cfg = load_config(a.config)
    fast = a.source == "mock" and a.speed <= 0
    clock = VirtualClock() if fast else RealClock()
    client = DSXClient.from_config(cfg, clock=clock.now, port=a.port)
    if a.source == "live":
        source = SimConnectSource(cfg.loop.reconnect_s)
    else:
        from .scenarios import load
        source = ReplaySource(load(a.scenario), clock=clock, realtime=not fast,
                              speed=max(a.speed, 0.01), loop=a.loop)
    if a.record:
        source = RecordingSource(source, a.record)
    events = None
    if cfg.hotkeys.enabled and not fast:
        h = cfg.hotkeys
        events = HotkeyListener({"toggle": h.toggle, "neutral": h.neutral, "quit": h.quit}).start()
        if events.registered:
            logging.info("热键: 暂停/恢复=%s  紧急回正=%s  退出=%s", h.toggle, h.neutral, h.quit)
    from . import sound
    snd = sound.from_config(cfg) if not fast else None  # 极速回放不出声
    app = App(cfg, source, client, clock, events=events, realtime=not fast, sound=snd)
    atexit.register(app.shutdown)
    if hasattr(signal, "SIGBREAK"):  # 关闭控制台窗口 / Ctrl+Break
        signal.signal(signal.SIGBREAK, lambda *_: setattr(app, "quit", True))
    logging.info("DSX → %s:%d  数据源=%s  L2=%s R2=%s", cfg.dsx.host, client.addr[1], a.source,
                 cfg.triggers.left_role, cfg.triggers.right_role)
    try:
        app.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
    return 0


PROBE_STEPS = [
    ("两扳机 Normal（无阻力）", dict(mode="normal"), dict(mode="normal"), (60, 60, 60)),
    ("L2 轻阻力 / R2 重阻力", dict(mode="resistance", start=0, force=2), dict(mode="resistance", start=0, force=7), (0, 80, 255)),
    ("L2 从 1/3 行程开始阻力 / R2 轻阻力", dict(mode="resistance", start=3, force=6), dict(mode="resistance", start=0, force=1), (0, 255, 60)),
    ("两扳机振动（按下去感受）", dict(mode="vibration", start=0, strength=6, frequency=10), dict(mode="vibration", start=0, strength=8, frequency=10), (255, 0, 0)),
    ("R2 滑行颗粒感", dict(mode="normal"), dict(mode="vibration", start=2, strength=2, frequency=15), (255, 150, 0)),
]


def cmd_probe(a) -> int:
    from .config import load_config
    from .dsx_client import DSXClient
    from .protocol import OutputFrame, TriggerEffect

    cfg = load_config(a.config)
    c = DSXClient.from_config(cfg, port=a.port)
    print(f"向 DSX {c.addr[0]}:{c.addr[1]} 发送测试序列，每步 {a.step_s}s，请握住手柄按压 L2/R2…")
    try:
        for i, (desc, l, r, rgb) in enumerate(PROBE_STEPS, 1):
            f = OutputFrame(TriggerEffect.make(**l), TriggerEffect.make(**r), rgb)
            c.send_instructions(c.builder.frame(f))
            resp = c.wait_response(0.5)
            print(f"  [{i}/{len(PROBE_STEPS)}] {desc}   灯条={rgb}   DSX回包={'有' if resp else '无'}")
            if i == 1 and resp:
                print("      ", json.dumps(resp, ensure_ascii=False)[:300])
            time.sleep(a.step_s)
    except KeyboardInterrupt:
        pass
    finally:
        c.neutral()
        print("已回正。")
        if c.unreachable:
            print("⚠ 端口无人监听：请确认 DSX 已运行并在设置里启用 UDP，端口与 config 一致。")
    return 0


def cmd_neutral(a) -> int:
    from .config import load_config
    from .dsx_client import DSXClient

    c = DSXClient.from_config(load_config(a.config), port=a.port)
    c.neutral()
    print(f"已向 {c.addr[0]}:{c.addr[1]} 发送回正指令。")
    return 0


def cmd_mock_server(a) -> int:
    from .mock_dsx import MockDSXServer

    def echo(obj, errs):
        print(("❌ " + "; ".join(errs)) if errs else "✓", json.dumps(obj, separators=(",", ":")), flush=True)

    with MockDSXServer(port=a.port, echo=echo) as s:
        print(f"Mock DSX 监听 127.0.0.1:{s.port}，Ctrl+C 退出", flush=True)
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    return 0


def cmd_scenarios(a) -> int:
    from .scenarios import SCENARIOS, build, dump

    if a.dump:
        dump(a.dump, a.out or f"{a.dump}.json")
        print("已导出", a.out or f"{a.dump}.json")
        return 0
    for name, fn in SCENARIOS.items():
        s = build(fn())
        print(f"  {name:<16} {s[-1].t:6.1f}s  {(fn.__doc__ or '').strip().splitlines()[0] if fn.__doc__ else ''}")
    return 0


def cmd_tray(a) -> int:
    from .tray import main as tray_main
    return tray_main(a.rest)


def cmd_selftest(a) -> int:
    from .selftest import main
    return main(verbose=a.verbose)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="dsx_flight", description="MSFS → DualSense 自适应扳机/灯效联动 (DSX UDP)")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="运行联动")
    r.add_argument("--source", choices=["live", "mock"], default="live")
    r.add_argument("--scenario", default="full_flight", help="mock 场景名或 .json/.jsonl 路径")
    r.add_argument("--speed", type=float, default=1.0, help="mock 回放倍速；0 = 不等待尽快跑完")
    r.add_argument("--loop", action="store_true", help="mock 循环播放")
    r.add_argument("--record", help="把遥测录制到 JSONL（可之后离线回放）")
    r.add_argument("--config", default=_default_cfg())
    r.add_argument("--port", type=int, help="覆盖 DSX 端口（例如指向 mock-server）")
    r.set_defaults(fn=cmd_run)

    pr = sub.add_parser("probe", help="不开 MSFS 测试手柄手感")
    pr.add_argument("--step-s", type=float, default=4.0)
    pr.add_argument("--config", default=_default_cfg())
    pr.add_argument("--port", type=int)
    pr.set_defaults(fn=cmd_probe)

    n = sub.add_parser("neutral", help="立即回正")
    n.add_argument("--config", default=_default_cfg())
    n.add_argument("--port", type=int)
    n.set_defaults(fn=cmd_neutral)

    m = sub.add_parser("mock-server", help="启动 Mock DSX")
    m.add_argument("--port", type=int, default=6970)
    m.set_defaults(fn=cmd_mock_server)

    sc = sub.add_parser("scenarios", help="列出/导出模拟场景")
    sc.add_argument("--dump", help="导出某个场景为 JSON")
    sc.add_argument("--out")
    sc.set_defaults(fn=cmd_scenarios)

    t = sub.add_parser("tray", help="托盘版（与 exe 相同）")
    t.add_argument("rest", nargs=argparse.REMAINDER)
    t.set_defaults(fn=cmd_tray)

    st = sub.add_parser("selftest", help="离线自测")
    st.set_defaults(fn=cmd_selftest)

    a = p.parse_args(argv)
    _setup_logging(a.verbose)
    from .config import ConfigError
    try:
        return a.fn(a)
    except ConfigError as e:
        logging.error("配置错误: %s", e)
        return 2
    except RuntimeError as e:
        logging.error("%s", e)
        return 1


def _default_cfg():
    from pathlib import Path
    p = Path("config.toml")
    return str(p) if p.exists() else None


if __name__ == "__main__":
    sys.exit(main())
