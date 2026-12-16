import sys
import time
import unittest

from dsx_flight.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, HotkeyListener, ScheduledEvents, parse_hotkey


class ParseTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_hotkey("ctrl+alt+f9"), (MOD_CONTROL | MOD_ALT, 0x78))
        self.assertEqual(parse_hotkey("Shift + P"), (MOD_SHIFT, ord("P")))
        self.assertEqual(parse_hotkey("ctrl+numpad5"), (MOD_CONTROL, 0x65))
        self.assertEqual(parse_hotkey("pause"), (0, 0x13))
        for bad in ["", "ctrl+", "ctrl+alt", "hyper+x", "ctrl+f99", "ctrl+foo"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_hotkey(bad)

    def test_scheduled(self):
        ev = ScheduledEvents([(2.0, "quit"), (1.0, "toggle")])
        self.assertEqual(ev.poll(0.5), [])
        self.assertEqual(ev.poll(1.5), ["toggle"])
        self.assertEqual(ev.poll(9), ["quit"])


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class WindowsListenerTest(unittest.TestCase):
    def test_message_loop_roundtrip(self):
        # 用冷门组合避免与系统热键冲突
        h = HotkeyListener({"toggle": "ctrl+alt+shift+f21", "quit": "ctrl+alt+shift+f22"}).start()
        try:
            self.assertEqual(sorted(h.registered), ["quit", "toggle"])
            h.inject("quit")
            h.inject("toggle")
            got = []
            end = time.monotonic() + 2
            while len(got) < 2 and time.monotonic() < end:
                got += h.poll()
                time.sleep(0.01)
            self.assertEqual(got, ["quit", "toggle"])
        finally:
            h.stop()
        self.assertFalse(h._thread.is_alive())
