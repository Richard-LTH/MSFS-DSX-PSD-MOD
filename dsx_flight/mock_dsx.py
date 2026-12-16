"""本地 Mock DSX UDP 服务器：接收、独立校验（不复用 protocol.py 的定义）、记录数据包，并模拟 DSX v3 回包。

用于回环自测，也可单独运行观察发出的指令：python -m dsx_flight mock-server --port 6970
"""
from __future__ import annotations

import json
import socket
import threading
import time
from datetime import datetime

# 独立的协议规格（与 DSX 官方 C# 示例对照手写），用于交叉校验发送端
_TRIGGER_MODES = {  # mode_id: [(lo, hi), ...]
    0: [],
    13: [(0, 9), (0, 8)],
    14: [(0, 8), (1, 9), (0, 8), (0, 8)],
    17: [(0, 9), (0, 8), (0, 40)],
    18: [(0, 9), (0, 9), (0, 7), (0, 7), (0, 40), (0, 9)],
}


def validate_packet(obj) -> list[str]:
    errs: list[str] = []
    if not isinstance(obj, dict) or set(obj) != {"instructions"}:
        return ["顶层必须是只含 instructions 的对象"]
    ins = obj["instructions"]
    if not isinstance(ins, list) or not ins:
        return ["instructions 必须是非空数组"]
    for i, it in enumerate(ins):
        w = f"instructions[{i}]"
        if not isinstance(it, dict) or set(it) != {"type", "parameters"}:
            errs.append(f"{w}: 只能含 type/parameters")
            continue
        t, p = it["type"], it["parameters"]
        if not isinstance(p, list) or not p or not all(isinstance(x, int) and not isinstance(x, bool) for x in p):
            errs.append(f"{w}: parameters 必须是整数数组")
            continue
        if p[0] < 0:
            errs.append(f"{w}: controllerIndex 非法")
        if t == 1:
            if len(p) < 3 or p[1] not in (1, 2):
                errs.append(f"{w}: TriggerUpdate 需要 [idx, trigger(1|2), mode, ...]")
                continue
            spec = _TRIGGER_MODES.get(p[2])
            if spec is None:
                errs.append(f"{w}: 未知/未支持的 TriggerMode {p[2]}")
                continue
            args = p[3:]
            if len(args) != len(spec):
                errs.append(f"{w}: mode {p[2]} 需要 {len(spec)} 个参数，实际 {len(args)}")
                continue
            for j, (v, (lo, hi)) in enumerate(zip(args, spec)):
                if not lo <= v <= hi:
                    errs.append(f"{w}: 参数{j}={v} 超出 {lo}~{hi}")
        elif t == 2:
            if len(p) != 4 or not all(0 <= x <= 255 for x in p[1:]):
                errs.append(f"{w}: RGBUpdate 需要 [idx, r, g, b] 且 0~255")
        elif t == 6:
            if len(p) != 2 or not 0 <= p[1] <= 5:
                errs.append(f"{w}: PlayerLEDNewRevision 需要 [idx, 0~5]")
        elif t == 7:
            if len(p) != 1:
                errs.append(f"{w}: ResetToUserSettings 只需要 [idx]")
        else:
            errs.append(f"{w}: 未预期的指令类型 {t}")
    return errs


class MockDSXServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, respond: bool = True, echo=None):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.respond = respond
        self.echo = echo
        self.packets: list[dict] = []
        self.errors: list[str] = []
        self.heartbeats = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="mock-dsx", daemon=True)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(2)
        self.sock.close()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                continue
            try:
                obj = json.loads(data.decode("utf-8"))
                errs = validate_packet(obj)
            except ValueError as e:
                obj, errs = None, [f"非法 JSON: {e}"]
            if obj == {"instructions": []}:
                # 空指令心跳：真实 DSX 也会回包，这里单独计数、不计入有效数据包
                with self._lock:
                    self.heartbeats += 1
            else:
                with self._lock:
                    n = len(self.packets)
                    if obj is not None:
                        self.packets.append(obj)
                    self.errors.extend(f"packet#{n}: {e}" for e in errs)
                if self.echo:
                    self.echo(obj, errs)
            if self.respond:
                resp = {"Status": "DSX Received UDP Instructions",
                        "TimeReceived": datetime.now().isoformat(timespec="milliseconds"),
                        "isControllerConnected": True, "BatteryLevel": 100,
                        "Devices": [{"Index": 0, "MacAddress": "MOCK", "DeviceType": 0,
                                     "ConnectionType": 0, "BatteryLevel": 100, "IsSupportAT": True,
                                     "IsSupportLightBar": True, "IsSupportPlayerLED": True,
                                     "IsSupportMicLED": True}]}
                try:
                    self.sock.sendto(json.dumps(resp).encode(), addr)
                except OSError:
                    pass

    def wait_for(self, count: int, timeout: float = 5.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                if len(self.packets) >= count:
                    return True
            time.sleep(0.01)
        return False

    def snapshot(self) -> tuple[list[dict], list[str]]:
        with self._lock:
            return list(self.packets), list(self.errors)
