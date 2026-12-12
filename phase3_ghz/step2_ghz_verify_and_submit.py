"""Phase 3 Step 2 — Offline Digital Twin, Experimental Verification & Task Submission for `ghz5`.

Combines:
  1. Offline 5-qubit Lindblad digital twin (`--sim-only`, 0 Q — also runs automatically before any live call):
     - Builds our Alien-Aware Selective-CNOT `ghz5` circuit (~960 ns, ZERO CZ(0,3), ZERO Q0-Q3 ZZ scrambling).
     - Compares it directly against the naive Textbook 4-CZ star circuit on the calibrated 5-qubit chip model.
     - Sweeps selective CNOT duration T_sel offline (including ZZ +/- 0.25 MHz robustness).
     - Verifies the broadband 15 ns + ZZ-revival 5-qubit parity readout sequence offline.
     - Saves `ghz5_circuit.json` and `ghz5_sim_comparison.json` (0 Q).

  2. Optional live Z-population verification (`--verify-pop`, 1 query, 300 shots, ~2.4 Q):
     - Runs the exact `ghz5` sequence, measures all 5 qubits `[0,1,2,3,4]`, saves `ghz5_populations.json`
       (dashboard `experiment` format), and reports BOTH raw and Q0-readout-mitigated bitstring probabilities.

  3. Optional live 5-qubit parity coherence verification (`--verify-parity`, 6 queries, 100 shots, ~5.2 Q):
     - Runs 6 parity tomography phases `phi_m = 2*pi*m / 30` using broadband 15 ns hub pulses + ZZ-revival idle
       so +20.1 MHz Q0-Q3 static ZZ does not scramble the parity readout.
     - Saves `ghz5_parity.json` (dashboard `sweep` format) and `ghz5_verify_summary.json`.

  4. Optional `ghz5` task submission (`--submit`, OFF by default, 5.0 Q):
     - Strictly guarded by `--dry-run`, `--max-q`, server cap, and `[y/N]` prompt (unless `--yes`).
     - Calls `dev.submit_task("ghz5", ops)` and saves `task_ghz5_q<N>.json` in exact
       `dashboard/parser.py` Case 5 (`task_submission`) format.

Uses ONLY Python standard library + NumPy (+ optional python-dotenv / certifi).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import math
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from phase1.analysis import classify_iq
from phase1.storage import (
    load_experiment,
    save_json_atomic,
    save_single_experiment,
    sanitize_for_json,
)
from phase2.common import (
    ALL_QUBITS,
    DEFAULT_Q3_RECAL,
    DEFAULT_SUMMARY,
    DEFAULT_ZZ_SUMMARY,
    collect_query_numbers,
    get_resume_split,
    init_device,
    load_calibrated_params,
    load_json,
    pt_iq,
    resolve_path,
    run_sweep_specs,
    validate_shots,
)
from phase3_ghz.simulator import (
    CAL_PULSE_NS,
    DEFAULT_ENTANGLE_ORDER,
    DEFAULT_PARITY_SPOKE_PULSE_NS,
    DEFAULT_SPOKE_PULSE_NS,
    DIM,
    N_QUBITS,
    ChipModel,
    bitstring_of,
    build_parity_readout_ops,
    build_selective_cnot_ghz5_ops,
    build_textbook_4cz_ghz5_ops,
    ghz5_fidelity,
    optimize_selective_pulse_duration,
    simulate_ops,
    simulate_parity_sweep,
)
from qhack_client import ConnectionLost, Device, QHackError, Result

DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/run_01/step2_ghz5")
DEFAULT_COHERENCE_SUMMARY = Path("results/phase2/run_01/step3_coherence_long/coherence_summary.json")
DEFAULT_CZ_TOPOLOGY = Path("results/phase2/run_01/step1_cz_topology/cz_topology_summary.json")
DEFAULT_QUICK_CONFIRM = Path("results/phase2/run_01/step8_quick_confirm/quick_confirm_summary.json")
DEFAULT_CAL_SUMMARY = Path("results/phase3_ghz/run_01/step1_cz_cnot_cal/cz_cnot_cal_summary.json")
DEFAULT_MAX_Q = 15.0
TASK_SUBMIT_COST_Q = 5.0
N_PARITY_PHASES = 6


def _extract_bitstrings_from_result(
    res: Result,
    params: Mapping[int, Mapping[str, Any]],
) -> np.ndarray:
    """Hard-classify all 5 qubits shot-by-shot into integer bit-array of shape (5, shots)."""
    n_shots = int(res.shots)
    bits = np.zeros((N_QUBITS, n_shots), dtype=np.int64)
    for q in ALL_QUBITS:
        clf_out = classify_iq(res[q], params[q]["clf"])
        bits[q, :] = np.asarray(clf_out["states"], dtype=np.int64)
    return bits


def mitigate_q0_populations(
    raw_probs: np.ndarray,
    *,
    p0_given_1: float = 0.174,
    p1_given_0: float = 0.0226,
) -> np.ndarray:
    """Invert Q0's 2x2 single-qubit readout assignment matrix across all 16 (Q1,Q2,Q3,Q4) patterns.

    For each 4-qubit spoke+Q3 pattern x in 0..15:
        [P_raw(0, x)]   [1 - e10   e01    ] [P_true(0, x)]
        [P_raw(1, x)] = [e10       1 - e01] [P_true(1, x)]
    Negative statistical fluctuations are clipped to 0 and the distribution is renormalized to 1.
    """
    e01 = float(min(max(p0_given_1, 0.0), 0.45))
    e10 = float(min(max(p1_given_0, 0.0), 0.25))
    det = 1.0 - e10 - e01
    if det <= 1e-6:
        return np.asarray(raw_probs, dtype=np.float64).copy()

    inv = np.array([[1.0 - e01, -e01], [-e10, 1.0 - e10]], dtype=np.float64) / det
    mit = np.zeros(DIM, dtype=np.float64)
    for tail in range(16):
        idx0 = tail  # b0 = 0
        idx1 = 16 + tail  # b0 = 1
        vec = inv @ np.array([raw_probs[idx0], raw_probs[idx1]], dtype=np.float64)
        mit[idx0] = max(float(vec[0]), 0.0)
        mit[idx1] = max(float(vec[1]), 0.0)

    total = float(np.sum(mit))
    if total > 1e-12:
        mit /= total
    return mit


def analyze_populations(
    res: Result,
    params: Mapping[int, Mapping[str, Any]],
    *,
    q0_p0_given_1: float = 0.174,
    q0_p1_given_0: float = 0.0226,
    top_k: int = 5,
) -> dict[str, Any]:
    """Compute raw and Q0-readout-mitigated 5-qubit Z-basis populations from a single experiment."""
    bits = _extract_bitstrings_from_result(res, params)
    n_shots = int(bits.shape[1])
    indices = (
        (bits[0] << 4)
        | (bits[1] << 3)
        | (bits[2] << 2)
        | (bits[3] << 1)
        | bits[4]
    )
    counts = np.bincount(indices, minlength=DIM)
    raw_probs = counts.astype(np.float64) / max(n_shots, 1)
    mit_probs = mitigate_q0_populations(
        raw_probs, p0_given_1=q0_p0_given_1, p1_given_0=q0_p1_given_0
    )

    def _top_states(probs: np.ndarray) -> list[dict[str, Any]]:
        order = np.argsort(probs)[::-1]
        return [
            {
                "bitstring": bitstring_of(int(i)),
                "prob": round(float(probs[i]), 5),
                "count": int(counts[i]),
            }
            for i in order[:top_k]
            if float(probs[i]) > 1e-5
        ]

    p0_raw, p31_raw = float(raw_probs[0]), float(raw_probs[31])
    p0_mit, p31_mit = float(mit_probs[0]), float(mit_probs[31])
    p_ghz_raw = p0_raw + p31_raw
    p_ghz_mit = p0_mit + p31_mit
    se_raw = math.sqrt(max(p_ghz_raw * (1.0 - p_ghz_raw), 1.0 / (4.0 * n_shots)) / max(n_shots, 1))

    return {
        "shots": n_shots,
        "query_number": res.query_number,
        "q0_readout_model": {
            "p0_given_1": round(float(q0_p0_given_1), 4),
            "p1_given_0": round(float(q0_p1_given_0), 4),
        },
        "raw": {
            "p00000": round(p0_raw, 5),
            "p11111": round(p31_raw, 5),
            "p01111": round(float(raw_probs[15]), 5),
            "ghz_population": round(p_ghz_raw, 5),
            "ghz_population_se": round(se_raw, 5),
            "top_states": _top_states(raw_probs),
        },
        "q0_readout_mitigated": {
            "p00000": round(p0_mit, 5),
            "p11111": round(p31_mit, 5),
            "p01111": round(float(mit_probs[15]), 5),
            "ghz_population": round(p_ghz_mit, 5),
            "top_states": _top_states(mit_probs),
        },
    }


def analyze_parity_sweep(
    pts: Sequence[Mapping[str, Any]],
    phases_rad: Sequence[float],
    params: Mapping[int, Mapping[str, Any]],
    *,
    q0_p0_given_1: float = 0.174,
    q0_p1_given_0: float = 0.0226,
) -> dict[str, Any]:
    """Extract raw and Q0-readout-mitigated 5-qubit parity oscillations and coherence C."""
    if len(pts) != len(phases_rad):
        raise ValueError("Parity point count must match phases_rad length")

    e01 = float(min(max(q0_p0_given_1, 0.0), 0.45))
    e10 = float(min(max(q0_p1_given_0, 0.0), 0.25))
    det = max(1.0 - e10 - e01, 1e-6)
    # Unbiased shot-by-shot Z_0 estimator weights: E[w | true 0] = +1, E[w | true 1] = -1
    w0 = (1.0 - e01 + e10) / det
    w1 = -(1.0 - e10 + e01) / det

    par_raw: list[float] = []
    par_raw_se: list[float] = []
    par_mit: list[float] = []
    par_mit_se: list[float] = []

    for pt in pts:
        n_shots = len(pt_iq(dict(pt), 0))
        bits = np.zeros((N_QUBITS, n_shots), dtype=np.int64)
        for q in ALL_QUBITS:
            bits[q, :] = np.asarray(
                classify_iq(pt_iq(dict(pt), q), params[q]["clf"])["states"], dtype=np.int64
            )
        rest_parity = np.where((np.sum(bits[1:, :], axis=0) % 2) == 0, 1.0, -1.0)
        z0_raw = np.where(bits[0, :] == 0, 1.0, -1.0)
        z0_mit = np.where(bits[0, :] == 0, w0, w1)

        p_raw_shots = z0_raw * rest_parity
        p_mit_shots = z0_mit * rest_parity

        par_raw.append(float(np.mean(p_raw_shots)))
        par_mit.append(float(np.mean(p_mit_shots)))
        if n_shots > 1:
            par_raw_se.append(float(np.std(p_raw_shots, ddof=1) / math.sqrt(n_shots)))
            par_mit_se.append(float(np.std(p_mit_shots, ddof=1) / math.sqrt(n_shots)))
        else:
            par_raw_se.append(1.0)
            par_mit_se.append(1.0)

    ph = np.asarray(phases_rad, dtype=np.float64)
    pr = np.asarray(par_raw, dtype=np.float64)
    pm = np.asarray(par_mit, dtype=np.float64)
    m_cnt = len(ph)

    fft_raw = np.mean(pr * np.exp(1j * N_QUBITS * ph))
    fft_mit = np.mean(pm * np.exp(1j * N_QUBITS * ph))

    c_raw = float(2.0 * abs(fft_raw))
    c_mit = float(2.0 * abs(fft_mit))
    theta_raw = float(-np.angle(fft_raw))
    theta_mit = float(-np.angle(fft_mit))

    # Propagated 1-sigma uncertainty on C = 2 * |(1/M) sum P_m e^{i 5 phi_m}|
    # Var(Re) + Var(Im) ~ (2/M^2) sum se_m^2 -> se(C) ~ (sqrt(2)/M) * sqrt(sum se_m^2)
    c_raw_se = float(math.sqrt(2.0) / m_cnt * math.sqrt(float(np.sum(np.square(par_raw_se)))))
    c_mit_se = float(math.sqrt(2.0) / m_cnt * math.sqrt(float(np.sum(np.square(par_mit_se)))))

    return {
        "n_phases": m_cnt,
        "phases_rad": [round(float(x), 6) for x in phases_rad],
        "parity_raw": [round(float(x), 5) for x in par_raw],
        "parity_raw_se": [round(float(x), 5) for x in par_raw_se],
        "parity_mitigated": [round(float(x), 5) for x in par_mit],
        "parity_mitigated_se": [round(float(x), 5) for x in par_mit_se],
        "coherence_raw": round(c_raw, 5),
        "coherence_raw_se": round(c_raw_se, 5),
        "theta_raw_rad": round(theta_raw, 5),
        "coherence_mitigated": round(c_mit, 5),
        "coherence_mitigated_se": round(c_mit_se, 5),
        "theta_mitigated_rad": round(theta_mit, 5),
        "query_numbers": collect_query_numbers(pts),
    }


def _load_step1_cal_overrides(
    cal_path: Path | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    """Load optional Phase 3 Step 1 calibration summary if present.

    Returns `(recommended_ghz5_params, full_cal_payload, source_label)`.
    """
    if cal_path is None:
        return None, None, "nominal_defaults"
    p = resolve_path(cal_path)
    if not p.exists():
        return None, None, "nominal_defaults (step1_cz_cnot_cal not yet run)"
    data = load_json(p)
    rec = data.get("recommended_ghz5_params")
    if isinstance(rec, dict):
        return rec, data, str(p)
    return None, data, "nominal_defaults (no recommended_ghz5_params)"


def _apply_step1_cz_cal_to_model(
    model: ChipModel,
    cal_data: Mapping[str, Any] | None,
) -> None:
    """Populate `model.cz_stray_z_rad` and `model.cz_angle_scale` from Step 1 `cz_star.spokes`."""
    if not isinstance(cal_data, Mapping):
        return
    cz_star = cal_data.get("cz_star")
    if not isinstance(cz_star, Mapping):
        return
    spokes = cz_star.get("spokes")
    if not isinstance(spokes, Mapping):
        return
    for k in (1, 2, 4):
        sp = spokes.get(str(k))
        if not isinstance(sp, Mapping):
            continue
        phi0 = sp.get("phi0_rad")
        if phi0 is not None and math.isfinite(float(phi0)):
            model.cz_stray_z_rad[(0, k)] = (0.0, float(phi0))
        if sp.get("recalibrate_duration"):
            theta_0k = sp.get("theta_0k_rad")
            if theta_0k is not None and math.isfinite(float(theta_0k)) and float(theta_0k) > 0.0:
                model.cz_angle_scale[(0, k)] = float(theta_0k) / math.pi


def _select_cnot_duration_from_cal(
    cal_rec: Mapping[str, Any] | None,
    cal_data: Mapping[str, Any] | None,
) -> tuple[float | None, str | None]:
    """Select the fastest hardware-verified selective CNOT duration from Step 1 calibration.

    When Q0 had drag=0 during Step 1, raw Q3 flip probabilities were penalized by Q0 prep error,
    while post-selected `p1_q3_when_q0_1_ps` directly measures Q3's conditional flip fidelity.
    Prefer the shortest candidate with `leakage_ok` and `p1_q3_when_q0_1_ps >= 0.95`.
    """
    if isinstance(cal_data, Mapping):
        sel = cal_data.get("selective_cnot")
        if isinstance(sel, Mapping) and isinstance(sel.get("candidates"), list):
            passing: list[float] = []
            for cand in sel["candidates"]:
                if not isinstance(cand, Mapping):
                    continue
                dur = cand.get("duration_ns")
                ps_flip = cand.get("p1_q3_when_q0_1_ps")
                leak_ok = bool(cand.get("leakage_ok"))
                if dur is not None and leak_ok and ps_flip is not None and float(ps_flip) >= 0.95:
                    passing.append(float(dur))
            if passing:
                return min(passing), "step1_cz_cnot_cal_postselected"
    if isinstance(cal_rec, Mapping) and "cnot_duration_ns" in cal_rec:
        return float(cal_rec["cnot_duration_ns"]), "step1_cz_cnot_cal"
    return None, None


def _q1_active_duration_ns(ops: Sequence[Mapping[str, Any]], nominal_cz_ns: float = 200.0) -> float:
    """Return time (ns) from Q1's first operation to the end of the sequence."""
    t_now = 0.0
    t_q1_start: float | None = None
    for op in ops:
        kind = str(op.get("op", ""))
        if kind == "pulse":
            dur = float(op.get("duration_ns", 0.0))
            if int(op.get("qubit", -1)) == 1 and t_q1_start is None:
                t_q1_start = t_now
            t_now += dur
        elif kind == "cz":
            dur = float(op.get("duration_ns") if op.get("duration_ns") is not None else nominal_cz_ns)
            qs = op.get("qubits", [])
            if 1 in qs and t_q1_start is None:
                t_q1_start = t_now
            t_now += dur
        elif kind == "idle":
            t_now += float(op.get("duration_ns", 0.0))
    return 0.0 if t_q1_start is None else float(t_now - t_q1_start)


def _run_offline_digital_twin(
    model: ChipModel,
    params: Mapping[int, Mapping[str, Any]],
    *,
    cnot_duration_override: float | None,
    cal_rec: Mapping[str, Any] | None,
    cal_data: Mapping[str, Any] | None = None,
    hub_parity_ns: float,
    layout: str = "jit_q1_last",
    spoke_pulse_ns: float | None = None,
    qubit_drag_ns: Mapping[int, float] | None = None,
    out_dir: Path,
    sources_meta: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run the 0-Q 5-qubit Lindblad twin comparison and save circuit + sim JSONs."""
    spoke_phase2: dict[int, float] = {1: math.pi, 2: math.pi, 4: math.pi}
    cz_durs: dict[int, float] = {1: model.nominal_cz_ns, 2: model.nominal_cz_ns, 4: model.nominal_cz_ns}
    q3_f1 = float(params[3]["freq_ghz"]) + model.zz_03_mhz() * 1e-3
    drag_map = dict(qubit_drag_ns) if qubit_drag_ns is not None else dict(model.qubit_drag_ns)
    eff_spoke_ns = (
        float(spoke_pulse_ns)
        if spoke_pulse_ns is not None
        else (DEFAULT_SPOKE_PULSE_NS if layout == "jit_q1_last" else CAL_PULSE_NS)
    )

    if cal_rec:
        if "q3_freq_q0_1_ghz" in cal_rec:
            q3_f1 = float(cal_rec["q3_freq_q0_1_ghz"])
        if isinstance(cal_rec.get("spoke_phase2_rad"), dict):
            for k in (1, 2, 4):
                if str(k) in cal_rec["spoke_phase2_rad"]:
                    spoke_phase2[k] = float(cal_rec["spoke_phase2_rad"][str(k)])
        if isinstance(cal_rec.get("cz_durations_ns"), dict):
            for k in (1, 2, 4):
                if str(k) in cal_rec["cz_durations_ns"]:
                    cz_durs[k] = float(cal_rec["cz_durations_ns"][str(k)])

    # Offline optimization of selective CNOT duration (including ZZ +/- 0.25 MHz robustness)
    opt = optimize_selective_pulse_duration(
        model,
        params,
        cz_durations_ns=cz_durs,
        spoke_phase2_rad=spoke_phase2,
        spoke_pulse_ns=eff_spoke_ns,
        qubit_drag_ns=drag_map,
        layout=layout,
        entangle_order=DEFAULT_ENTANGLE_ORDER,
        include_decoherence=True,
    )

    cal_cnot_ns, cal_cnot_src = _select_cnot_duration_from_cal(cal_rec, cal_data)
    if cnot_duration_override is not None:
        chosen_cnot_ns = float(cnot_duration_override)
        cnot_source = "cli_override"
    elif cal_cnot_ns is not None and cal_cnot_src is not None:
        chosen_cnot_ns = float(cal_cnot_ns)
        cnot_source = cal_cnot_src
    else:
        chosen_cnot_ns = float(opt["best_duration_ns"])
        cnot_source = "offline_simulator_optimum"

    sel_ops = build_selective_cnot_ghz5_ops(
        params,
        zz_03_mhz=model.zz_03_mhz(),
        cnot_duration_ns=chosen_cnot_ns,
        cz_durations_ns=cz_durs,
        spoke_phase2_rad=spoke_phase2,
        q3_freq_q0_1_ghz=q3_f1,
        spoke_pulse_ns=eff_spoke_ns,
        qubit_drag_ns=drag_map,
        layout=layout,
        entangle_order=DEFAULT_ENTANGLE_ORDER,
        nominal_cz_ns=model.nominal_cz_ns,
    )
    legacy_batch_ops = build_selective_cnot_ghz5_ops(
        params,
        zz_03_mhz=model.zz_03_mhz(),
        cnot_duration_ns=float(cal_rec["cnot_duration_ns"]) if (cal_rec and "cnot_duration_ns" in cal_rec) else 120.0,
        cz_durations_ns=cz_durs,
        spoke_phase2_rad=spoke_phase2,
        q3_freq_q0_1_ghz=q3_f1,
        spoke_pulse_ns=CAL_PULSE_NS,
        qubit_drag_ns={q: 0.0 for q in ALL_QUBITS},
        layout="batch",
        nominal_cz_ns=model.nominal_cz_ns,
    )
    tb_ops = build_textbook_4cz_ghz5_ops(params)

    sel_sim_noisy = simulate_ops(sel_ops, model, include_decoherence=True)
    sel_fid_noisy = ghz5_fidelity(sel_sim_noisy["rho"])
    sel_sim_ideal = simulate_ops(sel_ops, model, include_decoherence=False)
    sel_fid_ideal = ghz5_fidelity(sel_sim_ideal["rho"])

    leg_sim_noisy = simulate_ops(legacy_batch_ops, model, include_decoherence=True)
    leg_fid_noisy = ghz5_fidelity(leg_sim_noisy["rho"])

    tb_sim_noisy = simulate_ops(tb_ops, model, include_decoherence=True)
    tb_fid_noisy = ghz5_fidelity(tb_sim_noisy["rho"])
    tb_sim_ideal = simulate_ops(tb_ops, model, include_decoherence=False)
    tb_fid_ideal = ghz5_fidelity(tb_sim_ideal["rho"])

    parity_sim = simulate_parity_sweep(
        sel_ops,
        model,
        params,
        n_phases=N_PARITY_PHASES,
        hub_pulse_ns=hub_parity_ns,
        include_decoherence=True,
    )

    f_sel = float(sel_fid_noisy["fidelity"])
    f_leg = float(leg_fid_noisy["fidelity"])
    f_tb = float(tb_fid_noisy["fidelity"])
    f_prime_est = max(0.0, (f_sel - f_tb) / max(1.0 - f_tb, 1e-9))
    q1_active_new = _q1_active_duration_ns(sel_ops, model.nominal_cz_ns)
    q1_active_old = _q1_active_duration_ns(legacy_batch_ops, model.nominal_cz_ns)

    out_dir.mkdir(parents=True, exist_ok=True)
    circuit_payload = {
        "task_id": "ghz5",
        "strategy": f"alien_aware_selective_cnot_{layout}",
        "layout": layout,
        "entangle_order": list(DEFAULT_ENTANGLE_ORDER) if layout == "jit_q1_last" else [1, 2, 4, 3],
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "cnot_duration_ns": chosen_cnot_ns,
        "cnot_duration_source": cnot_source,
        "spoke_pulse_ns": eff_spoke_ns,
        "qubit_drag_ns": {str(q): float(drag_map.get(q, 0.0)) for q in ALL_QUBITS},
        "q3_freq_q0_1_ghz": q3_f1,
        "zz_03_mhz": model.zz_03_mhz(),
        "spoke_phase2_rad": {str(k): v for k, v in spoke_phase2.items()},
        "cz_durations_ns": {str(k): v for k, v in cz_durs.items()},
        "q1_active_duration_ns": round(q1_active_new, 2),
        "total_duration_ns": float(sel_sim_noisy["total_duration_ns"]),
        "n_operations": len(sel_ops),
        "sources": dict(sources_meta),
        "operations": sel_ops,
    }
    save_json_atomic(out_dir / "ghz5_circuit.json", sanitize_for_json(circuit_payload))

    sim_comparison = {
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "cost_q": 0.0,
        "model": {
            "freqs_ghz": {str(q): model.freqs_ghz[q] for q in ALL_QUBITS},
            "pi_amps": {str(q): model.pi_amps[q] for q in ALL_QUBITS},
            "t1_us": {str(q): model.t1_us[q] for q in ALL_QUBITS},
            "t2_us": {str(q): model.effective_t2_us(q) for q in ALL_QUBITS},
            "qubit_drag_ns": {str(q): float(drag_map.get(q, 0.0)) for q in ALL_QUBITS},
            "zz_03_mhz": model.zz_03_mhz(),
            "coupled_pairs": sorted([list(p) for p in model.coupled_pairs]),
        },
        "selective_cnot_ghz5": {
            "layout": layout,
            "spoke_pulse_ns": eff_spoke_ns,
            "cnot_duration_ns": chosen_cnot_ns,
            "cnot_duration_source": cnot_source,
            "q1_active_duration_ns": round(q1_active_new, 2),
            "total_duration_ns": float(sel_sim_noisy["total_duration_ns"]),
            "noisy": sel_fid_noisy,
            "unitary_ideal": sel_fid_ideal,
        },
        "legacy_batch_ghz5": {
            "layout": "batch",
            "spoke_pulse_ns": CAL_PULSE_NS,
            "q1_active_duration_ns": round(q1_active_old, 2),
            "total_duration_ns": float(leg_sim_noisy["total_duration_ns"]),
            "noisy": leg_fid_noisy,
        },
        "textbook_4cz_ghz5": {
            "total_duration_ns": float(tb_sim_noisy["total_duration_ns"]),
            "noisy": tb_fid_noisy,
            "unitary_ideal": tb_fid_ideal,
        },
        "comparison": {
            "fidelity_gain_abs": round(f_sel - f_tb, 6),
            "fidelity_gain_vs_legacy_batch_abs": round(f_sel - f_leg, 6),
            "q1_active_time_saved_ns": round(q1_active_old - q1_active_new, 2),
            "estimated_leaderboard_f_prime": round(f_prime_est, 4),
            "duration_saved_ns": round(
                float(tb_sim_noisy["total_duration_ns"] - sel_sim_noisy["total_duration_ns"]), 2
            ),
        },
        "cnot_duration_optimization": opt,
        "parity_readout_simulation": {
            "hub_pulse_ns": float(hub_parity_ns),
            "spoke_pulse_ns": float(DEFAULT_PARITY_SPOKE_PULSE_NS),
            "true_coherence": round(float(sel_fid_noisy["coherence"]), 5),
            "simulated_measured_coherence": round(float(parity_sim["coherence_measured"]), 5),
            "simulated_branch_resolved_coherence": round(
                float(parity_sim["coherence_branch_resolved"]), 5
            ),
            "recovery_ratio": round(
                float(parity_sim["coherence_measured"]) / max(float(sel_fid_noisy["coherence"]), 1e-9),
                4,
            ),
            "phases_rad": parity_sim["phases_rad"],
            "parities": [round(float(x), 5) for x in parity_sim["parities"]],
        },
    }
    save_json_atomic(out_dir / "ghz5_sim_comparison.json", sanitize_for_json(sim_comparison))
    return sel_ops, sim_comparison


def _print_sim_report(sim: Mapping[str, Any], out_dir: Path) -> None:
    sel = sim["selective_cnot_ghz5"]
    leg = sim.get("legacy_batch_ghz5")
    tb = sim["textbook_4cz_ghz5"]
    comp = sim["comparison"]
    par = sim["parity_readout_simulation"]
    mdl = sim["model"]

    print("=" * 88)
    print("Phase 3 — 5-Qubit Lindblad Digital Twin Comparison (0 Q — 100% Offline)")
    print(
        f"Model: T2(Q1) = {mdl['t2_us']['1']:.2f} us  |  Q0 drag = {mdl.get('qubit_drag_ns', {}).get('0', 0.0):+.2f} ns  |  "
        f"ZZ(0,3) = +{mdl['zz_03_mhz']:.2f} MHz"
    )
    print("=" * 88)
    print(
        f"{'Circuit':<28} | {'Dur (ns)':>8} | {'F (noisy)':>9} | {'F (ideal)':>9} | "
        f"{'P(00000)':>8} | {'P(11111)':>8} | {'Coh C':>7}"
    )
    print("-" * 88)
    sel_label = f"Selective-CNOT ({sel.get('layout', 'jit')})"
    print(
        f"{sel_label:<28} | {sel['total_duration_ns']:8.1f} | "
        f"{sel['noisy']['fidelity']:9.5f} | {sel['unitary_ideal']['fidelity']:9.5f} | "
        f"{sel['noisy']['p00000']:8.4f} | {sel['noisy']['p11111']:8.4f} | "
        f"{sel['noisy']['coherence']:7.4f}"
    )
    if isinstance(leg, Mapping):
        print(
            f"{'Legacy #213 (batch, 40ns)':<28} | {leg['total_duration_ns']:8.1f} | "
            f"{leg['noisy']['fidelity']:9.5f} | {'—':>9} | "
            f"{leg['noisy']['p00000']:8.4f} | {leg['noisy']['p11111']:8.4f} | "
            f"{leg['noisy']['coherence']:7.4f}"
        )
    print(
        f"{'Textbook 4-CZ ghz5':<28} | {tb['total_duration_ns']:8.1f} | "
        f"{tb['noisy']['fidelity']:9.5f} | {tb['unitary_ideal']['fidelity']:9.5f} | "
        f"{tb['noisy']['p00000']:8.4f} | {tb['noisy']['p11111']:8.4f} | "
        f"{tb['noisy']['coherence']:7.4f}"
    )
    print("-" * 88)
    print(
        f"Gain vs Textbook : +{comp['fidelity_gain_abs'] * 100:.2f} pct pts  |  "
        f"Gain vs #213 Batch: +{comp.get('fidelity_gain_vs_legacy_batch_abs', 0.0) * 100:.2f} pct pts  |  "
        f"Est. F' = {comp['estimated_leaderboard_f_prime']:.3f}"
    )
    print(
        f"Timing & Pulses  : spoke = {sel.get('spoke_pulse_ns', 40.0):.1f} ns, "
        f"CNOT = {sel['cnot_duration_ns']:.1f} ns ({sel['cnot_duration_source']}), "
        f"Q1 active = {sel.get('q1_active_duration_ns', 0.0):.1f} ns "
        f"(saved {comp.get('q1_active_time_saved_ns', 0.0):.1f} ns)"
    )
    print(
        f"Parity Twin Check: hub = {par['hub_pulse_ns']:.1f} ns, spoke = {par.get('spoke_pulse_ns', 15.0):.1f} ns + ZZ-revival -> "
        f"C_sim = {par['simulated_measured_coherence']:.4f} vs C_true = {par['true_coherence']:.4f} "
        f"({par['recovery_ratio'] * 100:.1f}% recovery)"
    )
    print("\nSelective CNOT Duration Sweep (with ZZ +/- 0.25 MHz robustness):")
    for r in sim["cnot_duration_optimization"]["candidates"]:
        mark = " <-- OPT" if math.isclose(r["cnot_duration_ns"], sel["cnot_duration_ns"]) else ""
        print(
            f"  T_sel = {r['cnot_duration_ns']:5.1f} ns (total {r['total_duration_ns']:5.0f} ns, amp={r['cnot_amplitude']:.4f}): "
            f"F = {r['fidelity']:.5f}, min(ZZ+-0.25) = {r['min_robust_fidelity']:.5f}, "
            f"P0+P1 = {r['p00000'] + r['p11111']:.4f}, C = {r['coherence']:.4f}{mark}"
        )
    print(f"Saved circuit & twin report to: {out_dir}")
    print("=" * 88)


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Phase 3 Step 2 — Offline Digital Twin, Live Verification & Task Submission for ghz5."
    )
    ap.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY, help="Phase 1 summary JSON.")
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY, help="(Q0,Q3) ZZ summary JSON.")
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL, help="Phase 2 Step 2 Q3 recal JSON.")
    ap.add_argument(
        "--coherence-summary",
        type=Path,
        default=DEFAULT_COHERENCE_SUMMARY,
        help="Phase 2 Step 3 coherence summary JSON.",
    )
    ap.add_argument(
        "--cz-topology",
        type=Path,
        default=DEFAULT_CZ_TOPOLOGY,
        help="Phase 2 Step 1 CZ topology summary JSON.",
    )
    ap.add_argument(
        "--quick-confirm",
        type=Path,
        default=DEFAULT_QUICK_CONFIRM,
        help="Optional Phase 2 Step 8 quick-confirm summary JSON (Q0 DRAG & Q1 short echo).",
    )
    ap.add_argument(
        "--cal-summary",
        type=Path,
        default=DEFAULT_CAL_SUMMARY,
        help="Optional Phase 3 Step 1 CZ/CNOT calibration summary JSON.",
    )
    ap.add_argument(
        "--layout",
        type=str,
        choices=("jit_q1_last", "batch"),
        default="jit_q1_last",
        help="Circuit layout: 'jit_q1_last' (default, Q4->Q2->Q3->Q1) or legacy 'batch'.",
    )
    ap.add_argument(
        "--spoke-pulse-ns",
        type=float,
        default=None,
        help="Spoke pi/2 pulse duration in ns (default: 12.0 ns for jit_q1_last, 40.0 ns for batch).",
    )
    ap.add_argument(
        "--q0-drag",
        type=float,
        default=None,
        help="Override Q0 DRAG coefficient in ns (default: from quick_confirm_summary.json, -2.5 ns).",
    )
    ap.add_argument(
        "--t2-q1-us",
        type=float,
        default=None,
        help="Optional override for Q1 T2 in us in the offline digital twin.",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR}).",
    )
    ap.add_argument(
        "--sim-only",
        action="store_true",
        help="Run ONLY the 0-Q offline 5-qubit Lindblad digital twin comparison.",
    )
    ap.add_argument(
        "--verify-pop",
        action="store_true",
        help="Run 1 live Z-basis population verification query (default 300 shots, ~2.4 Q).",
    )
    ap.add_argument(
        "--verify-parity",
        action="store_true",
        help="Run 6 live broadband 5-qubit parity tomography queries (default 100 shots, ~5.2 Q).",
    )
    ap.add_argument(
        "--submit",
        action="store_true",
        help="Submit the `ghz5` sequence via dev.submit_task('ghz5', ops) (OFF by default, 5.0 Q).",
    )
    ap.add_argument(
        "--cnot-duration-ns",
        type=float,
        default=None,
        help="Override selective CNOT(0->3) pulse duration in ns (default: from Step 1 cal or twin optimum).",
    )
    ap.add_argument(
        "--hub-parity-ns",
        type=float,
        default=15.0,
        help="Broadband pi/2 pulse duration on hubs Q0/Q3 for parity readout (default: 15.0 ns).",
    )
    ap.add_argument(
        "--pop-shots",
        type=int,
        default=300,
        help="Shots for --verify-pop in [100, 2000] (default: 300).",
    )
    ap.add_argument(
        "--parity-shots",
        type=int,
        default=100,
        help="Shots per phase for --verify-parity in [100, 2000] (default: 100).",
    )
    ap.add_argument(
        "--q0-readout-decay",
        type=float,
        default=None,
        help="Override Q0 P(0|1) readout decay for mitigation (default: from zz_summary ~0.174).",
    )
    ap.add_argument(
        "--q0-readout-fp",
        type=float,
        default=None,
        help="Override Q0 P(1|0) false-positive rate for mitigation (default: from zz_summary ~0.0226).",
    )
    ap.add_argument(
        "--max-q",
        type=float,
        default=DEFAULT_MAX_Q,
        help=f"Hard Q budget guard (default: {DEFAULT_MAX_Q}).",
    )
    ap.add_argument(
        "--dry-run",
        "--dry",
        dest="dry_run",
        action="store_true",
        help="Quote all planned live queries/submissions without spending any Q (0 Q).",
    )
    ap.add_argument("--yes", "-y", action="store_true", help="Skip interactive [y/N] confirmation prompt.")
    ap.add_argument(
        "--resume",
        action="store_true",
        help="Reuse already-saved population/parity data in --output-dir without re-spending Q.",
    )
    args = ap.parse_args(argv)

    if args.verify_pop and not validate_shots(args.pop_shots):
        return 1
    if args.verify_parity and not validate_shots(args.parity_shots):
        return 1
    if args.cnot_duration_ns is not None and (
        not math.isfinite(float(args.cnot_duration_ns))
        or float(args.cnot_duration_ns) < 0.5
        or float(args.cnot_duration_ns) > 1000.0
    ):
        print("Error: --cnot-duration-ns must be finite and in [0.5, 1000.0] ns.", file=sys.stderr)
        return 1
    if (
        not math.isfinite(float(args.hub_parity_ns))
        or float(args.hub_parity_ns) < 0.5
        or float(args.hub_parity_ns) > 1000.0
    ):
        print("Error: --hub-parity-ns must be finite and in [0.5, 1000.0] ns.", file=sys.stderr)
        return 1
    if args.spoke_pulse_ns is not None and (
        not math.isfinite(float(args.spoke_pulse_ns))
        or float(args.spoke_pulse_ns) < 0.5
        or float(args.spoke_pulse_ns) > 1000.0
    ):
        print("Error: --spoke-pulse-ns must be finite and in [0.5, 1000.0] ns.", file=sys.stderr)
        return 1
    if args.q0_drag is not None and (
        not math.isfinite(float(args.q0_drag)) or abs(float(args.q0_drag)) > 5.0
    ):
        print("Error: --q0-drag must be finite and in [-5.0, 5.0] ns.", file=sys.stderr)
        return 1
    if args.t2_q1_us is not None and (
        not math.isfinite(float(args.t2_q1_us)) or float(args.t2_q1_us) <= 0.0
    ):
        print("Error: --t2-q1-us must be finite and > 0.", file=sys.stderr)
        return 1

    try:
        params, sources = load_calibrated_params(args.summary, args.zz_summary, args.q3_recal)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    eff_spoke_ns = (
        float(args.spoke_pulse_ns)
        if args.spoke_pulse_ns is not None
        else (DEFAULT_SPOKE_PULSE_NS if args.layout == "jit_q1_last" else CAL_PULSE_NS)
    )
    spoke_max_amp = max(float(params[k]["pi2_amp"]) for k in (1, 2, 4)) * (CAL_PULSE_NS / eff_spoke_ns)
    if spoke_max_amp > 1.0:
        print(
            f"Error: --spoke-pulse-ns={eff_spoke_ns:.2f} ns is too short — "
            f"requires spoke pi/2 amplitude {spoke_max_amp:.3f} > 1.0 hardware limit.",
            file=sys.stderr,
        )
        return 1

    hub_max_amp = max(float(params[0]["pi2_amp"]), float(params[3]["pi2_amp"])) * (
        40.0 / float(args.hub_parity_ns)
    )
    if hub_max_amp > 1.0:
        print(
            f"Error: --hub-parity-ns={float(args.hub_parity_ns):.2f} ns is too short — "
            f"requires hub pi/2 amplitude {hub_max_amp:.3f} > 1.0 hardware limit.",
            file=sys.stderr,
        )
        return 1

    qc_path = resolve_path(args.quick_confirm) if args.quick_confirm is not None else None
    model = ChipModel.from_measured_results(
        summary_path=resolve_path(args.summary),
        zz_summary_path=resolve_path(args.zz_summary),
        q3_recal_path=resolve_path(args.q3_recal),
        coherence_summary_path=resolve_path(args.coherence_summary),
        cz_topology_path=resolve_path(args.cz_topology),
        quick_confirm_path=qc_path,
    )
    if args.q0_drag is not None:
        model.qubit_drag_ns[0] = float(args.q0_drag)
    if args.t2_q1_us is not None:
        model.t2_us[1] = float(args.t2_q1_us)

    cal_rec, cal_data, cal_source = _load_step1_cal_overrides(args.cal_summary)
    _apply_step1_cz_cal_to_model(model, cal_data)
    sources["phase3_step1_cal_source"] = cal_source
    sources["phase2_quick_confirm_source"] = str(qc_path) if (qc_path is not None and qc_path.exists()) else "none"

    out_dir = resolve_path(args.output_dir)
    sel_ops, sim_comparison = _run_offline_digital_twin(
        model,
        params,
        cnot_duration_override=args.cnot_duration_ns,
        cal_rec=cal_rec,
        cal_data=cal_data,
        hub_parity_ns=args.hub_parity_ns,
        layout=args.layout,
        spoke_pulse_ns=eff_spoke_ns,
        qubit_drag_ns=model.qubit_drag_ns,
        out_dir=out_dir,
        sources_meta=sources,
    )
    _print_sim_report(sim_comparison, out_dir)

    want_live = bool(args.verify_pop or args.verify_parity or args.submit)
    if args.sim_only or not want_live:
        if not want_live and not args.sim_only:
            print(
                "\nNo live action requested (default = offline twin only, 0 Q). "
                "Add --verify-pop, --verify-parity, and/or --submit (with --dry-run first!)."
            )
        return 0

    # Prepare live device & quotes
    device = init_device(dev)
    if device is None:
        return 1

    q0_p0_1 = (
        float(args.q0_readout_decay)
        if args.q0_readout_decay is not None
        else float(model.q0_readout_p0_given_1)
    )
    q0_p1_0 = (
        float(args.q0_readout_fp)
        if args.q0_readout_fp is not None
        else float(model.q0_readout_p1_given_0)
    )

    pop_path = out_dir / "ghz5_populations.json"
    parity_path = out_dir / "ghz5_parity.json"
    phases_rad = [2.0 * math.pi * m / (N_PARITY_PHASES * N_QUBITS) for m in range(N_PARITY_PHASES)]

    parity_specs: list[dict[str, Any]] = []
    if args.verify_parity:
        for m, phi in enumerate(phases_rad):
            ops_m = build_parity_readout_ops(
                sel_ops,
                params,
                phi,
                zz_03_mhz=model.zz_03_mhz(),
                hub_pulse_ns=args.hub_parity_ns,
            )
            parity_specs.append(
                {
                    "x": float(phi),
                    "ops": ops_m,
                    "measure": list(ALL_QUBITS),
                    "point_meta": {
                        "phase_index": int(m),
                        "phi_rad": float(phi),
                        "hub_pulse_ns": float(args.hub_parity_ns),
                    },
                }
            )

    need_pop = bool(args.verify_pop and not (args.resume and pop_path.exists()))
    rem_parity_specs: list[dict[str, Any]] = []
    skipped_parity = 0
    if args.verify_parity:
        try:
            existing_p, rem_parity_specs = get_resume_split(
                parity_specs, parity_path, args.resume, shots=args.parity_shots
            )
            skipped_parity = len(existing_p)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    status_before = device.status()
    pricing = device.pricing()
    q_before = float(status_before["query_cost_total"])
    q0_const = float(pricing.get("Q0", pricing.get("q0", 600.0)))
    cap = float(status_before.get("query_cost_cap", 5000.0))

    total_q = 0.0
    total_s: float | None = 0.0
    max_s = 0.0
    n_exp_queries = 0

    def _add_exp_quote(ops: Sequence[Mapping[str, Any]], measure: Sequence[int], shots: int) -> float:
        nonlocal total_q, total_s, max_s, n_exp_queries
        c = float(device.quote(ops, measure=measure, shots=int(shots)))
        sec = device.quote_time(ops, measure=measure, shots=int(shots))
        total_q += c
        n_exp_queries += 1
        if sec is None:
            total_s = None
        else:
            sf = float(sec)
            max_s = max(max_s, sf)
            if total_s is not None:
                total_s += sf
        return c

    pop_quote_q = _add_exp_quote(sel_ops, ALL_QUBITS, args.pop_shots) if need_pop else 0.0
    parity_quote_q = 0.0
    for sp in rem_parity_specs:
        parity_quote_q += _add_exp_quote(sp["ops"], sp["measure"], args.parity_shots)
    submit_preflight_s: float | None = None
    if args.submit and not need_pop:
        # Free server preflight check on sel_ops (verifies schema validity & <120 s sim time; 0 Q)
        device.quote(sel_ops, measure=[0], shots=100)
        sec_pf = device.quote_time(sel_ops, measure=[0], shots=100)
        if sec_pf is not None:
            submit_preflight_s = float(sec_pf)
            max_s = max(max_s, submit_preflight_s)
    submit_quote_q = TASK_SUBMIT_COST_Q if args.submit else 0.0
    total_q += submit_quote_q

    q_proj = q_before + total_q
    eff_now = 1.0 / (1.0 + q_before / q0_const)
    eff_proj = 1.0 / (1.0 + q_proj / q0_const)
    time_str = f"{total_s:.2f} s" if total_s is not None else "N/A"

    actions_desc: list[str] = []
    if args.verify_pop:
        actions_desc.append(
            f"verify-pop ({'resume cached' if not need_pop else f'1 query, {args.pop_shots} shots, {pop_quote_q:.3f} Q'})"
        )
    if args.verify_parity:
        actions_desc.append(
            f"verify-parity ({len(rem_parity_specs)}/{N_PARITY_PHASES} queries, {args.parity_shots} shots, {parity_quote_q:.3f} Q"
            + (f", {skipped_parity} resumed" if skipped_parity else "")
            + ")"
        )
    if args.submit:
        pf_note = (
            f", free preflight OK ({submit_preflight_s:.2f} s)"
            if submit_preflight_s is not None
            else ""
        )
        actions_desc.append(f"SUBMIT TASK 'ghz5' ({submit_quote_q:.3f} Q{pf_note})")

    print("\n" + "=" * 82)
    print("Phase 3 Step 2 — Live Action Quote & Safety Check")
    print("=" * 82)
    for line in actions_desc:
        print(f"  * {line}")
    print(f"Total cost     : {total_q:.4f} Q  (Q: {q_before:.4f} -> {q_proj:.4f})")
    print(f"Efficiency     : {eff_now * 100:.4f}% -> {eff_proj * 100:.4f}%")
    print(f"Est. sim time  : {time_str}  (max single query: {max_s:.2f} s < 120 s)")
    print(f"Budget guard   : --max-q = {float(args.max_q):.2f} Q  |  cap = {cap:.1f} Q")
    print("=" * 82)

    exceeds_limits = (
        total_q > float(args.max_q) + 1e-9 or q_proj > cap or max_s >= 120.0
    )

    if args.dry_run:
        if exceeds_limits:
            print(
                "[DRY-RUN WARNING] Planned actions exceed --max-q, server cap, or 120 s limit "
                "— a live run with these flags will abort."
            )
        q_after = float(device.status()["query_cost_total"])
        print(
            f"Dry-run check  : Q before = {q_before:.4f} | Q after = {q_after:.4f} | "
            f"delta Q = {q_after - q_before:.4f} (FREE OK — NO experiments or task submitted)"
        )
        return 0

    if exceeds_limits:
        print(
            "Aborting: planned actions exceed --max-q, server cap, or 120 s simulation limit.",
            file=sys.stderr,
        )
        return 2

    if total_q > 0.0 and not args.yes:
        try:
            ans = input(
                f"Proceed with Phase 3 Step 2 live actions ({total_q:.4f} Q)? [y/N] "
            ).strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            print("Aborted — nothing spent.")
            return 0

    spent = 0.0
    pop_analysis: dict[str, Any] | None = None
    parity_analysis: dict[str, Any] | None = None
    submit_record: dict[str, Any] | None = None
    qnums: list[int] = []

    try:
        # 1. Z-basis population verification
        if args.verify_pop:
            if need_pop:
                c = float(device.quote(sel_ops, measure=ALL_QUBITS, shots=args.pop_shots))
                if spent + c > float(args.max_q) + 1e-9:
                    raise RuntimeError(f"Budget guard reached before verify-pop ({spent + c:.4f} > {args.max_q:.4f})")
                pop_res = device.run(sel_ops, measure=ALL_QUBITS, shots=args.pop_shots)
                spent += float(pop_res.cost if pop_res.cost is not None else c)
                save_single_experiment(
                    pop_path,
                    pop_res,
                    sel_ops,
                    metadata={
                        "step": "phase3_ghz5_populations",
                        "cnot_duration_ns": sim_comparison["selective_cnot_ghz5"]["cnot_duration_ns"],
                    },
                )
            else:
                pop_res = load_experiment(pop_path)["result"]

            if pop_res.query_number is not None:
                qnums.append(int(pop_res.query_number))
            pop_analysis = analyze_populations(
                pop_res,
                params,
                q0_p0_given_1=q0_p0_1,
                q0_p1_given_0=q0_p1_0,
            )
            print("\n=== ghz5 Z-Basis Population Verification ===")
            print(
                f"Raw        : P(00000)={pop_analysis['raw']['p00000']:.4f}, "
                f"P(11111)={pop_analysis['raw']['p11111']:.4f}, "
                f"P(01111)={pop_analysis['raw']['p01111']:.4f} -> "
                f"P_GHZ = {pop_analysis['raw']['ghz_population']:.4f} +/- {pop_analysis['raw']['ghz_population_se']:.4f}"
            )
            print(
                f"Q0-Mitigat.: P(00000)={pop_analysis['q0_readout_mitigated']['p00000']:.4f}, "
                f"P(11111)={pop_analysis['q0_readout_mitigated']['p11111']:.4f}, "
                f"P(01111)={pop_analysis['q0_readout_mitigated']['p01111']:.4f} -> "
                f"P_GHZ = {pop_analysis['q0_readout_mitigated']['ghz_population']:.4f}"
            )

        # 2. 5-qubit parity tomography verification
        if args.verify_parity:
            par_pts, spent = run_sweep_specs(
                device,
                parity_specs,
                sweep_path=parity_path,
                axis_name="phases_rad",
                axis_values=phases_rad,
                shots=args.parity_shots,
                max_q=args.max_q,
                spent_so_far=spent,
                resume=args.resume,
                metadata={
                    "step": "phase3_ghz5_parity",
                    "hub_pulse_ns": float(args.hub_parity_ns),
                    "zz_03_mhz": model.zz_03_mhz(),
                },
            )
            parity_analysis = analyze_parity_sweep(
                par_pts,
                phases_rad,
                params,
                q0_p0_given_1=q0_p0_1,
                q0_p1_given_0=q0_p1_0,
            )
            qnums.extend(parity_analysis["query_numbers"])
            print("\n=== ghz5 5-Qubit Parity Oscillation Verification ===")
            print(
                f"Raw Coherence       : C = {parity_analysis['coherence_raw']:.4f} "
                f"+/- {parity_analysis['coherence_raw_se']:.4f}  (theta = {parity_analysis['theta_raw_rad']:.3f} rad)"
            )
            print(
                f"Q0-Mitigated Coh.   : C = {parity_analysis['coherence_mitigated']:.4f} "
                f"+/- {parity_analysis['coherence_mitigated_se']:.4f}  (theta = {parity_analysis['theta_mitigated_rad']:.3f} rad)"
            )

        # 3. Optional task submission (5.0 Q)
        if args.submit:
            if spent + TASK_SUBMIT_COST_Q > float(args.max_q) + 1e-9:
                raise RuntimeError(
                    f"Budget guard reached before submit_task ({spent + TASK_SUBMIT_COST_Q:.4f} > {args.max_q:.4f})"
                )
            sub_resp = device.submit_task("ghz5", sel_ops)
            sub_cost = float(sub_resp.get("cost", TASK_SUBMIT_COST_Q))
            spent += sub_cost
            sub_qnum = sub_resp.get("query_number")
            if sub_qnum is not None:
                qnums.append(int(sub_qnum))
            submit_record = {
                "task_id": str(sub_resp.get("task_id", "ghz5")),
                "score": float(sub_resp["score"]),
                "best_score": float(sub_resp.get("best_score", sub_resp["score"])),
                "query_number": sub_qnum,
                "cost": sub_cost,
                "query_cost_total": sub_resp.get("query_cost_total"),
                "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "operations": sel_ops,
            }
            fname = f"task_ghz5_q{sub_qnum}.json" if sub_qnum is not None else "task_ghz5.json"
            task_path = out_dir / fname
            save_json_atomic(task_path, sanitize_for_json(submit_record))
            print("\n=== ghz5 Task Submission Result ===")
            print(
                f"Query #{sub_qnum}: score F' = {submit_record['score']:.3f} "
                f"(best = {submit_record['best_score']:.3f}), cost = {sub_cost:.3f} Q"
            )
            print(f"Saved dashboard task_submission JSON to {task_path}")

    except ConnectionLost as exc:
        print(
            f"\n[CONNECTION LOST] {exc}\nPartial data saved in {out_dir}. Do NOT blindly retry.",
            file=sys.stderr,
        )
        return 3
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2

    # Merge with any prior ghz5_verify_summary.json so separate invocations
    # (e.g. `--verify-pop`, then `--verify-parity`, then `--submit`) preserve all blocks.
    sum_path = out_dir / "ghz5_verify_summary.json"
    prior_verify: dict[str, Any] = {}
    if sum_path.exists():
        try:
            loaded_prior = load_json(sum_path)
            if isinstance(loaded_prior, dict):
                prior_verify = loaded_prior
        except Exception:
            prior_verify = {}

    if pop_analysis is None and isinstance(prior_verify.get("populations"), dict):
        pop_analysis = prior_verify["populations"]
    if parity_analysis is None and isinstance(prior_verify.get("parity"), dict):
        parity_analysis = prior_verify["parity"]
    if submit_record is None and isinstance(prior_verify.get("task_submission"), dict):
        submit_record = prior_verify["task_submission"]

    merged_qnums = set(qnums)
    for qn in prior_verify.get("query_numbers", []) or []:
        if qn is not None:
            merged_qnums.add(int(qn))

    # Combined experimental fidelity estimate (whenever both pop & parity are available)
    exp_fidelity: dict[str, Any] | None = None
    if pop_analysis is not None and parity_analysis is not None:
        f_raw = 0.5 * pop_analysis["raw"]["ghz_population"] + 0.5 * parity_analysis["coherence_raw"]
        f_mit = (
            0.5 * pop_analysis["q0_readout_mitigated"]["ghz_population"]
            + 0.5 * parity_analysis["coherence_mitigated"]
        )
        exp_fidelity = {
            "raw": round(float(f_raw), 5),
            "q0_readout_mitigated": round(float(f_mit), 5),
            "digital_twin_predicted": round(
                float(sim_comparison["selective_cnot_ghz5"]["noisy"]["fidelity"]), 5
            ),
        }
        print(
            f"\nCombined Experimental GHZ5 Fidelity: raw = {exp_fidelity['raw']:.4f} | "
            f"Q0-mitigated = {exp_fidelity['q0_readout_mitigated']:.4f} | "
            f"twin predicted = {exp_fidelity['digital_twin_predicted']:.4f}"
        )

    verify_summary = {
        "step": "phase3_step2_ghz5_verify_and_submit",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "spent_q": round(spent, 4),
        "query_numbers": sorted(merged_qnums),
        "sources": sources,
        "digital_twin_summary": {
            "selective_cnot_fidelity": sim_comparison["selective_cnot_ghz5"]["noisy"]["fidelity"],
            "textbook_4cz_fidelity": sim_comparison["textbook_4cz_ghz5"]["noisy"]["fidelity"],
            "estimated_f_prime": sim_comparison["comparison"]["estimated_leaderboard_f_prime"],
            "cnot_duration_ns": sim_comparison["selective_cnot_ghz5"]["cnot_duration_ns"],
            "total_duration_ns": sim_comparison["selective_cnot_ghz5"]["total_duration_ns"],
        },
        "populations": pop_analysis,
        "parity": parity_analysis,
        "experimental_fidelity": exp_fidelity,
        "task_submission": submit_record,
    }
    save_json_atomic(sum_path, sanitize_for_json(verify_summary))
    print(f"Saved verification summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
