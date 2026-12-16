"""离线自测：① 全部单元测试 ② 真实 UDP 回环端到端（模拟遥测 → 引擎 → UDP → Mock DSX 校验）③ 打印阶段时间线。

不需要 MSFS、DSX、手柄。退出码 0 = 全部通过。
"""
from __future__ import annotations

import logging
import sys
import unittest
from dataclasses import dataclass, field
from pathlib import Path

from .app import App, VirtualClock
from .config import load_config
from .dsx_client import DSXClient
from .hotkeys import ScheduledEvents
from .mock_dsx import MockDSXServer
from .scenarios import load
from .telemetry import ReplaySource

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class LoopbackResult:
    timeline: list[tuple[float, str, tuple[str, ...]]] = field(default_factory=list)
    frames: list = field(default_factory=list)  # (t, frame)
    packets: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    sent: int = 0
    skipped: int = 0
    last_response: dict | None = None


def run_loopback(scenario: str = "full_flight", schedule=None, overrides=None) -> LoopbackResult:
    """在虚拟时间里把场景完整跑一遍，所有指令经真实 UDP 发给本地 Mock DSX。"""
    cfg = load_config(None, overrides)
    res = LoopbackResult()
    clock = VirtualClock()
    with MockDSXServer() as srv:
        client = DSXClient.from_config(cfg, clock=clock.now, port=srv.port)
        src = ReplaySource(load(scenario), clock=clock, realtime=False)

        def on_frame(t, _s, f):
            res.frames.append((t, f))
            key = (f.phase, f.overlays)
            if not res.timeline or (res.timeline[-1][1], res.timeline[-1][2]) != key:
                res.timeline.append((t, f.phase, f.overlays))

        app = App(cfg, src, client, clock, events=ScheduledEvents(schedule or []),
                  realtime=False, on_frame=on_frame)
        app.run()
        srv.wait_for(client.sent, timeout=5)
        client.poll_responses()
        res.packets, res.errors = srv.snapshot()
        res.sent, res.skipped, res.last_response = client.sent, client.skipped, client.last_response
        client.close()
    return res


def main(verbose: bool = False) -> int:
    logging.getLogger("dsx_flight").setLevel(logging.DEBUG if verbose else logging.WARNING)
    print("=" * 72)
    print(" ① 单元测试 + 端到端回环测试")
    print("=" * 72)
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=2 if verbose else 1, stream=sys.stdout).run(suite)

    print("\n" + "=" * 72)
    print(" ② full_flight 场景回环时间线（虚拟时间）")
    print("=" * 72)
    r = run_loopback("full_flight")
    for t, phase, ovs in r.timeline:
        print(f"  {t:7.2f}s  {phase:<13} {' + '.join(ovs)}")
    print(f"\n  UDP 包: 发送 {r.sent}，Mock DSX 收到 {len(r.packets)}，去重跳过 {r.skipped}，"
          f"协议校验错误 {len(r.errors)}，DSX 回包 {'正常' if r.last_response else '无'}")
    for e in r.errors[:10]:
        print("   ❌", e)

    ok = result.wasSuccessful() and not r.errors and len(r.packets) == r.sent
    print("\n" + ("✅ 自测全部通过" if ok else "❌ 自测失败"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main("-v" in sys.argv))
