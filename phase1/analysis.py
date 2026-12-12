"""Pure-NumPy physics analysis and fitting routines for Phase 1 Single-Qubit Calibration.

Uses ONLY Python standard library + NumPy (no scipy or matplotlib).

Physics conventions follow `participant_handout.md` §3:
- Time in ns (or us where explicitly suffixed `_us`), frequency in GHz, angles in rad.
- §3.2 Ramsey sign convention:
  In the drive frame at f_d, free evolution is 2*pi*(f_q - f_d)*|1><1|, so the Bloch vector
  rotates clockwise about +Z when df = f_q - f_d > 0.
  With first pulse R_X(pi/2) (phase_rad=0) and second pulse at phase_rad = phi2:
    P_1(t_idle; phi2=0)    = (1 + A * exp(-t/T2) * cos(2*pi*df*t + theta0)) / 2  -> s_X = +A*exp(-t/T2)*cos(theta)
    P_1(t_idle; phi2=pi/2) = (1 - A * exp(-t/T2) * sin(2*pi*df*t + theta0)) / 2  -> s_Y = -A*exp(-t/T2)*sin(theta)
  Therefore:
    Z(t) = s_X(t) - 1j * s_Y(t) = A * exp(-t/T2) * exp(+1j * (2*pi*df*t + theta0))
  so freq_ghz = f_drive_ghz + df.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Sequence

import numpy as np


# ---------------------------------------------------------------------------
# Pure-NumPy nonlinear least squares (projected Levenberg-Marquardt)
# ---------------------------------------------------------------------------


def _wrap_pi(angle: float | np.ndarray) -> float | np.ndarray:
    """Wrap angle(s) into (-pi, pi]."""
    wrapped = (np.asarray(angle) + math.pi) % (2.0 * math.pi) - math.pi
    if np.ndim(wrapped) == 0:
        val = float(wrapped)
        return math.pi if val == -math.pi else val
    return np.where(wrapped == -math.pi, math.pi, wrapped)


def _lm_fit(
    residual_and_jac: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]],
    p0: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
    *,
    max_iter: int = 100,
    tol: float = 1e-11,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """Scale-invariant projected Levenberg-Marquardt solver using only NumPy."""
    p = np.clip(np.asarray(p0, dtype=float), lower, upper)
    r, J = residual_and_jac(p)
    cost = 0.5 * float(np.dot(r, r))
    lam = 1e-3
    converged = False

    for _ in range(max_iter):
        col_scale = np.maximum(np.linalg.norm(J, axis=0), 1e-12)
        Js = J / col_scale
        jtj_s = Js.T @ Js
        g_s = Js.T @ r
        diag_s = np.maximum(np.diag(jtj_s), 1e-8)

        accepted = False
        for _ in range(12):
            lhs = jtj_s + lam * np.diag(diag_s)
            try:
                step_s = -np.linalg.solve(lhs, g_s)
            except np.linalg.LinAlgError:
                step_s = -np.linalg.pinv(lhs) @ g_s
            step = step_s / col_scale

            p_trial = np.clip(p + step, lower, upper)
            actual_step = p_trial - p
            rel_step = float(np.max(np.abs(actual_step) / np.maximum(np.abs(p), 1e-6)))
            if rel_step < tol:
                converged = True
                accepted = True
                break

            r_trial, J_trial = residual_and_jac(p_trial)
            cost_trial = 0.5 * float(np.dot(r_trial, r_trial))
            if math.isfinite(cost_trial) and cost_trial <= cost:
                rel_improv = (cost - cost_trial) / max(cost, 1e-12)
                p, r, J, cost = p_trial, r_trial, J_trial, cost_trial
                lam = max(lam * 0.3, 1e-12)
                accepted = True
                if rel_improv < tol:
                    converged = True
                break
            lam = min(lam * 5.0, 1e12)

        if converged or not accepted:
            break

    return p, r, J, converged


def _param_errors_from_jac(
    J: np.ndarray,
    weighted_residuals: np.ndarray,
    *,
    is_weighted: bool = True,
) -> np.ndarray:
    """Estimate 1-sigma parameter uncertainties via column-normalized SVD of J."""
    n_obs, n_params = J.shape
    dof = max(n_obs - n_params, 1)
    chi2_red = float(np.dot(weighted_residuals, weighted_residuals)) / dof
    scale = max(chi2_red, 1.0) if is_weighted else max(chi2_red, 1e-12)

    col_norms = np.maximum(np.linalg.norm(J, axis=0), 1e-30)
    J_scaled = J / col_norms
    _, svals, vt = np.linalg.svd(J_scaled, full_matrices=False)
    s_max = float(np.max(svals)) if len(svals) else 0.0
    thresh = 1e-12 * s_max
    inv_s2 = np.where(svals > thresh, 1.0 / np.maximum(svals * svals, 1e-300), 0.0)
    diag_scaled = np.sum((vt.T ** 2) * inv_s2[None, :], axis=1)
    diag_cov = (diag_scaled / (col_norms * col_norms)) * scale
    return np.sqrt(np.maximum(diag_cov, 0.0))


# ---------------------------------------------------------------------------
# 1. 2D Gaussian IQ Classifier
# ---------------------------------------------------------------------------


def _cloud_elongation(iq: np.ndarray) -> float:
    """Covariance eigenvalue ratio sqrt(lambda_max / lambda_min) of an IQ cloud."""
    z = np.asarray(iq, dtype=complex).ravel()
    n = len(z)
    if n < 5:
        return 1.0
    pts = np.vstack([z.real - float(np.mean(z.real)), z.imag - float(np.mean(z.imag))])
    cov = np.cov(pts)
    eigvals = np.linalg.eigvalsh(cov)
    if eigvals[0] <= 1e-12:
        return 1.0 if eigvals[1] <= 1e-12 else 100.0
    ratio = math.sqrt(max(float(eigvals[1]), 0.0) / float(eigvals[0]))
    return min(ratio, 100.0)


def _isotropic_sigma(iq: np.ndarray) -> tuple[float, float, int]:
    """Return (sigma, variance, dof) for an isotropic 2D Gaussian cloud."""
    z = np.asarray(iq, dtype=complex).ravel()
    n = len(z)
    if n <= 1:
        return 0.0, 0.0, 0
    ddof = 1
    var_i = float(np.var(z.real, ddof=ddof))
    var_q = float(np.var(z.imag, ddof=ddof))
    var = 0.5 * (var_i + var_q)
    return math.sqrt(max(var, 0.0)), max(var, 0.0), n - ddof


def fit_iq_classifier(iq0: np.ndarray, iq1: np.ndarray) -> dict[str, Any]:
    """Fit a per-qubit 2D isotropic Gaussian IQ classifier from |0> and |1> clouds.

    Returns a JSON-friendly dict containing centers, spreads, SNR, elongation ratios,
    degeneracy guard flag, and anomaly flags.
    """
    z0 = np.asarray(iq0, dtype=complex).ravel()
    z1 = np.asarray(iq1, dtype=complex).ravel()
    if len(z0) == 0 or len(z1) == 0:
        raise ValueError("iq0 and iq1 must be non-empty arrays")

    c0 = complex(np.mean(z0))
    c1 = complex(np.mean(z1))
    diff = c1 - c0
    sep = float(abs(diff))

    sigma0, var0, dof0 = _isotropic_sigma(z0)
    sigma1, var1, dof1 = _isotropic_sigma(z1)
    total_dof = dof0 + dof1
    if total_dof > 0:
        pooled_var = (dof0 * var0 + dof1 * var1) / total_dof
    else:
        pooled_var = 0.0
    sigma = math.sqrt(max(pooled_var, 0.0))

    elong0 = _cloud_elongation(z0)
    elong1 = _cloud_elongation(z1)

    # If the |1> calibration cloud is elongated or much broader than |0> (e.g., due to an
    # off-resonant coarse pi-pulse leaving partial |0> population), run fixed-c0 2-component
    # EM to separate the true |1> cluster from |0> contamination without extra queries.
    em_separated = False
    step3_p_excited = 1.0
    if len(z1) >= 20 and sigma0 > 1e-12 and (elong1 > 1.55 or (sigma1 / sigma0) > 1.35):
        dists0 = np.abs(z1 - c0)
        far_thresh = float(np.quantile(dists0, 0.70))
        far_pts = z1[dists0 >= far_thresh]
        if len(far_pts) >= 5:
            c1_em = complex(np.mean(far_pts))
            pi1 = 0.5
            inv_2var0 = 1.0 / (2.0 * sigma0 * sigma0)
            for _ in range(30):
                d0_sq = (z1.real - c0.real) ** 2 + (z1.imag - c0.imag) ** 2
                d1_sq = (z1.real - c1_em.real) ** 2 + (z1.imag - c1_em.imag) ** 2
                ll0 = -d0_sq * inv_2var0 + math.log(max(1.0 - pi1, 1e-6))
                ll1 = -d1_sq * inv_2var0 + math.log(max(pi1, 1e-6))
                diff_ll = np.clip(ll0 - ll1, -50.0, 50.0)
                w1 = 1.0 / (1.0 + np.exp(diff_ll))
                w_sum = float(np.sum(w1))
                if w_sum < 5.0:
                    break
                pi1 = float(np.clip(w_sum / len(z1), 0.05, 0.99))
                c1_em = complex(np.sum(w1 * z1) / w_sum)

            # Evaluate both component-0 (|0> contamination) and component-1 (|1> cloud) after EM
            d1_sq_final = (z1.real - c1_em.real) ** 2 + (z1.imag - c1_em.imag) ** 2
            w_sum = float(np.sum(w1))
            sigma1_em = (
                math.sqrt(max(0.5 * float(np.sum(w1 * d1_sq_final)) / max(w_sum, 1.0), 0.0))
                if w_sum >= 5.0
                else sigma1
            )
            w0 = 1.0 - w1
            w0_sum = float(np.sum(w0))
            if w0_sum >= 5.0:
                c0_em = complex(np.sum(w0 * z1) / w0_sum)
                c0_em_shift = float(abs(c0_em - c0))
                d0_sq_final = (z1.real - c0_em.real) ** 2 + (z1.imag - c0_em.imag) ** 2
                sigma0_em = math.sqrt(max(0.5 * float(np.sum(w0 * d0_sq_final)) / w0_sum, 0.0))
            else:
                c0_em_shift = float("inf")
                sigma0_em = float("inf")

            sep_em = float(abs(c1_em - c0))
            if (
                pi1 < 0.92
                and w0_sum >= 5.0
                and sigma0_em < 1.5 * sigma0
                and c0_em_shift < 1.2 * sigma0
                and sep_em > 1.15 * sep
                and sep_em > 2.5 * sigma0
                and sigma1_em < 0.85 * sigma1
            ):
                em_separated = True
                step3_p_excited = pi1
                c1 = c1_em
                diff = c1 - c0
                sep = sep_em
                sigma1 = sigma1_em
                var1_em = sigma1_em * sigma1_em
                eff_dof1 = max(w_sum - 1.0, 1.0)
                sigma = math.sqrt(max((dof0 * var0 + eff_dof1 * var1_em) / (dof0 + eff_dof1), 0.0))

    degenerate = bool((sep < 1e-9) or (sigma < 1e-12))
    if sep < 1e-9:
        snr = 0.0
        unit_i, unit_q = 1.0, 0.0
    elif sigma < 1e-12:
        snr = 1e6
        unit_i, unit_q = float(diff.real / sep), float(diff.imag / sep)
    else:
        snr = float(sep / sigma)
        unit_i, unit_q = float(diff.real / sep), float(diff.imag / sep)

    anomalies: list[str] = []
    if degenerate:
        anomalies.append("degenerate_iq_clouds")
    elif snr < 1.5:
        anomalies.append(f"low_readout_snr ({snr:.2f})")
    if elong0 > 1.6:
        anomalies.append(f"ground_cloud_elongated ({elong0:.2f}): possible thermal population")
    if em_separated:
        anomalies.append(
            f"excited_baseline_partial_excitation (p_exc={step3_p_excited:.2f}, raw_elong={elong1:.2f}; EM-separated |1> center)"
        )
    else:
        if elong1 > 1.6:
            anomalies.append(
                f"excited_cloud_elongated ({elong1:.2f}): possible |2> leakage or imperfect pi-pulse"
            )
        if sigma0 > 1e-12 and (sigma1 / sigma0) > 1.6:
            anomalies.append(
                f"excited_cloud_broader_than_ground (ratio={sigma1 / sigma0:.2f}): possible decay/leakage"
            )

    return {
        "c0_i": float(c0.real),
        "c0_q": float(c0.imag),
        "c1_i": float(c1.real),
        "c1_q": float(c1.imag),
        "unit_i": unit_i,
        "unit_q": unit_q,
        "sep": sep,
        "sigma": sigma,
        "sigma0": sigma0,
        "sigma1": sigma1,
        "snr": snr,
        "elongation_0": elong0,
        "elongation_1": elong1,
        "em_separated": em_separated,
        "step3_p_excited": step3_p_excited,
        "n0": int(len(z0)),
        "n1": int(len(z1)),
        "degenerate": degenerate,
        "anomalies": anomalies,
    }


def project_iq(iq: np.ndarray, clf: dict[str, Any]) -> np.ndarray:
    """Project complex IQ points onto the |0> -> |1> axis so c0 -> 0.0 and c1 -> 1.0."""
    z = np.asarray(iq, dtype=complex)
    sep = float(clf["sep"])
    if sep < 1e-9:
        return np.zeros(z.shape, dtype=float)
    c0 = complex(float(clf["c0_i"]), float(clf["c0_q"]))
    c1 = complex(float(clf["c1_i"]), float(clf["c1_q"]))
    diff = c1 - c0
    proj = ((z - c0) * np.conj(diff)).real / (sep * sep)
    return np.asarray(proj, dtype=float)


def classify_iq(iq: np.ndarray, clf: dict[str, Any]) -> dict[str, Any]:
    """Classify complex IQ shots using both linear projection and hard nearest-center decision.

    `p1` uses the unbiased linear projection estimator (`p1_proj`), which remains unbiased
    across all readout SNRs; `p1_hard` provides the hard-thresholded P(|1>) fraction.
    """
    z = np.asarray(iq, dtype=complex).ravel()
    n = len(z)
    if n == 0:
        raise ValueError("iq array must be non-empty")

    if float(clf["sep"]) < 1e-9:
        return {
            "states": np.zeros(n, dtype=int),
            "shots": n,
            "p1_hard": 0.5,
            "p1_hard_se": 0.5,
            "p1_proj": 0.5,
            "p1_proj_se": 0.5,
            "p1": 0.5,
            "p1_se": 0.5,
        }

    proj = project_iq(z, clf)
    states = (proj > 0.5).astype(int)
    p1_hard = float(np.mean(states))
    p1_hard_se = float(math.sqrt(max(p1_hard * (1.0 - p1_hard), 1.0 / (4.0 * n)) / n))

    p1_proj = float(np.mean(proj))
    if n > 1:
        p1_proj_se = float(np.std(proj, ddof=1) / math.sqrt(n))
    else:
        p1_proj_se = float(clf["sigma"] / max(float(clf["sep"]), 1e-9))
    p1_proj_se = max(p1_proj_se, 1.0 / (2.0 * n))

    return {
        "states": states,
        "shots": n,
        "p1_hard": p1_hard,
        "p1_hard_se": p1_hard_se,
        "p1_proj": p1_proj,
        "p1_proj_se": p1_proj_se,
        "p1": p1_proj,
        "p1_se": p1_proj_se,
    }


# ---------------------------------------------------------------------------
# 2. Coarse Rabi Fit (from raw IQ before |1> center is known)
# ---------------------------------------------------------------------------


def fit_rabi_cosine(
    amplitudes: Sequence[float],
    iq_means: Sequence[complex],
    *,
    iq0_center: complex | None = None,
    sigma0: float | None = None,
    shots: int = 100,
    min_pi_amp: float = 0.08,
    max_pi_amp: float = 1.6,
) -> dict[str, Any]:
    """Fit a coarse Rabi oscillation y(a) = C - A*cos(omega*a) from raw mean IQ points.

    Projects the 2D IQ trajectory onto the principal axis of variation (anchored at |0>
    when `iq0_center` is provided) so no |1> classifier is needed yet. Detects flat/detuned
    qubits via `is_flat`.
    """
    amps = np.asarray(amplitudes, dtype=float).ravel()
    z = np.asarray(iq_means, dtype=complex).ravel()
    if len(amps) != len(z) or len(amps) < 3:
        raise ValueError("amplitudes and iq_means must have the same length (>= 3)")

    if iq0_center is not None:
        c0 = complex(iq0_center)
        v = z - c0
        V = np.column_stack([v.real, v.imag])
        _, _, vt = np.linalg.svd(V, full_matrices=False)
        axis = vt[0]
        raw_proj = V @ axis
        if abs(float(np.min(raw_proj))) > abs(float(np.max(raw_proj))):
            axis = -axis
            raw_proj = -raw_proj
        max_disp = float(np.max(np.abs(v)))

        # Include a=0 anchor from |0> baseline (Step 1 has higher shot count)
        a_fit = np.concatenate([[0.0], amps])
        proj_fit = np.concatenate([[0.0], raw_proj])
        weights = np.concatenate([[1.5], np.ones(len(amps), dtype=float)])
    else:
        mean_z = complex(np.mean(z))
        V = np.column_stack([z.real - mean_z.real, z.imag - mean_z.imag])
        _, _, vt = np.linalg.svd(V, full_matrices=False)
        axis = vt[0]
        raw_proj = V @ axis
        min_idx = int(np.argmin(amps))
        if raw_proj[min_idx] > float(np.median(raw_proj)):
            axis = -axis
            raw_proj = -raw_proj
        raw_proj = raw_proj - float(np.min(raw_proj))
        max_disp = float(np.max(raw_proj) - np.min(raw_proj))
        a_fit = amps
        proj_fit = raw_proj
        weights = np.ones(len(amps), dtype=float)

    scale = max(float(np.max(proj_fit) - np.min(proj_fit)), 1e-12)
    y_fit = proj_fit / scale

    # Determine unaliased frequency grid bounds
    diffs = np.diff(np.sort(a_fit))
    pos_diffs = diffs[diffs > 1e-9]
    min_da = float(np.min(pos_diffs)) if len(pos_diffs) else 0.125
    omega_min = math.pi / max_pi_amp
    omega_nyq = math.pi / min_da
    omega_max = min(math.pi / min_pi_amp, 0.94 * omega_nyq)
    if omega_max <= omega_min:
        omega_max = omega_min * 4.0

    omega_grid = np.linspace(omega_min, omega_max, 600)
    best_sse = float("inf")
    best_params = np.array([0.5, 0.5, math.pi / 0.5], dtype=float)

    w2 = weights * weights
    for om in omega_grid:
        c_vec = -np.cos(om * a_fit)
        X = np.column_stack([np.ones_like(a_fit), c_vec])
        Xw = X * weights[:, None]
        yw = y_fit * weights
        try:
            theta, _, _, _ = np.linalg.lstsq(Xw, yw, rcond=None)
        except np.linalg.LinAlgError:
            continue
        C_cand, A_cand = float(theta[0]), float(theta[1])
        if A_cand <= 0.0:
            continue
        pred = C_cand - A_cand * np.cos(om * a_fit)
        res = pred - y_fit
        # Gentle soft prior that y(0) = C - A stays near 0
        sse = float(np.sum(w2 * res * res)) + 0.25 * (C_cand - A_cand) ** 2
        if sse < best_sse:
            best_sse = sse
            best_params = np.array([C_cand, A_cand, float(om)], dtype=float)

    def _res_and_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        C_v, A_v, om_v = float(p[0]), float(p[1]), float(p[2])
        cos_t = np.cos(om_v * a_fit)
        sin_t = np.sin(om_v * a_fit)
        pred = C_v - A_v * cos_t
        r = (pred - y_fit) * weights
        J = np.column_stack(
            [
                weights,
                -cos_t * weights,
                (A_v * a_fit * sin_t) * weights,
            ]
        )
        return r, J

    lower = np.array([-0.5, 0.0, omega_min], dtype=float)
    upper = np.array([1.5, 1.5, omega_max], dtype=float)
    p_opt, r_opt, _, _ = _lm_fit(_res_and_jac, best_params, lower, upper)
    C_opt, A_opt, om_opt = float(p_opt[0]), float(p_opt[1]), float(p_opt[2])

    pred_norm = C_opt - A_opt * np.cos(om_opt * a_fit)
    rmse_norm = float(math.sqrt(np.mean((pred_norm - y_fit) ** 2)))
    ss_res = float(np.sum((pred_norm - y_fit) ** 2))
    ss_tot = float(np.sum((y_fit - np.mean(y_fit)) ** 2))
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 0.0

    contrast_iq = float(2.0 * A_opt * scale)
    if sigma0 is not None and sigma0 > 0.0:
        noise_se = float(sigma0) / math.sqrt(max(shots, 1))
        disp_snr = float(max_disp / max(noise_se, 1e-12))
        contrast_snr = float(contrast_iq / max(noise_se, 1e-12))
        is_flat = bool((disp_snr < 5.0) or (contrast_snr < 4.5))
    else:
        disp_snr = float(max_disp / max(rmse_norm * scale, 1e-12))
        contrast_snr = float((2.0 * A_opt) / max(rmse_norm, 1e-9))
        is_flat = bool((max_disp < 1e-6) or (r_squared < 0.25 and contrast_snr < 4.0))

    raw_pi_amp = math.pi / om_opt
    raw_pi2_amp = math.pi / (2.0 * om_opt)
    if is_flat or not math.isfinite(raw_pi_amp):
        pi_amp = 0.5
        pi2_amp = 0.25
        clamped = False
    else:
        pi_amp = float(np.clip(raw_pi_amp, 0.01, 1.0))
        pi2_amp = float(np.clip(raw_pi2_amp, 0.005, 1.0))
        clamped = bool(raw_pi_amp < 0.01 or raw_pi_amp > 1.0)

    return {
        "pi_amp": pi_amp,
        "pi2_amp": pi2_amp,
        "raw_pi_amp": float(raw_pi_amp),
        "omega": om_opt,
        "offset": C_opt,
        "amplitude": A_opt,
        "contrast": float(2.0 * A_opt),
        "contrast_iq": contrast_iq,
        "max_disp": max_disp,
        "disp_snr": disp_snr,
        "contrast_snr": contrast_snr,
        "r_squared": float(r_squared),
        "rmse": rmse_norm,
        "clamped": clamped,
        "is_flat": is_flat,
        "principal_axis": [float(axis[0]), float(axis[1])],
        "projected_values": [float(v) for v in raw_proj],
    }


# ---------------------------------------------------------------------------
# 3. Coarse Frequency Search Peak Fit (adaptive Step 2b)
# ---------------------------------------------------------------------------


def fit_freq_peak(
    frequencies_ghz: Sequence[float],
    iq_means: Sequence[complex],
    *,
    iq0_center: complex | None = None,
    sigma0: float | None = None,
    shots: int = 100,
) -> dict[str, Any]:
    """Find the peak excitation frequency from IQ distance to |0> baseline."""
    freqs = np.asarray(frequencies_ghz, dtype=float).ravel()
    z = np.asarray(iq_means, dtype=complex).ravel()
    if len(freqs) != len(z) or len(freqs) < 3:
        raise ValueError("frequencies_ghz and iq_means must have the same length (>= 3)")

    if iq0_center is not None:
        c0 = complex(iq0_center)
    else:
        c0 = complex(float(np.median(z.real)), float(np.median(z.imag)))

    dists = np.abs(z - c0)
    idx_max = int(np.argmax(dists))
    best_freq = float(freqs[idx_max])

    # 3-point quadratic interpolation around interior peak
    if 0 < idx_max < len(freqs) - 1:
        f_sub = freqs[idx_max - 1 : idx_max + 2]
        d_sub = dists[idx_max - 1 : idx_max + 2]
        if len(np.unique(f_sub)) == 3:
            f_shift = f_sub - f_sub[1]
            coeffs = np.polyfit(f_shift, d_sub, 2)
            a_q, b_q = float(coeffs[0]), float(coeffs[1])
            if a_q < -1e-12:
                df_v = -b_q / (2.0 * a_q)
                f_v = float(f_sub[1] + df_v)
                f_lo, f_hi = float(min(f_sub[0], f_sub[2])), float(max(f_sub[0], f_sub[2]))
                if f_lo <= f_v <= f_hi:
                    best_freq = f_v

    peak_disp = float(dists[idx_max])
    baseline_disp = float(np.median(dists))
    if sigma0 is not None and sigma0 > 0.0:
        noise_se = float(sigma0) / math.sqrt(max(shots, 1))
        peak_snr = float(peak_disp / max(noise_se, 1e-12))
        found_peak = bool(peak_snr > 5.0)
    else:
        peak_snr = float(peak_disp / max(baseline_disp, 1e-9))
        found_peak = bool(peak_disp > 2.5 * max(baseline_disp, 1e-9))

    return {
        "best_freq_ghz": best_freq,
        "peak_index": idx_max,
        "peak_disp": peak_disp,
        "baseline_disp": baseline_disp,
        "peak_snr": peak_snr,
        "found_peak": found_peak,
        "distances": [float(d) for d in dists],
    }


# ---------------------------------------------------------------------------
# 4. Anti-Aliased Quadrature Ramsey Fit (Handout §3.2)
# ---------------------------------------------------------------------------


def _unwrap_multiscale_phase(
    t_ns: np.ndarray,
    Z: np.ndarray,
    sigma_s: np.ndarray,
) -> tuple[float, float, list[float], list[int]]:
    """Bootstrap unwrapped phases from shortest to longest delay for non-uniform grids.

    Returns (df_ghz_est, theta0_est, unwrapped_phases_all, valid_indices).
    """
    order = np.argsort(t_ns)
    t_s = t_ns[order]
    Z_s = Z[order]
    sig_s = sigma_s[order]

    mags = np.abs(Z_s)
    wrapped = np.angle(Z_s)
    valid = [i for i in range(len(t_s)) if mags[i] > max(0.16, 2.2 * float(sig_s[i]))]
    if len(valid) < 2:
        valid = list(range(min(2, len(t_s))))

    unwrapped_valid: list[float] = []
    t_valid: list[float] = []
    w_valid: list[float] = []

    for pos, idx in enumerate(valid):
        phi = float(wrapped[idx])
        tk = float(t_s[idx])
        # Phase variance ~ (sigma_s / mag)^2
        phi_se = float(sig_s[idx]) / max(float(mags[idx]), 0.05)
        wk = 1.0 / max(phi_se * phi_se, 1e-6)

        if pos == 0:
            unwrapped_valid.append(phi)
        elif pos == 1:
            dphi = float(_wrap_pi(phi - unwrapped_valid[0]))
            unwrapped_valid.append(unwrapped_valid[0] + dphi)
        else:
            # Predict phase at tk using weighted linear regression of previous valid points
            tv = np.asarray(t_valid, dtype=float)
            pv = np.asarray(unwrapped_valid, dtype=float)
            wv = np.asarray(w_valid, dtype=float)
            X = np.column_stack([np.ones_like(tv), tv])
            sw = np.sqrt(wv)
            beta, _, _, _ = np.linalg.lstsq(X * sw[:, None], pv * sw, rcond=None)
            pred = float(beta[0] + beta[1] * tk)
            unwrapped_valid.append(pred + float(_wrap_pi(phi - pred)))

        t_valid.append(tk)
        w_valid.append(wk)

    tv = np.asarray(t_valid, dtype=float)
    pv = np.asarray(unwrapped_valid, dtype=float)
    wv = np.asarray(w_valid, dtype=float)
    X = np.column_stack([np.ones_like(tv), tv])
    sw = np.sqrt(wv)
    beta, _, _, _ = np.linalg.lstsq(X * sw[:, None], pv * sw, rcond=None)
    theta0_est = float(beta[0])
    omega_est = float(beta[1])
    df_ghz_est = omega_est / (2.0 * math.pi)

    # Produce full unwrapped array in original input order
    unwrapped_all = np.zeros(len(t_ns), dtype=float)
    for k, orig_idx in enumerate(order):
        pred = theta0_est + omega_est * float(t_s[k])
        unwrapped_all[orig_idx] = pred + float(_wrap_pi(float(wrapped[k]) - pred))

    return df_ghz_est, theta0_est, [float(x) for x in unwrapped_all], [int(order[i]) for i in valid]


def fit_quadrature_ramsey(
    idle_ns: Sequence[float],
    p1_x: Sequence[float],
    p1_y: Sequence[float],
    f_drive_ghz: float,
    *,
    p1_x_se: Sequence[float] | None = None,
    p1_y_se: Sequence[float] | None = None,
    shots: int = 100,
) -> dict[str, Any]:
    """Fit anti-aliased quadrature Ramsey fringes under Handout §3.2 sign conventions.

    Uses both quadrature measurements (second pulse phase 0 for X, pi/2 for Y):
      s_X(t) = 2*P_1^(X)(t) - 1 =  A * exp(-t/T2) * cos(2*pi*df*t + theta0)
      s_Y(t) = 2*P_1^(Y)(t) - 1 = -A * exp(-t/T2) * sin(2*pi*df*t + theta0)
      Z(t)   = s_X(t) - 1j*s_Y(t) = A * exp(-t/T2) * exp(+1j*(2*pi*df*t + theta0))
    where df = f_q - f_drive_ghz, so freq_ghz = f_drive_ghz + df.
    """
    t_ns = np.asarray(idle_ns, dtype=float).ravel()
    px = np.asarray(p1_x, dtype=float).ravel()
    py = np.asarray(p1_y, dtype=float).ravel()
    n = len(t_ns)
    if not (n == len(px) == len(py)) or n < 3:
        raise ValueError("idle_ns, p1_x, and p1_y must have the same length (>= 3)")

    s_x = 2.0 * px - 1.0
    s_y = 2.0 * py - 1.0
    Z = s_x - 1j * s_y

    default_se = 1.0 / math.sqrt(max(shots, 1))
    if p1_x_se is not None:
        se_x = np.maximum(2.0 * np.asarray(p1_x_se, dtype=float).ravel(), 1e-3)
    else:
        se_x = np.full(n, default_se, dtype=float)
    if p1_y_se is not None:
        se_y = np.maximum(2.0 * np.asarray(p1_y_se, dtype=float).ravel(), 1e-3)
    else:
        se_y = np.full(n, default_se, dtype=float)
    se_avg = np.sqrt(0.5 * (se_x * se_x + se_y * se_y))

    # 1. Estimate initial envelope (A0, T2_0) from |Z(t) - b0*(1-1j)| (using rough DC estimate)
    b0_rough = float(np.clip(0.5 * (np.mean(s_x) + np.mean(s_y)), -0.9, 0.9))
    mags = np.abs((s_x - b0_rough) - 1j * (s_y - b0_rough))
    t2_grid = np.geomspace(50.0, 200000.0, 250)
    best_env_sse = float("inf")
    t2_init = 5000.0
    a_init = max(float(mags[int(np.argmin(t_ns))]), 0.3)
    for t2_cand in t2_grid:
        g = np.exp(-t_ns / t2_cand)
        denom = float(np.dot(g, g))
        if denom < 1e-12:
            continue
        a_cand = float(np.clip(np.dot(mags, g) / denom, 0.02, 1.5))
        sse = float(np.sum((mags - a_cand * g) ** 2))
        if sse < best_env_sse:
            best_env_sse = sse
            t2_init = float(t2_cand)
            a_init = a_cand

    # 2. Anti-aliased frequency initialization:
    #    Global vectorized 3-parameter linear-projection scan over [-f_nyq, +f_nyq]
    #    fitting s_X = b0 + a_c*g*cos - a_s*g*sin, s_Y = b0 - a_c*g*sin - a_s*g*cos exactly!
    t_sorted = np.sort(t_ns)
    dt_pos = np.diff(t_sorted)
    dt_pos = dt_pos[dt_pos > 1e-9]
    dt_min = float(np.min(dt_pos)) if len(dt_pos) else 10.0
    f_nyq_ghz = 0.5 / dt_min  # 0.050 GHz (50 MHz) for 10 ns minimum spacing

    n_grid = max(8001, int(math.ceil(2.0 * f_nyq_ghz / 1e-5)) + 1)
    n_grid = min(n_grid, 20001)
    df_grid = np.linspace(-f_nyq_ghz, f_nyq_ghz, n_grid)

    w_xy = np.concatenate([1.0 / (se_x * se_x), 1.0 / (se_y * se_y)])
    y_xy = np.concatenate([s_x, s_y])
    w_sum = float(np.sum(w_xy))
    y_mean = float(np.sum(w_xy * y_xy) / max(w_sum, 1e-12))
    y_tilde = y_xy - y_mean
    wy_tilde = w_xy * y_tilde

    g0 = np.exp(-t_ns / t2_init)
    ang_mat = 2.0 * math.pi * np.outer(df_grid, t_ns)  # (G, n)
    cos_mat = np.cos(ang_mat) * g0[None, :]
    sin_mat = np.sin(ang_mat) * g0[None, :]
    vc = np.hstack([cos_mat, -sin_mat])   # (G, 2n)
    vs = np.hstack([-sin_mat, -cos_mat])  # (G, 2n)

    # Orthogonalize vc and vs against constant DC offset vector u = [1, ..., 1]
    vc_mean = (vc @ w_xy) / max(w_sum, 1e-12)
    vs_mean = (vs @ w_xy) / max(w_sum, 1e-12)
    vc_t = vc - vc_mean[:, None]
    vs_t = vs - vs_mean[:, None]

    # Exact 2x2 weighted normal equations for (a_c, a_s) at every df on the grid
    g11 = np.sum(vc_t * vc_t * w_xy[None, :], axis=1)
    g22 = np.sum(vs_t * vs_t * w_xy[None, :], axis=1)
    g12 = np.sum(vc_t * vs_t * w_xy[None, :], axis=1)
    r1 = vc_t @ wy_tilde
    r2 = vs_t @ wy_tilde

    det = np.maximum(g11 * g22 - g12 * g12, 1e-18)
    ac_grid = (g22 * r1 - g12 * r2) / det
    as_grid = (-g12 * r1 + g11 * r2) / det
    # Reduction in weighted SSE = r1*ac + r2*as
    explained = ac_grid * r1 + as_grid * r2
    best_mf_idx = int(np.argmax(explained))

    df_mf = float(df_grid[best_mf_idx])
    ac_mf = float(ac_grid[best_mf_idx])
    as_mf = float(as_grid[best_mf_idx])
    b0_mf = float(
        np.clip(
            y_mean - ac_mf * float(vc_mean[best_mf_idx]) - as_mf * float(vs_mean[best_mf_idx]),
            -0.95,
            0.95,
        )
    )
    a_mf = float(np.clip(math.hypot(ac_mf, as_mf), 0.02, 1.5))
    th0_mf = float(_wrap_pi(math.atan2(as_mf, ac_mf)))

    # Multi-scale sequential phase unwrapping on DC-removed signal (diagnostic + secondary seed)
    Z_dc_removed = (s_x - b0_mf) - 1j * (s_y - b0_mf)
    df_unwrap, th0_unwrap, unwrapped_phases, valid_indices = _unwrap_multiscale_phase(
        t_ns, Z_dc_removed, se_avg
    )
    th0_unwrap = float(_wrap_pi(th0_unwrap))

    # 3. Joint nonlinear LM fit in well-conditioned O(1) natural units:
    #    p = [df_mhz, th0_rad, A, gamma2_per_us, b0], with t_us = t_ns / 1000.0
    #    and T2* (us) = 1 / gamma2_per_us.
    t_us = t_ns / 1000.0
    f_nyq_mhz = f_nyq_ghz * 1000.0
    two_pi_t_us = 2.0 * math.pi * t_us
    ones = np.ones_like(t_us)

    def _joint_res_and_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        df_m, th0_v, a_v, gam_v, b0_v = (
            float(p[0]),
            float(p[1]),
            float(p[2]),
            float(p[3]),
            float(p[4]),
        )
        env = np.exp(-gam_v * t_us)
        ang = two_pi_t_us * df_m + th0_v
        cos_a = np.cos(ang)
        sin_a = np.sin(ang)

        pred_x = b0_v + a_v * env * cos_a
        pred_y = b0_v - a_v * env * sin_a

        rx = (pred_x - s_x) / se_x
        ry = (pred_y - s_y) / se_y
        r = np.concatenate([rx, ry])

        # Analytical derivatives w.r.t. [df_mhz, th0_rad, A, gamma2_per_us, b0]
        dpx_ddf = -a_v * env * sin_a * two_pi_t_us
        dpx_dth0 = -a_v * env * sin_a
        dpx_da = env * cos_a
        dpx_dgam = -a_v * t_us * env * cos_a

        dpy_ddf = -a_v * env * cos_a * two_pi_t_us
        dpy_dth0 = -a_v * env * cos_a
        dpy_da = -env * sin_a
        dpy_dgam = a_v * t_us * env * sin_a

        Jx = np.column_stack([dpx_ddf, dpx_dth0, dpx_da, dpx_dgam, ones]) / se_x[:, None]
        Jy = np.column_stack([dpy_ddf, dpy_dth0, dpy_da, dpy_dgam, ones]) / se_y[:, None]
        J = np.vstack([Jx, Jy])
        return r, J

    gamma2_min = 1.0 / 500.0  # T2 <= 500 us
    gamma2_max = 1.0 / 0.02   # T2 >= 0.02 us (20 ns)
    gamma2_init = float(np.clip(1000.0 / t2_init, gamma2_min, gamma2_max))

    lower = np.array([-f_nyq_mhz, -4.0 * math.pi, 0.02, gamma2_min, -0.95], dtype=float)
    upper = np.array([f_nyq_mhz, 4.0 * math.pi, 1.5, gamma2_max, 0.95], dtype=float)

    candidates = [
        np.array([df_mf * 1000.0, th0_mf, a_mf, gamma2_init, b0_mf], dtype=float),
    ]
    if -f_nyq_ghz <= df_unwrap <= f_nyq_ghz:
        candidates.append(
            np.array([df_unwrap * 1000.0, th0_unwrap, a_mf, gamma2_init, b0_mf], dtype=float)
        )

    best_opt: tuple[np.ndarray, np.ndarray, np.ndarray, float] | None = None
    for p0 in candidates:
        p_opt, r_opt, J_opt, _ = _lm_fit(_joint_res_and_jac, p0, lower, upper)
        c_val = float(np.dot(r_opt, r_opt))
        if best_opt is None or c_val < best_opt[3]:
            best_opt = (p_opt, r_opt, J_opt, c_val)

    assert best_opt is not None
    p_opt, r_opt, J_opt, _ = best_opt
    errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=True)

    df_mhz_opt = float(p_opt[0])
    df_opt = df_mhz_opt / 1000.0
    th0_opt = float(_wrap_pi(float(p_opt[1])))
    a_opt = float(p_opt[2])
    gamma2_opt = float(p_opt[3])
    b0_opt = float(p_opt[4])

    t2_us = 1.0 / gamma2_opt
    t2_ns_opt = t2_us * 1000.0

    df_err_mhz = float(errs[0])
    df_err_ghz = df_err_mhz / 1000.0
    gamma2_err = float(errs[3])
    t2_err_us = float(gamma2_err / (gamma2_opt * gamma2_opt))

    # Compute unweighted RMSE on (s_X, s_Y) and compare exponential vs Gaussian envelope
    env_opt = np.exp(-gamma2_opt * t_us)
    ang_opt = two_pi_t_us * df_mhz_opt + th0_opt
    pred_x = b0_opt + a_opt * env_opt * np.cos(ang_opt)
    pred_y = b0_opt - a_opt * env_opt * np.sin(ang_opt)
    rmse = float(math.sqrt(0.5 * (np.mean((pred_x - s_x) ** 2) + np.mean((pred_y - s_y) ** 2))))
    mags_corr = np.abs((s_x - b0_opt) - 1j * (s_y - b0_opt))
    exp_env_rmse = float(math.sqrt(np.mean((mags_corr - a_opt * env_opt) ** 2)))

    # Quick Gaussian decay envelope fit |Z_corr(t)| = A_g * exp(-(t/T2g)^2) for anomaly comparison
    best_gauss_sse = float("inf")
    t2_gauss_ns = t2_ns_opt
    for t2g in t2_grid:
        gg = np.exp(-((t_ns / t2g) ** 2))
        denom_g = float(np.dot(gg, gg))
        if denom_g < 1e-12:
            continue
        ag = float(np.clip(np.dot(mags_corr, gg) / denom_g, 0.02, 1.5))
        sse_g = float(np.sum((mags_corr - ag * gg) ** 2))
        if sse_g < best_gauss_sse:
            best_gauss_sse = sse_g
            t2_gauss_ns = float(t2g)
    gauss_env_rmse = float(math.sqrt(best_gauss_sse / n))

    # Anomaly diagnostics
    anomalies: list[str] = []
    order = np.argsort(t_ns)
    mags_ord = mags_corr[order]
    mags_raw_ord = np.abs(Z)[order]
    se_ord = se_avg[order]
    for k in range(len(mags_ord) - 1):
        jump_corr = float(mags_ord[k + 1] - mags_ord[k])
        jump_raw = float(mags_raw_ord[k + 1] - mags_raw_ord[k])
        jump = max(jump_corr, jump_raw) if abs(b0_opt) < 0.35 else jump_corr
        thresh = max(0.22, 3.0 * math.sqrt(float(se_ord[k] ** 2 + se_ord[k + 1] ** 2)))
        if jump > thresh:
            anomalies.append(
                f"non_monotonic_envelope_possible_beating (revival +{jump:.2f} at t={t_ns[order[k + 1]]:.0f} ns)"
            )
            break
    if abs(df_opt) > 0.85 * f_nyq_ghz:
        anomalies.append(
            f"near_ramsey_nyquist_limit (|df|={abs(df_mhz_opt):.2f} MHz > 85% of {f_nyq_mhz:.1f} MHz Nyquist)"
        )
    if gauss_env_rmse < 0.7 * exp_env_rmse and exp_env_rmse > 0.05:
        anomalies.append(
            f"gaussian_decay_preferred (exp_rmse={exp_env_rmse:.3f} vs gauss_rmse={gauss_env_rmse:.3f})"
        )
    if rmse > 0.18:
        anomalies.append(f"high_ramsey_fit_rmse ({rmse:.3f})")
    t_max_us = float(np.max(t_us))
    if t2_us > 5.0 * max(t_max_us, 0.1):
        anomalies.append(f"t2_exceeds_window (T2={t2_us:.1f} us > 5x max_idle={t_max_us:.1f} us)")
    if t2_us < 0.5:
        anomalies.append(f"short_t2 ({t2_us:.3f} us)")

    return {
        "df_ghz": df_opt,
        "df_mhz": df_mhz_opt,
        "df_err_ghz": df_err_ghz,
        "df_err_mhz": df_err_mhz,
        "freq_ghz": float(f_drive_ghz + df_opt),
        "freq_err_ghz": df_err_ghz,
        "t2_us": t2_us,
        "t2_err_us": t2_err_us,
        "t2_gauss_us": t2_gauss_ns / 1000.0,
        "amplitude": a_opt,
        "offset_dc": b0_opt,
        "phase0_rad": th0_opt,
        "rmse": rmse,
        "exp_env_rmse": exp_env_rmse,
        "gauss_env_rmse": gauss_env_rmse,
        "unwrapped_phases_rad": unwrapped_phases,
        "valid_phase_indices": valid_indices,
        "anomalies": anomalies,
    }


# ---------------------------------------------------------------------------
# 5. Refined Resonant Rabi & Error-Amplified pi-Pulse Fit
# ---------------------------------------------------------------------------


def fit_refined_rabi(
    pulse_counts: Sequence[int],
    amplitudes: Sequence[float],
    p1: Sequence[float],
    *,
    init_pi_amp: float,
    p1_se: Sequence[float] | None = None,
    anchor_zero: bool = True,
) -> dict[str, Any]:
    """Fit P_1(k, a) = C - A * cos(k * pi * a / A_pi_true) to fine + error-amplified (3pi, 5pi) data."""
    k_arr = np.asarray(pulse_counts, dtype=float).ravel()
    a_arr = np.asarray(amplitudes, dtype=float).ravel()
    y_arr = np.asarray(p1, dtype=float).ravel()
    n = len(y_arr)
    if not (n == len(k_arr) == len(a_arr)) or n < 3:
        raise ValueError("pulse_counts, amplitudes, and p1 must have the same length (>= 3)")

    eff_area = k_arr * a_arr
    if p1_se is not None:
        se = np.maximum(np.asarray(p1_se, dtype=float).ravel(), 1e-3)
    else:
        se = np.full(n, 0.05, dtype=float)

    if anchor_zero:
        eff_fit = np.concatenate([[0.0], eff_area])
        y_fit = np.concatenate([[0.0], y_arr])
        se_fit = np.concatenate([[0.025], se])
    else:
        eff_fit = eff_area
        y_fit = y_arr
        se_fit = se

    inv_se = 1.0 / se_fit

    # Dense 1D grid search around init_pi_amp to avoid local minima from 3pi/5pi oscillations
    a_lo = max(0.01, 0.60 * float(init_pi_amp))
    a_hi = min(1.50, 1.65 * float(init_pi_amp))
    if a_hi <= a_lo:
        a_lo, a_hi = 0.01, 1.50
    grid = np.linspace(a_lo, a_hi, 1200)

    best_sse = float("inf")
    best_p0 = np.array([0.5, 0.5, float(np.clip(init_pi_amp, a_lo, a_hi))], dtype=float)
    for api_cand in grid:
        c_vec = -np.cos(math.pi * eff_fit / api_cand)
        X = np.column_stack([np.ones_like(eff_fit), c_vec]) * inv_se[:, None]
        yw = y_fit * inv_se
        try:
            theta, _, _, _ = np.linalg.lstsq(X, yw, rcond=None)
        except np.linalg.LinAlgError:
            continue
        C_c, A_c = float(theta[0]), float(theta[1])
        if A_c < 0.15 or A_c > 0.75 or C_c < 0.15 or C_c > 0.85:
            continue
        pred = C_c - A_c * np.cos(math.pi * eff_fit / api_cand)
        res = (pred - y_fit) * inv_se
        sse = float(np.dot(res, res))
        if sse < best_sse:
            best_sse = sse
            best_p0 = np.array([C_c, A_c, float(api_cand)], dtype=float)

    def _res_and_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        C_v, A_v, api_v = float(p[0]), float(p[1]), float(p[2])
        ang = math.pi * eff_fit / api_v
        cos_a = np.cos(ang)
        sin_a = np.sin(ang)
        pred = C_v - A_v * cos_a
        r = (pred - y_fit) * inv_se
        d_dapi = -A_v * sin_a * (math.pi * eff_fit / (api_v * api_v))
        J = np.column_stack([np.ones_like(eff_fit), -cos_a, d_dapi]) * inv_se[:, None]
        return r, J

    lower = np.array([0.1, 0.1, a_lo], dtype=float)
    upper = np.array([0.9, 0.8, a_hi], dtype=float)
    p_opt, r_opt, J_opt, _ = _lm_fit(_res_and_jac, best_p0, lower, upper)
    errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=True)

    C_opt, A_opt, raw_pi_amp = float(p_opt[0]), float(p_opt[1]), float(p_opt[2])
    pi_amp_err = float(errs[2])

    pred_data = C_opt - A_opt * np.cos(math.pi * eff_area / raw_pi_amp)
    rmse = float(math.sqrt(np.mean((pred_data - y_arr) ** 2)))

    pi_amp = float(np.clip(raw_pi_amp, 0.01, 1.0))
    pi2_amp = float(np.clip(0.5 * raw_pi_amp, 0.005, 1.0))

    anomalies: list[str] = []
    if raw_pi_amp > 1.0:
        anomalies.append(f"pi_amp_exceeds_hardware_max ({raw_pi_amp:.4f} > 1.0)")
    if rmse > 0.12:
        anomalies.append(f"high_refined_rabi_rmse ({rmse:.3f}): possible DRAG/leakage or decay")
    high_k_mask = k_arr >= 5
    if np.any(high_k_mask) and float(np.min(y_arr[high_k_mask])) < 0.70 and rmse > 0.08:
        anomalies.append("5pi_contrast_drop: possible leakage or fast decoherence")

    return {
        "pi_amp": pi_amp,
        "pi2_amp": pi2_amp,
        "raw_pi_amp": raw_pi_amp,
        "pi_amp_err": pi_amp_err,
        "offset": C_opt,
        "amplitude": A_opt,
        "contrast": float(2.0 * A_opt),
        "rmse": rmse,
        "anomalies": anomalies,
    }


# ---------------------------------------------------------------------------
# 6. Parallel T1 Exponential Decay Fit
# ---------------------------------------------------------------------------


def fit_t1_decay(
    idle_ns: Sequence[float],
    p1: Sequence[float],
    *,
    p1_se: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Fit T1 relaxation P_1(t) = A * exp(-t / T1) + B with Jacobian uncertainty & anomaly checks."""
    t_us = np.asarray(idle_ns, dtype=float).ravel() / 1000.0
    y = np.asarray(p1, dtype=float).ravel()
    n = len(t_us)
    if n != len(y) or n < 3:
        raise ValueError("idle_ns and p1 must have the same length (>= 3)")

    if p1_se is not None:
        se = np.maximum(np.asarray(p1_se, dtype=float).ravel(), 1e-3)
        is_weighted = True
    else:
        se = np.full(n, 0.05, dtype=float)
        is_weighted = False
    inv_se = 1.0 / se

    # Log-spaced grid initialization with exact linear least squares for (A, B)
    t1_grid = np.geomspace(0.1, 500.0, 300)
    best_sse = float("inf")
    best_p0 = np.array([0.9, 0.0, 25.0], dtype=float)
    for t1_cand in t1_grid:
        exp_t = np.exp(-t_us / t1_cand)
        X = np.column_stack([exp_t, np.ones_like(t_us)]) * inv_se[:, None]
        yw = y * inv_se
        try:
            theta, _, _, _ = np.linalg.lstsq(X, yw, rcond=None)
        except np.linalg.LinAlgError:
            continue
        A_c = float(np.clip(theta[0], 0.0, 1.2))
        B_c = float(np.clip(theta[1], -0.1, 0.5))
        pred = A_c * exp_t + B_c
        res = (pred - y) * inv_se
        sse = float(np.dot(res, res))
        if sse < best_sse:
            best_sse = sse
            best_p0 = np.array([A_c, B_c, float(t1_cand)], dtype=float)

    def _res_and_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        A_v, B_v, t1_v = float(p[0]), float(p[1]), float(p[2])
        exp_t = np.exp(-t_us / t1_v)
        pred = A_v * exp_t + B_v
        r = (pred - y) * inv_se
        J = (
            np.column_stack(
                [
                    exp_t,
                    np.ones_like(t_us),
                    A_v * (t_us / (t1_v * t1_v)) * exp_t,
                ]
            )
            * inv_se[:, None]
        )
        return r, J

    lower = np.array([0.0, -0.1, 0.1], dtype=float)
    upper = np.array([1.2, 0.5, 1000.0], dtype=float)
    p_opt, r_opt, J_opt, _ = _lm_fit(_res_and_jac, best_p0, lower, upper)
    errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=is_weighted)

    A_opt, B_opt, t1_opt = float(p_opt[0]), float(p_opt[1]), float(p_opt[2])
    t1_err = float(errs[2])

    pred = A_opt * np.exp(-t_us / t1_opt) + B_opt
    rmse = float(math.sqrt(np.mean((pred - y) ** 2)))
    ss_res = float(np.sum((pred - y) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 0.0

    anomalies: list[str] = []
    if B_opt > 0.12:
        anomalies.append(f"elevated_t1_offset (B={B_opt:.3f}): possible thermal equilibrium or pumping")
    if rmse > 0.08:
        anomalies.append(f"high_t1_rmse ({rmse:.3f}): possible non-exponential decay or leakage")
    t_max_us = float(np.max(t_us))
    if t1_opt > 3.0 * max(t_max_us, 1.0):
        anomalies.append(f"t1_exceeds_window (T1={t1_opt:.1f} us > 3x max_idle={t_max_us:.1f} us)")

    order = np.argsort(t_us)
    y_ord = y[order]
    se_ord = se[order]
    for k in range(n - 1):
        jump = float(y_ord[k + 1] - y_ord[k])
        thresh = max(0.15, 3.0 * math.sqrt(float(se_ord[k] ** 2 + se_ord[k + 1] ** 2)))
        if jump > thresh:
            anomalies.append(
                f"non_monotonic_t1_revival (+{jump:.2f} at t={t_us[order[k + 1]]:.1f} us): possible swap/coupling"
            )
            break

    return {
        "t1_us": t1_opt,
        "t1_err_us": t1_err,
        "amplitude": A_opt,
        "offset": B_opt,
        "rmse": rmse,
        "r_squared": float(r_squared),
        "anomalies": anomalies,
    }
