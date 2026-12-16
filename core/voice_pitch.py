"""The other side's gender by the pitch of the voice (Igor 16.12: «сделай авто пол по умолчанию, пусть сам переключает»).

The Hebrew shows the speaker's gender only in first-person phrases («אני מתקשרת»); the pitch is there in every phrase. The
median fundamental frequency of the voiced 40 ms frames, by autocorrelation in 70–350 Hz: men speak at about 85–155 Hz,
women at about 165–255 Hz. Between LOW and HIGH it says nothing.
"""
import numpy as np

RATE = 16000
FRAME = 640                 # 40 ms
LOW, HIGH = 145.0, 160.0    # Hz: below a man, above a woman (16.12: men 83–128, women 180–185)
MIN_FRAMES = 10             # 0.4 s of voiced frames
F0_MIN, F0_MAX = 70.0, 350.0


def f0(audio):
    """The median F0 in Hz of the voiced frames of 16 kHz mono float audio, and how many frames it took; (None, n)."""
    a = np.asarray(audio, np.float32)
    if len(a) < FRAME: return None, 0
    frames = a[:len(a) // FRAME * FRAME].reshape(-1, FRAME)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    loud = rms > max(rms.max() * 0.1, 1e-3)
    lo, hi = int(RATE / F0_MAX), int(RATE / F0_MIN)
    got = []
    for fr in frames[loud]:
        fr = fr - fr.mean()
        ac = np.correlate(fr, fr, "full")[FRAME - 1:]
        if ac[0] <= 0: continue
        seg = ac[lo:hi]
        k = int(np.argmax(seg))
        if seg[k] / ac[0] < 0.45: continue          # not periodic enough: unvoiced or noise
        lag = lo + k
        # an octave error: half the lag nearly as strong means the true period is the shorter one
        half = lag // 2
        if half >= lo and ac[half] / ac[0] > 0.8 * seg[k] / ac[0]: lag = half
        got.append(RATE / lag)
    if len(got) < MIN_FRAMES: return None, len(got)
    return float(np.median(got)), len(got)


def gender(audio):
    """"m", "f" or None, and the F0 it saw."""
    hz, n = f0(audio)
    if hz is None: return None, None
    if hz < LOW: return "m", hz
    if hz > HIGH: return "f", hz
    return None, hz
