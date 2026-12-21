"""Offline speech finishing for the local engine. The last axis is time."""

import numpy as np
from scipy.signal import butter, sosfiltfilt


def process(audio, sample_rate, *, deess=0.0, lowpass_hz=20000, normalize_dbfs=0.0):
    """Return finite float32 samples and a summary of the filters applied."""
    samples = np.array(audio, dtype=np.float64, copy=True)
    np.nan_to_num(samples, copy=False, nan=0, posinf=0, neginf=0)
    if samples.ndim == 0 or not samples.size:
        return samples.astype(np.float32), {"applied": False}

    rate = float(sample_rate)
    strength = float(np.clip(deess, 0, 1))
    info = {"deess_applied": False, "lowpass_applied": False, "normalize_applied": False}

    def filtered(cutoff, kind):
        sections = butter(3, cutoff, btype=kind, fs=rate, output="sos")
        return sosfiltfilt(sections, samples, axis=-1, padlen=min(24, samples.shape[-1] - 1))

    if strength and rate > 12000 and samples.shape[-1] > 24:
        # Attenuate only the upper band when it dominates a short speech window.
        from scipy.ndimage import uniform_filter1d
        band = filtered((4500, min(11000, rate * .46)), "bandpass")
        window = max(1, round(rate * .012))
        energy = uniform_filter1d(samples ** 2, window, axis=-1)
        hiss = uniform_filter1d(band ** 2, window, axis=-1)
        amount = np.clip((hiss / (np.maximum(energy, 0) + 1e-7) - .12) / .55, 0, 1)
        samples -= band * (.72 * strength * amount)
        info["deess_applied"] = True

    if 0 < lowpass_hz < min(rate / 2, 20000) and samples.shape[-1] > 1:
        samples = filtered(lowpass_hz, "lowpass")
        info["lowpass_applied"] = True

    peak = np.max(np.abs(samples))
    if normalize_dbfs < 0 and peak > 1e-7:
        samples *= 10 ** (normalize_dbfs / 20) / peak
        info["normalize_applied"] = True
    info["applied"] = any(info.values())
    return samples.astype(np.float32), info
