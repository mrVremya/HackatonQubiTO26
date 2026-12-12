"""Physics curve fitting & IQ readout analysis for Artifact X-5 superconducting transmons."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import curve_fit


def _r2_score(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    if ss_tot <= 1e-15:
        return 1.0 if ss_res <= 1e-15 else 0.0
    return float(1.0 - ss_res / ss_tot)


def _safe_err(pcov: np.ndarray, idx: int) -> float | None:
    try:
        v = float(pcov[idx, idx])
        if math.isfinite(v) and v >= 0:
            return math.sqrt(v)
    except Exception:
        pass
    return None


def _fmt_param(name: str, value: float, err: float | None, unit: str = "") -> dict[str, Any]:
    return {
        "name": name,
        "value": round(float(value), 6),
        "uncertainty": round(float(err), 6) if err is not None and math.isfinite(err) else None,
        "unit": unit,
    }


def _estimate_dominant_freq(x: np.ndarray, y: np.ndarray) -> float:
    """Estimate dominant oscillation frequency (cycles per x-unit) via FFT."""
    order = np.argsort(x)
    xs, ys = x[order], y[order]
    span = float(xs[-1] - xs[0])
    if len(xs) < 4 or span <= 0:
        return 1.0 / max(span, 1e-6)
    dx = span / (len(xs) - 1)
    y_detrend = ys - np.mean(ys)
    freqs = np.fft.rfftfreq(len(xs), d=dx)
    spec = np.abs(np.fft.rfft(y_detrend))
    if len(spec) > 1:
        spec[0] = 0.0
        best_idx = int(np.argmax(spec))
        if freqs[best_idx] > 0:
            return float(freqs[best_idx])
    return 1.0 / span


# ---------- 1. Rabi Oscillation Fit ----------


def fit_rabi(x_in: list[float], y_in: list[float]) -> dict[str, Any]:
    """Fit damped Rabi oscillation: y(x) = A * cos(2*pi*f*x + phi) * exp(-x/tau) + C."""
    x = np.asarray(x_in, dtype=float)
    y = np.asarray(y_in, dtype=float)
    if len(x) < 5:
        raise ValueError("Need at least 5 data points for Rabi fit.")

    def model(xv, amp, freq, phase, tau, offset):
        return amp * np.cos(2.0 * np.pi * freq * xv + phase) * np.exp(-xv / tau) + offset

    amp0 = 0.5 * float(np.max(y) - np.min(y))
    off0 = float(np.mean(y))
    f0 = _estimate_dominant_freq(x, y)
    span = max(float(np.max(x) - np.min(x)), 1e-6)
    tau0 = span * 5.0

    p0 = [amp0, f0, 0.0, tau0, off0]
    bounds = (
        [0.0, 0.0, -2 * np.pi, span * 0.05, -np.inf],
        [np.inf, np.inf, 2 * np.pi, span * 1e5, np.inf],
    )
    popt, pcov = curve_fit(model, x, y, p0=p0, bounds=bounds, maxfev=15000)
    amp, freq, phase, tau, offset = [float(v) for v in popt]
    y_pred = model(x, *popt)
    r2 = _r2_score(y, y_pred)

    # pi-pulse is half a full period: 1 / (2 * freq)
    pi_val = 0.5 / freq if freq > 1e-12 else float("nan")
    pi_err = None
    f_err = _safe_err(pcov, 1)
    if f_err is not None and freq > 1e-12:
        pi_err = 0.5 * f_err / (freq ** 2)

    fit_x = np.linspace(float(np.min(x)), float(np.max(x)), 250)
    fit_y = model(fit_x, *popt)

    return {
        "model": "rabi",
        "equation": "y(x) = A · cos(2π f x + φ) · exp(-x / τ) + C",
        "r2": round(r2, 5),
        "params": [
            _fmt_param("pi_pulse (x_π)", pi_val, pi_err, "x-units"),
            _fmt_param("pi_half (x_π/2)", pi_val / 2.0, (pi_err / 2.0) if pi_err else None, "x-units"),
            _fmt_param("rabi_freq (f)", freq, f_err, "1/x-units"),
            _fmt_param("amplitude (A)", amp, _safe_err(pcov, 0)),
            _fmt_param("phase (φ)", phase, _safe_err(pcov, 2), "rad"),
            _fmt_param("decay (τ)", tau, _safe_err(pcov, 3), "x-units"),
            _fmt_param("offset (C)", offset, _safe_err(pcov, 4)),
        ],
        "fit_x": [round(float(v), 6) for v in fit_x],
        "fit_y": [round(float(v), 6) for v in fit_y],
        "residuals": [round(float(v), 6) for v in (y - y_pred)],
    }


# ---------- 2. Lorentzian Resonance Fit (Spectroscopy) ----------


def fit_lorentzian(x_in: list[float], y_in: list[float]) -> dict[str, Any]:
    """Fit Lorentzian peak or dip: y(x) = C + A * (gamma/2)^2 / ((x - x0)^2 + (gamma/2)^2)."""
    x = np.asarray(x_in, dtype=float)
    y = np.asarray(y_in, dtype=float)
    if len(x) < 4:
        raise ValueError("Need at least 4 data points for Lorentzian fit.")

    def model(xv, x0, gamma, amp, offset):
        half = 0.5 * gamma
        return offset + amp * (half ** 2) / ((xv - x0) ** 2 + half ** 2)

    median_y = float(np.median(y))
    idx_peak = int(np.argmax(np.abs(y - median_y)))
    x0_init = float(x[idx_peak])
    amp_init = float(y[idx_peak] - median_y)
    span = max(float(np.max(x) - np.min(x)), 1e-6)
    gamma_init = span * 0.1

    p0 = [x0_init, gamma_init, amp_init, median_y]
    bounds = (
        [float(np.min(x)) - span * 0.2, 1e-9, -np.inf, -np.inf],
        [float(np.max(x)) + span * 0.2, span * 5.0, np.inf, np.inf],
    )
    popt, pcov = curve_fit(model, x, y, p0=p0, bounds=bounds, maxfev=15000)
    x0, gamma, amp, offset = [float(v) for v in popt]
    y_pred = model(x, *popt)
    r2 = _r2_score(y, y_pred)

    fit_x = np.linspace(float(np.min(x)), float(np.max(x)), 250)
    fit_y = model(fit_x, *popt)

    return {
        "model": "lorentzian",
        "equation": "y(x) = C + A · (γ/2)² / ((x - x₀)² + (γ/2)²)",
        "r2": round(r2, 5),
        "params": [
            _fmt_param("center (x₀)", x0, _safe_err(pcov, 0), "x-units"),
            _fmt_param("FWHM (γ)", gamma, _safe_err(pcov, 1), "x-units"),
            _fmt_param("amplitude (A)", amp, _safe_err(pcov, 2)),
            _fmt_param("baseline (C)", offset, _safe_err(pcov, 3)),
        ],
        "fit_x": [round(float(v), 6) for v in fit_x],
        "fit_y": [round(float(v), 6) for v in fit_y],
        "residuals": [round(float(v), 6) for v in (y - y_pred)],
    }


# ---------- 3. Exponential Decay Fit (T1 / Echo T2) ----------


def fit_exponential(x_in: list[float], y_in: list[float]) -> dict[str, Any]:
    """Fit exponential decay: y(t) = A * exp(-t / T1) + C."""
    x = np.asarray(x_in, dtype=float)
    y = np.asarray(y_in, dtype=float)
    if len(x) < 4:
        raise ValueError("Need at least 4 data points for exponential fit.")

    def model(xv, amp, tau, offset):
        return amp * np.exp(-xv / tau) + offset

    order = np.argsort(x)
    xs, ys = x[order], y[order]
    offset0 = float(ys[-1])
    amp0 = float(ys[0] - offset0)
    span = max(float(xs[-1] - xs[0]), 1e-6)
    tau0 = span * 0.35

    p0 = [amp0, tau0, offset0]
    bounds = ([-np.inf, 1e-9, -np.inf], [np.inf, span * 1e4, np.inf])
    popt, pcov = curve_fit(model, x, y, p0=p0, bounds=bounds, maxfev=15000)
    amp, tau, offset = [float(v) for v in popt]
    y_pred = model(x, *popt)
    r2 = _r2_score(y, y_pred)

    fit_x = np.linspace(float(np.min(x)), float(np.max(x)), 250)
    fit_y = model(fit_x, *popt)

    return {
        "model": "exponential",
        "equation": "y(t) = A · exp(-t / τ) + C",
        "r2": round(r2, 5),
        "params": [
            _fmt_param("decay_time (τ / T₁)", tau, _safe_err(pcov, 1), "x-units"),
            _fmt_param("amplitude (A)", amp, _safe_err(pcov, 0)),
            _fmt_param("offset (C)", offset, _safe_err(pcov, 2)),
        ],
        "fit_x": [round(float(v), 6) for v in fit_x],
        "fit_y": [round(float(v), 6) for v in fit_y],
        "residuals": [round(float(v), 6) for v in (y - y_pred)],
    }


# ---------- 4. Ramsey Fringe Fit (Detuning & T2*) ----------


def fit_ramsey(x_in: list[float], y_in: list[float]) -> dict[str, Any]:
    """Fit Ramsey fringes: y(t) = A * cos(2*pi*df*t + phi) * exp(-t / T2*) + C."""
    res = fit_rabi(x_in, y_in)
    res["model"] = "ramsey"
    res["equation"] = "y(t) = A · cos(2π Δf t + φ) · exp(-t / T₂*) + C"
    # Relabel parameters in Ramsey terminology
    p_map = {p["name"]: p for p in res["params"]}
    f_p = p_map["rabi_freq (f)"]
    t_p = p_map["decay (τ)"]
    res["params"] = [
        _fmt_param("detuning (Δf)", f_p["value"], f_p["uncertainty"], "1/t-units"),
        _fmt_param("T2* (dephasing)", t_p["value"], t_p["uncertainty"], "t-units"),
        p_map["amplitude (A)"],
        p_map["phase (φ)"],
        p_map["offset (C)"],
    ]
    return res


# ---------- 5. Asymmetric SQUID Flux Curve Fit ----------


def fit_squid_flux(x_in: list[float], y_in: list[float]) -> dict[str, Any]:
    """Fit Artifact X-5 asymmetric SQUID frequency vs flux:
    f(phi) = (f_max - alpha) * [cos^2(pi*(phi - phi0)) + d^2 * sin^2(pi*(phi - phi0))]^(1/4) + alpha
    """
    x = np.asarray(x_in, dtype=float)
    y = np.asarray(y_in, dtype=float)
    if len(x) < 5:
        raise ValueError("Need at least 5 data points for SQUID flux fit.")

    def model(phi, f_max, d_asym, alpha, phi0):
        ang = np.pi * (phi - phi0)
        factor = (np.cos(ang) ** 2 + (d_asym ** 2) * (np.sin(ang) ** 2)) ** 0.25
        return (f_max - alpha) * factor + alpha

    f_max0 = float(np.max(y))
    f_min0 = float(np.min(y))
    alpha0 = -0.25  # typical transmon -250 MHz in GHz
    ratio = max(min((f_min0 - alpha0) / max(f_max0 - alpha0, 1e-6), 0.99), 0.05)
    d0 = float(ratio ** 2)
    phi0_init = float(x[int(np.argmax(y))])

    p0 = [f_max0, d0, alpha0, phi0_init]
    bounds = (
        [f_min0, 0.0, -1.5, -0.5],
        [f_max0 + 2.0, 1.0, 0.0, 0.5],
    )
    popt, pcov = curve_fit(model, x, y, p0=p0, bounds=bounds, maxfev=20000)
    f_max, d_asym, alpha, phi0 = [float(v) for v in popt]
    y_pred = model(x, *popt)
    r2 = _r2_score(y, y_pred)

    fit_x = np.linspace(float(np.min(x)), float(np.max(x)), 250)
    fit_y = model(fit_x, *popt)

    return {
        "model": "squid",
        "equation": "f(φ) = (f_max - α)·[cos²(π(φ-φ₀)) + d² sin²(π(φ-φ₀))]^(1/4) + α",
        "r2": round(r2, 5),
        "params": [
            _fmt_param("f_max", f_max, _safe_err(pcov, 0), "GHz"),
            _fmt_param("asymmetry (d_q)", d_asym, _safe_err(pcov, 1)),
            _fmt_param("anharmonicity (α)", alpha, _safe_err(pcov, 2), "GHz"),
            _fmt_param("flux_offset (φ₀)", phi0, _safe_err(pcov, 3), "a.u."),
        ],
        "fit_x": [round(float(v), 6) for v in fit_x],
        "fit_y": [round(float(v), 6) for v in fit_y],
        "residuals": [round(float(v), 6) for v in (y - y_pred)],
    }


# ---------- 6. 2D IQ Cloud Clustering (Isotropic Gaussian Mixture / Readout Analysis) ----------


def analyze_iq_gmm(
    i_in: list[float],
    q_in: list[float],
    n_clusters: int = 2,
    ref_c0: tuple[float, float] | None = None,
    ref_c1: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Fit an isotropic 2D Gaussian Mixture (EM) to raw IQ shots to separate |0>, |1> (, |2>).

    If calibrated reference centers `ref_c0` (and optionally `ref_c1`) are provided,
    clusters are physically labeled as `|0⟩`, `|1⟩`, `|2⟩` by nearest Euclidean distance.
    Otherwise, clusters are ordered by population and marked uncalibrated.
    """
    i_arr = np.asarray(i_in, dtype=float).ravel()
    q_arr = np.asarray(q_in, dtype=float).ravel()
    n = min(len(i_arr), len(q_arr))
    if n < max(10, n_clusters * 3):
        raise ValueError("Not enough IQ shots for clustering.")

    pts = np.column_stack([i_arr[:n], q_arr[:n]])

    # Initialize centroids along the principal PCA axis
    mean_pt = pts.mean(axis=0)
    centered = pts - mean_pt
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    axis = vt[0]
    proj = centered @ axis
    quantiles = np.linspace(0.15, 0.85, n_clusters)
    centers = np.array([mean_pt + np.quantile(proj, q) * axis for q in quantiles])
    weights = np.full(n_clusters, 1.0 / n_clusters)
    variances = np.full(n_clusters, max(float(np.var(pts)), 1e-6))

    # EM iterations for isotropic 2D Gaussians
    for _ in range(40):
        dists2 = np.sum((pts[:, None, :] - centers[None, :, :]) ** 2, axis=2)  # (N, K)
        log_prob = (
            np.log(np.clip(weights, 1e-12, 1.0))[None, :]
            - np.log(2.0 * np.pi * np.clip(variances, 1e-12, None))[None, :]
            - 0.5 * dists2 / np.clip(variances, 1e-12, None)[None, :]
        )
        log_prob -= np.max(log_prob, axis=1, keepdims=True)
        resp = np.exp(log_prob)
        resp /= np.sum(resp, axis=1, keepdims=True)

        nk = np.sum(resp, axis=0) + 1e-12
        weights = nk / n
        centers = (resp.T @ pts) / nk[:, None]
        dists2 = np.sum((pts[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        variances = np.sum(resp * dists2, axis=0) / (2.0 * nk)
        variances = np.clip(variances, 1e-9, None)

    sigmas = np.sqrt(variances)

    labeled_with_ref = ref_c0 is not None
    if labeled_with_ref:
        c0_vec = np.array(ref_c0, dtype=float)
        d0 = [float(np.linalg.norm(centers[k] - c0_vec)) for k in range(n_clusters)]
        idx0 = int(np.argmin(d0))
        remaining = [k for k in range(n_clusters) if k != idx0]
        if ref_c1 is not None and len(remaining) > 1:
            c1_vec = np.array(ref_c1, dtype=float)
            remaining.sort(key=lambda k: float(np.linalg.norm(centers[k] - c1_vec)))
        else:
            remaining.sort(key=lambda k: -weights[k])
        order = [idx0] + remaining
        state_names = ["|0⟩", "|1⟩", "|2⟩"]
    else:
        order = list(np.argsort(-weights))
        state_names = [f"Cluster {k}" for k in range(n_clusters)]

    centers = centers[order]
    weights = weights[order]
    sigmas = sigmas[order]

    clusters = []
    for idx in range(n_clusters):
        clusters.append(
            {
                "cluster": idx,
                "label": state_names[idx] if idx < len(state_names) else f"Cluster {idx}",
                "center_i": round(float(centers[idx, 0]), 5),
                "center_q": round(float(centers[idx, 1]), 5),
                "sigma": round(float(sigmas[idx]), 5),
                "population": round(float(weights[idx]), 4),
            }
        )

    sep_dist = float(np.linalg.norm(centers[0] - centers[1])) if n_clusters >= 2 else 0.0
    avg_sigma = float(0.5 * (sigmas[0] + sigmas[1])) if n_clusters >= 2 else float(sigmas[0])
    snr = sep_dist / max(avg_sigma, 1e-12)
    est_fidelity = 0.5 * (1.0 + math.erf(snr / (2.0 * math.sqrt(2.0))))

    return {
        "model": "iq_gmm",
        "n_shots": int(n),
        "n_clusters": int(n_clusters),
        "labeled_with_ref": labeled_with_ref,
        "ref_c0": list(ref_c0) if ref_c0 is not None else None,
        "ref_c1": list(ref_c1) if ref_c1 is not None else None,
        "clusters": clusters,
        "separation_distance": round(sep_dist, 5),
        "snr_d_over_sigma": round(snr, 3),
        "est_readout_fidelity": round(est_fidelity, 4),
        "pca_axis": [round(float(axis[0]), 4), round(float(axis[1]), 4)],
    }


def extract_1d_signal_from_sweep(
    sweep_points: list[dict[str, Any]], qubit: int, signal: str = "pca"
) -> tuple[list[float], list[float]]:
    """Extract (x, y) arrays from parsed sweep_points for a given qubit."""
    xs: list[float] = []
    is_: list[float] = []
    qs_: list[float] = []
    mags: list[float] = []
    qkey = str(qubit)

    for pt in sweep_points:
        m = (pt.get("means") or {}).get(qkey)
        if not m:
            continue
        try:
            xv = float(pt["x"])
            iv = float(m["mean_i"])
            qv = float(m["mean_q"])
            mv = float(m.get("mean_mag", math.hypot(iv, qv)))
        except Exception:
            continue
        xs.append(xv)
        is_.append(iv)
        qs_.append(qv)
        mags.append(mv)

    if not xs:
        raise ValueError(f"No sweep data found for qubit Q{qubit}")

    if signal == "mean_i":
        return xs, is_
    if signal == "mean_q":
        return xs, qs_
    if signal == "mean_mag":
        return xs, mags

    # Default: 1D PCA projection of (mean_i, mean_q) along maximum-variance readout axis
    pts = np.column_stack([is_, qs_])
    centered = pts - pts.mean(axis=0)
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    proj = centered @ vt[0]
    return xs, [round(float(v), 6) for v in proj]


def collect_fit_warnings(
    model_name: str,
    x_in: list[float],
    r2: float | None = None,
    *,
    filename: str = "",
    x_label: str = "",
) -> list[str]:
    """Detect common failure modes (non-uniform Ramsey grid, Step 5 refined Rabi, low R²)."""
    warnings: list[str] = []
    model = model_name.strip().lower()
    fname = (filename or "").lower()
    xlabel = (x_label or "").lower()

    xs = np.sort(np.asarray(x_in, dtype=float))
    diffs = np.diff(xs)
    pos_diffs = diffs[diffs > 1e-12]
    dx_ratio = float(np.max(pos_diffs) / np.min(pos_diffs)) if len(pos_diffs) >= 2 else 1.0

    is_refined_rabi_grid = (
        len(xs) == 5
        and bool(np.allclose(xs, [0.92, 1.0, 1.08, 3.0, 5.0], atol=0.05))
    )

    # 1. Step 5 Refined Rabi (error-amplified 0.92pi..5pi)
    if "rabi_refined" in fname or is_refined_rabi_grid:
        warnings.append(
            "Step 5 Refined Rabi detected: the X-axis is effective π-multiples "
            "(0.92π, 1π, 1.08π, 3π, 5π) all near |1⟩, not raw drive amplitudes. "
            "Generic 1D curve fits on raw Mean I/Q or PCA are not valid here — "
            "use the Phase 1 tab (fit_refined_rabi) for calibrated pi_amp."
        )

    # 2. Single-quadrature Ramsey file or durations_ns fit with Rabi model
    if "ramsey" in fname or (xlabel == "durations_ns" and model == "rabi"):
        warnings.append(
            "Single-quadrature Ramsey sweep detected: fitting a single X or Y file with a 1D "
            "Rabi/Ramsey model ignores the second quadrature and IQ classifier. "
            "Use the Phase 1 tab (fit_quadrature_ramsey on X+Y) for calibrated Δf and T2*."
        )

    # 3. Non-uniform / logarithmic X-grid aliasing in FFT initializer
    if model in ("rabi", "ramsey") and dx_ratio > 4.0 and not is_refined_rabi_grid:
        warnings.append(
            f"Non-uniform / logarithmic X-grid detected (max Δx / min Δx = {dx_ratio:.1f}×). "
            "The generic 1D FFT frequency guess assumes uniform spacing and can severely alias "
            "fast oscillations, trapping curve_fit in a local minimum."
        )

    # 4. Very low R² on oscillatory fits
    if model in ("rabi", "ramsey") and r2 is not None and math.isfinite(r2) and r2 < 0.5:
        warnings.append(
            f"Very low R² ({r2:.4f}): the 1D fit likely converged to an aliased local minimum "
            "or mismatched model — do not rely on these fitted parameters."
        )

    return warnings


def run_curve_fit(
    model_name: str,
    x: list[float],
    y: list[float],
    *,
    filename: str = "",
    x_label: str = "",
) -> dict[str, Any]:
    """Dispatch curve fitting by model name."""
    name = model_name.strip().lower()
    if name == "rabi":
        res = fit_rabi(x, y)
    elif name == "lorentzian":
        res = fit_lorentzian(x, y)
    elif name == "exponential":
        res = fit_exponential(x, y)
    elif name == "ramsey":
        res = fit_ramsey(x, y)
    elif name == "squid":
        res = fit_squid_flux(x, y)
    else:
        raise ValueError(f"Unknown fit model: {model_name!r}")
    res["warnings"] = collect_fit_warnings(
        name, x, res.get("r2"), filename=filename, x_label=x_label
    )
    return res
