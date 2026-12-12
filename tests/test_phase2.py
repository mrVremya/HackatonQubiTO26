"""Comprehensive synthetic unit tests for Phase 2 (Steps 2-7) scripts and shared helpers.

NEVER calls live server endpoints; uses pure-NumPy physics simulators and mock Device objects.
Tests:
  1. Exact 2x2 unitary physics: Hahn Echo (C_echo = 1 - 2*P1), Flux-Ramsey sign & SQUID fit,
     and static ZZ two-delay unwrapping across [40, 400] ns and [0, 20] ns.
  2. `common.load_calibrated_params` override chain (Phase 1 -> Q3 ZZ freq -> Q3 recal amps) & clamping.
  3. `--dry-run` / `--dry` zero-cost guarantee across ALL 6 scripts (step2..step7) with both
     float and `None` returns from `quote_time()`.
  4. End-to-end synthetic runs of ALL 6 scripts verifying:
       - All emitted sweep JSONs parse cleanly via `dashboard/parser.py` (`detected_kind == "sweep"`).
       - Accurate physics recovery (recal pi_amp, T1/T2*/T2_echo, crosstalk matrix, ZZ shifts,
         SQUID d_q / flux offset / flux crosstalk, ef anharmonicity, DRAG optimum).
       - `--resume` spends 0 Q on completed runs.
       - `ConnectionLost` aborts cleanly without retrying (exit code 3).
       - `--max-q` aborts before overspending (exit code 2, 0 charged calls).
"""

from __future__ import annotations

import contextlib
import io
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
from phase2 import (
    common,
    step2_q3_recal,
    step3_coherence_long,
    step4_crosstalk_scan,
    step5_zz_all_pairs,
    step6_flux_probe,
    step7_leakage_drag,
)
from phase2.step3_coherence_long import fit_visibility_decay
from phase2.step5_zz_all_pairs import extract_zz_from_two_delays
from phase2.step6_flux_probe import fit_squid_asymmetry, squid_df_mhz, squid_freq_ghz
from qhack_client import ConnectionLost, Result


# ---------------------------------------------------------------------------
# Exact 2x2 Unitary + Lindblad Helpers (Handout §3.1 - §3.4)
# ---------------------------------------------------------------------------


def _expm_2x2_herm(H: np.ndarray, dt: float) -> np.ndarray:
    """Exact 2x2 exp(-i * H * dt) for Hermitian H."""
    evals, evecs = np.linalg.eigh(H)
    return (evecs * np.exp(-1j * evals * dt)) @ evecs.conj().T


def _lifted_gaussian(tau: np.ndarray, T: float) -> np.ndarray:
    sigma = T / 4.0
    e0 = math.exp(-0.5 * (T / (2.0 * sigma)) ** 2)
    raw = np.exp(-0.5 * ((tau - 0.5 * T) / sigma) ** 2)
    return (raw - e0) / (1.0 - e0)


def _pulse_u_2x2(df_ghz: float, angle_rad: float, phase_rad: float, duration_ns: float = 40.0) -> np.ndarray:
    """Exact 2x2 lifted-Gaussian pulse unitary in the drive frame (Handout §3.2)."""
    sx = np.array([[0.0, 1.0], [1.0, 0.0]], dtype=complex)
    sy = np.array([[0.0, -1j], [1j, 0.0]], dtype=complex)
    p1 = np.array([[0.0, 0.0], [0.0, 1.0]], dtype=complex)

    n_st = 40
    dt = duration_ns / n_st
    taus = (np.arange(n_st) + 0.5) * dt
    g = _lifted_gaussian(taus, duration_ns)
    omega_peak = angle_rad / float(np.sum(g) * dt)
    dw = 2.0 * math.pi * df_ghz
    drive_op = math.cos(phase_rad) * sx + math.sin(phase_rad) * sy

    U = np.eye(2, dtype=complex)
    for gv in g:
        H = dw * p1 + 0.5 * (omega_peak * float(gv)) * drive_op
        U = _expm_2x2_herm(H, dt) @ U
    return U


# ---------------------------------------------------------------------------
# Mock Devices
# ---------------------------------------------------------------------------


class ZeroCostGuardMockDevice:
    """Mock Device that fails immediately if ANY charged endpoint or submission is called."""

    def __init__(self, *, return_none_time: bool = False) -> None:
        self.return_none_time = return_none_time
        self.q_total = 25.0
        self.quote_calls = 0
        self.quote_time_calls = 0

    def info(self) -> dict[str, Any]:
        return {
            "name": "Mock-Artifact-X5",
            "n_qubits": 5,
            "approx_frequencies_ghz": [5.48, 5.15, 5.04, 5.33, 4.95],
            "nominal_cz_duration_ns": 60.0,
        }

    def pricing(self) -> dict[str, Any]:
        return {"Q0": 600.0}

    def status(self) -> dict[str, Any]:
        return {
            "team": "test-team",
            "query_cost_total": self.q_total,
            "efficiency": 1.0 / (1.0 + self.q_total / 600.0),
            "queries": 76,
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
        return 0.4 + 0.02 * len(ops)

    def run(self, *args, **kwargs):
        raise AssertionError("Charged endpoint dev.run() MUST NOT be called!")

    def calibration(self, *args, **kwargs):
        raise AssertionError("Charged endpoint dev.calibration() MUST NOT be called!")

    def submit_task(self, *args, **kwargs):
        raise AssertionError("Charged endpoint dev.submit_task() MUST NOT be called!")

    def submit_discovery(self, *args, **kwargs):
        raise AssertionError("dev.submit_discovery() MUST NOT be called!")


class Phase2SyntheticChipMockDevice(ZeroCostGuardMockDevice):
    """Rich 5-qubit synthetic chip simulator exercising all Phase 2 physics & alien effects."""

    def __init__(
        self,
        *,
        seed: int = 123,
        fail_on_run_call: int | None = None,
    ) -> None:
        super().__init__(return_none_time=False)
        self.rng = np.random.default_rng(seed)
        self.q_total = 25.0
        self.query_number = 76
        self.run_calls = 0
        self.fail_on_run_call = fail_on_run_call

        # True parameters matching Artifact X-5 ballpark
        self.true_freqs = [5.464976, 5.171586, 5.061387, 5.309746, 4.930193]
        self.true_pi_amps = [0.3755, 0.4105, 0.4278, 0.4400, 0.1365]  # Q3 true pi_amp = 0.44 (vs 0.4838 Phase 1)
        self.true_t1_us = [32.0, 80.0, 75.0, 35.0, 68.0]
        self.true_t1_offset = [0.16, 0.0, 0.0, 0.0, 0.0]  # Q0 has real steady-state B = 0.16!
        self.true_t2_star_us = [35.0, 14.0, 60.0, 28.0, 55.0]
        self.true_t2_echo_us = [36.0, 60.0, 62.0, 30.0, 56.0]  # Q1 has strong non-Markovian dephasing (60/14 = 4.3)!
        self.true_alpha_ghz = [-0.240, -0.265, -0.230, -0.250, -0.285]
        self.true_squid_d = [0.30, 0.45, 0.20, 0.55, 0.35]
        self.true_flux_phi0 = [0.0, 0.0, 0.015, 0.0, 0.0]  # Q2 has hidden flux offset phi0 = +0.015!
        self.flux_dephasing_qubits = {4}  # Q4 has fast flux-dependent dephasing away from phi=0!
        self.true_drag_opt = [0.0, 1.0, 0.0, 0.0, 0.0]  # Q1 benefits from drag = +1.0 ns!

        # Static ZZ matrix in MHz (symmetric)
        self.zz_mhz: dict[tuple[int, int], float] = {
            (0, 3): 20.1,
            (3, 0): 20.1,
            (0, 1): 1.8,
            (1, 0): 1.8,
            (3, 2): -1.2,
            (2, 3): -1.2,
        }
        # Flux crosstalk matrix M[flux_q, spec_q]: effective flux induced on spec_q = M * phi_flux_q
        self.flux_crosstalk: dict[tuple[int, int], float] = {
            (0, 1): 0.05,  # 5% flux crosstalk onto Q1 -> df ~ -1.68 MHz (inside +-2.5 MHz @ 100 ns!)
        }
        # Drive crosstalk: driving Q1 puts 0.18 excitation onto Q2
        self.drive_crosstalk: dict[tuple[int, int], float] = {
            (1, 2): 0.18,
        }

        # Readout IQ centers (|0>, |1>, |2>) and tight sigma for deterministic, clean unit tests
        self.c0 = [-0.31 + 0.95j, 0.74 - 0.68j, 1.00 + 0.17j, -0.88 + 0.31j, 0.17 - 1.02j]
        self.c1 = [0.84 + 0.43j, -0.86 - 0.38j, -0.36 + 0.89j, 0.47 - 0.88j, 0.89 + 0.45j]
        self.c2 = [0.10 - 0.90j, 0.15 + 0.95j, -0.95 - 0.60j, 0.95 + 0.70j, -0.85 + 0.55j]
        self.sigma_iq = [0.18, 0.18, 0.18, 0.18, 0.18]

    def make_phase1_summary(self) -> dict[str, Any]:
        """Build a realistic phase1_summary.json payload matching this synthetic chip."""
        qubits_dict: dict[str, Any] = {}
        for q in range(5):
            c0, c1 = self.c0[q], self.c1[q]
            diff = c1 - c0
            sep = abs(diff)
            sig = self.sigma_iq[q]
            # Deliberately give Q3 Phase 1's old off-resonant freq & pi_amp so override chain is tested!
            f_p1 = 5.318924 if q == 3 else self.true_freqs[q]
            pi_p1 = 0.483788 if q == 3 else self.true_pi_amps[q]
            qubits_dict[str(q)] = {
                "freq_ghz": f_p1,
                "pi_amp": pi_p1,
                "pi2_amp": 0.5 * pi_p1,
                "iq_classifier": {
                    "c0_i": float(c0.real),
                    "c0_q": float(c0.imag),
                    "c1_i": float(c1.real),
                    "c1_q": float(c1.imag),
                    "unit_i": float(diff.real / sep),
                    "unit_q": float(diff.imag / sep),
                    "sep": float(sep),
                    "sigma": float(sig),
                    "sigma0": float(sig),
                    "sigma1": float(sig),
                    "snr": float(sep / sig),
                    "degenerate": False,
                },
            }
        return {"phase": "phase1", "qubits": qubits_dict}

    def make_zz_summary(self) -> dict[str, Any]:
        return {
            "fit_q0_0": {"freq_ghz": self.true_freqs[3]},
            "fit_q0_1": {"freq_ghz": self.true_freqs[3] + 0.0201},
            "zz_shift_mhz": 20.1,
        }

    def _effective_freq(self, q: int, fluxes: list[float], p1_excited: list[float]) -> float:
        # Local flux + flux crosstalk
        phi_eff = fluxes[q]
        for fq in range(5):
            if fq != q and abs(fluxes[fq]) > 0.0:
                phi_eff += self.flux_crosstalk.get((fq, q), 0.0) * fluxes[fq]
        # SQUID frequency shift relative to phi=0
        df_flux_ghz = squid_df_mhz(
            phi_eff,
            self.true_freqs[q],
            self.true_squid_d[q],
            self.true_alpha_ghz[q],
            self.true_flux_phi0[q],
        ) / 1000.0
        # Static ZZ shift from neighbors prepared in |1> (threshold 0.7 avoids cliff at p1=0.50)
        df_zz_ghz = 0.0
        for other in range(5):
            if other != q and p1_excited[other] > 0.7:
                df_zz_ghz += self.zz_mhz.get((other, q), 0.0) / 1000.0
        return self.true_freqs[q] + df_flux_ghz + df_zz_ghz

    def _simulate_ops(self, ops: list[dict[str, Any]]) -> tuple[list[float], list[float]]:
        """Simulate all 5 qubits through `ops`, returning `(p1_by_q, p2_by_q)`."""
        # Detect if this sequence is a Hahn Echo (has 2 idles with a pi-pulse in between)
        n_idles = sum(1 for op in ops if op["op"] == "idle")
        is_echo = n_idles == 2
        n_q1_pi_pulses = sum(
            1
            for op in ops
            if op["op"] == "pulse"
            and int(op["qubit"]) == 1
            and abs(float(op["amplitude"]) / self.true_pi_amps[1] - 1.0) < 0.15
        )

        rhos = [np.array([[1.0, 0.0], [0.0, 0.0]], dtype=complex) for _ in range(5)]
        p2_pop = [0.0] * 5
        fluxes = [0.0] * 5
        t_cur = 0.0

        def _free_step(dt_ns: float) -> None:
            nonlocal t_cur
            if dt_ns <= 0.0:
                return
            p1_snap = [float(rhos[k][1, 1].real) for k in range(5)]
            for k in range(5):
                fk = self._effective_freq(k, fluxes, p1_snap)
                phase = 2.0 * math.pi * fk * dt_ns
                U = np.array([[1.0, 0.0], [0.0, np.exp(-1j * phase)]], dtype=complex)
                r = U @ rhos[k] @ U.conj().T

                # T1 decay toward steady-state B_k
                t1_ns = self.true_t1_us[k] * 1000.0
                b_k = self.true_t1_offset[k]
                e1 = math.exp(-dt_ns / t1_ns)
                p1_old = float(r[1, 1].real)
                p1_new = b_k + (p1_old - b_k) * e1 if p1_old > b_k else p1_old

                # T2 decay (echo vs Ramsey, plus flux-dependent dephasing)
                t2_us = self.true_t2_echo_us[k] if is_echo else self.true_t2_star_us[k]
                if k in self.flux_dephasing_qubits and abs(fluxes[k]) >= 0.05:
                    t2_us = 1.2  # fast dephasing at phi != 0 -> vis_ratio ~ exp(-2/1.2) = 0.19!
                coh = r[0, 1] * math.exp(-dt_ns / (t2_us * 1000.0))
                rhos[k] = np.array([[1.0 - p1_new, coh], [coh.conjugate(), p1_new]], dtype=complex)
            t_cur += dt_ns

        for op in ops:
            kind = op["op"]
            if kind == "set_flux":
                fluxes[int(op["qubit"])] = float(op["flux"])
            elif kind == "idle":
                _free_step(float(op["duration_ns"]))
            elif kind == "pulse":
                q = int(op["qubit"])
                dur = float(op["duration_ns"])
                amp = float(op["amplitude"])
                f_d = float(op["frequency_ghz"])
                phi_p = float(op.get("phase_rad", 0.0))
                drag = float(op.get("drag", 0.0))

                p1_snap = [float(rhos[k][1, 1].real) for k in range(5)]
                fq = self._effective_freq(q, fluxes, p1_snap)

                # Check if this pulse is near the 1->2 transition (ef spectroscopy)
                f_ef = fq + self.true_alpha_ghz[q]
                if abs(f_d - f_ef) < 0.060 and p1_snap[q] > 0.3:
                    det_ef = f_d - f_ef
                    # Gaussian line shape with ~18 MHz sigma
                    transfer = math.exp(-0.5 * (det_ef / 0.018) ** 2) * p1_snap[q]
                    p2_pop[q] = min(1.0, p2_pop[q] + 0.85 * transfer)
                    p1_rem = max(0.0, p1_snap[q] - 0.85 * transfer)
                    rhos[q] = np.array([[1.0 - p1_rem - p2_pop[q], 0.0], [0.0, p1_rem]], dtype=complex)
                else:
                    # Standard 0->1 pulse in drive frame
                    U_r0 = np.array([[1.0, 0.0], [0.0, np.exp(-1j * 2.0 * math.pi * f_d * t_cur)]], dtype=complex)
                    rho_rot = U_r0.conj().T @ rhos[q] @ U_r0
                    angle = math.pi * (amp / self.true_pi_amps[q])
                    U_p = _pulse_u_2x2(fq - f_d, angle, phi_p, dur)
                    rho_rot = U_p @ rho_rot @ U_p.conj().T
                    U_r1 = np.array(
                        [[1.0, 0.0], [0.0, np.exp(-1j * 2.0 * math.pi * f_d * (t_cur + dur))]],
                        dtype=complex,
                    )
                    rhos[q] = U_r1 @ rho_rot @ U_r1.conj().T

                    # DRAG leakage penalty on Q1 when drag != true_drag_opt[1] during 3*pi multi-pulse trains
                    if q == 1 and n_q1_pi_pulses >= 3 and abs(amp / self.true_pi_amps[q] - 1.0) < 0.15:
                        err_drag = abs(drag - self.true_drag_opt[1])
                        leak = min(0.08 * (err_drag ** 2), 0.20)
                        if leak > 0.0 and rhos[q][1, 1].real > leak:
                            rhos[q][1, 1] -= leak
                            p2_pop[q] = min(0.5, p2_pop[q] + leak)

                # Drive crosstalk to spectator qubits (only if pulse is resonant on q)
                if abs(f_d - fq) < 0.03:
                    for other in range(5):
                        if other != q and (q, other) in self.drive_crosstalk:
                            xt = self.drive_crosstalk[(q, other)] * (amp / self.true_pi_amps[q])
                            if rhos[other][1, 1].real < xt:
                                rhos[other] = np.array([[1.0 - xt, 0.0], [0.0, xt]], dtype=complex)

                # Other qubits evolve freely during dur
                for k in range(5):
                    if k != q:
                        fk = self._effective_freq(k, fluxes, p1_snap)
                        phase = 2.0 * math.pi * fk * dur
                        Uk = np.array([[1.0, 0.0], [0.0, np.exp(-1j * phase)]], dtype=complex)
                        rhos[k] = Uk @ rhos[k] @ Uk.conj().T
                t_cur += dur

        p1_out = [float(np.clip(rhos[k][1, 1].real, 0.0, 1.0)) for k in range(5)]
        p2_out = [float(np.clip(p2_pop[k], 0.0, 1.0)) for k in range(5)]
        return p1_out, p2_out

    def run(self, ops, measure, shots) -> Result:
        self.run_calls += 1
        if self.fail_on_run_call is not None and self.run_calls == self.fail_on_run_call:
            raise ConnectionLost(504, "Simulated gateway timeout (charged call may have run)")

        cost = self._calc_cost(ops, measure, shots)
        self.query_number += 1
        self.q_total += cost

        p1s, p2s = self._simulate_ops(ops)
        meas_list = [int(q) for q in measure]
        iq_mat = np.zeros((len(meas_list), int(shots)), dtype=complex)
        for idx, q in enumerate(meas_list):
            p2 = p2s[q]
            p1 = min(p1s[q], 1.0 - p2)
            p0 = max(0.0, 1.0 - p1 - p2)
            u = self.rng.random(int(shots))
            centers = np.where(u < p2, self.c2[q], np.where(u < p2 + p1, self.c1[q], self.c0[q]))
            noise = self.rng.normal(0.0, self.sigma_iq[q], size=int(shots)) + 1j * self.rng.normal(
                0.0, self.sigma_iq[q], size=int(shots)
            )
            iq_mat[idx] = centers + noise

        return Result(
            qubits=meas_list,
            iq=iq_mat,
            query_number=self.query_number,
            cost=cost,
            query_cost_total=self.q_total,
        )


# ---------------------------------------------------------------------------
# 1. Exact 2x2 Unitary Physics Verification Tests
# ---------------------------------------------------------------------------


class TestPhase2PhysicsUnitary(unittest.TestCase):
    def test_hahn_echo_exact_unitary_sign_and_detuning_cancellation(self) -> None:
        """Verify Rx(pi/2)->idle(t/2)->Rx(pi)->idle(t/2)->Rx(pi/2) gives C_echo = 1 - 2*P1 = exp(-t/T2_echo)."""
        t2_echo_us = 32.0
        t1_us = 25.0
        delays_ns = [10000.0, 25000.0, 55000.0]

        for df_ghz, tol in ((0.0, 1e-10), (0.0005, 0.015)):
            U_pi2 = _pulse_u_2x2(df_ghz, math.pi / 2.0, 0.0, 40.0)
            U_pi = _pulse_u_2x2(df_ghz, math.pi, 0.0, 40.0)

            def _free(rho: np.ndarray, dt_ns: float) -> np.ndarray:
                U = np.array([[1.0, 0.0], [0.0, np.exp(-1j * 2.0 * math.pi * df_ghz * dt_ns)]], dtype=complex)
                r = U @ rho @ U.conj().T
                p1_new = r[1, 1].real * math.exp(-dt_ns / (t1_us * 1000.0))
                coh = r[0, 1] * math.exp(-dt_ns / (t2_echo_us * 1000.0))
                return np.array([[1.0 - p1_new, coh], [coh.conjugate(), p1_new]], dtype=complex)

            c_echo_vals = []
            for t_ns in delays_ns:
                rho = np.array([[1.0, 0.0], [0.0, 0.0]], dtype=complex)
                rho = U_pi2 @ rho @ U_pi2.conj().T
                rho = _free(rho, 0.5 * t_ns)
                rho = U_pi @ rho @ U_pi.conj().T
                rho = _free(rho, 0.5 * t_ns)
                rho = U_pi2 @ rho @ U_pi2.conj().T
                p1 = float(rho[1, 1].real)
                c_echo = 1.0 - 2.0 * p1
                # With ideal echo, P1 < 0.5 and C_echo = 1 - 2*P1 > 0 matches exp(-t/T2_echo)
                self.assertGreater(c_echo, 0.0)
                self.assertAlmostEqual(c_echo, math.exp(-(t_ns / 1000.0) / t2_echo_us), delta=tol)
                c_echo_vals.append(c_echo)

            fit = fit_visibility_decay(delays_ns, c_echo_vals)
            self.assertAlmostEqual(fit["t2_us"], t2_echo_us, delta=1.0)

    def test_flux_ramsey_sign_and_squid_fit(self) -> None:
        """Verify Flux-Ramsey gives negative df(phi) under Z = s_X - i*s_Y and recovers d_q & phi0."""
        f_zero = 5.300
        d_true = 0.35
        alpha_ghz = -0.25
        phi0_true = 0.012

        U_x = _pulse_u_2x2(0.0, math.pi / 2.0, 0.0, 40.0)
        U_y = _pulse_u_2x2(0.0, math.pi / 2.0, math.pi / 2.0, 40.0)
        rho0 = np.array([[1.0, 0.0], [0.0, 0.0]], dtype=complex)
        rho_after_1 = U_x @ rho0 @ U_x.conj().T

        def _flux_ramsey_z(phi: float, t_ns: float) -> complex:
            df_ghz = squid_df_mhz(phi, f_zero, d_true, alpha_ghz, phi0_true) / 1000.0
            U_f = np.array([[1.0, 0.0], [0.0, np.exp(-1j * 2.0 * math.pi * df_ghz * t_ns)]], dtype=complex)
            rho_f = U_f @ rho_after_1 @ U_f.conj().T
            p1_x = float((U_x @ rho_f @ U_x.conj().T)[1, 1].real)
            p1_y = float((U_y @ rho_f @ U_y.conj().T)[1, 1].real)
            return complex(2.0 * p1_x - 1.0, -(2.0 * p1_y - 1.0))

        z_ref = _flux_ramsey_z(0.0, 0.0)
        phis = [0.05, -0.05, 0.12]
        t_list = [6.0, 6.0, 2.0]
        dfs = []
        for phi, t_ns in zip(phis, t_list):
            z = _flux_ramsey_z(phi, t_ns)
            dtheta = float(np.angle(z / z_ref))
            df_mhz = (dtheta / (2.0 * math.pi * t_ns)) * 1000.0
            self.assertLess(df_mhz, 0.0)  # Flux lowers frequency!
            expected = squid_df_mhz(phi, f_zero, d_true, alpha_ghz, phi0_true)
            self.assertAlmostEqual(df_mhz, expected, delta=0.05)
            dfs.append(df_mhz)

        # Asymmetric points must yield distinct df(+0.05) != df(-0.05)
        self.assertGreater(abs(dfs[0] - dfs[1]), 2.0)

        fit = fit_squid_asymmetry(phis, dfs, [0.5, 0.5, 1.0], f_zero, alpha_ghz=alpha_ghz)
        self.assertAlmostEqual(fit["d_with_offset"], d_true, delta=0.03)
        self.assertAlmostEqual(fit["phi0_est"], phi0_true, delta=0.003)

        # Also test symmetric SQUID (phi0 = 0)
        dfs_sym = [squid_df_mhz(p, f_zero, d_true, alpha_ghz, 0.0) for p in phis]
        fit_sym = fit_squid_asymmetry(phis, dfs_sym, [0.5, 0.5, 1.0], f_zero, alpha_ghz=alpha_ghz)
        self.assertAlmostEqual(fit_sym["d_sym"], d_true, delta=0.02)

    def test_zz_unwrapping_spokes_and_symmetry(self) -> None:
        """Verify two-delay ZZ extraction on [0, 400] ns spokes (+-4.17 MHz) and aliasing anomaly."""
        # Spokes: 3 parallel targets, idle=[0, 400] ns => T_ss = [120, 520] ns (+-4.17 MHz unaliased!)
        for true_zz_mhz in (3.8, 2.2, -1.7, 0.0):
            t_list = [0.0, 400.0]
            t_ss = [120.0 + t for t in t_list]
            z0 = [complex(0.95, 0.0), complex(0.94, 0.0)]
            z1 = [0.95 * np.exp(1j * 2.0 * math.pi * (true_zz_mhz / 1000.0) * t) for t in t_ss]
            ext = extract_zz_from_two_delays(
                t_list, z0, [0.005, 0.005], z1, [0.005, 0.005], n_parallel_targets=3, use_difference_only=False
            )
            self.assertAlmostEqual(ext["zz_mhz"], true_zz_mhz, delta=0.02)
            self.assertAlmostEqual(ext["zz_diff_mhz"], true_zz_mhz, delta=0.02)
            self.assertEqual(ext["anomalies"], [])

        # Visibility drop anomaly check
        z0_v = [complex(0.95, 0.0), complex(0.95, 0.0)]
        z1_v = [complex(0.95, 0.0), complex(0.30, 0.0)]
        ext_v = extract_zz_from_two_delays(
            [0.0, 400.0], z0_v, [0.005, 0.005], z1_v, [0.005, 0.005], n_parallel_targets=3
        )
        self.assertTrue(any("ctrl1_visibility_drop" in a for a in ext_v["anomalies"]))

        # Coarse-vs-diff mismatch (aliasing) anomaly check (residual ~ pi rad => 1.24 MHz > 1.0 MHz)
        z0_a = [complex(0.95, 0.0), complex(0.95, 0.0)]
        z1_a = [0.95 * np.exp(1j * 1.5), 0.95 * np.exp(1j * (-2.9))]
        ext_a = extract_zz_from_two_delays(
            [0.0, 400.0], z0_a, [0.005, 0.005], z1_a, [0.005, 0.005], n_parallel_targets=3
        )
        self.assertTrue(any("possible_zz_aliasing" in a for a in ext_a["anomalies"]))

        # Symmetry check: [0, 20] ns with +20.1 MHz (wraps at T_ss(0)=40 ns, clean via diff over dt=20 ns!)
        true_sym = 20.1
        t_sym = [0.0, 20.0]
        t_ss_sym = [40.0 + t for t in t_sym]
        z0 = [complex(0.9, 0.1), complex(0.9, 0.1)]
        z1 = [z0[k] * np.exp(1j * 2.0 * math.pi * (true_sym / 1000.0) * t_ss_sym[k]) for k in range(2)]
        ext_sym = extract_zz_from_two_delays(
            t_sym, z0, [0.005, 0.005], z1, [0.005, 0.005], n_parallel_targets=1, use_difference_only=True
        )
        self.assertAlmostEqual(ext_sym["zz_mhz"], true_sym, delta=0.02)

    def test_flux_curve_unwraps_past_minus_pi(self) -> None:
        """Verify (+0.12, 2 ns) unwraps past -pi when df < -250 MHz and df(+-0.05) < -5 MHz."""
        chip = Phase2SyntheticChipMockDevice(seed=99)
        summary = chip.make_phase1_summary()
        qparams = {
            q: {
                "freq_ghz": chip.true_freqs[q],
                "pi_amp": chip.true_pi_amps[q],
                "pi2_amp": 0.5 * chip.true_pi_amps[q],
                "clf": summary["qubits"][str(q)]["iq_classifier"],
            }
            for q in range(5)
        }

        # Synthetic Q3 curve where df(+0.05)=-35 MHz, df(-0.05)=-35 MHz, df(+0.12)=-290 MHz
        # At 2 ns, -290 MHz => dtheta = -3.644 rad -> wraps to +2.639 rad (> +0.5 rad)!
        c0, c1 = chip.c0[3], chip.c1[3]
        dfs_mhz = [0.0, -35.0, -35.0, -290.0]
        t_ns_list = [0.0, 6.0, 6.0, 2.0]
        pts_x, pts_y = [], []
        for idx, (df_m, t_ns) in enumerate(zip(dfs_mhz, t_ns_list)):
            th = 2.0 * math.pi * (df_m / 1000.0) * t_ns
            p1_x = 0.5 * (1.0 + 0.92 * math.cos(th))
            p1_y = 0.5 * (1.0 - 0.92 * math.sin(th))
            for p1_val, bucket in ((p1_x, pts_x), (p1_y, pts_y)):
                n_s = 200
                n1 = int(round(p1_val * n_s))
                z = np.array([c1] * n1 + [c0] * (n_s - n1), dtype=complex)
                bucket.append(
                    {
                        "x": step6_flux_probe.FLUX_CURVE_POINTS[idx][0],
                        "query_number": idx + 1,
                        "result": {"qubits": [3], "i": [z.real.tolist()], "q": [z.imag.tolist()]},
                    }
                )

        out = step6_flux_probe.analyze_flux_probe({"curve_q3_x": pts_x, "curve_q3_y": pts_y}, qparams)
        q3_cv = out["qubits"]["3"]["curve"]
        self.assertTrue(q3_cv["unwrapped_past_pi"])
        self.assertTrue(q3_cv["points"][2]["unwrapped_past_pi"])
        self.assertAlmostEqual(q3_cv["points"][2]["df_mhz"], -290.0, delta=5.0)
        self.assertTrue(any("flux_curve_unwrapped_past_pi" in a for a in out["qubits"]["3"]["anomalies"]))

    def test_drag_selection_resists_collinear_c2_leakage(self) -> None:
        """Verify 2D |1>-ball DRAG selection picks minimum leakage even when proj(c2) = 1.5 > 1.2."""
        rng = np.random.default_rng(1234)
        c0 = 0.0 + 0.0j
        c1 = 1.0 + 0.0j
        # Collinear |2> center BEYOND |1> -> 1D projection gives proj(c2) = +1.5!
        c2_collinear = 1.5 + 0.0j
        sigma = 0.12
        clf = {
            "c0_i": 0.0,
            "c0_q": 0.0,
            "c1_i": 1.0,
            "c1_q": 0.0,
            "unit_i": 1.0,
            "unit_q": 0.0,
            "sep": 1.0,
            "sigma": sigma,
            "sigma0": sigma,
            "sigma1": sigma,
            "snr": 1.0 / sigma,
            "degenerate": False,
        }
        qparams = {q: {"freq_ghz": 5.0, "pi_amp": 0.3, "pi2_amp": 0.15, "clf": clf} for q in range(5)}

        # Grid [-2, -1, 0, +1, +2]: drag=+1 has 0% leakage; drag=-2 has 40% collinear |2> leakage!
        leak_by_drag = {-2.0: 0.40, -1.0: 0.25, 0.0: 0.12, 1.0: 0.0, 2.0: 0.15}
        pts = []
        for idx, dval in enumerate(step7_leakage_drag.DRAG_GRID_Q0124):
            n_s = 200
            n2 = int(round(leak_by_drag[dval] * n_s))
            n1 = n_s - n2
            centers = np.array([c2_collinear] * n2 + [c1] * n1, dtype=complex)
            z = centers + rng.normal(0.0, sigma, size=n_s) + 1j * rng.normal(0.0, sigma, size=n_s)
            pts.append(
                {
                    "x": dval,
                    "query_number": idx + 1,
                    "result": {
                        "qubits": [0, 1, 2, 4],
                        "i": [z.real.tolist() for _ in range(4)],
                        "q": [z.imag.tolist() for _ in range(4)],
                    },
                }
            )

        out = step7_leakage_drag.analyze_leakage_drag({"drag_q0124": pts}, qparams)
        dg = out["1"]["drag"]
        # Confirm 1D projection at drag=-2 WAS inflated above 1.0 (would have tricked argmax(p1_proj)!)
        self.assertGreater(dg["p1_proj"][0], 1.10)
        # Confirm 2D leakage-aware metric picked drag=+1.0 (zero leakage), NOT drag=-2.0!
        self.assertAlmostEqual(dg["best_drag_grid_ns"], 1.0, places=6)
        self.assertTrue(dg["drag_improves_fidelity"])


# ---------------------------------------------------------------------------
# 2. Shared Parameter Loading & Override Chain Tests
# ---------------------------------------------------------------------------


class TestCommonHelpers(unittest.TestCase):
    def test_load_calibrated_params_override_chain_and_clamping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            chip = Phase2SyntheticChipMockDevice()
            sum_p = td / "phase1_summary.json"
            zz_p = td / "q0_q3_zz_summary.json"
            recal_p = td / "q3_recal_summary.json"

            summary = chip.make_phase1_summary()
            summary["qubits"]["0"]["pi_amp"] = 1.5  # out of bounds -> must clamp to 1.0
            summary["qubits"]["4"]["pi2_amp"] = 0.0001  # out of bounds -> must clamp to 0.005
            sum_p.write_text(json.dumps(summary), encoding="utf-8")
            zz_p.write_text(json.dumps(chip.make_zz_summary()), encoding="utf-8")
            recal_p.write_text(json.dumps({"pi_amp": 0.442, "pi2_amp": 0.221}), encoding="utf-8")

            params, sources = common.load_calibrated_params(sum_p, zz_p, recal_p)
            self.assertAlmostEqual(params[0]["pi_amp"], 1.0)
            self.assertAlmostEqual(params[4]["pi2_amp"], 0.005)
            self.assertAlmostEqual(params[3]["freq_ghz"], chip.true_freqs[3], places=6)
            self.assertAlmostEqual(params[3]["pi_amp"], 0.442, places=6)
            self.assertAlmostEqual(params[3]["pi2_amp"], 0.221, places=6)
            self.assertTrue(sources["q3_zz_override_applied"])
            self.assertTrue(sources["q3_recal_override_applied"])

    def test_resume_axis_mismatch_raises_and_shot_mismatch_warns(self) -> None:
        """Verify M3: get_resume_split raises ValueError on axis mismatch and warns on shot mismatch."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            sweep_p = td / "saved_sweep.json"
            payload = {
                "x": [1.0, 2.0],
                "results": [
                    {"query_number": 1, "cost": 0.2, "x": 1.0, "result": {"qubits": [0], "i": [[0.1] * 100], "q": [[0.2] * 100]}},
                    {"query_number": 2, "cost": 0.2, "x": 2.0, "result": {"qubits": [0], "i": [[0.1] * 100], "q": [[0.2] * 100]}},
                ],
            }
            sweep_p.write_text(json.dumps(payload), encoding="utf-8")

            # Mismatched axis must raise ValueError
            bad_specs = [{"x": 1.0}, {"x": 2.5}, {"x": 3.0}]
            with self.assertRaises(ValueError):
                common.get_resume_split(bad_specs, sweep_p, resume=True, shots=100)

            # Matching axis with different shots must warn on stderr
            good_specs = [{"x": 1.0}, {"x": 2.0}, {"x": 3.0}]
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                existing, remaining = common.get_resume_split(good_specs, sweep_p, resume=True, shots=200)
            self.assertEqual(len(existing), 2)
            self.assertEqual(len(remaining), 1)
            self.assertIn("[RESUME WARNING]", err_buf.getvalue())


# ---------------------------------------------------------------------------
# 3. Zero-Cost Dry-Run Tests Across ALL 6 Scripts (float & None quote_time)
# ---------------------------------------------------------------------------


class TestPhase2DryRuns(unittest.TestCase):
    SCRIPTS = [
        ("step2", step2_q3_recal),
        ("step3", step3_coherence_long),
        ("step4", step4_crosstalk_scan),
        ("step5", step5_zz_all_pairs),
        ("step6", step6_flux_probe),
        ("step7", step7_leakage_drag),
    ]

    def test_all_six_scripts_dry_run_zero_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            chip = Phase2SyntheticChipMockDevice()
            sum_p = td / "phase1_summary.json"
            zz_p = td / "q0_q3_zz_summary.json"
            sum_p.write_text(json.dumps(chip.make_phase1_summary()), encoding="utf-8")
            zz_p.write_text(json.dumps(chip.make_zz_summary()), encoding="utf-8")

            for return_none_time, dry_flag in ((False, "--dry-run"), (True, "--dry")):
                for name, mod in self.SCRIPTS:
                    with self.subTest(script=name, return_none_time=return_none_time, flag=dry_flag):
                        guard_dev = ZeroCostGuardMockDevice(return_none_time=return_none_time)
                        q_before = guard_dev.q_total
                        buf = io.StringIO()
                        with contextlib.redirect_stdout(buf):
                            rc = mod.main(
                                [
                                    dry_flag,
                                    "--summary",
                                    str(sum_p),
                                    "--zz-summary",
                                    str(zz_p),
                                    "--q3-recal",
                                    str(td / "nonexistent_recal.json"),
                                    "--output-dir",
                                    str(td / f"out_{name}"),
                                ],
                                dev=guard_dev,
                            )
                        self.assertEqual(rc, 0)
                        self.assertEqual(guard_dev.q_total, q_before)
                        self.assertGreater(guard_dev.quote_calls, 0)
                        self.assertGreater(guard_dev.quote_time_calls, 0)
                        self.assertIn("FREE OK", buf.getvalue())

            # Verify L1: --dry-run warns when plan exceeds --max-q, while still exiting 0 with 0 Q spent
            guard_dev = ZeroCostGuardMockDevice()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = step5_zz_all_pairs.main(
                    [
                        "--dry-run",
                        "--max-q",
                        "0.01",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--output-dir",
                        str(td / "out_warn"),
                    ],
                    dev=guard_dev,
                )
            self.assertEqual(rc, 0)
            self.assertIn("[DRY-RUN WARNING]", buf.getvalue())
            self.assertIn("FREE OK", buf.getvalue())


# ---------------------------------------------------------------------------
# 4. End-to-End Synthetic Runs, Dashboard Compatibility, Resume, Fault Safety
# ---------------------------------------------------------------------------


class TestPhase2EndToEndAndSafety(unittest.TestCase):
    def _assert_dashboard_sweep(self, path: Path, expected_points: int) -> None:
        self.assertTrue(path.exists(), f"Expected sweep JSON missing: {path}")
        parsed = parse_uploaded_bytes(path.name, path.read_bytes())
        self.assertEqual(parsed["detected_kind"], "sweep", f"{path.name} parsed as {parsed['detected_kind']}")
        pts = parsed["summary"]["sweep_points"]
        self.assertEqual(len(pts), expected_points, f"{path.name} had {len(pts)} points != {expected_points}")

    def test_end_to_end_all_six_scripts_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            chip = Phase2SyntheticChipMockDevice(seed=777)
            sum_p = td / "phase1_summary.json"
            zz_p = td / "q0_q3_zz_summary.json"
            sum_p.write_text(json.dumps(chip.make_phase1_summary()), encoding="utf-8")
            zz_p.write_text(json.dumps(chip.make_zz_summary()), encoding="utf-8")

            # --- Step 2: Q3 recalibration ---
            d2 = td / "step2"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step2_q3_recal.main(
                    ["--yes", "--shots", "200", "--summary", str(sum_p), "--zz-summary", str(zz_p), "--output-dir", str(d2)],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            self._assert_dashboard_sweep(d2 / "q3_rabi_refined.json", 5)
            recal_p = d2 / "q3_recal_summary.json"
            recal_data = json.loads(recal_p.read_text(encoding="utf-8"))
            self.assertAlmostEqual(recal_data["pi_amp"], chip.true_pi_amps[3], delta=0.025)

            # Verify --resume spends 0 Q on completed Step 2
            q_before_resume = chip.q_total
            calls_before_resume = chip.run_calls
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step2_q3_recal.main(
                    ["--yes", "--resume", "--shots", "200", "--summary", str(sum_p), "--zz-summary", str(zz_p), "--output-dir", str(d2)],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(chip.q_total, q_before_resume)
            self.assertEqual(chip.run_calls, calls_before_resume)

            # --- Step 3: Long-Window Coherence (t1, t2, echo) + combined Phase 1 T1 ---
            # Also create a synthetic Phase 1 step6_t1/t1_decay.json to exercise combined T1 fitting!
            p1_t1_path = td / "phase1_t1_decay.json"
            p1_t1_delays = [0.0, 5000.0, 15000.0, 35000.0, 70000.0]
            p1_t1_pts = []
            for t_ns in p1_t1_delays:
                ops_p1 = [
                    {"op": "pulse", "qubit": q, "amplitude": chip.true_pi_amps[q], "frequency_ghz": chip.true_freqs[q], "duration_ns": 40.0, "phase_rad": 0.0, "drag": 0.0}
                    for q in range(5)
                ]
                if t_ns > 0.0:
                    ops_p1.append({"op": "idle", "duration_ns": t_ns})
                res_p1 = chip.run(ops_p1, measure=[0, 1, 2, 3, 4], shots=200)
                p1_t1_pts.append(
                    {
                        "query_number": res_p1.query_number,
                        "cost": res_p1.cost,
                        "x": t_ns,
                        "operations": ops_p1,
                        "result": {"qubits": res_p1.qubits, "i": res_p1.i.tolist(), "q": res_p1.q.tolist()},
                    }
                )
            p1_t1_path.write_text(json.dumps({"durations_ns": p1_t1_delays, "results": p1_t1_pts}), encoding="utf-8")

            d3 = td / "step3"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step3_coherence_long.main(
                    [
                        "--yes",
                        "--shots",
                        "200",
                        "--max-q",
                        "30",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--q3-recal",
                        str(recal_p),
                        "--phase1-t1",
                        str(p1_t1_path),
                        "--output-dir",
                        str(d3),
                    ],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            self._assert_dashboard_sweep(d3 / "t1_long_q0124.json", 4)
            self._assert_dashboard_sweep(d3 / "t1_long_q3.json", 4)
            self._assert_dashboard_sweep(d3 / "t2_long_q0124_x.json", 3)
            self._assert_dashboard_sweep(d3 / "t2_long_q0124_y.json", 3)
            self._assert_dashboard_sweep(d3 / "t2_long_q3_x.json", 3)
            self._assert_dashboard_sweep(d3 / "t2_long_q3_y.json", 3)
            self._assert_dashboard_sweep(d3 / "echo_q0124.json", 3)
            self._assert_dashboard_sweep(d3 / "echo_q3.json", 3)

            coh = json.loads((d3 / "coherence_summary.json").read_text(encoding="utf-8"))
            # C1 regression: isolated Q3 T1 starts with full resonant excitation (not shifted by Q0's +20.1 MHz ZZ!)
            self.assertGreater(coh["qubits"]["3"]["t1_long"]["p1"][0], 0.85)
            # L3 regression: Combined Phase 1 (5 pts) + Phase 2 (4 pts) deduplicates t=0.0 -> 8 strictly increasing points
            self.assertEqual(coh["qubits"]["0"]["t1_combined"]["n_points"], 8)
            comb_t = coh["qubits"]["0"]["t1_combined"]["idle_ns"]
            self.assertTrue(all(comb_t[i] < comb_t[i + 1] for i in range(len(comb_t) - 1)))
            self.assertTrue(coh["qubits"]["0"]["t1_combined"]["steady_state_offset_confirmed"])
            self.assertGreater(coh["qubits"]["0"]["t1_offset"], 0.10)
            # M1 regression: Rician debiased visibility stored alongside raw visibility
            t2_q1 = coh["qubits"]["1"]["t2_star"]
            self.assertIn("visibility_debiased", t2_q1)
            for v_deb, v_raw in zip(t2_q1["visibility_debiased"], t2_q1["visibility"]):
                self.assertLessEqual(v_deb, v_raw + 1e-9)
            # Q1 has non-Markovian dephasing (T2_echo=60 us vs T2*=14 us -> ratio > 1.5)
            self.assertTrue(coh["qubits"]["1"]["non_markovian_dephasing"])

            # --- Step 4: 5x5 Crosstalk Scan ---
            d4 = td / "step4"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step4_crosstalk_scan.main(
                    [
                        "--yes",
                        "--shots",
                        "200",
                        "--max-q",
                        "10",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--q3-recal",
                        str(recal_p),
                        "--output-dir",
                        str(d4),
                    ],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            self._assert_dashboard_sweep(d4 / "crosstalk_scan.json", 5)
            xt = json.loads((d4 / "crosstalk_summary.json").read_text(encoding="utf-8"))
            # Synthetic drive crosstalk Q1 -> Q2 = 0.18 must be detected!
            self.assertGreater(xt["p1_matrix"][1][2], 0.10)
            flagged_pairs = {(f["driven_qubit"], f["measured_qubit"]) for f in xt["off_diagonal_flags"]}
            self.assertIn((1, 2), flagged_pairs)

            # --- Step 5: Static ZZ All Pairs + Symmetry ---
            d5 = td / "step5"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step5_zz_all_pairs.main(
                    [
                        "--yes",
                        "--shots",
                        "200",
                        "--max-q",
                        "20",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--q3-recal",
                        str(recal_p),
                        "--output-dir",
                        str(d5),
                    ],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            for fname in (
                "zz_spokes_base_x.json",
                "zz_spokes_base_y.json",
                "zz_spokes_q0_x.json",
                "zz_spokes_q0_y.json",
                "zz_spokes_q3_x.json",
                "zz_spokes_q3_y.json",
            ):
                self._assert_dashboard_sweep(d5 / fname, 2)
            for fname in ("zz_sym_q0_q3_x.json", "zz_sym_q0_q3_y.json"):
                self._assert_dashboard_sweep(d5 / fname, 4)

            zz_out = json.loads((d5 / "zz_all_pairs_summary.json").read_text(encoding="utf-8"))
            by_pair = {tuple(r["pair"]): r for r in zz_out["pairs"]}
            self.assertAlmostEqual(by_pair[(0, 1)]["zz_mhz"], 1.8, delta=0.25)
            self.assertAlmostEqual(by_pair[(3, 2)]["zz_mhz"], -1.2, delta=0.25)
            self.assertAlmostEqual(by_pair[(0, 4)]["zz_mhz"], 0.0, delta=0.25)
            self.assertAlmostEqual(by_pair[(3, 0)]["zz_mhz"], 20.1, delta=1.2)

            # --- Step 6: Flux Probe (curve, dephasing, crosstalk) ---
            d6 = td / "step6"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step6_flux_probe.main(
                    [
                        "--yes",
                        "--shots",
                        "200",
                        "--max-q",
                        "25",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--q3-recal",
                        str(recal_p),
                        "--output-dir",
                        str(d6),
                    ],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            self._assert_dashboard_sweep(d6 / "flux_curve_q0124_x.json", 4)
            self._assert_dashboard_sweep(d6 / "flux_curve_q0124_y.json", 4)
            self._assert_dashboard_sweep(d6 / "flux_curve_q3_x.json", 4)
            self._assert_dashboard_sweep(d6 / "flux_curve_q3_y.json", 4)
            self._assert_dashboard_sweep(d6 / "flux_dephasing_q0124.json", 2)
            self._assert_dashboard_sweep(d6 / "flux_dephasing_q3.json", 2)
            self._assert_dashboard_sweep(d6 / "flux_crosstalk_main.json", 5)
            self._assert_dashboard_sweep(d6 / "flux_crosstalk_q3.json", 3)

            flx = json.loads((d6 / "flux_probe_summary.json").read_text(encoding="utf-8"))
            # Q2 has hidden flux offset phi0 = +0.015 -> must flag flux_offset_asymmetry!
            self.assertTrue(flx["qubits"]["2"]["curve"]["flux_offset_asymmetry_detected"])
            # Q4 has fast flux-dependent dephasing -> must flag!
            self.assertTrue(flx["qubits"]["4"]["dephasing"]["flux_dependent_dephasing"])
            # Flux on Q0 leaks 8% onto Q1 -> must detect (0, 1) flux crosstalk with correct sign & magnitude!
            fc_by_pair = {
                (p["flux_qubit"], p["spectator_qubit"]): p
                for p in flx["flux_crosstalk"]["detected_pairs"]
            }
            self.assertIn((0, 1), fc_by_pair)
            expected_xt_df = squid_df_mhz(
                0.05 * step6_flux_probe.CROSSTALK_FLUX,
                chip.true_freqs[1],
                chip.true_squid_d[1],
                chip.true_alpha_ghz[1],
                chip.true_flux_phi0[1],
            )
            self.assertLess(fc_by_pair[(0, 1)]["est_df_mhz"], 0.0)
            self.assertAlmostEqual(fc_by_pair[(0, 1)]["est_df_mhz"], expected_xt_df, delta=0.4)

            # --- Step 7: 1->2 Anharmonicity & DRAG (both Q0/Q3-isolated) ---
            d7 = td / "step7"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step7_leakage_drag.main(
                    [
                        "--yes",
                        "--shots",
                        "200",
                        "--max-q",
                        "20",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--q3-recal",
                        str(recal_p),
                        "--output-dir",
                        str(d7),
                    ],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            self._assert_dashboard_sweep(d7 / "ef_spectroscopy_q0124.json", 7)
            self._assert_dashboard_sweep(d7 / "ef_spectroscopy_q3.json", 7)
            self._assert_dashboard_sweep(d7 / "drag_sweep_q0124.json", 5)
            self._assert_dashboard_sweep(d7 / "drag_sweep_q3.json", 3)

            ld = json.loads((d7 / "leakage_drag_summary.json").read_text(encoding="utf-8"))
            for q in range(5):
                ef = ld["qubits"][str(q)]["ef_spectroscopy"]
                self.assertTrue(ef["ef_transition_detected"], f"Q{q} ef transition not detected")
                self.assertAlmostEqual(ef["anharmonicity_mhz"], chip.true_alpha_ghz[q] * 1000.0, delta=30.0)
            # Q1 benefits from drag = +1.0 ns
            self.assertAlmostEqual(ld["qubits"]["1"]["drag"]["best_drag_grid_ns"], 1.0, delta=0.01)

            # Verify --resume spends 0 Q on completed Step 7
            q_before = chip.q_total
            calls_before = chip.run_calls
            with contextlib.redirect_stdout(io.StringIO()):
                rc = step7_leakage_drag.main(
                    [
                        "--yes",
                        "--resume",
                        "--shots",
                        "200",
                        "--max-q",
                        "20",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--q3-recal",
                        str(recal_p),
                        "--output-dir",
                        str(d7),
                    ],
                    dev=chip,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(chip.q_total, q_before)
            self.assertEqual(chip.run_calls, calls_before)

    def test_connection_lost_no_retry_and_partial_resume(self) -> None:
        """Verify ConnectionLost aborts immediately (rc=3, no retry) and --resume finishes remaining points."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            chip = Phase2SyntheticChipMockDevice(seed=42, fail_on_run_call=3)
            sum_p = td / "phase1_summary.json"
            zz_p = td / "q0_q3_zz_summary.json"
            sum_p.write_text(json.dumps(chip.make_phase1_summary()), encoding="utf-8")
            zz_p.write_text(json.dumps(chip.make_zz_summary()), encoding="utf-8")
            out_dir = td / "step4_partial"

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = step4_crosstalk_scan.main(
                    ["--yes", "--summary", str(sum_p), "--zz-summary", str(zz_p), "--output-dir", str(out_dir)],
                    dev=chip,
                )
            self.assertEqual(rc, 3)
            # Failed on call #3 -> MUST NOT retry (run_calls == 3, 2 points atomically saved)
            self.assertEqual(chip.run_calls, 3)
            self._assert_dashboard_sweep(out_dir / "crosstalk_scan.json", 2)

            # Resume without failure -> runs only remaining 3 points!
            chip.fail_on_run_call = None
            chip.run_calls = 0
            with contextlib.redirect_stdout(io.StringIO()):
                rc2 = step4_crosstalk_scan.main(
                    ["--yes", "--resume", "--summary", str(sum_p), "--zz-summary", str(zz_p), "--output-dir", str(out_dir)],
                    dev=chip,
                )
            self.assertEqual(rc2, 0)
            self.assertEqual(chip.run_calls, 3)
            self._assert_dashboard_sweep(out_dir / "crosstalk_scan.json", 5)

    def test_max_q_budget_guard_aborts_before_spending(self) -> None:
        """Verify --max-q aborts with exit code 2 and 0 charged calls when plan exceeds budget."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            chip = Phase2SyntheticChipMockDevice(seed=42)
            sum_p = td / "phase1_summary.json"
            zz_p = td / "q0_q3_zz_summary.json"
            sum_p.write_text(json.dumps(chip.make_phase1_summary()), encoding="utf-8")
            zz_p.write_text(json.dumps(chip.make_zz_summary()), encoding="utf-8")

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = step5_zz_all_pairs.main(
                    [
                        "--yes",
                        "--max-q",
                        "1.0",
                        "--summary",
                        str(sum_p),
                        "--zz-summary",
                        str(zz_p),
                        "--output-dir",
                        str(td / "step5_guard"),
                    ],
                    dev=chip,
                )
            self.assertEqual(rc, 2)
            self.assertEqual(chip.run_calls, 0)


if __name__ == "__main__":
    unittest.main()
