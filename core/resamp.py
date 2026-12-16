"""Integer-ratio streaming resamplers (e.g. 16 kHz Bluetooth headset <-> 48 kHz processing). No added drift:
every input sample produces exactly L output samples (Up) and every L input samples one output (Down)."""
import numpy as np


def lowpass(L, taps_per_phase=24):
    n = taps_per_phase * L
    k = np.arange(n) - (n - 1) / 2
    fc = 0.45 / L                                   # cutoff just below the low rate's Nyquist
    h = 2 * fc * np.sinc(2 * fc * k) * np.blackman(n)
    return h / h.sum()


class Up:
    def __init__(self, L):
        self.L = L; self.h = lowpass(L) * L; self.tail = np.zeros(len(self.h) - 1)

    def run(self, x):
        z = np.zeros(len(x) * self.L); z[::self.L] = x
        y = np.convolve(np.concatenate([self.tail, z]), self.h, "valid")
        self.tail = np.concatenate([self.tail, z])[-(len(self.h) - 1):]
        return y.astype(np.float32)


class Down:
    def __init__(self, L):
        self.L = L; self.h = lowpass(L); self.tail = np.zeros(len(self.h) - 1)

    def run(self, x):                               # len(x) must be a multiple of L
        y = np.convolve(np.concatenate([self.tail, x]), self.h, "valid")
        self.tail = np.concatenate([self.tail, x])[-(len(self.h) - 1):]
        return y[self.L - 1::self.L].astype(np.float32)
