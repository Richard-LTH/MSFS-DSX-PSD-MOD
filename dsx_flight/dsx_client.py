"""DSX UDP 发送客户端：去重 + 保活重发 + 回包读取 + Windows UDP 连接重置怪癖处理。"""
from __future__ import annotations

import json
import logging
import socket
import time
from typing import Callable

from .protocol import OutputFrame, PacketBuilder, encode

log = logging.getLogger("dsx_flight.dsx")


class DSXClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 6969, builder: PacketBuilder | None = None,
                 keepalive_s: float = 1.0, read_responses: bool = True,
                 clock: Callable[[], float] = time.monotonic):
        self.addr = (host, port)
        self.builder = builder or PacketBuilder()
        self.keepalive_s = keepalive_s
        self.read_responses = read_responses
        self.clock = clock
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        if hasattr(socket, "SIO_UDP_CONNRESET"):
            # Windows：目标端口无人监听时 ICMP 会让后续 recvfrom 抛 WSAECONNRESET，关掉它
            try:
                self.sock.ioctl(socket.SIO_UDP_CONNRESET, False)  # type: ignore[attr-defined]
            except OSError:
                pass
        self._last_payload: bytes | None = None
        self._last_sent = -1e9
        self.sent = 0
        self.skipped = 0
        self.last_response: dict | None = None
        self.unreachable = False
        self.last_response_at: float | None = None

    @classmethod
    def from_config(cls, cfg, clock=time.monotonic, port: int | None = None) -> "DSXClient":
        d = cfg.dsx
        b = PacketBuilder(d.controller_index, dict(d.mode_ids), dict(d.instruction_ids))
        return cls(d.host, port if port is not None else d.port, b, d.keepalive_s,
                   d.read_responses, clock)

    # -- 发送 --
    def send_instructions(self, instructions: list[dict]) -> None:
        payload = encode(instructions)
        try:
            self.sock.sendto(payload, self.addr)
        except OSError as e:
            log.warning("UDP 发送失败: %s", e)
            return
        self._last_payload = payload
        self._last_sent = self.clock()
        self.sent += 1
        self.poll_responses()

    def apply(self, frame: OutputFrame) -> bool:
        """发送一帧；与上一帧相同且未到保活周期则跳过。返回是否真的发送了。"""
        payload = encode(self.builder.frame(frame))
        if payload == self._last_payload and self.clock() - self._last_sent < self.keepalive_s:
            self.skipped += 1
            return False
        self.send_instructions(self.builder.frame(frame))
        return True

    def neutral(self) -> None:
        """安全回正：两扳机 Normal + 交还 DSX 用户配置。"""
        self.send_instructions(self.builder.neutral())
        self._last_payload = None  # 恢复后下一帧必定重发

    def invalidate(self) -> None:
        self._last_payload = None

    # -- 回包 --
    def poll_responses(self) -> None:
        if not self.read_responses:
            return
        while True:
            try:
                data, _ = self.sock.recvfrom(65535)
            except (BlockingIOError, InterruptedError):
                return
            except ConnectionResetError:
                if not self.unreachable:
                    log.warning("DSX 未在 %s:%d 监听（检查 DSX 是否运行、UDP 端口是否一致）", *self.addr)
                self.unreachable = True
                return
            except OSError:
                return
            self.unreachable = False
            self.last_response_at = time.monotonic()
            try:
                self.last_response = json.loads(data.decode("utf-8", "replace"))
            except ValueError:
                self.last_response = {"raw": data[:200].decode("utf-8", "replace")}

    def wait_response(self, timeout: float = 1.0) -> dict | None:
        end = time.monotonic() + timeout
        self.last_response = None
        while time.monotonic() < end:
            self.poll_responses()
            if self.last_response is not None:
                return self.last_response
            time.sleep(0.02)
        return None

    def close(self) -> None:
        self.sock.close()
