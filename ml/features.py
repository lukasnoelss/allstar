"""Features for freeze-of-gait detection, shared by training (Daphnet) and live (board).

Golden rule 4 (CLAUDE.md): training and live data go through exactly these
functions: resample to 64 Hz, units in g, clip to the board's ±2 g, 2 s windows.

Every feature is orientation-free (the board is not mounted like the Daphnet sensor):
  - |a|: acceleration magnitude
  - vertical / horizontal: the moving part of the acceleration split along gravity,
    where gravity = the mean acceleration vector of the window. Works however the
    board is clipped on.
Per signal: power in the walking band (0.5-3 Hz) and the freeze/trembling band
(3-8 Hz), the freeze index (Bächlin et al. 2010) and the dominant frequency.
Only content below 12 Hz is used, so the board's ~50 Hz stream loses nothing.
"""

from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

FS = 64.0                 # Hz, Daphnet's rate; live data is resampled to it
WIN_S = 2.0               # window length
STEP_S = 0.25             # hop between windows
WIN = int(WIN_S * FS)     # 128 samples
STEP = int(STEP_S * FS)   # 16 samples
NFFT = 256                # zero-padded FFT: 0.25 Hz bins
ACC_RANGE_G = 2.0         # board IMU range (icm40608 at ±2 g)
LOCO_BAND = (0.5, 3.0)
FREEZE_BAND = (3.0, 8.0)
MAX_HZ = 12.0
EPS = 1e-6

_FREQS = np.fft.rfftfreq(NFFT, d=1.0 / FS)
_HANN = np.hanning(WIN)
_SIGNALS = ("mag", "vert", "horiz")


def _band(lo: float, hi: float) -> np.ndarray:
    return (_FREQS >= lo) & (_FREQS < hi)


_LOCO = _band(*LOCO_BAND)
_FRZ = _band(*FREEZE_BAND)
_ALL = _band(LOCO_BAND[0], MAX_HZ)


def _feature_names() -> list[str]:
    names = []
    for s in _SIGNALS:
        names += [f"{s}_std", f"{s}_loco_pow", f"{s}_frz_pow", f"{s}_total_pow", f"{s}_fi", f"{s}_dom_hz"]
    names += ["mag_jerk", "vert_horiz_ratio", "mag_mean"]
    return names


FEATURE_NAMES: list[str] = _feature_names()


def resample_uniform(t_s: np.ndarray, xyz: np.ndarray, fs: float = FS) -> tuple[np.ndarray, np.ndarray]:
    """Linear interpolation of irregular samples (live board, ~50 Hz) onto a uniform fs grid."""
    t_s = np.asarray(t_s, dtype=float)
    xyz = np.asarray(xyz, dtype=float)
    t_new = np.arange(t_s[0], t_s[-1] + 1e-9, 1.0 / fs)
    out = np.column_stack([np.interp(t_new, t_s, xyz[:, k]) for k in range(3)])
    return t_new, out


def clip_range(xyz: np.ndarray) -> np.ndarray:
    """Clip to the board's ±2 g, so training data saturates like the live sensor."""
    return np.clip(xyz, -ACC_RANGE_G, ACC_RANGE_G)


def windows_of(xyz: np.ndarray) -> np.ndarray:
    """(N, 3) at 64 Hz -> (M, WIN, 3) windows, one every STEP samples; last window ends at the last full step."""
    if len(xyz) < WIN:
        return np.empty((0, WIN, 3))
    return sliding_window_view(xyz, (WIN, 3))[::STEP, 0]


def features_from_windows(w: np.ndarray) -> np.ndarray:
    """(M, WIN, 3) windows in g -> (M, len(FEATURE_NAMES)) features."""
    w = clip_range(w)
    g_vec = w.mean(axis=1)                                         # gravity estimate per window
    g_norm = np.linalg.norm(g_vec, axis=1, keepdims=True)
    g_hat = g_vec / np.maximum(g_norm, EPS)
    dyn = w - g_vec[:, None, :]                                    # moving part
    vert = np.einsum("mwk,mk->mw", dyn, g_hat)                     # along gravity
    horiz = np.linalg.norm(dyn - vert[..., None] * g_hat[:, None, :], axis=2)
    mag_raw = np.linalg.norm(w, axis=2)
    sigs = {
        "mag": mag_raw - mag_raw.mean(axis=1, keepdims=True),
        "vert": vert,
        "horiz": horiz - horiz.mean(axis=1, keepdims=True),
    }
    n = w.shape[1]
    hann = _HANN if n == WIN else np.hanning(n)
    cols = []
    for name in _SIGNALS:
        x = sigs[name]
        spec = np.abs(np.fft.rfft(x * hann, n=max(NFFT, n), axis=1)) ** 2 / n
        if spec.shape[1] != len(_FREQS):          # longer window: resample spectrum to the 0.25 Hz grid
            f = np.fft.rfftfreq(max(NFFT, n), d=1.0 / FS)
            spec = np.stack([np.interp(_FREQS, f, row) for row in spec]) * (len(f) / len(_FREQS))
        loco = spec[:, _LOCO].sum(axis=1)
        frz = spec[:, _FRZ].sum(axis=1)
        total = spec[:, _ALL].sum(axis=1)
        dom = _FREQS[_ALL][np.argmax(spec[:, _ALL], axis=1)]
        cols += [x.std(axis=1), np.log(loco + EPS), np.log(frz + EPS), np.log(total + EPS),
                 np.log((frz + EPS) / (loco + EPS)), dom]
    jerk = np.diff(mag_raw, axis=1).std(axis=1) * FS
    vh = np.log((sigs["vert"].std(axis=1) + EPS) / (sigs["horiz"].std(axis=1) + EPS))
    cols += [jerk, vh, mag_raw.mean(axis=1)]
    return np.column_stack(cols)


def features_from_xyz(xyz: np.ndarray) -> np.ndarray:
    """(N, 3) uniform 64 Hz acceleration in g -> one feature row per window (STEP apart)."""
    return features_from_windows(windows_of(np.asarray(xyz, dtype=float)))


# ---------- long (4 s) windows: sharper spectrum, same feature definitions ----------
LONG_WIN_S = 4.0
LONG_WIN = int(LONG_WIN_S * FS)        # 256 samples
LONG_FEATURE_NAMES = [f"L_{n}" for n in FEATURE_NAMES]


def long_features_aligned(xyz: np.ndarray, n_short: int) -> np.ndarray:
    """4 s features ending at the same samples as the n_short 2 s windows of xyz.

    Windows too early for 4 s of history use the 2 s window's own samples (no peeking ahead).
    """
    xyz = np.asarray(xyz, dtype=float)
    out = np.empty((n_short, len(FEATURE_NAMES)))
    ends = np.arange(n_short) * STEP + WIN - 1
    full = ends >= LONG_WIN - 1
    if full.any():
        lw = sliding_window_view(xyz, (LONG_WIN, 3))[:, 0]          # window k ends at k + LONG_WIN - 1
        out[full] = features_from_windows(lw[ends[full] - (LONG_WIN - 1)])
    if (~full).any():
        out[~full] = features_from_windows(windows_of(xyz)[:n_short][~full])
    return out


# ---------- gravity-free features (shared with the Twente dataset, 2026-12-05) ----------
# The Twente ankle dataset (21 patients) ships acceleration band-passed 0.3-15 Hz (3rd-order
# Butterworth), gravity removed, in m/s^2. To train on Daphnet + Twente together, every source
# (Daphnet, Twente, live board) is brought to the same form: g units, band-passed 0.3-15 Hz,
# then these orientation-free features. Rotation-invariant because the spectrum is the SUM of
# the three axes' spectra (trace of the spectral matrix) and |d| is a vector norm.
BP_BAND = (0.3, 15.0)
G = 9.81


def bandpass(xyz: np.ndarray, fs: float = FS) -> np.ndarray:
    """Causal 3rd-order Butterworth 0.3-15 Hz per axis (same filter offline and live)."""
    from scipy.signal import butter, sosfilt
    sos = butter(3, BP_BAND, btype="bandpass", fs=fs, output="sos")
    return sosfilt(sos, np.asarray(xyz, dtype=float), axis=0)


def _bp_feature_names() -> list[str]:
    return ["bp_std", "bp_loco_pow", "bp_frz_pow", "bp_total_pow", "bp_fi", "bp_dom_hz",
            "bp_hi_pow", "bp_jerk", "bp_axis_ratio", "bp_peak_ratio"]


BP_FEATURE_NAMES: list[str] = _bp_feature_names()
_HI = _band(8.0, MAX_HZ)


def bp_features_from_windows(d: np.ndarray) -> np.ndarray:
    """(M, n, 3) band-passed acceleration in g -> (M, len(BP_FEATURE_NAMES))."""
    d = np.asarray(d, dtype=float)
    n = d.shape[1]
    hann = np.hanning(n)[None, :, None]
    spec = (np.abs(np.fft.rfft((d - d.mean(axis=1, keepdims=True)) * hann, n=max(NFFT, n), axis=1)) ** 2 / n).sum(axis=2)
    f = np.fft.rfftfreq(max(NFFT, n), d=1.0 / FS)
    band = lambda lo, hi: (f >= lo) & (f < hi)
    loco, frz = spec[:, band(*LOCO_BAND)].sum(1), spec[:, band(*FREEZE_BAND)].sum(1)
    allb = band(LOCO_BAND[0], MAX_HZ)
    total, hi = spec[:, allb].sum(1), spec[:, band(8.0, MAX_HZ)].sum(1)
    dom = f[allb][np.argmax(spec[:, allb], axis=1)]
    peak = spec[:, allb].max(1)
    mag = np.linalg.norm(d, axis=2)
    ax_std = np.sort(d.std(axis=1), axis=1)                      # per-axis spread, sorted = rotation-robust-ish
    return np.column_stack([
        mag.std(1), np.log(loco + EPS), np.log(frz + EPS), np.log(total + EPS),
        np.log((frz + EPS) / (loco + EPS)), dom, np.log(hi + EPS),
        np.diff(mag, axis=1).std(1) * FS,
        np.log((ax_std[:, 2] + EPS) / (ax_std[:, 0] + EPS)),
        np.log((peak + EPS) / (total + EPS)),
    ])


GYRO_SCALE = 100.0   # deg/s -> "hectodeg/s" so magnitudes are comparable to acceleration in g
GYRO_FEATURE_NAMES: list[str] = [f"gy_{n[3:]}" for n in BP_FEATURE_NAMES]


def gyro_features_from_windows(g: np.ndarray) -> np.ndarray:
    """(M, n, 3) band-passed angular velocity in deg/s -> same rotation-invariant features as acc.

    Walking swings the shin strongly at the step rate (0.5-3 Hz); trembling-in-place freezes
    shake without that swing. Twente and the board both have a gyroscope; Daphnet does not.
    """
    return bp_features_from_windows(np.asarray(g, dtype=float) / GYRO_SCALE)


def live_features(t_s: np.ndarray, xyz: np.ndarray) -> np.ndarray | None:
    """Features of the most recent 2 s of live board data (irregular ~50 Hz). None if < 2 s."""
    if len(t_s) < 4 or t_s[-1] - t_s[0] < WIN_S:
        return None
    _, u = resample_uniform(t_s, xyz)
    if len(u) < WIN:
        return None
    return features_from_windows(u[-WIN:][None, ...])[0]
