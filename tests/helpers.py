from dsx_flight.config import load_config
from dsx_flight.telemetry import FlightState


def cfg(**overrides):
    return load_config(None, overrides or None)


def st(t=0.0, **kw):
    return FlightState(t=t, **kw)


def run_states(engine, states):
    """喂一串状态，返回每帧输出。"""
    return [engine.update(s, s.t) for s in states]


def phase_sequence(frames):
    seq = []
    for f in frames:
        if not seq or seq[-1] != f.phase:
            seq.append(f.phase)
    return seq


def is_subsequence(needle, hay):
    it = iter(hay)
    return all(any(x == y for y in it) for x in needle)
