import socket
import unittest

from dsx_flight.dsx_client import DSXClient
from dsx_flight.mock_dsx import MockDSXServer
from dsx_flight.protocol import OutputFrame, TriggerEffect


def frame(force=1, rgb=(1, 2, 3)):
    return OutputFrame(TriggerEffect.make("resistance", start=0, force=force), TriggerEffect.off(), rgb)


class ClientTest(unittest.TestCase):
    def test_dedup_and_keepalive(self):
        t = [0.0]
        with MockDSXServer() as srv:
            c = DSXClient(port=srv.port, keepalive_s=1.0, clock=lambda: t[0])
            self.assertTrue(c.apply(frame()))
            t[0] = 0.5
            self.assertFalse(c.apply(frame()))       # 相同且未到保活
            self.assertTrue(c.apply(frame(force=2)))  # 变化立即发
            t[0] = 1.6
            self.assertTrue(c.apply(frame(force=2)))  # 保活重发
            self.assertTrue(srv.wait_for(3))
            c.neutral()
            self.assertTrue(c.apply(frame(force=2)))  # 回正后必定重发
            self.assertTrue(srv.wait_for(5))
            pk, errs = srv.snapshot()
            self.assertEqual(errs, [])
            self.assertEqual(len(pk), 5)
            self.assertEqual(c.sent, 5)
            self.assertEqual(c.skipped, 1)
            self.assertEqual(pk[3]["instructions"][-1], {"type": 7, "parameters": [0]})
            c.close()

    def test_response_read(self):
        with MockDSXServer() as srv:
            c = DSXClient(port=srv.port)
            c.send_instructions(c.builder.neutral())
            r = c.wait_response(2.0)
            self.assertIsNotNone(r)
            self.assertTrue(r["isControllerConnected"])
            c.close()

    def test_unreachable_port_does_not_crash(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()  # 端口无人监听
        c = DSXClient(port=port)
        for i in range(3):
            c.apply(frame(force=i))
        c.wait_response(0.3)
        self.assertEqual(c.sent, 3)
        c.close()
