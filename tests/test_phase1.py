"""Comprehensive synthetic unit tests for Phase 1 Core Single-Qubit Calibration.

NEVER calls live server endpoints; uses pure-NumPy physics simulators and mock Device objects.
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.parser import parse_uploaded_bytes
from phase1.analysis import (
    classify_iq,
    fit_freq_peak,
    fit_iq_classifier,
    fit_quadrature_ramsey,
    fit_rabi_cosine,
    fit_refined_rabi,
    fit_t1_decay,
    project_iq,
)
from phase1.context import BudgetExceededError, Phase1Context
from phase1.run_phase1 import (
    Phase1Runner,
    main as cli_main,
    run_dry_run,
)
from phase1.steps import STEP_MODULES
from phase1.steps.step4_ramsey import RAMSEY_IDLE_NS
from phase1.steps.step6_t1 import T1_IDLE_NS
from phase1.storage import (
    load_device_info,
    load_experiment,
    load_sweep,
    make_sweep_point,
    save_device_info,
    save_single_experiment,
    save_sweep,
)
from qhack_client import ConnectionLost, Result


# ---------------------------------------------------------------------------
# Exact 2x2 Unitary + Lindblad-like Simulator for Handout §3.2 Verification
# ---------------------------------------------------------------------------


def _matrix_exp_2x2_anti_hermitian(H: np.ndarray, dt: float) -> np.ndarray:
    """Exact 2x2 unitary exp(-i * H * dt) for Hermitian 2x2 matrix H via eigendecomposition."""
    evals, evecs = np.linalg.eigh(H)
    return (evecs * np.exp(-1j * evals * dt)) @ evecs.conj().T


def _lifted_gaussian_envelope(tau: np.ndarray, duration_ns: float) -> np.ndarray:
    """Handout §3.2 lifted Gaussian envelope g(tau) with sigma = T/4, peak 1, zero at ends."""
    sigma = duration_ns / 4.0
    e0 = math.exp(-0.5 * (duration_ns / (2.0 * sigma)) ** 2)
    raw = np.exp(-0.5 * ((tau - 0.5 * duration_ns) / sigma) ** 2)
    return (raw - e0) / (1.0 - e0)


def simulate_ramsey_handout_3_2(
    idle_ns_list: list[float],
    f_q_ghz: float,
    f_d_ghz: float,
    t2_us: float,
    *,
    pulse_ns: float = 40.0,
    seq_offset_ns: float = 200.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Simulate Handout §3.2 Ramsey sequence in the drive frame using exact 2x2 unitaries.

    Models:
      H_rot(t) = 2*pi*(f_q - f_d)*|1><1| + 0.5*Omega(tau)*(cos(phi)*sigma_x + sin(phi)*sigma_y)
    with lifted Gaussian pi/2 pulses (duration `pulse_ns`), sequential pulse start-to-start
    offset `seq_offset_ns` (so extra idle between pulse 1 end and pulse 2 start is
    `(seq_offset_ns - pulse_ns) + t_idle`), and pure dephasing exp(-t_total / T2*).
    """
    sigma_x = np.array([[0.0, 1.0], [1.0, 0.0]], dtype=complex)
    sigma_y = np.array([[0.0, -1j], [1j, 0.0]], dtype=complex)
    proj_1 = np.array([[0.0, 0.0], [0.0, 1.0]], dtype=complex)

    df_ghz = f_q_ghz - f_d_ghz
    dw = 2.0 * math.pi * df_ghz  # rad/ns

    # Calibrate lifted Gaussian integral so integral(Omega(tau) dtau) = pi/2
    n_steps = 200
    dt = pulse_ns / n_steps
    taus = (np.arange(n_steps) + 0.5) * dt
    g = _lifted_gaussian_envelope(taus, pulse_ns)
    area_g = float(np.sum(g) * dt)
    omega_peak = (math.pi / 2.0) / area_g

    def _pulse_unitary(phase_rad: float) -> np.ndarray:
        U = np.eye(2, dtype=complex)
        drive_op = math.cos(phase_rad) * sigma_x + math.sin(phase_rad) * sigma_y
        for gv in g:
            H = dw * proj_1 + 0.5 * (omega_peak * float(gv)) * drive_op
            U = _matrix_exp_2x2_anti_hermitian(H, dt) @ U
        return U

    U_p1 = _pulse_unitary(0.0)
    U_p2_x = _pulse_unitary(0.0)
    U_p2_y = _pulse_unitary(math.pi / 2.0)

    rho0 = np.array([[1.0, 0.0], [0.0, 0.0]], dtype=complex)
    rho_after_p1 = U_p1 @ rho0 @ U_p1.conj().T

    p1_x = []
    p1_y = []
    t2_ns = t2_us * 1000.0
    inter_gap_base = max(0.0, seq_offset_ns - pulse_ns)

    for t_idle in idle_ns_list:
        t_free = inter_gap_base + float(t_idle)
        # Free evolution unitary + T2* coherence damping on off-diagonals
        U_free = np.array([[1.0, 0.0], [0.0, np.exp(-1j * dw * t_free)]], dtype=complex)
        rho_free = U_free @ rho_after_p1 @ U_free.conj().T
        damp = math.exp(-t_free / t2_ns)
        rho_free[0, 1] *= damp
        rho_free[1, 0] *= damp

        rho_x = U_p2_x @ rho_free @ U_p2_x.conj().T
        rho_y = U_p2_y @ rho_free @ U_p2_y.conj().T
        p1_x.append(float(rho_x[1, 1].real))
        p1_y.append(float(rho_y[1, 1].real))

    return np.asarray(p1_x), np.asarray(p1_y)


# ---------------------------------------------------------------------------
# Mock Devices for Zero-Cost Dry-Run & End-to-End Physics Tests
# ---------------------------------------------------------------------------


class ZeroCostGuardMockDevice:
    """Mock Device that fails the test immediately if ANY charged endpoint is called."""

    def __init__(self, *, return_none_time: bool = False) -> None:
        self.return_none_time = return_none_time
        self.q_total = 12.5
        self.quote_calls = 0
        self.quote_time_calls = 0

    def info(self) -> dict[str, Any]:
        return {
            "name": "Mock-Artifact-X5",
            "n_qubits": 5,
            "approx_frequencies_ghz": [5.00, 5.12, 5.25, 5.38, 5.50],
            "nominal_cz_duration_ns": 60.0,
            "calibration_parameters": ["q0.t1_us"],
            "tasks": ["ghz5", "w5"],
        }

    def pricing(self) -> dict[str, Any]:
        return {"Q0": 600.0}

    def status(self) -> dict[str, Any]:
        return {
            "team": "test-team",
            "query_cost_total": self.q_total,
            "efficiency": 1.0 / (1.0 + self.q_total / 600.0),
            "queries": 5,
            "query_cost_cap": 5000.0,
            "best_scores": {},
            "live_score": 0.0,
        }

    def _calc_cost(self, ops, measure, shots) -> float:
        t_eff = 0.0
        for op in ops:
            if op["op"] == "pulse":
                t_eff += float(op["duration_ns"])
            elif op["op"] == "cz":
                t_eff += float(op.get("duration_ns", 60.0))
            elif op["op"] == "idle":
                t_eff += 0.02 * float(op["duration_ns"])
        return max(shots / 500.0, 0.2) * (1.0 + t_eff / 1000.0) * (1.0 + 0.25 * (len(measure) - 1))

    def quote(self, ops, measure, shots) -> float:
        self.quote_calls += 1
        return self._calc_cost(ops, measure, shots)

    def quote_time(self, ops, measure, shots) -> float | None:
        self.quote_time_calls += 1
        if self.return_none_time:
            return None
        return 0.5 + 0.02 * len(ops)

    def run(self, *args, **kwargs):
        raise AssertionError("Charged endpoint dev.run() MUST NOT be called during dry-run!")

    def calibration(self, *args, **kwargs):
        raise AssertionError("Charged endpoint dev.calibration() MUST NOT be called!")

    def submit_task(self, *args, **kwargs):
        raise AssertionError("Charged endpoint dev.submit_task() MUST NOT be called!")

    def submit_discovery(self, *args, **kwargs):
        raise AssertionError("dev.submit_discovery() MUST NOT be called!")


class SyntheticChipMockDevice(ZeroCostGuardMockDevice):
    """5-qubit synthetic chip simulator (with optional detuned qubit + crash injection)."""

    def __init__(
        self,
        *,
        seed: int = 42,
        fail_on_run_call: int | None = None,
        make_q4_detuned: bool = True,
    ) -> None:
        super().__init__(return_none_time=False)
        self.rng = np.random.default_rng(seed)
        self.q_total = 0.0
        self.query_number = 0
        self.run_calls = 0
        self.fail_on_run_call = fail_on_run_call

        self.approx_freqs = [5.000, 5.120, 5.250, 5.380, 5.500]
        # True frequencies: q0..q3 within +-18 MHz, q4 detuned by +60 MHz (triggers Step 2b!)
        self.true_freqs = [
            5.0123,   # +12.3 MHz
            5.1013,   # -18.7 MHz
            5.2545,   # +4.5 MHz
            5.3710,   # -9.0 MHz
            5.5600 if make_q4_detuned else 5.5060,  # +60 MHz detuned -> flat in Step 2!
        ]
        self.true_pi_amps = [0.38, 0.52, 0.29, 0.64, 0.44]
        self.true_t1_us = [32.0, 24.0, 45.0, 18.0, 29.0]
        self.true_t2_us = [14.0, 9.5, 22.0, 6.5, 11.0]
        self.c0 = [-1.0 + 0.3j, 0.4 - 1.1j, -0.8 - 0.9j, 1.1 + 0.5j, -0.3 + 1.2j]
        self.c1 = [1.2 - 0.5j, -1.0 + 0.8j, 1.1 + 0.7j, -0.9 - 1.0j, 0.9 - 0.8j]
        self.sigma_iq = [0.35, 0.40, 0.30, 0.42, 0.36]

    def info(self) -> dict[str, Any]:
        d = super().info()
        d["approx_frequencies_ghz"] = list(self.approx_freqs)
        return d

    def _simulate_qubit_p1(self, q: int, ops: list[dict[str, Any]]) -> float:
        """Simulate single qubit evolution under sequential ops (exact 2x2 + T1/T2 decay)."""
        f_q = self.true_freqs[q]
        t1_ns = self.true_t1_us[q] * 1000.0
        t2_ns = self.true_t2_us[q] * 1000.0
        pi_amp = self.true_pi_amps[q]

        # Track density matrix in lab-like frame relative to first drive frequency
        rho = np.array([[1.0, 0.0], [0.0, 0.0]], dtype=complex)
        t_cur = 0.0

        sigma_x = np.array([[0.0, 1.0], [1.0, 0.0]], dtype=complex)
        sigma_y = np.array([[0.0, -1j], [1j, 0.0]], dtype=complex)

        def _apply_decay(r: np.ndarray, dt_ns: float) -> np.ndarray:
            p1_new = r[1, 1].real * math.exp(-dt_ns / t1_ns)
            coh = r[0, 1] * math.exp(-dt_ns / t2_ns)
            return np.array([[1.0 - p1_new, coh], [coh.conjugate(), p1_new]], dtype=complex)

        for op in ops:
            kind = op["op"]
            if kind == "idle":
                dur = float(op["duration_ns"])
                phase = 2.0 * math.pi * f_q * dur
                U = np.array([[1.0, 0.0], [0.0, np.exp(-1j * phase)]], dtype=complex)
                rho = _apply_decay(U @ rho @ U.conj().T, dur)
                t_cur += dur
            elif kind == "pulse":
                dur = float(op["duration_ns"])
                if int(op["qubit"]) != q:
                    phase = 2.0 * math.pi * f_q * dur
                    U = np.array([[1.0, 0.0], [0.0, np.exp(-1j * phase)]], dtype=complex)
                    rho = _apply_decay(U @ rho @ U.conj().T, dur)
                    t_cur += dur
                else:
                    amp = float(op["amplitude"])
                    f_d = float(op["frequency_ghz"])
                    phi_p = float(op.get("phase_rad", 0.0))
                    # Transform rho from lab frame to drive frame at t_cur
                    U_r0 = np.array([[1.0, 0.0], [0.0, np.exp(-1j * 2.0 * math.pi * f_d * t_cur)]], dtype=complex)
                    rho_rot = U_r0.conj().T @ rho @ U_r0

                    df = f_q - f_d
                    dw = 2.0 * math.pi * df
                    # Effective rectangular approximation with Gaussian bandwidth factor for speed
                    # Wait: use 20-step lifted Gaussian so detuned pulses have realistic Gaussian selectivity!
                    n_st = 24
                    dt = dur / n_st
                    taus = (np.arange(n_st) + 0.5) * dt
                    g = _lifted_gaussian_envelope(taus, dur)
                    area_g = float(np.sum(g) * dt)
                    # Nominal 40 ns pulse at pi_amp rotates by pi
                    theta_target = math.pi * (amp / pi_amp) * (dur / 40.0)
                    omega_pk = theta_target / area_g
                    drive_op = math.cos(phi_p) * sigma_x + math.sin(phi_p) * sigma_y
                    proj_1 = np.array([[0.0, 0.0], [0.0, 1.0]], dtype=complex)
                    U_p = np.eye(2, dtype=complex)
                    for gv in g:
                        H = dw * proj_1 + 0.5 * (omega_pk * float(gv)) * drive_op
                        U_p = _matrix_exp_2x2_anti_hermitian(H, dt) @ U_p

                    rho_rot = _apply_decay(U_p @ rho_rot @ U_p.conj().T, dur)
                    t_cur += dur
                    # Transform back to lab frame at t_cur
                    U_r1 = np.array([[1.0, 0.0], [0.0, np.exp(-1j * 2.0 * math.pi * f_d * t_cur)]], dtype=complex)
                    rho = U_r1 @ rho_rot @ U_r1.conj().T

        return float(np.clip(rho[1, 1].real, 0.0, 1.0))

    def run(self, ops, measure, shots) -> Result:
        self.run_calls += 1
        if self.fail_on_run_call is not None and self.run_calls == self.fail_on_run_call:
            raise ConnectionLost(504, "simulated gateway timeout")

        cost = self._calc_cost(ops, measure, shots)
        self.query_number += 1
        self.q_total += cost

        iq_rows = []
        for q in measure:
            p1 = self._simulate_qubit_p1(int(q), ops)
            states = self.rng.random(shots) < p1
            centers = np.where(states, self.c1[int(q)], self.c0[int(q)])
            sig = self.sigma_iq[int(q)]
            noise = self.rng.normal(0.0, sig, shots) + 1j * self.rng.normal(0.0, sig, shots)
            iq_rows.append(centers + noise)

        iq = np.vstack(iq_rows)
        return Result(
            qubits=[int(q) for q in measure],
            iq=iq,
            query_number=self.query_number,
            cost=cost,
            query_cost_total=self.q_total,
        )


# ---------------------------------------------------------------------------
# Unit Test Suite
# ---------------------------------------------------------------------------


class TestPhase1Analysis(unittest.TestCase):
    def test_iq_classifier_normal_elongation_and_degenerate(self) -> None:
        rng = np.random.default_rng(123)
        c0 = -1.2 + 0.5j
        c1 = 1.4 - 0.6j
        sigma = 0.35
        iq0 = c0 + rng.normal(0, sigma, 400) + 1j * rng.normal(0, sigma, 400)
        iq1 = c1 + rng.normal(0, sigma, 400) + 1j * rng.normal(0, sigma, 400)

        clf = fit_iq_classifier(iq0, iq1)
        self.assertFalse(clf["degenerate"])
        self.assertAlmostEqual(clf["c0_i"], c0.real, delta=0.08)
        self.assertAlmostEqual(clf["c1_q"], c1.imag, delta=0.08)
        self.assertAlmostEqual(clf["sigma"], sigma, delta=0.05)
        self.assertGreater(clf["snr"], 6.0)
        self.assertLess(clf["elongation_0"], 1.35)
        self.assertLess(clf["elongation_1"], 1.35)

        # Projection maps c0 -> 0 and c1 -> 1
        proj_centers = project_iq(np.array([c0, c1]), clf)
        self.assertAlmostEqual(proj_centers[0], 0.0, delta=0.05)
        self.assertAlmostEqual(proj_centers[1], 1.0, delta=0.05)

        # Classification on 70% |1> mixture
        mix_states = rng.random(500) < 0.7
        mix_iq = np.where(mix_states, c1, c0) + rng.normal(0, sigma, 500) + 1j * rng.normal(0, sigma, 500)
        cls_out = classify_iq(mix_iq, clf)
        self.assertAlmostEqual(cls_out["p1"], 0.7, delta=0.06)
        self.assertAlmostEqual(cls_out["p1_hard"], 0.7, delta=0.06)

        # Elongation anomaly detection (|1> + |2> leakage mixture):
        # EM must NOT lock onto |2> and must still flag elongation anomaly!
        c2 = c1 + 2.0 + 0.2j
        iq1_leaky = np.concatenate(
            [
                c1 + rng.normal(0, 0.25, 250) + 1j * rng.normal(0, 0.25, 250),
                c2 + rng.normal(0, 0.25, 150) + 1j * rng.normal(0, 0.25, 150),
            ]
        )
        clf_leaky = fit_iq_classifier(iq0, iq1_leaky)
        self.assertFalse(clf_leaky["em_separated"])
        self.assertGreater(clf_leaky["elongation_1"], 1.6)
        self.assertTrue(any("elongated" in a for a in clf_leaky["anomalies"]))
        # Verify c1 was NOT falsely shifted to c2
        est_c1 = complex(clf_leaky["c1_i"], clf_leaky["c1_q"])
        self.assertGreater(abs(est_c1 - c2), 0.8)

        # Genuine |0> + |1> partial-excitation mixture SHOULD trigger EM separation and recover c1
        iq1_partial = np.concatenate(
            [
                c0 + rng.normal(0, sigma, 180) + 1j * rng.normal(0, sigma, 180),
                c1 + rng.normal(0, sigma, 220) + 1j * rng.normal(0, sigma, 220),
            ]
        )
        clf_part = fit_iq_classifier(iq0, iq1_partial)
        self.assertTrue(clf_part["em_separated"])
        self.assertAlmostEqual(clf_part["c1_i"], c1.real, delta=0.12)
        self.assertAlmostEqual(clf_part["c1_q"], c1.imag, delta=0.12)

        # Degenerate cloud guard (identical centers)
        clf_deg = fit_iq_classifier(iq0, iq0)
        self.assertTrue(clf_deg["degenerate"])
        self.assertEqual(clf_deg["snr"], 0.0)
        self.assertEqual(classify_iq(iq0, clf_deg)["p1"], 0.5)

        # Degenerate zero-variance guard
        clf_zero = fit_iq_classifier(np.full(10, c0), np.full(10, c1))
        self.assertTrue(clf_zero["degenerate"])
        self.assertTrue(math.isfinite(clf_zero["snr"]))

    def test_ramsey_handout_3_2_positive_and_negative_detuning(self) -> None:
        """Verify Handout §3.2 Ramsey sign convention via exact 2x2 unitary simulation."""
        f_drive = 5.1000
        # Case A: positive detuning +12.3 MHz, T2* = 12 us, 200 ns sequential offset
        p1_x_pos, p1_y_pos = simulate_ramsey_handout_3_2(
            RAMSEY_IDLE_NS, f_drive + 0.0123, f_drive, t2_us=12.0, seq_offset_ns=200.0
        )
        fit_pos = fit_quadrature_ramsey(RAMSEY_IDLE_NS, p1_x_pos, p1_y_pos, f_drive, shots=200)
        self.assertAlmostEqual(fit_pos["df_mhz"], +12.3, delta=0.15)
        self.assertAlmostEqual(fit_pos["freq_ghz"], f_drive + 0.0123, delta=2e-4)
        self.assertAlmostEqual(fit_pos["t2_us"], 12.0, delta=0.8)
        # Verify well-conditioned finite uncertainties at T2 = 12 us
        self.assertTrue(math.isfinite(fit_pos["df_err_ghz"]) and 0.0 < fit_pos["df_err_ghz"] < 1e-3)
        self.assertTrue(math.isfinite(fit_pos["t2_err_us"]) and 0.0 < fit_pos["t2_err_us"] < 30.0)

        # Case A2: longer T2* = 50 us -> verify well-conditioned finite positive uncertainties
        p1_x_long, p1_y_long = simulate_ramsey_handout_3_2(
            RAMSEY_IDLE_NS, f_drive + 0.0065, f_drive, t2_us=50.0, seq_offset_ns=200.0
        )
        fit_long = fit_quadrature_ramsey(RAMSEY_IDLE_NS, p1_x_long, p1_y_long, f_drive, shots=200)
        self.assertAlmostEqual(fit_long["df_mhz"], +6.5, delta=0.15)
        self.assertTrue(math.isfinite(fit_long["df_err_ghz"]) and 0.0 < fit_long["df_err_ghz"] < 1e-3)
        self.assertTrue(math.isfinite(fit_long["t2_err_us"]) and 0.0 < fit_long["t2_err_us"] < 500.0)

        # Case B: negative detuning -18.7 MHz, T2* = 8 us, 200 ns sequential offset
        p1_x_neg, p1_y_neg = simulate_ramsey_handout_3_2(
            RAMSEY_IDLE_NS, f_drive - 0.0187, f_drive, t2_us=8.0, seq_offset_ns=200.0
        )
        fit_neg = fit_quadrature_ramsey(RAMSEY_IDLE_NS, p1_x_neg, p1_y_neg, f_drive, shots=200)
        self.assertAlmostEqual(fit_neg["df_mhz"], -18.7, delta=0.15)
        self.assertAlmostEqual(fit_neg["freq_ghz"], f_drive - 0.0187, delta=2e-4)
        self.assertAlmostEqual(fit_neg["t2_us"], 8.0, delta=0.6)

        # Case B2: high detuning +38.0 MHz (unaliased within +-50 MHz Nyquist of 10 ns step!)
        t_arr = np.asarray(RAMSEY_IDLE_NS, dtype=float)
        theta_38 = 2.0 * math.pi * 0.038 * (t_arr + 200.0)
        env_38 = np.exp(-t_arr / 10000.0)
        p1_x_38 = 0.5 * (1.0 + 0.9 * env_38 * np.cos(theta_38))
        p1_y_38 = 0.5 * (1.0 - 0.9 * env_38 * np.sin(theta_38))
        fit_38 = fit_quadrature_ramsey(RAMSEY_IDLE_NS, p1_x_38, p1_y_38, f_drive, shots=200)
        self.assertAlmostEqual(fit_38["df_mhz"], +38.0, delta=0.15)
        self.assertAlmostEqual(fit_38["t2_us"], 10.0, delta=0.5)

        # Case B3: detuning near Nyquist limit (+45 MHz > 85% of 50 MHz) flags anomaly
        theta_45 = 2.0 * math.pi * 0.045 * (t_arr + 200.0)
        p1_x_45 = 0.5 * (1.0 + 0.9 * env_38 * np.cos(theta_45))
        p1_y_45 = 0.5 * (1.0 - 0.9 * env_38 * np.sin(theta_45))
        fit_45 = fit_quadrature_ramsey(RAMSEY_IDLE_NS, p1_x_45, p1_y_45, f_drive, shots=200)
        self.assertAlmostEqual(fit_45["df_mhz"], +45.0, delta=0.2)
        self.assertTrue(any("near_ramsey_nyquist_limit" in a for a in fit_45["anomalies"]))

        # Case C: noisy 100-shot sampling at -14.2 MHz
        rng = np.random.default_rng(77)
        p1_x_n, p1_y_n = simulate_ramsey_handout_3_2(
            RAMSEY_IDLE_NS, f_drive - 0.0142, f_drive, t2_us=10.0, seq_offset_ns=200.0
        )
        obs_x = rng.binomial(100, np.clip(p1_x_n, 0, 1)) / 100.0
        obs_y = rng.binomial(100, np.clip(p1_y_n, 0, 1)) / 100.0
        fit_noisy = fit_quadrature_ramsey(RAMSEY_IDLE_NS, obs_x, obs_y, f_drive, shots=100)
        self.assertAlmostEqual(fit_noisy["df_mhz"], -14.2, delta=0.5)
        self.assertLess(fit_noisy["df_mhz"], 0.0)

        # Case D: beating / non-monotonic revival anomaly
        revival_x = np.array([0.98, 0.55, 0.52, 0.50, 0.96, 0.51])
        revival_y = np.array([0.50, 0.51, 0.49, 0.50, 0.52, 0.50])
        fit_rev = fit_quadrature_ramsey(RAMSEY_IDLE_NS, revival_x, revival_y, f_drive, shots=200)
        self.assertTrue(any("non_monotonic" in a for a in fit_rev["anomalies"]))

    def test_coarse_rabi_partial_full_multi_and_flat(self) -> None:
        amps = np.linspace(0.125, 1.0, 8)
        c0 = -1.0 + 0.4j
        c1 = 1.2 - 0.6j
        rng = np.random.default_rng(99)

        for true_pi in (0.85, 0.42, 0.24):
            p1 = 0.5 * (1.0 - np.cos(math.pi * amps / true_pi))
            iq_means = c0 + p1 * (c1 - c0) + (rng.normal(0, 0.03, len(amps)) + 1j * rng.normal(0, 0.03, len(amps)))
            fit = fit_rabi_cosine(amps, iq_means, iq0_center=c0, sigma0=0.35, shots=100)
            self.assertFalse(fit["is_flat"])
            self.assertAlmostEqual(fit["pi_amp"], true_pi, delta=0.03)
            self.assertAlmostEqual(fit["pi2_amp"], true_pi / 2.0, delta=0.02)

        # Flat / detuned qubit detection
        iq_flat = c0 + rng.normal(0, 0.035, len(amps)) + 1j * rng.normal(0, 0.035, len(amps))
        fit_flat = fit_rabi_cosine(amps, iq_flat, iq0_center=c0, sigma0=0.35, shots=100)
        self.assertTrue(fit_flat["is_flat"])
        self.assertGreater(fit_flat["pi_amp"], 0.0)
        self.assertLessEqual(fit_flat["pi_amp"], 1.0)

    def test_freq_peak_search(self) -> None:
        f_grid = np.linspace(5.40, 5.60, 11)
        f_true = 5.546
        c0 = -0.5 + 0.8j
        c1 = 1.1 - 0.4j
        p1 = np.exp(-0.5 * ((f_grid - f_true) / 0.015) ** 2)
        iq_means = c0 + p1 * (c1 - c0)
        pk = fit_freq_peak(f_grid, iq_means, iq0_center=c0, sigma0=0.30, shots=100)
        self.assertTrue(pk["found_peak"])
        self.assertAlmostEqual(pk["best_freq_ghz"], f_true, delta=0.01)

    def test_refined_rabi_error_amplified(self) -> None:
        counts = [1, 1, 1, 3, 5]
        init_pi = 0.40
        for true_pi in (0.424, 0.376, 0.400, 0.560):
            amps = [0.92 * init_pi, 1.00 * init_pi, 1.08 * init_pi, 1.00 * init_pi, 1.00 * init_pi]
            eff = np.asarray(counts) * np.asarray(amps)
            p1 = 0.5 - 0.48 * np.cos(math.pi * eff / true_pi)
            fit = fit_refined_rabi(counts, amps, p1, init_pi_amp=init_pi)
            self.assertAlmostEqual(fit["pi_amp"], true_pi, delta=0.002)
            self.assertAlmostEqual(fit["pi2_amp"], true_pi / 2.0, delta=0.001)

    def test_t1_decay_fit_and_anomalies(self) -> None:
        t_ns = np.asarray(T1_IDLE_NS, dtype=float)
        t_us = t_ns / 1000.0
        p1 = 0.94 * np.exp(-t_us / 28.5) + 0.02
        fit = fit_t1_decay(t_ns, p1)
        self.assertAlmostEqual(fit["t1_us"], 28.5, delta=0.2)
        self.assertAlmostEqual(fit["offset"], 0.02, delta=0.01)
        self.assertEqual(fit["anomalies"], [])

        # Elevated offset anomaly
        p1_thermal = 0.70 * np.exp(-t_us / 20.0) + 0.25
        fit_th = fit_t1_decay(t_ns, p1_thermal)
        self.assertTrue(any("elevated_t1_offset" in a for a in fit_th["anomalies"]))

        # Non-monotonic revival anomaly
        p1_rev = np.array([0.95, 0.65, 0.40, 0.72, 0.20])
        fit_rev = fit_t1_decay(t_ns, p1_rev)
        self.assertTrue(any("non_monotonic_t1_revival" in a for a in fit_rev["anomalies"]))


class TestPhase1DryRunAndEndToEnd(unittest.TestCase):
    def test_dry_run_zero_cost_with_float_and_none_quote_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dry_test"
            for ret_none in (False, True):
                mock_dev = ZeroCostGuardMockDevice(return_none_time=ret_none)
                res = run_dry_run(mock_dev, [0, 1, 2, 3, 4, 5, 6], out_dir, max_q=35.0)
                self.assertEqual(res["delta_q"], 0.0)
                self.assertGreater(mock_dev.quote_calls, 25)
                self.assertGreater(mock_dev.quote_time_calls, 25)
                self.assertAlmostEqual(res["plan"]["total_cost_q"], 19.57008, delta=0.05)
                self.assertGreater(
                    res["plan"]["step2b_reprobe_5q_cost_q"], res["plan"]["step2b_reprobe_cost_q"]
                )
                if ret_none:
                    self.assertIsNone(res["plan"]["total_sim_seconds"])
                    self.assertIn("N/A", res["report"])
                else:
                    self.assertIsNotNone(res["plan"]["total_sim_seconds"])

            # Verify CLI flags --dry-run and --dry both exit 0 without charging
            mock_cli = ZeroCostGuardMockDevice(return_none_time=True)
            rc1 = cli_main(["--dry-run", "--output-dir", str(out_dir)], dev=mock_cli)
            rc2 = cli_main(["--dry", "--output-dir", str(out_dir)], dev=mock_cli)
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)

    def test_end_to_end_live_resume_and_dashboard_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "run_live"
            dev = SyntheticChipMockDevice(seed=101, make_q4_detuned=True)

            runner = Phase1Runner(dev, out_dir, max_q=40.0)
            summary = runner.execute([0, 1, 2, 3, 4, 5, 6])

            # Check adaptive Step 2b fired for detuned q4 and reprobe fit is in summary
            self.assertIn("2b", summary["completed_steps"])
            self.assertTrue((out_dir / "step2_rabi_coarse" / "freq_search_q4.json").exists())
            self.assertTrue((out_dir / "step2_rabi_coarse" / "rabi_reprobe.json").exists())
            self.assertIsNotNone(summary["qubits"]["4"]["rabi_reprobe_fit"])

            # Verify recovered physics parameters for all 5 qubits
            for q in range(5):
                qs = summary["qubits"][str(q)]
                self.assertAlmostEqual(qs["freq_ghz"], dev.true_freqs[q], delta=0.002)
                self.assertAlmostEqual(qs["pi_amp"], dev.true_pi_amps[q], delta=0.04)
                self.assertGreater(qs["t1_us"], 5.0)
                self.assertGreater(qs["t2_us"], 2.0)

            # Verify EVERY saved per-step JSON file parses cleanly in dashboard/parser.py!
            expected_kinds = {
                "step0_recon/device_info.json": "device_info",
                "step1_ground/ground_baseline.json": "experiment",
                "step2_rabi_coarse/rabi_coarse.json": "sweep",
                "step2_rabi_coarse/freq_search_q4.json": "sweep",
                "step2_rabi_coarse/rabi_reprobe.json": "sweep",
                "step3_excited/excited_baseline.json": "experiment",
                "step4_ramsey/ramsey_x.json": "sweep",
                "step4_ramsey/ramsey_y.json": "sweep",
                "step5_rabi_refined/rabi_refined.json": "sweep",
                "step6_t1/t1_decay.json": "sweep",
            }
            for rel_path, exp_kind in expected_kinds.items():
                fpath = out_dir / rel_path
                self.assertTrue(fpath.exists(), f"Missing expected file {rel_path}")
                parsed = parse_uploaded_bytes(fpath.name, fpath.read_bytes())
                self.assertEqual(
                    parsed["detected_kind"],
                    exp_kind,
                    f"{rel_path}: expected detected_kind={exp_kind}, got {parsed['detected_kind']}",
                )
                self.assertEqual(parsed["qubits"], [0, 1, 2, 3, 4])
                self.assertTrue(parsed["summary"], f"{rel_path}: empty summary")
                if exp_kind in ("experiment", "sweep"):
                    self.assertTrue(parsed["query_numbers"], f"{rel_path}: missing query_numbers")
                    self.assertGreater(parsed["shots"], 0)
                if exp_kind == "sweep":
                    self.assertGreater(parsed["summary"]["n_points"], 0)
                    self.assertIn(
                        parsed["summary"]["x_label"],
                        ("amplitudes", "frequencies_ghz", "durations_ns"),
                    )

            # Verify summary JSON is valid and does not falsely trigger discovery_report
            summary_parsed = parse_uploaded_bytes(
                "phase1_summary.json", (out_dir / "phase1_summary.json").read_bytes()
            )
            self.assertEqual(summary_parsed["detected_kind"], "generic_json")

            # Verify --resume-dir skips all completed steps with ZERO new dev.run calls!
            guard_dev = ZeroCostGuardMockDevice()
            resumed_runner = Phase1Runner(guard_dev, out_dir, resume_dir=out_dir, max_q=35.0)
            resumed_summary = resumed_runner.execute([0, 1, 2, 3, 4, 5, 6])
            self.assertEqual(resumed_summary["cost_summary"]["spent_this_run_q"], 0.0)

    def test_step_modules_interface(self) -> None:
        """Verify all 7 per-step modules expose uniform build_dry_run_specs / run_step APIs."""
        mock_dev = ZeroCostGuardMockDevice()
        info = mock_dev.info()
        self.assertEqual(sorted(STEP_MODULES.keys()), [0, 1, 2, 3, 4, 5, 6])
        for step_id, mod in STEP_MODULES.items():
            self.assertEqual(mod.STEP_ID, step_id)
            spec = mod.build_dry_run_specs(info)
            self.assertEqual(spec["step"], str(step_id))
            self.assertTrue(spec["files"])
            for rel_f in spec["files"]:
                self.assertTrue(rel_f.startswith(mod.STEP_NAME + "/"))
            self.assertTrue(callable(mod.run_step))
            self.assertTrue(callable(mod.has_saved_artifacts))

    def test_connection_lost_partial_sweep_resume_and_budget_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "run_crash"
            # Crash on the 4th dev.run call (Step 1 is call #1; Step 2 points 0,1 are #2,#3; point 2 crashes!)
            crash_dev = SyntheticChipMockDevice(seed=7, fail_on_run_call=4, make_q4_detuned=False)
            runner = Phase1Runner(crash_dev, out_dir, max_q=35.0)
            with self.assertRaises(ConnectionLost):
                runner.execute([0, 1, 2])

            # Confirm NO retry occurred (exactly 4 run calls) and 2/8 sweep points were saved atomically!
            self.assertEqual(crash_dev.run_calls, 4)
            coarse_path = out_dir / "step2_rabi_coarse" / "rabi_coarse.json"
            sw_partial = load_sweep(coarse_path)
            self.assertEqual(len(sw_partial["points"]), 2)
            # Partial sweep must ALSO parse cleanly in dashboard/parser.py!
            parsed_partial = parse_uploaded_bytes(coarse_path.name, coarse_path.read_bytes())
            self.assertEqual(parsed_partial["detected_kind"], "sweep")
            self.assertEqual(parsed_partial["summary"]["n_points"], 2)

            # Resume from crash_dir: should run ONLY remaining 6 points of Step 2!
            resume_dev = SyntheticChipMockDevice(seed=7, make_q4_detuned=False)
            runner2 = Phase1Runner(resume_dev, out_dir, resume_dir=out_dir, max_q=35.0)
            runner2.execute([0, 1, 2])
            self.assertEqual(resume_dev.run_calls, 6)
            self.assertEqual(len(load_sweep(coarse_path)["points"]), 8)

            # Test --max-q budget guard aborts before exceeding cap
            tight_dir = Path(tmp) / "run_budget"
            budget_dev = SyntheticChipMockDevice(seed=7, make_q4_detuned=False)
            budget_runner = Phase1Runner(budget_dev, tight_dir, max_q=2.0)
            with self.assertRaises(BudgetExceededError):
                budget_runner.execute([0, 1, 2])
            # Step 1 (1.20 Q) + Step 2 pt 0 (0.48 Q) = 1.68 Q <= 2.0; pt 1 (+0.48 = 2.16 > 2.0) aborts!
            self.assertLessEqual(budget_runner.spent_this_run_q, 2.0)
            self.assertTrue((tight_dir / "phase1_summary.json").exists())

    def test_subset_resume_never_charges_incomplete_prerequisites(self) -> None:
        """Verify `--steps 5,6 --resume-dir <partial_step4>` raises cleanly with ZERO dev.run calls."""
        with tempfile.TemporaryDirectory() as tmp:
            partial_dir = Path(tmp) / "partial_step4"
            # Complete Steps 0..3 (1 + 8 + 1 = 10 run calls), then crash during Step 4 pt 3 (call #14)
            dev_partial = SyntheticChipMockDevice(seed=11, fail_on_run_call=14, make_q4_detuned=False)
            runner = Phase1Runner(dev_partial, partial_dir, max_q=35.0)
            with self.assertRaises(ConnectionLost):
                runner.execute([0, 1, 2, 3, 4])

            self.assertEqual(len(load_sweep(partial_dir / "step4_ramsey" / "ramsey_x.json")["points"]), 3)
            self.assertFalse((partial_dir / "step4_ramsey" / "ramsey_y.json").exists())

            # Now request --steps 5,6 with ZeroCostGuardMockDevice: MUST raise RuntimeError, NEVER call dev.run!
            guard_dev = ZeroCostGuardMockDevice()
            subset_runner = Phase1Runner(guard_dev, partial_dir, resume_dir=partial_dir, max_q=35.0)
            with self.assertRaises(RuntimeError):
                subset_runner.execute([5, 6])

    def test_find_resume_file_precedence_and_fresh_run_isolation(self) -> None:
        """Fresh runs (resume_dir=None) ignore pre-existing files; resumed runs prefer output_dir."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            res_dir = Path(tmp) / "res"
            (out_dir / "step0_recon").mkdir(parents=True)
            (res_dir / "step0_recon").mkdir(parents=True)
            f_out = out_dir / "step0_recon" / "device_info.json"
            f_res = res_dir / "step0_recon" / "device_info.json"
            f_out.write_text("{}", encoding="utf-8")
            f_res.write_text("{}", encoding="utf-8")

            guard_dev = ZeroCostGuardMockDevice()
            # Fresh run (resume_dir=None) must NOT silently pick up files in output_dir
            ctx_fresh = Phase1Context(guard_dev, out_dir, resume_dir=None)
            self.assertIsNone(ctx_fresh.find_resume_file("step0_recon/device_info.json"))

            # Resumed run prefers newer progress in output_dir over older resume_dir
            ctx_resumed = Phase1Context(guard_dev, out_dir, resume_dir=res_dir)
            self.assertEqual(ctx_resumed.find_resume_file("step0_recon/device_info.json"), f_out)
            f_out.unlink()
            self.assertEqual(ctx_resumed.find_resume_file("step0_recon/device_info.json"), f_res)

    def test_live_cli_aborts_if_sim_time_exceeds_limit(self) -> None:
        """Live mode must abort before charging if any quoted query >= 120 s."""

        class SlowMockDevice(ZeroCostGuardMockDevice):
            def quote_time(self, ops, measure, shots) -> float:
                return 125.0

        with tempfile.TemporaryDirectory() as tmp:
            slow_dev = SlowMockDevice()
            rc = cli_main(["--yes", "--output-dir", tmp], dev=slow_dev)
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
