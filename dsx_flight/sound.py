"""手柄扬声器音效：只把少数提示音送到 DualSense 自带扬声器，游戏主音仍走电脑默认设备。

结构：
  CueTracker  纯逻辑：根据 FlightState + OutputFrame 判断哪些循环音该响、触发哪些一次性音效
  Mixer       纯 numpy 混音器：循环音带淡入淡出，一次性音效叠加，可离线测试
  SoundOutput sounddevice 输出流，写到名称包含 "DualSense" 的音频设备（需 USB 连接）
  NullOutput  无设备/未启用时的空实现

内置音效全部为程序合成，不含任何采样素材；也可在配置里给每个音效指定自己的 wav。
"""
from __future__ import annotations

import logging
import threading
import wave
from pathlib import Path

log = logging.getLogger("dsx_flight.sound")

SR = 48000

LOOP_CUES = ("stall", "overspeed", "pre_stall", "gear_motor")
ONESHOT_CUES = ("touchdown", "gear_locked", "flaps", "parking_brake")
ALL_CUES = LOOP_CUES + ONESHOT_CUES


# --------------------------------------------------------------------------- 合成
def _np():
    import numpy as np
    return np


def _env(n: int, attack: float, release: float):
    np = _np()
    e = np.ones(n, dtype=np.float32)
    a, r = int(attack * SR), int(release * SR)
    if a:
        e[:a] = np.linspace(0, 1, a, dtype=np.float32)
    if r:
        e[-r:] *= np.linspace(1, 0, r, dtype=np.float32)
    return e


def _synth_raw(name: str):
    """生成内置音效（float32 单声道，-1..1）。循环音长度为整数周期，可无缝循环。"""
    np = _np()
    rng = np.random.default_rng(7)
    if name == "stall":
        # 失速喇叭：两个错开的中频方波（柔化），0.5 s 可无缝循环
        t = np.arange(int(SR * 0.5)) / SR
        w = np.tanh(3 * np.sin(2 * np.pi * 1000 * t)) + 0.6 * np.tanh(3 * np.sin(2 * np.pi * 1500 * t))
        return (0.45 * w).astype(np.float32)
    if name == "overspeed":
        # 超速“哒哒”警告器：每秒 8 次短促金属敲击
        n = SR // 8
        t = np.arange(n) / SR
        click = np.sin(2 * np.pi * 2200 * t) * np.exp(-t * 90) + 0.5 * rng.standard_normal(n) * np.exp(-t * 300)
        return (0.8 * click).astype(np.float32)
    if name == "pre_stall":
        # 轻柔提示：每 0.5 s 一声短 beep
        n = SR // 2
        t = np.arange(n) / SR
        beep = np.sin(2 * np.pi * 1300 * t) * (t < 0.08) * _env(n, 0.005, 0)
        beep[: int(0.08 * SR)] *= np.linspace(1, 0.2, int(0.08 * SR))
        return (0.5 * beep).astype(np.float32)
    if name == "gear_motor":
        # 液压/电机嗡声：低频 + 谐波 + 少量噪声，1 s 可循环
        t = np.arange(SR) / SR
        w = (np.sin(2 * np.pi * 180 * t) + 0.5 * np.sin(2 * np.pi * 360 * t)
             + 0.25 * np.sin(2 * np.pi * 540 * t)) * (1 + 0.15 * np.sin(2 * np.pi * 6 * t))
        noise = np.convolve(rng.standard_normal(SR), np.ones(24) / 24, mode="same")
        return (0.25 * w + 0.15 * noise).astype(np.float32)
    if name == "touchdown":
        # 接地：低频“咚” + 短促胎噪
        n = int(SR * 0.45)
        t = np.arange(n) / SR
        thump = np.sin(2 * np.pi * (70 + 60 * np.exp(-t * 20)) * t) * np.exp(-t * 9)
        chirp = rng.standard_normal(n) * np.exp(-t * 18) * 0.5
        chirp = np.convolve(chirp, np.ones(6) / 6, mode="same")
        return (0.9 * thump + 0.6 * chirp).astype(np.float32)
    if name == "gear_locked":
        # 起落架锁定：两声金属“咔-咚”
        n = int(SR * 0.35)
        t = np.arange(n) / SR
        k1 = np.sin(2 * np.pi * 900 * t) * np.exp(-t * 60)
        t2 = np.clip(t - 0.09, 0, None)
        k2 = (np.sin(2 * np.pi * 140 * t2) * np.exp(-t2 * 25) + 0.4 * np.sin(2 * np.pi * 600 * t2) * np.exp(-t2 * 50))
        k2[t < 0.09] = 0
        return (0.6 * k1 + 0.9 * k2).astype(np.float32)
    if name == "flaps":
        # 襟翼手柄卡位：短促“咔哒”
        n = int(SR * 0.08)
        t = np.arange(n) / SR
        c = np.sin(2 * np.pi * 1800 * t) * np.exp(-t * 120) + 0.6 * rng.standard_normal(n) * np.exp(-t * 400)
        return (0.7 * c).astype(np.float32)
    if name == "parking_brake":
        # 停留刹车：棘轮“咔咔咔”
        n = int(SR * 0.25)
        out = np.zeros(n, dtype=np.float32)
        for k in range(4):
            s = int(k * 0.05 * SR)
            m = min(n - s, int(0.03 * SR))
            t = np.arange(m) / SR
            out[s:s + m] += (np.sin(2 * np.pi * 2500 * t) * np.exp(-t * 200)).astype(np.float32)
        return 0.6 * out
    raise KeyError(name)


def synth(name: str, peak: float = 0.8):
    """内置音效，峰值统一归一化到 peak，避免叠加时削波。"""
    np = _np()
    b = _synth_raw(name)
    m = float(np.abs(b).max())
    return (b * (peak / m)).astype(np.float32) if m > 0 else b


def load_wav(path: str | Path):
    """读取 wav（8/16/24/32 位 PCM，任意声道）→ 48 kHz float32 单声道。"""
    np = _np()
    with wave.open(str(path), "rb") as w:
        ch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if width == 1:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    elif width == 2:
        a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif width == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        v = np.where(v >= 1 << 23, v - (1 << 24), v)
        a = v.astype(np.float32) / (1 << 23)
    elif width == 4:
        a = np.frombuffer(raw, "<i4").astype(np.float32) / (1 << 31)
    else:
        raise ValueError(f"不支持的 wav 位深: {width * 8}")
    a = a.reshape(-1, ch).mean(axis=1)
    if rate != SR and len(a) > 1:
        x = np.linspace(0, len(a) - 1, int(len(a) * SR / rate))
        a = np.interp(x, np.arange(len(a)), a).astype(np.float32)
    return a.astype(np.float32)


# --------------------------------------------------------------------------- 触发逻辑
class CueTracker:
    """把飞行状态变化翻译成音效：返回 (应持续的循环音集合, 本帧触发的一次性音效[(名, 增益)])。"""

    def __init__(self, flap_click_gap_s: float = 0.12):
        self.flap_gap = flap_click_gap_s
        self._prev_ovs: frozenset[str] = frozenset()
        self._prev_flaps: float | None = None
        self._prev_park: bool | None = None
        self._last_flap_click = -1e9
        self._air_vs = 0.0

    def reset(self) -> None:
        self.__init__(self.flap_gap)

    def update(self, s, frame, now: float) -> tuple[set[str], list[tuple[str, float]]]:
        ovs = frozenset(frame.overlays)
        loops: set[str] = set()
        shots: list[tuple[str, float]] = []
        if "stall" in ovs:
            loops.add("stall")
        elif "pre_stall" in ovs:
            loops.add("pre_stall")
        if "overspeed" in ovs:
            loops.add("overspeed")
        if "gear_transit" in ovs:
            loops.add("gear_motor")

        if not s.on_ground:
            self._air_vs = s.vs_fpm
        if "touchdown" in ovs and "touchdown" not in self._prev_ovs:
            vs = abs(self._air_vs)
            shots.append(("touchdown", min(1.0, max(0.35, vs / 500.0))))
        if "gear_transit" in self._prev_ovs and "gear_transit" not in ovs:
            shots.append(("gear_locked", 1.0))
        if self._prev_flaps is not None and abs(s.flaps - self._prev_flaps) > 0.02 \
                and now - self._last_flap_click >= self.flap_gap:
            shots.append(("flaps", 1.0))
            self._last_flap_click = now
        if self._prev_park is not None and s.parking_brake != self._prev_park:
            shots.append(("parking_brake", 1.0))

        self._prev_ovs = ovs
        self._prev_flaps = s.flaps
        self._prev_park = s.parking_brake
        return loops, shots


# --------------------------------------------------------------------------- 混音
class Mixer:
    """线程安全的小混音器。render(n) 在音频回调线程里调用。"""

    def __init__(self, sounds: dict, gains: dict[str, float], master: float = 1.0, fade_s: float = 0.04):
        self.sounds = sounds
        self.gains = gains
        self.master = master
        self.fade_step = 1.0 / max(1, int(fade_s * SR))
        self._loops: dict[str, list] = {}      # name -> [pos, cur_gain, target]
        self._shots: list[list] = []           # [buf, pos, gain]
        self._lock = threading.Lock()

    def set_loops(self, names) -> None:
        with self._lock:
            for name in names:
                if name not in self.sounds or self.gains.get(name, 0) <= 0:
                    continue
                st = self._loops.setdefault(name, [0, 0.0, 1.0])
                st[2] = 1.0
            for name, st in self._loops.items():
                if name not in names:
                    st[2] = 0.0

    def play(self, name: str, gain: float = 1.0) -> None:
        g = self.gains.get(name, 0) * gain
        if name in self.sounds and g > 0:
            with self._lock:
                self._shots.append([self.sounds[name], 0, g])

    def silence(self) -> None:
        self.set_loops(())
        with self._lock:
            self._shots.clear()

    @property
    def active(self) -> bool:
        with self._lock:
            return bool(self._shots) or any(st[1] > 0 or st[2] > 0 for st in self._loops.values())

    def render(self, n: int):
        np = _np()
        out = np.zeros(n, dtype=np.float32)
        with self._lock:
            for name in list(self._loops):
                pos, cur, tgt = self._loops[name]
                buf = self.sounds[name]
                idx = (pos + np.arange(n)) % len(buf)
                step = self.fade_step * n
                nxt = min(tgt, cur + step) if tgt > cur else max(tgt, cur - step)
                ramp = np.linspace(cur, nxt, n, dtype=np.float32)
                out += buf[idx] * ramp * self.gains.get(name, 0)
                if nxt <= 0 and tgt <= 0:
                    del self._loops[name]
                else:
                    self._loops[name] = [(pos + n) % len(buf), nxt, tgt]
            keep = []
            for shot in self._shots:
                buf, pos, g = shot
                m = min(n, len(buf) - pos)
                out[:m] += buf[pos:pos + m] * g
                shot[1] = pos + m
                if shot[1] < len(buf):
                    keep.append(shot)
            self._shots = keep
        out *= self.master
        np.clip(out, -1.0, 1.0, out=out)
        return out


def build_mixer(sc) -> Mixer:
    """根据 [sound] 配置构建混音器；自定义 wav 读取失败时回退到内置音。"""
    sounds, gains = {}, {}
    for name in ALL_CUES:
        cue = sc.cues[name]
        gains[name] = float(cue.volume)
        if cue.volume <= 0:
            continue
        buf = None
        if cue.file:
            try:
                buf = load_wav(cue.file)
                log.info("音效 %s 使用自定义文件 %s", name, cue.file)
            except Exception as e:  # noqa: BLE001
                log.warning("音效 %s 读取 %s 失败（%s），改用内置音", name, cue.file, e)
        sounds[name] = buf if buf is not None and len(buf) else synth(name)
    return Mixer(sounds, gains, float(sc.volume))


# --------------------------------------------------------------------------- 输出
class NullOutput:
    devices: list[str] = []
    error: str | None = None

    def update(self, s, frame, now) -> None: ...
    def silence(self) -> None: ...
    def test(self) -> None: ...
    def close(self) -> None: ...


def find_devices(match: str) -> list[tuple[int, str]]:
    """名称包含 match 的输出设备（优先 MME，兼容 4 声道的 DualSense 端点）。"""
    import sounddevice as sd
    devs = sd.query_devices()
    apis = sd.query_hostapis()
    found: dict[str, list[tuple[int, str, str]]] = {}
    for i, d in enumerate(devs):
        if d["max_output_channels"] <= 0 or match.lower() not in d["name"].lower():
            continue
        found.setdefault(apis[d["hostapi"]]["name"], []).append((i, d["name"], apis[d["hostapi"]]["name"]))
    for api in ("MME", "Windows DirectSound", "Windows WASAPI"):
        if api in found:
            return [(i, n) for i, n, _ in found[api]]
    return [(i, n) for lst in found.values() for i, n, _ in lst]


class SoundOutput:
    """把 Mixer 输出到匹配的设备。匹配到多个（例如 Windows 残留的旧端点）时同时输出，
    保证真正在用的那个一定能响；也可在配置里写更完整的设备名只选一个。"""

    def __init__(self, mixer: Mixer, match: str, tracker: CueTracker | None = None):
        import sounddevice as sd
        self.mixer = mixer
        self.tracker = tracker or CueTracker()
        self.streams = []
        self.devices: list[str] = []
        self.error: str | None = None
        targets = find_devices(match)
        if not targets:
            self.error = f"没有找到名称含“{match}”的音频设备（手柄需用 USB 线连接）"
            log.warning("手柄扬声器：%s", self.error)
            return
        for idx, name in targets:
            try:
                st = sd.OutputStream(device=idx, samplerate=SR, channels=2, dtype="float32",
                                     latency="low", callback=self._callback)
                st.start()
            except Exception as e:  # noqa: BLE001
                log.warning("手柄扬声器：打开 %s 失败：%s", name, e)
                continue
            self.streams.append(st)
            self.devices.append(name)
        if self.streams:
            log.info("手柄扬声器已就绪：%s", "；".join(self.devices))
        else:
            self.error = "匹配的音频设备都无法打开"

    def _callback(self, outdata, frames, _time, _status) -> None:
        mono = self.mixer.render(frames)
        outdata[:, 0] = mono
        outdata[:, 1] = mono

    def update(self, s, frame, now: float) -> None:
        loops, shots = self.tracker.update(s, frame, now)
        self.mixer.set_loops(loops)
        for name, g in shots:
            self.mixer.play(name, g)

    def silence(self) -> None:
        self.mixer.silence()
        self.tracker.reset()

    def test(self) -> None:
        self.mixer.play("gear_locked", 1.0)

    def close(self) -> None:
        for st in self.streams:
            try:
                st.stop()
                st.close()
            except Exception:  # noqa: BLE001
                pass
        self.streams.clear()


def from_config(cfg):
    sc = cfg.sound
    if not sc.enabled:
        return NullOutput()
    try:
        return SoundOutput(build_mixer(sc), sc.device)
    except ImportError as e:
        log.warning("手柄扬声器不可用（缺少依赖 %s），已跳过", e.name)
    except Exception as e:  # noqa: BLE001
        log.warning("手柄扬声器初始化失败：%s", e)
    out = NullOutput()
    out.error = "初始化失败，详见日志"
    return out
