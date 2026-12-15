"""LoRA 录音的吸气声衰减：只压「低能量 + 噪声状（谱平坦）+ 连续 ≥150 ms」的片段，默认 -12 dB。

辅音（し、つ、は）也是噪声状，但很短（<120 ms）且贴着元音，按最短时长和与有声帧的距离排除。
用法：python breath.py in.wav out.wav [--db 12] [--report]
"""
import sys
import numpy as np, soundfile as sf

FRAME = .02


def frames(y, sr):
    n = int(sr * FRAME); m = len(y) // n
    return y[:m * n].reshape(m, n), n


def detect(y, sr, min_len=.14, guard=.02):
    f, n = frames(y, sr)
    rms = np.sqrt(np.mean(f * f, axis=1)) + 1e-9
    db = 20 * np.log10(rms)
    peak = np.percentile(db, 98)
    spec = np.abs(np.fft.rfft(f * np.hanning(n), axis=1)) + 1e-9
    freq = np.fft.rfftfreq(n, 1 / sr)
    total = spec[:, freq >= 80].sum(1)
    low = spec[:, (freq >= 80) & (freq < 1000)].sum(1) / total
    hi = spec[:, freq >= 3000].sum(1) / total
    # 实测（羽那「わぁ〜！」后的吸气）：吸气 = 几乎没有 1 kHz 以下能量、3 kHz 以上占 0.25–0.65；
    # 「し/す」这类齿擦音 3 kHz 以上 >0.8，元音 low >0.2。
    voiced = (db > peak - 25) & (low > .2)
    cand = (db > peak - 55) & (db < peak - 8) & (low < .09) & (hi > .2) & (hi < .7)
    g = int(round(guard / FRAME))
    near = np.convolve(voiced.astype(int), np.ones(2 * g + 1, int), 'same') > 0
    cand &= ~near
    out, i = [], 0
    while i < len(cand):
        if cand[i]:
            j = i
            while j < len(cand) and cand[j]:
                j += 1
            if (j - i) * FRAME >= min_len:
                out.append((i * n, j * n))
            i = j
        else:
            i += 1
    return out


def attenuate(y, sr, spans, db=12.0, fade=.02):
    g = np.ones(len(y)); k = 10 ** (-db / 20); r = int(sr * fade)
    for a, b in spans:
        g[a:b] = np.minimum(g[a:b], k)
        if r:
            g[max(0, a - r):a] = np.minimum(g[max(0, a - r):a], np.linspace(1, k, a - max(0, a - r)))
            e = min(len(y), b + r); g[b:e] = np.minimum(g[b:e], np.linspace(k, 1, e - b))
    return y * g


def process(path_in, path_out, db=12.0):
    y, sr = sf.read(path_in)
    y = y.mean(axis=1) if y.ndim > 1 else y
    spans = detect(y, sr)
    sf.write(path_out, attenuate(y, sr, spans, db), sr, subtype='PCM_16')
    return [(round(a / sr, 2), round(b / sr, 2)) for a, b in spans]


if __name__ == '__main__':
    db = float(sys.argv[sys.argv.index('--db') + 1]) if '--db' in sys.argv else 12.0
    print(process(sys.argv[1], sys.argv[2], db))
