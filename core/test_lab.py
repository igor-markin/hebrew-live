"""The sound lab (lab.py): off it leaves audio untouched; each stage keeps the length; the probe WAV gets its seconds."""
import os, sys, tempfile, wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lab  # noqa: E402


def chunks(x, n=1600):
    return [x[i:i + n] for i in range(0, len(x), n)]


def main():
    rng = np.random.default_rng(1)
    t = np.arange(16000 * 3) / 16000
    x = (0.2 * np.sin(2 * np.pi * 220 * t) + 0.02 * rng.standard_normal(len(t))).astype(np.float32)
    notes = []
    with tempfile.TemporaryDirectory() as d:
        L = lab.Lab(lambda **k: notes.append(k), d)
        y = np.concatenate([L.run(c) for c in chunks(x)])
        assert np.array_equal(y, x), "off must be a passthrough"
        L.set({"rnnoise": True, "aec": True, "dfn": False})
        L.voice((0.1 * np.sin(2 * np.pi * 440 * t[:8000]) * 32767).astype(np.int16))
        L.record("rn1-aec1-test", 1)
        y = [L.run(c) for c in chunks(x)]
        assert all(len(a) == len(b) for a, b in zip(y, chunks(x))), "lengths"
        st = L.stat() or {}
        assert st.get("on") == ["aec", "rnnoise"] and st["level_db"] < 0, st
        files = [f for f in os.listdir(d) if f.endswith("-rn1-aec1-test.wav")]
        assert len(files) == 1, files
        with wave.open(os.path.join(d, files[0])) as w: assert w.getnframes() == 16000, w.getnframes()
        assert any(n.get("t") == "lab" for n in notes) and any(n.get("t") == "lab_rec_end" for n in notes)
        L.close()
    print("test_lab ok", "rnnoise" if lab.RN_LIB else "(no rnnoise lib)")


if __name__ == "__main__":
    main()
