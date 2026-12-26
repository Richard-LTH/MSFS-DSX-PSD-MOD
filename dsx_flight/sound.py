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

from .i18n import tr

log = logging.getLogger("dsx_flight.sound")

SR = 48000

LOOP_CUES = ("stall", "overspeed", "pre_stall", "gear_motor")
ONESHOT_CUES = ("touchdown", "gear_locked", "flaps", "parking_brake")
ALL_CUES = LOOP_CUES + ONESHOT_CUES


# --------------------------------------------------------------------------- 合成
# 手柄扬声器很小（约 300 Hz 以下基本放不出来），所以：主体能量放在 300 Hz~7 kHz；
# 低沉感靠谐波暗示（“缺失基频”）；金属声用非谐波模态叠加；噪声都先带通再用；起音/收尾加平滑。
def _np():
    import numpy as np
    return np


def _band(x, lo: float, hi: float, circular: bool = False):
    """FFT 带通（升余弦过渡带）。circular=True 用于循环音（保持无缝）；否则补零避免尾巴绕回开头。"""
    np = _np()
    n = len(x)
    m = n if circular else n + int(0.1 * SR)
    X = np.fft.rfft(x, m)
    f = np.fft.rfftfreq(m, 1 / SR)
    g = np.ones_like(f)
    if lo > 0:
        w = lo * 0.5
        g *= np.clip((f - (lo - w)) / w, 0, 1)
        g = np.where((f > lo - w) & (f < lo), 0.5 - 0.5 * np.cos(np.pi * (f - (lo - w)) / w), g)
    if hi > 0:
        w = hi * 0.3
        hm = np.clip(((hi + w) - f) / w, 0, 1)
        hm = np.where((f > hi) & (f < hi + w), 0.5 + 0.5 * np.cos(np.pi * (f - hi) / w), hm)
        g *= hm
    return np.fft.irfft(X * g, m)[:n].astype(np.float32)


def _t(dur: float):
    np = _np()
    return np.arange(int(dur * SR)) / SR


def _attack(t, a: float = 0.002):
    np = _np()
    return np.clip(t / a, 0, 1)


def _modal(t, modes, t0: float = 0.0):
    """modes: [(频率, 衰减率/s, 幅度)]，从 t0 开始敲击。"""
    np = _np()
    tt = np.clip(t - t0, 0, None)
    out = np.zeros_like(t)
    for f, d, a in modes:
        out += a * np.sin(2 * np.pi * f * tt) * np.exp(-d * tt)
    return out * (t >= t0) * _attack(tt, 0.0008)


def _noise(n: int, lo: float, hi: float, seed: int, circular: bool = False):
    np = _np()
    return _band(np.random.default_rng(seed).standard_normal(n), lo, hi, circular)


def _synth_raw(name: str):
    """生成内置音效（float32 单声道）。循环音长度为整数周期，可无缝循环。"""
    np = _np()
    if name == "stall":
        # 失速警告：簧片喇叭式的持续蜂鸣，820 Hz 基频 + 递减谐波，轻微颤音；0.5 s 无缝循环
        t = _t(0.5)
        w = sum((0.75 ** k) * np.sin(2 * np.pi * 820 * (k + 1) * t) for k in range(7))
        w *= 1 + 0.12 * np.sin(2 * np.pi * 8 * t)
        return _band(w, 500, 6000, circular=True)
    if name == "overspeed":
        # 超速警告器：每秒 8 次干脆的“哒”
        t = _t(0.125)
        n = len(t)
        clack = _modal(t, [(1150, 70, 1.0), (2870, 110, 0.6), (4300, 160, 0.35)])
        clack += 0.5 * _noise(n, 1500, 5000, 1) * np.exp(-t * 250)
        return clack
    if name == "pre_stall":
        # 柔和的提示音：每 0.5 s 一声 80 ms 的 beep
        t = _t(0.5)
        env = np.clip(t / 0.01, 0, 1) * np.clip((0.08 - t) / 0.04, 0, 1)
        return env * (np.sin(2 * np.pi * 1000 * t) + 0.25 * np.sin(2 * np.pi * 2000 * t))
    if name == "gear_motor":
        # 液压泵：410 Hz 谐波列的“呜”声 + 带通嘶声 + 12 Hz 脉动；1 s 无缝循环
        t = _t(1.0)
        whine = sum(a * np.sin(2 * np.pi * 410 * k * t) for k, a in
                    [(1, 1.0), (2, 0.55), (3, 0.35), (4, 0.2), (5, 0.12), (6, 0.08)])
        whine *= 1 + 0.25 * np.sin(2 * np.pi * 12 * t)
        hiss = _noise(len(t), 600, 3000, 2, circular=True)
        hiss /= np.abs(hiss).max()
        return _band(0.7 * whine / 2.3 + 0.35 * hiss, 300, 6000, circular=True)
    if name == "touchdown":
        # 接地：中低频“咚”（谐波暗示低沉）+ 轮胎“吱”一声 + 短暂滚动噪声
        t = _t(0.5)
        n = len(t)
        f0 = 120 + 100 * np.exp(-t * 25)
        ph = 2 * np.pi * np.cumsum(f0) / SR
        body = (np.sin(ph) + 0.8 * np.sin(2 * ph) + 0.6 * np.sin(3 * ph) + 0.35 * np.sin(4 * ph)) \
            * np.exp(-t * 11) * _attack(t, 0.003)
        squeal_env = _attack(t, 0.004) * np.exp(-t * 28)
        fs = 2600 - 500 * t / 0.5
        squeal = np.sin(2 * np.pi * np.cumsum(fs) / SR) * squeal_env
        tyre = _noise(n, 1500, 4500, 3) * squeal_env * 3
        rumble = _noise(n, 300, 900, 4) * np.exp(-t * 7) * 2
        return _band(0.9 * body + 0.35 * squeal + 0.4 * tyre + 0.5 * rumble, 280, 7000)
    if name == "gear_locked":
        # 锁定：先一声清脆“咔”（锁钩），90 ms 后一声沉闷“咚”（作动筒到底）
        t = _t(0.45)
        n = len(t)
        click = _modal(t, [(1830, 90, 1.0), (3400, 130, 0.6), (5200, 200, 0.3)])
        click += 0.4 * _noise(n, 2000, 6000, 5) * np.exp(-t * 300)
        thud = _modal(t, [(310, 14, 1.0), (520, 18, 0.7), (870, 25, 0.45), (1340, 32, 0.25)], t0=0.09)
        thud += 0.5 * _noise(n, 300, 1200, 6) * np.exp(-np.clip(t - 0.09, 0, None) * 40) * (t >= 0.09)
        return 0.55 * click + thud
    if name == "flaps":
        # 襟翼手柄：一声“咔”+ 25 ms 后轻一点的卡位声
        t = _t(0.12)
        n = len(t)
        c = _modal(t, [(2100, 150, 1.0), (3900, 220, 0.5)]) + 0.5 * _noise(n, 2000, 6000, 7) * np.exp(-t * 500)
        c += 0.55 * _modal(t, [(1700, 160, 1.0), (3300, 240, 0.5)], t0=0.025)
        return c
    if name == "parking_brake":
        # 停留刹车：越拉越快的棘轮“咔咔咔咔咔”
        t = _t(0.3)
        n = len(t)
        out = np.zeros(n)
        for k, t0 in enumerate((0.0, 0.06, 0.11, 0.155, 0.195)):
            out += (1 - 0.08 * k) * _modal(t, [(2600, 180, 1.0), (4100, 260, 0.5), (1400, 120, 0.3)], t0=t0)
        out += 0.3 * _noise(n, 2500, 6000, 8) * np.exp(-t * 15)
        return out
    raise KeyError(name)


def synth(name: str, peak: float = 0.7):
    """内置音效：去掉喇叭放不出的低频后，峰值归一化到 peak（留余量，避免小喇叭破音）。"""
    np = _np()
    b = np.asarray(_synth_raw(name), dtype=np.float32)
    b = _band(b, 250, 0, circular=name in LOOP_CUES)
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
        raise ValueError(tr("不支持的 wav 位深: {bits}", bits=width * 8))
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
            self.error = tr("没有找到名称含“{match}”的音频设备（手柄需用 USB 线连接）", match=match)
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
            log.info("手柄扬声器已就绪：%s", tr("；").join(self.devices))
        else:
            self.error = tr("匹配的音频设备都无法打开")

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
    out.error = tr("初始化失败，详见日志")
    return out
