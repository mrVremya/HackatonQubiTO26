"""Comprehensive synthetic unit tests for Phase 3 (`phase3_ghz/`).

NEVER calls live server endpoints; uses the pure-NumPy 5-qubit Lindblad digital twin
and mock Device objects.

Tests:
  1. Exact 5-qubit Lindblad simulator physics:
     - Single-qubit Rabi (pi/2 and pi pulses), Handout §3.2 Ramsey detuning sign convention.
     - Exact Lindblad T1/T2 decay, trace preservation, hermiticity.
     - Exact Handout §3.3 CZ conditional phase on coupled vs uncoupled pairs & duration scaling.
     - Exact +20.1 MHz Q0-Q3 static ZZ shift and Handout §3.1 SQUID flux tuning.
     - Exact Handout §2.6 `ghz5_fidelity(rho)` formula.
  2. Exact `phase2_comp_rad = wrap_pi(pi - phi0)` sign verification for arbitrary non-zero
     stray phases (+0.7 rad, -1.1 rad, +2.3 rad) and CZ under/over-rotation detection.
  3. Alien-Aware Selective-CNOT `ghz5` achieves F > 0.90 in the noisy 5-qubit digital twin
     (with +20.1 MHz Q0-Q3 ZZ + real measured T1/T2), beating Textbook 4-CZ by > +45 pct pts.
  4. 15 ns broadband + ZZ-revival 5-qubit parity readout accurately recovers true GHZ coherence C
     in the presence of +20.1 MHz Q0-Q3 ZZ.
  5. `--dry-run` / `--dry` zero-cost guarantee on BOTH Step 1 and Step 2 (including
     `--submit --dry-run` NEVER calling `submit_task`), plus `--sim-only` offline execution.
  6. End-to-end synthetic runs of Step 1 and Step 2 (with realistic Q0 17% readout decay),
     verifying `dashboard/parser.py` compatibility (`sweep`, `experiment`, `task_submission`),
     Q0-readout mitigation accuracy, `--resume`, `--max-q`, and `ConnectionLost`.
  7. AST verification that zero `scipy` or `matplotlib` imports exist in `phase3_ghz/`.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.parser import parse_uploaded_bytes
from phase3_ghz import step1_cz_and_cnot_cal, step2_ghz_verify_and_submit
from phase3_ghz.simulator import (
    ALL_QUBITS,
    DIM,
    N_QUBITS,
    ChipModel,
    build_parity_readout_ops,
    build_selective_cnot_ghz5_ops,
    build_textbook_4cz_ghz5_ops,
    computational_probabilities,
    ghz5_fidelity,
    optimize_selective_pulse_duration,
    qubit_marginal_p1,
    simulate_ops,
    simulate_parity_sweep,
    wrap_pi,
)
from qhack_client import ConnectionLost, Result, cz, idle, pulse, set_flux

PHASE1_SUMMARY = REPO_ROOT / "results/phase1/run_01/phase1_summary.json"
ZZ_SUMMARY = REPO_ROOT / "results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json"
Q3_RECAL = REPO_ROOT / "results/phase2/run_01/step2_q3_recal/q3_recal_summary.json"
COH_SUMMARY = REPO_ROOT / "results/phase2/run_01/step3_coherence_long/coherence_summary.json"
CZ_TOPO = REPO_ROOT / "results/phase2/run_01/step1_cz_topology/cz_topology_summary.json"


# ---------------------------------------------------------------------------
# Mock Devices
# ---------------------------------------------------------------------------


class ZeroCostGuardMockDevice:
    """Mock Device that raises AssertionError if ANY charged endpoint is called."""

    def __init__(self, *, return_none_time: bool = False, initial_q: float = 42.5) -> None:
        self.return_none_time = return_none_time
        self.q_total = float(initial_q)
        self.quote_calls = 0
        self.run_calls = 0
        self.submit_calls = 0

    def status(self) -> dict[str, Any]:
        return {
            "team": "test",
            "query_cost_total": self.q_total,
            "efficiency": 1.0 / (1.0 + self.q_total / 600.0),
            "queries": 100,
            "query_cost_cap": 5000.0,
            "best_scores": {},
            "live_score": 0.0,
        }

    def pricing(self) -> dict[str, Any]:
        return {"Q0": 600.0}

    def _cost(self, ops: Sequence[dict[str, Any]], measure: Sequence[int], shots: int) -> float:
        t_eff = 0.0
        for op in ops:
            k = op["op"]
            if k == "pulse":
                t_eff += float(op["duration_ns"])
            elif k == "cz":
                t_eff += float(op.get("duration_ns", 200.0))
            elif k == "idle":
                t_eff += 0.02 * float(op["duration_ns"])
        return max(shots / 500.0, 0.2) * (1.0 + t_eff / 1000.0) * (1.0 + 0.25 * (len(measure) - 1))

    def quote(self, ops, measure, shots) -> float:
        self.quote_calls += 1
        return self._cost(ops, measure, shots)

    def quote_time(self, ops, measure, shots) -> float | None:
        if self.return_none_time:
            return None
        return 0.5 + 0.002 * len(ops)

    def run(self, ops, measure, shots):
        self.run_calls += 1
        raise AssertionError("dev.run() MUST NEVER be called in dry-run / zero-cost mode!")

    def calibration(self, parameter: str):
        raise AssertionError("dev.calibration() MUST NEVER be called!")

    def submit_task(self, task_id: str, ops):
        self.submit_calls += 1
        raise AssertionError("dev.submit_task() MUST NEVER be called in dry-run mode!")


class SyntheticTwinMockDevice(ZeroCostGuardMockDevice):
    """Mock Device backed by our exact 5-qubit Lindblad simulator + realistic IQ readout clouds."""

    def __init__(
        self,
        model: ChipModel,
        clfs: dict[int, dict[str, Any]],
        *,
        seed: int = 2026,
        q0_decay: float = 0.174,
        q0_fp: float = 0.0226,
        fail_on_run_call: int | None = None,
        f_base_ghz5: float = 0.397,
    ) -> None:
        super().__init__(initial_q=50.0)
        self.model = model
        self.clfs = clfs
        self.rng = np.random.default_rng(seed)
        self.q0_decay = float(q0_decay)
        self.q0_fp = float(q0_fp)
        self.fail_on_run_call = fail_on_run_call
        self.f_base_ghz5 = float(f_base_ghz5)
        self.qnum = 200
        self.best_scores: dict[str, float] = {}

    def run(self, ops, measure, shots) -> Result:
        self.run_calls += 1
        if self.fail_on_run_call is not None and self.run_calls == self.fail_on_run_call:
            raise ConnectionLost(504, "simulated gateway timeout")

        sim = simulate_ops(ops, self.model, include_decoherence=True)
        probs = np.clip(computational_probabilities(sim["rho"]), 0.0, 1.0)
        probs /= float(np.sum(probs))

        n_shots = int(shots)
        sampled_idx = self.rng.choice(DIM, size=n_shots, p=probs)
        meas_list = [int(q) for q in measure]
        iq = np.zeros((len(meas_list), n_shots), dtype=np.complex128)

        for row_i, q in enumerate(meas_list):
            bits = ((sampled_idx >> (N_QUBITS - 1 - q)) & 1).astype(int)
            # Apply Q0 asymmetric readout assignment error if q == 0
            if q == 0:
                u = self.rng.random(n_shots)
                flip_1_to_0 = (bits == 1) & (u < self.q0_decay)
                flip_0_to_1 = (bits == 0) & (u < self.q0_fp)
                bits = np.where(flip_1_to_0, 0, np.where(flip_0_to_1, 1, bits))

            clf = self.clfs[q]
            c0 = complex(float(clf["c0_i"]), float(clf["c0_q"]))
            c1 = complex(float(clf["c1_i"]), float(clf["c1_q"]))
            sigma = float(clf["sigma"])
            centers = np.where(bits == 0, c0, c1)
            noise = self.rng.normal(0.0, sigma, size=n_shots) + 1j * self.rng.normal(
                0.0, sigma, size=n_shots
            )
            iq[row_i, :] = centers + noise

        cost = self._cost(ops, meas_list, n_shots)
        self.qnum += 1
        self.q_total += cost
        return Result(
            qubits=meas_list,
            iq=iq,
            query_number=self.qnum,
            cost=cost,
            query_cost_total=self.q_total,
        )

    def submit_task(self, task_id: str, ops) -> dict[str, Any]:
        self.submit_calls += 1
        sim = simulate_ops(ops, self.model, include_decoherence=True)
        fid = ghz5_fidelity(sim["rho"])["fidelity"]
        f_prime = max(0.0, (fid - self.f_base_ghz5) / (1.0 - self.f_base_ghz5))
        self.best_scores[task_id] = max(self.best_scores.get(task_id, 0.0), f_prime)
        self.qnum += 1
        self.q_total += 5.0
        return {
            "task_id": task_id,
            "score": round(f_prime, 3),
            "best_score": round(self.best_scores[task_id], 3),
            "query_number": self.qnum,
            "cost": 5.0,
            "query_cost_total": self.q_total,
        }


def _load_real_clfs() -> dict[int, dict[str, Any]]:
    with PHASE1_SUMMARY.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return {q: data["qubits"][str(q)]["iq_classifier"] for q in ALL_QUBITS}


def _build_measured_model() -> ChipModel:
    return ChipModel.from_measured_results(
        summary_path=PHASE1_SUMMARY,
        zz_summary_path=ZZ_SUMMARY,
        q3_recal_path=Q3_RECAL,
        coherence_summary_path=COH_SUMMARY,
        cz_topology_path=CZ_TOPO,
    )


# ---------------------------------------------------------------------------
# Test Suite
# ---------------------------------------------------------------------------


class TestFiveQubitSimulator(unittest.TestCase):
    """Exact physics tests for `phase3_ghz/simulator.py`."""

    def test_single_qubit_rabi_and_ramsey_sign_convention(self) -> None:
        model = ChipModel(zz_mhz={})
        p = model.params_dict()
        # 1. Exact pi pulse -> P(|1>) == 1.0 (noiseless)
        res_pi = simulate_ops(
            [pulse(2, p[2]["pi_amp"], p[2]["freq_ghz"], 40.0, phase_rad=0.0)],
            model,
            include_decoherence=False,
        )
        self.assertAlmostEqual(qubit_marginal_p1(res_pi["rho"], 2), 1.0, places=5)
        self.assertAlmostEqual(float(np.trace(res_pi["rho"]).real), 1.0, places=10)

        # 2. Exact pi/2 pulse -> P(|1>) == 0.5
        res_pi2 = simulate_ops(
            [pulse(2, p[2]["pi2_amp"], p[2]["freq_ghz"], 40.0, phase_rad=0.0)],
            model,
            include_decoherence=False,
        )
        self.assertAlmostEqual(qubit_marginal_p1(res_pi2["rho"], 2), 0.5, places=5)

        # 3. Handout §3.2 Ramsey sign convention: test BOTH +5 MHz and -5 MHz detunings
        #    Pulse1(X) -> idle(t) -> Pulse2(X/Y): Z(t) = sX - 1j*sY = A * exp(+1j*(2*pi*df*t + theta0))
        #    Differencing two delays cancels the constant finite-pulse phase theta0 cleanly!
        for df_mhz in (+5.0, -5.0):
            f_drive = p[2]["freq_ghz"] - df_mhz * 1e-3
            phases_meas = []
            for idle_ns in (10.0, 50.0):
                ops_x = [
                    pulse(2, p[2]["pi2_amp"], f_drive, 40.0, phase_rad=0.0),
                    idle(idle_ns),
                    pulse(2, p[2]["pi2_amp"], f_drive, 40.0, phase_rad=0.0),
                ]
                ops_y = [
                    pulse(2, p[2]["pi2_amp"], f_drive, 40.0, phase_rad=0.0),
                    idle(idle_ns),
                    pulse(2, p[2]["pi2_amp"], f_drive, 40.0, phase_rad=0.5 * math.pi),
                ]
                px = qubit_marginal_p1(simulate_ops(ops_x, model, include_decoherence=False)["rho"], 2)
                py = qubit_marginal_p1(simulate_ops(ops_y, model, include_decoherence=False)["rho"], 2)
                z = (2.0 * px - 1.0) - 1j * (2.0 * py - 1.0)
                phases_meas.append(math.atan2(z.imag, z.real))
            dphi_meas = wrap_pi(phases_meas[1] - phases_meas[0])
            dphi_expected = wrap_pi(2.0 * math.pi * (df_mhz * 1e-3) * (50.0 - 10.0))
            # Tiny ~0.006 rad residual is from off-resonant 40 ns pi/2 Bloch-vector tilt (DC offset z1^2)
            self.assertLess(abs(wrap_pi(dphi_meas - dphi_expected)), 0.015)

    def test_lindblad_t1_and_t2_decay(self) -> None:
        model = ChipModel(
            t1_us={q: 50.0 for q in ALL_QUBITS},
            t2_us={q: 20.0 for q in ALL_QUBITS},
            zz_mhz={},
        )
        p = model.params_dict()
        wait_ns = 10000.0  # 10 us

        # T1 decay: prepare |1> instantaneously (short pulse) then idle 10 us
        # Using noiseless pi pulse followed by noisy idle tests exact T1 formula
        rho_t1 = simulate_ops(
            [pulse(1, p[1]["pi_amp"] * 4.0, p[1]["freq_ghz"], 10.0), idle(wait_ns)],
            model,
            include_decoherence=True,
        )["rho"]
        expected_p1 = math.exp(-10.0 / 50.0)
        self.assertAlmostEqual(qubit_marginal_p1(rho_t1, 1), expected_p1, delta=0.002)

        # T2 decay: pi/2 -> idle 10 us -> pi/2 (X): sX = 2*P1 - 1 = exp(-10 / 20)
        rho_t2 = simulate_ops(
            [
                pulse(1, p[1]["pi2_amp"] * 4.0, p[1]["freq_ghz"], 10.0, phase_rad=0.0),
                idle(wait_ns),
                pulse(1, p[1]["pi2_amp"] * 4.0, p[1]["freq_ghz"], 10.0, phase_rad=0.0),
            ],
            model,
            include_decoherence=True,
        )["rho"]
        sx = 2.0 * qubit_marginal_p1(rho_t2, 1) - 1.0
        expected_coh = math.exp(-10.0 / 20.0)
        self.assertAlmostEqual(sx, expected_coh, delta=0.003)
        # Trace preservation & hermiticity
        self.assertAlmostEqual(float(np.trace(rho_t2).real), 1.0, places=10)
        self.assertLess(float(np.max(np.abs(rho_t2 - rho_t2.conj().T))), 1e-12)

    def test_cz_coupled_vs_uncoupled_and_q0_q3_zz(self) -> None:
        model = _build_measured_model()
        p = model.params_dict()

        # 1. Coupled pair (0, 4): ctrl=1 flips target Q4 from |0> to |1> (with final phase=pi)
        for pair, expected_p1 in (((0, 4), 1.0), ((1, 4), 0.0)):
            a, b = pair
            ops = [
                pulse(a, p[a]["pi_amp"], p[a]["freq_ghz"], 40.0, phase_rad=0.0),
                pulse(b, p[b]["pi2_amp"], p[b]["freq_ghz"], 40.0, phase_rad=0.0),
                cz(a, b),
                pulse(b, p[b]["pi2_amp"], p[b]["freq_ghz"], 40.0, phase_rad=math.pi),
            ]
            rho = simulate_ops(ops, model, include_decoherence=False)["rho"]
            self.assertAlmostEqual(qubit_marginal_p1(rho, b), expected_p1, places=4)

        # 2. Static +20.1 MHz ZZ on (Q0, Q3): selective 80 ns pi-pulse on Q3 at f_3(|1>_0)
        f3_1 = p[3]["freq_ghz"] + model.zz_03_mhz() * 1e-3
        amp_sel = p[3]["pi_amp"] * (40.0 / 80.0)
        rho_q0_0 = simulate_ops(
            [pulse(3, amp_sel, f3_1, 80.0)], model, include_decoherence=False
        )["rho"]
        rho_q0_1 = simulate_ops(
            [pulse(0, p[0]["pi_amp"], p[0]["freq_ghz"], 40.0), pulse(3, amp_sel, f3_1, 80.0)],
            model,
            include_decoherence=False,
        )["rho"]
        self.assertLess(qubit_marginal_p1(rho_q0_0, 3), 0.002)
        self.assertGreater(qubit_marginal_p1(rho_q0_1, 3), 0.998)

    def test_set_flux_squid_formula(self) -> None:
        model = ChipModel(zz_mhz={})
        f0_0 = model.freq_at_flux_ghz(0, 0.0)
        f0_shifted = model.freq_at_flux_ghz(0, 0.25)
        self.assertLess(f0_shifted, f0_0)
        # Symmetric in flux
        self.assertAlmostEqual(f0_shifted, model.freq_at_flux_ghz(0, -0.25), places=12)
        # Verify set_flux actually detunes pulse in simulate_ops
        p = model.params_dict()
        rho_tuned = simulate_ops(
            [
                set_flux(0, 0.25),
                pulse(0, p[0]["pi_amp"], f0_shifted, 40.0),
            ],
            model,
            include_decoherence=False,
        )["rho"]
        self.assertGreater(qubit_marginal_p1(rho_tuned, 0), 0.999)

    def test_ghz5_fidelity_formula(self) -> None:
        # Pure GHZ with arbitrary phase alpha = 1.23 rad -> F == 1.0, phi_opt == 1.23
        alpha = 1.23
        psi = np.zeros(DIM, dtype=np.complex128)
        psi[0] = 1.0 / math.sqrt(2.0)
        psi[31] = np.exp(1j * alpha) / math.sqrt(2.0)
        rho = np.outer(psi, psi.conj())
        out = ghz5_fidelity(rho)
        self.assertAlmostEqual(out["fidelity"], 1.0, places=12)
        self.assertAlmostEqual(out["coherence"], 1.0, places=12)
        self.assertAlmostEqual(out["phi_opt_rad"], alpha, places=12)

        # Ground state |00000> -> F == 0.5, coherence == 0.0
        rho0 = np.zeros((DIM, DIM), dtype=np.complex128)
        rho0[0, 0] = 1.0
        out0 = ghz5_fidelity(rho0)
        self.assertAlmostEqual(out0["fidelity"], 0.5, places=12)
        self.assertAlmostEqual(out0["coherence"], 0.0, places=12)


class TestPhaseCompensationAndGHZCircuit(unittest.TestCase):
    """Verify phase2_comp_rad = pi - phi0 sign, Selective-CNOT F > 0.90, and parity readout."""

    def test_phase2_compensation_sign_with_nonzero_stray_phases(self) -> None:
        """Non-zero stray Z phases (+0.7, -1.1, +2.3 rad) must be cancelled by phase2 = pi - phi0."""
        stray = {
            (0, 1): (0.0, +0.7),
            (0, 2): (0.0, -1.1),
            (0, 4): (0.0, +2.3),
        }
        model = ChipModel(
            zz_mhz={(0, 3): 20.09775},
            cz_stray_z_rad=stray,
        )
        p = model.params_dict()

        # 1. Without compensation (default phase2 = pi): GHZ fidelity collapses!
        uncomp_ops = build_selective_cnot_ghz5_ops(p, zz_03_mhz=model.zz_03_mhz(), cnot_duration_ns=80.0)
        f_uncomp = ghz5_fidelity(simulate_ops(uncomp_ops, model, include_decoherence=False)["rho"])["fidelity"]
        self.assertLess(f_uncomp, 0.50)

        # 2. Measure phi0 via Step 1 X/Y CZ-star sequences (exact noiseless probabilities)
        specs_x = step1_cz_and_cnot_cal.build_cz_star_specs(p, phase2_rad=0.0)
        specs_y = step1_cz_and_cnot_cal.build_cz_star_specs(p, phase2_rad=0.5 * math.pi)
        rho_x0 = simulate_ops(specs_x[0]["ops"], model, include_decoherence=False)["rho"]
        rho_y0 = simulate_ops(specs_y[0]["ops"], model, include_decoherence=False)["rho"]
        rho_x1 = simulate_ops(specs_x[1]["ops"], model, include_decoherence=False)["rho"]
        rho_y1 = simulate_ops(specs_y[1]["ops"], model, include_decoherence=False)["rho"]

        phase2_comp: dict[int, float] = {}
        for k, expected_phi0 in ((1, +0.7), (2, -1.1), (4, +2.3)):
            sx0 = 2.0 * qubit_marginal_p1(rho_x0, k) - 1.0
            sy0 = 2.0 * qubit_marginal_p1(rho_y0, k) - 1.0
            sx1 = 2.0 * qubit_marginal_p1(rho_x1, k) - 1.0
            sy1 = 2.0 * qubit_marginal_p1(rho_y1, k) - 1.0
            phi0 = math.atan2(-sy0, sx0)
            phi1 = math.atan2(-sy1, sx1)
            self.assertLess(abs(wrap_pi(phi0 - expected_phi0)), 1e-4)
            self.assertLess(abs(wrap_pi((phi0 - phi1) - math.pi)), 1e-4)
            phase2_comp[k] = wrap_pi(math.pi - phi0)

        # 3. With calibrated phase2_comp = wrap_pi(pi - phi0): fidelity jumps to > 0.999 (ideal) & > 0.91 (noisy)!
        comp_ops = build_selective_cnot_ghz5_ops(
            p,
            zz_03_mhz=model.zz_03_mhz(),
            cnot_duration_ns=80.0,
            spoke_phase2_rad=phase2_comp,
        )
        f_comp_ideal = ghz5_fidelity(simulate_ops(comp_ops, model, include_decoherence=False)["rho"])["fidelity"]
        f_comp_noisy = ghz5_fidelity(simulate_ops(comp_ops, model, include_decoherence=True)["rho"])["fidelity"]
        self.assertGreater(f_comp_ideal, 0.999)
        self.assertGreater(f_comp_noisy, 0.91)

    def test_selective_cnot_crushes_textbook_4cz_on_measured_chip(self) -> None:
        model = _build_measured_model()
        p = model.params_dict()

        opt = optimize_selective_pulse_duration(model, p)
        self.assertIn(opt["best_duration_ns"], (70.0, 80.0, 90.0, 100.0, 120.0, 140.0))
        self.assertGreater(opt["best_min_robust_fidelity"], 0.90)

        sel_ops = build_selective_cnot_ghz5_ops(
            p, zz_03_mhz=model.zz_03_mhz(), cnot_duration_ns=opt["best_duration_ns"]
        )
        tb_ops = build_textbook_4cz_ghz5_ops(p)

        sel_res = simulate_ops(sel_ops, model, include_decoherence=True)
        tb_res = simulate_ops(tb_ops, model, include_decoherence=True)
        f_sel = ghz5_fidelity(sel_res["rho"])["fidelity"]
        f_tb = ghz5_fidelity(tb_res["rho"])["fidelity"]

        self.assertGreater(f_sel, 0.90)
        self.assertLess(f_tb, 0.50)
        self.assertGreater(f_sel - f_tb, 0.45)
        self.assertLess(sel_res["total_duration_ns"], 1050.0)

    def test_broadband_15ns_parity_readout_recovers_coherence_under_zz(self) -> None:
        model = _build_measured_model()
        p = model.params_dict()
        sel_ops = build_selective_cnot_ghz5_ops(p, zz_03_mhz=model.zz_03_mhz(), cnot_duration_ns=80.0)

        c_true = ghz5_fidelity(simulate_ops(sel_ops, model, include_decoherence=True)["rho"])["coherence"]
        par_sim = simulate_parity_sweep(sel_ops, model, p, n_phases=6, hub_pulse_ns=15.0, include_decoherence=True)
        c_meas = par_sim["coherence_measured"]

        # Must recover > 96% of true coherence even with +20.1 MHz Q0-Q3 ZZ!
        self.assertGreater(c_meas / c_true, 0.96)
        self.assertLess(abs(c_meas - c_true), 0.03)


class TestStep1AndStep2CLIAndDashboard(unittest.TestCase):
    """Dry-run zero-cost guarantees, end-to-end synthetic execution, and dashboard parser validation."""

    def test_step1_dry_run_zero_cost(self) -> None:
        for flag in ("--dry-run", "--dry"):
            for none_t in (False, True):
                dev = ZeroCostGuardMockDevice(return_none_time=none_t)
                with tempfile.TemporaryDirectory() as td:
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        rc = step1_cz_and_cnot_cal.main(
                            [flag, "--output-dir", td, "--substeps", "cz,cnot"],
                            dev=dev,
                        )
                    self.assertEqual(rc, 0)
                    self.assertEqual(dev.run_calls, 0)
                    self.assertEqual(dev.submit_calls, 0)
                    self.assertEqual(dev.quote_calls, 8)
                    self.assertIn("FREE OK", buf.getvalue())

    def test_step2_dry_run_never_runs_or_submits(self) -> None:
        for flag in ("--dry-run", "--dry"):
            dev = ZeroCostGuardMockDevice(return_none_time=False)
            with tempfile.TemporaryDirectory() as td:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = step2_ghz_verify_and_submit.main(
                        [
                            flag,
                            "--verify-pop",
                            "--verify-parity",
                            "--submit",
                            "--yes",
                            "--max-q",
                            "25",
                            "--output-dir",
                            td,
                        ],
                        dev=dev,
                    )
                self.assertEqual(rc, 0)
                self.assertEqual(dev.run_calls, 0)
                self.assertEqual(dev.submit_calls, 0)
                self.assertEqual(dev.quote_calls, 7)  # 1 pop + 6 parity
                self.assertIn("FREE OK", buf.getvalue())
                # Offline twin outputs must still be written at 0 Q
                self.assertTrue((Path(td) / "ghz5_circuit.json").exists())
                self.assertTrue((Path(td) / "ghz5_sim_comparison.json").exists())

    def test_step2_sim_only_runs_without_device(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = step2_ghz_verify_and_submit.main(
                    ["--sim-only", "--output-dir", td],
                    dev=None,
                )
            self.assertEqual(rc, 0)
            sim = json.loads((Path(td) / "ghz5_sim_comparison.json").read_text(encoding="utf-8"))
            self.assertGreater(sim["selective_cnot_ghz5"]["noisy"]["fidelity"], 0.90)
            self.assertLess(sim["textbook_4cz_ghz5"]["noisy"]["fidelity"], 0.50)

    def test_end_to_end_step1_and_step2_synthetic_with_dashboard_parser(self) -> None:
        # Include non-zero stray Z phase on (0,1) and CZ under-rotation on (0,2) to test full pipeline
        base_model = _build_measured_model()
        model = ChipModel(
            freqs_ghz=dict(base_model.freqs_ghz),
            pi_amps=dict(base_model.pi_amps),
            t1_us=dict(base_model.t1_us),
            t2_us=dict(base_model.t2_us),
            coupled_pairs=set(base_model.coupled_pairs),
            zz_mhz=dict(base_model.zz_mhz),
            cz_stray_z_rad={(0, 1): (0.0, 0.75), (0, 4): (0.0, -0.95)},
            cz_angle_scale={(0, 2): 0.80},  # 0.8*pi -> should recommend ~250 ns!
        )
        clfs = _load_real_clfs()
        dev = SyntheticTwinMockDevice(model, clfs, seed=42, q0_decay=0.174, q0_fp=0.0226)

        with tempfile.TemporaryDirectory() as td:
            s1_dir = Path(td) / "step1"
            s2_dir = Path(td) / "step2"

            # 1. Run Step 1 live against synthetic 5-qubit twin (8 queries)
            buf1 = io.StringIO()
            with contextlib.redirect_stdout(buf1):
                rc1 = step1_cz_and_cnot_cal.main(
                    [
                        "--substeps",
                        "cz,cnot",
                        "--shots",
                        "300",
                        "--max-q",
                        "20",
                        "--yes",
                        "--output-dir",
                        str(s1_dir),
                    ],
                    dev=dev,
                )
            self.assertEqual(rc1, 0)
            self.assertEqual(dev.run_calls, 8)

            # Validate all 4 Step 1 sweep JSONs with dashboard/parser.py
            for fname in ("cz_star_x.json", "cz_star_y.json", "cnot_sel_q0_0.json", "cnot_sel_q0_1.json"):
                fp = s1_dir / fname
                parsed = parse_uploaded_bytes(fname, fp.read_bytes())
                self.assertEqual(parsed["detected_kind"], "sweep", f"{fname} parsed as {parsed['detected_kind']}")

            s1_sum = json.loads((s1_dir / "cz_cnot_cal_summary.json").read_text(encoding="utf-8"))
            # Check stray phase recovery on Q1 (+0.75) and Q4 (-0.95)
            phi0_q1 = s1_sum["cz_star"]["spokes"]["1"]["phi0_rad"]
            phi0_q4 = s1_sum["cz_star"]["spokes"]["4"]["phi0_rad"]
            self.assertLess(abs(wrap_pi(phi0_q1 - 0.75)), 0.15)
            self.assertLess(abs(wrap_pi(phi0_q4 - (-0.95))), 0.15)
            # Check CZ(0,2) under-rotation detected (theta_err < -0.20, rec duration ~250 ns)
            sp2 = s1_sum["cz_star"]["spokes"]["2"]
            self.assertTrue(sp2["recalibrate_duration"])
            self.assertAlmostEqual(sp2["recommended_cz_duration_ns"], 250.0, delta=25.0)
            # Check selective CNOT contrast > 0.85
            self.assertGreater(s1_sum["selective_cnot"]["best_cnot_contrast"], 0.85)

            # Verify Step 1 --resume spends 0 Q
            runs_before = dev.run_calls
            with contextlib.redirect_stdout(io.StringIO()):
                rc1_res = step1_cz_and_cnot_cal.main(
                    [
                        "--substeps",
                        "cz,cnot",
                        "--shots",
                        "300",
                        "--max-q",
                        "20",
                        "--yes",
                        "--resume",
                        "--output-dir",
                        str(s1_dir),
                    ],
                    dev=dev,
                )
            self.assertEqual(rc1_res, 0)
            self.assertEqual(dev.run_calls, runs_before)

            # 2. Run Step 2 chaining Step 1 calibration (--verify-pop --verify-parity --submit --yes)
            with contextlib.redirect_stdout(io.StringIO()):
                rc2 = step2_ghz_verify_and_submit.main(
                    [
                        "--cal-summary",
                        str(s1_dir / "cz_cnot_cal_summary.json"),
                        "--verify-pop",
                        "--verify-parity",
                        "--submit",
                        "--pop-shots",
                        "400",
                        "--parity-shots",
                        "200",
                        "--max-q",
                        "30",
                        "--yes",
                        "--output-dir",
                        str(s2_dir),
                    ],
                    dev=dev,
                )
            self.assertEqual(rc2, 0)
            self.assertEqual(dev.submit_calls, 1)

            # Validate ALL Step 2 dashboard JSONs with dashboard/parser.py
            pop_parsed = parse_uploaded_bytes(
                "ghz5_populations.json", (s2_dir / "ghz5_populations.json").read_bytes()
            )
            self.assertEqual(pop_parsed["detected_kind"], "experiment")

            par_parsed = parse_uploaded_bytes(
                "ghz5_parity.json", (s2_dir / "ghz5_parity.json").read_bytes()
            )
            self.assertEqual(par_parsed["detected_kind"], "sweep")

            task_files = list(s2_dir.glob("task_ghz5_q*.json"))
            self.assertEqual(len(task_files), 1)
            task_parsed = parse_uploaded_bytes(task_files[0].name, task_files[0].read_bytes())
            self.assertEqual(task_parsed["detected_kind"], "task_submission")
            self.assertEqual(task_parsed["summary"]["task_id"], "ghz5")
            self.assertGreater(task_parsed["summary"]["score"], 0.80)

            # Verify Q0-readout mitigation boosts raw P_GHZ and C closer to the true >0.88 values
            vsum = json.loads((s2_dir / "ghz5_verify_summary.json").read_text(encoding="utf-8"))
            p_raw = vsum["populations"]["raw"]["ghz_population"]
            p_mit = vsum["populations"]["q0_readout_mitigated"]["ghz_population"]
            self.assertGreater(p_mit, p_raw)
            self.assertGreater(p_mit, 0.85)
            self.assertGreater(vsum["parity"]["coherence_mitigated"], vsum["parity"]["coherence_raw"])
            self.assertGreater(vsum["experimental_fidelity"]["q0_readout_mitigated"], 0.82)

    def test_budget_guard_and_connection_lost(self) -> None:
        model = _build_measured_model()
        clfs = _load_real_clfs()

        # 1. --max-q aborts cleanly with exit code 2 and 0 charged calls
        dev_guard = SyntheticTwinMockDevice(model, clfs, seed=1)
        with tempfile.TemporaryDirectory() as td:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = step2_ghz_verify_and_submit.main(
                    ["--verify-pop", "--submit", "--yes", "--max-q", "1.0", "--output-dir", td],
                    dev=dev_guard,
                )
            self.assertEqual(rc, 2)
            self.assertEqual(dev_guard.run_calls, 0)
            self.assertEqual(dev_guard.submit_calls, 0)

        # 2. ConnectionLost aborts with exit code 3 without retrying
        dev_lost = SyntheticTwinMockDevice(model, clfs, seed=2, fail_on_run_call=2)
        with tempfile.TemporaryDirectory() as td:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = step1_cz_and_cnot_cal.main(
                    ["--substeps", "cz", "--yes", "--max-q", "10", "--output-dir", td],
                    dev=dev_lost,
                )
            self.assertEqual(rc, 3)
            self.assertEqual(dev_lost.run_calls, 2)  # did not retry after failure


class TestNoForbiddenImports(unittest.TestCase):
    """Ensure zero scipy or matplotlib imports anywhere in phase3_ghz/ or test_phase3_ghz.py."""

    def test_ast_no_scipy_or_matplotlib(self) -> None:
        forbidden = {"scipy", "matplotlib"}
        files = sorted((REPO_ROOT / "phase3_ghz").glob("*.py")) + [Path(__file__)]
        self.assertGreaterEqual(len(files), 4)
        for fp in files:
            tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, forbidden, f"Forbidden import {alias.name} in {fp}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, forbidden, f"Forbidden import from {node.module} in {fp}")


if __name__ == "__main__":
    unittest.main()
