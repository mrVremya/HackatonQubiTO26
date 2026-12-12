"""Offline unit and physics tests for W5 XY/iSWAP simulation, Steps 1-2 cal, and Step 3 submission.

NEVER calls live server endpoints; uses synthetic TwinMockDevice and pure NumPy.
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
from phase2.common import load_calibrated_params
from phase3_ghz import high_fidelity_cal as hfc
from phase3_ghz import step3_w5_verify_and_submit as s3w5
from phase3_ghz.simulator import (
    W5_BASIS_INDICES,
    ChipModel,
    build_w5_iswap_ops,
    qubit_marginal_p1,
    refit_q0_squid_d_from_measured,
    simulate_ops,
    w5_fidelity,
)
from qhack_client import idle, pulse, set_flux
from tests.test_high_fidelity_cal import TwinMockDevice, ZeroCostMockDevice

PHASE1_SUMMARY = REPO_ROOT / "results/phase1/run_01/phase1_summary.json"
ZZ_SUMMARY = REPO_ROOT / "results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json"
Q3_RECAL = REPO_ROOT / "results/phase2/run_01/step2_q3_recal/q3_recal_summary.json"
FLUX_SUMMARY = REPO_ROOT / "results/phase2/run_01/step6_flux_probe/flux_probe_summary.json"
HFC_SUMMARY = REPO_ROOT / "results/phase3_ghz/high_fidelity_cal/high_fidelity_cal_summary.json"
DISCOVERY_DRAFT = REPO_ROOT / "results/discovery_report_draft.json"


class W5SubmitMockDevice(TwinMockDevice):
    """Extends TwinMockDevice with exact synthetic dev.submit_task('w5', ops)."""

    def __init__(self, model: ChipModel, clfs: dict[int, dict[str, Any]], *, f_base: float = 0.35) -> None:
        super().__init__(model, clfs, seed=4242, initial_q=107.568)
        self.f_base = float(f_base)
        self.submit_calls = 0

    def submit_task(self, task_id: str, ops: Sequence[dict[str, Any]]) -> dict[str, Any]:
        self.submit_calls += 1
        assert task_id == "w5"
        sim = simulate_ops(ops, self.model, dt_ns=1.0, include_decoherence=True)
        fid = w5_fidelity(sim["rho"])["fidelity"]
        score = round(max(0.0, (fid - self.f_base) / (1.0 - self.f_base)), 3)
        self.q_total += 5.0
        qn = self.next_qn
        self.next_qn += 1
        return {
            "task_id": task_id,
            "score": score,
            "best_score": score,
            "query_number": qn,
            "cost": 5.0,
            "query_cost_total": self.q_total,
        }


class TestW5PhysicsAndPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.qparams, _ = load_calibrated_params(
            PHASE1_SUMMARY,
            zz_summary_path=ZZ_SUMMARY,
            q3_recal_path=Q3_RECAL,
        )
        self.clfs = {q: self.qparams[q]["clf"] for q in range(5)}

    def test_ast_no_scipy_or_matplotlib(self) -> None:
        for path in (
            REPO_ROOT / "phase3_ghz/simulator.py",
            REPO_ROOT / "phase3_ghz/high_fidelity_cal.py",
            REPO_ROOT / "phase3_ghz/step3_w5_verify_and_submit.py",
            REPO_ROOT / "tests/test_w5_pipeline.py",
        ):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith(("scipy", "matplotlib")))
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith(("scipy", "matplotlib")))

    def test_w5_fidelity_exact_local_phase_invariance(self) -> None:
        rng = np.random.default_rng(123)
        phases = rng.uniform(-math.pi, math.pi, size=5)
        psi = np.zeros(32, dtype=np.complex128)
        for k, idx in enumerate(W5_BASIS_INDICES):
            psi[idx] = np.exp(1j * phases[k]) / math.sqrt(5.0)
        rho_pure = np.outer(psi, psi.conj())
        out = w5_fidelity(rho_pure)
        self.assertAlmostEqual(out["fidelity"], 1.0, places=10)
        self.assertAlmostEqual(out["p_one_hot"], 1.0, places=10)

        # Completely dephased diagonal W5 has fidelity 1/5
        rho_diag = np.diag(np.real(np.diag(rho_pure))).astype(np.complex128)
        self.assertAlmostEqual(w5_fidelity(rho_diag)["fidelity"], 0.2, places=10)

        # Ground state |00000> has fidelity 0
        rho_zero = np.zeros((32, 32), dtype=np.complex128)
        rho_zero[0, 0] = 1.0
        self.assertAlmostEqual(w5_fidelity(rho_zero)["fidelity"], 0.0, places=10)

    def test_xy_iswap_resonance_and_both_w5_trees_immune_to_zz(self) -> None:
        m = ChipModel()
        m.freqs_ghz[0] = 5.458341
        m.pi_amps[0] = 0.400422
        m.squid_d[0] = 0.105
        m.zz_mhz = {(0, 3): 20.09775}  # full alien +20.1 MHz ZZ!
        m.xy_coupling_mhz = {
            (0, 1): 2.0,
            (0, 2): 3.0,
            (0, 3): 4.5,
            (0, 4): 3.5,
            (3, 4): 3.2,
        }

        # Verify single resonant exchange matches sin^2(2*pi*g*t)
        phi_01 = hfc.squid_flux_for_target_freq(m.freqs_ghz[0], m.freqs_ghz[1], m.anharmonicity_ghz[0], m.squid_d[0])
        t_half = 125.0 / 2.0  # pi/4 swap (50% population) for g=2.0 MHz -> t = 62.5 ns
        ops_swap = [
            pulse(0, m.pi_amps[0], m.freqs_ghz[0], 40.0),
            set_flux(0, phi_01),
            idle(t_half),
            set_flux(0, 0.0),
        ]
        rho_swap = simulate_ops(ops_swap, m, dt_ns=0.5, include_decoherence=False)["rho"]
        self.assertAlmostEqual(qubit_marginal_p1(rho_swap, 1), 0.5, delta=0.01)
        self.assertAlmostEqual(qubit_marginal_p1(rho_swap, 0), 0.5, delta=0.01)

        # Build exact edge calibrations for both Tree A and Tree B
        edge_cals = {}
        for a, b in ((0, 4), (0, 3), (0, 2), (0, 1), (3, 4)):
            phi_ab = hfc.squid_flux_for_target_freq(
                m.freqs_ghz[a], m.freqs_ghz[b], m.anharmonicity_ghz[a], m.squid_d[a]
            )
            edge_cals[(a, b)] = {"tuned_qubit": a, "phi_res": phi_ab, "g_mhz": m.xy_coupling_mhz[(a, b)]}

        for tree_name in ("star_q4_q3_q2_q1", "branch_q3_q4", "branch_q4_q3"):
            ops_w5, recs = build_w5_iswap_ops(
                q0_freq_ghz=m.freqs_ghz[0],
                q0_pi_amp=m.pi_amps[0],
                edge_cals=edge_cals,
                tree=tree_name,
            )
            self.assertEqual(len(ops_w5), 13)
            self.assertEqual(len(recs), 4)
            # Zero CZ gates in W5!
            self.assertEqual(sum(1 for o in ops_w5 if o["op"] == "cz"), 0)

            fid_ideal = w5_fidelity(simulate_ops(ops_w5, m, dt_ns=0.5, include_decoherence=False)["rho"])
            fid_noisy = w5_fidelity(simulate_ops(ops_w5, m, dt_ns=0.5, include_decoherence=True)["rho"])
            self.assertGreater(fid_ideal["fidelity"], 0.995, f"{tree_name} ideal F={fid_ideal['fidelity']}")
            self.assertGreater(fid_noisy["fidelity"], 0.96, f"{tree_name} noisy F={fid_noisy['fidelity']}")

        # Verify cycle rejection
        with self.assertRaises(ValueError):
            build_w5_iswap_ops(
                q0_freq_ghz=m.freqs_ghz[0],
                q0_pi_amp=m.pi_amps[0],
                edge_cals=edge_cals,
                custom_steps=[(0, 3, 0.4), (0, 4, 0.2), (3, 4, 0.5), (0, 1, 0.5)],
            )

    def test_q0_squid_d_refit_from_real_measured_data(self) -> None:
        flux_data = json.loads(FLUX_SUMMARY.read_text(encoding="utf-8"))
        d0 = refit_q0_squid_d_from_measured(
            flux_data,
            true_f0_ghz=5.458341,
            alpha0_ghz=-0.22042,
            old_f0_drive_ghz=5.46497643761425,
        )
        self.assertIsNotNone(d0)
        self.assertAlmostEqual(float(d0), 0.105, delta=0.02)

    def test_step3_strict_provenance_dry_run_and_end_to_end_merge(self) -> None:
        m = ChipModel()
        m.freqs_ghz[0] = 5.458341
        m.pi_amps[0] = 0.400422
        m.squid_d[0] = 0.105
        m.t2_us[1] = 20.0
        m.xy_coupling_mhz = {(0, 1): 2.2, (0, 2): 3.1, (0, 3): 4.2, (0, 4): 3.4}

        # 1. Missing measured w5_exchange edges (or low-amplitude A<0.50 fits) must fail!
        with tempfile.TemporaryDirectory() as tmp:
            empty_cal = Path(tmp) / "empty_cal.json"
            real_hfc = json.loads(HFC_SUMMARY.read_text(encoding="utf-8"))
            empty_cal.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "q0_freq": real_hfc["tasks"]["q0_freq"],
                            "q0_amp": real_hfc["tasks"]["q0_amp"],
                        }
                    }
                ),
                encoding="utf-8",
            )
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = s3w5.main(
                    [
                        "--cal-summary",
                        str(empty_cal),
                        "--output-dir",
                        tmp,
                        "--sim-only",
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertIn("Missing measured `w5_exchange` calibrations", err_buf.getvalue())

        # 2. Full synthetic Steps 1-2 -> Step 3 pipeline (flux -> time -> sim-only -> dry-run -> verify-pop -> submit)
        dev = W5SubmitMockDevice(m, self.clfs)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cal_dir = tmp_p / "cal"
            w5_dir = tmp_p / "w5"
            cal_dir.mkdir()
            # Copy real measured q0_freq + q0_amp into synthetic cal_dir
            real_hfc = json.loads(HFC_SUMMARY.read_text(encoding="utf-8"))
            seed_summary = {
                "suite": "high_fidelity_cal",
                "query_numbers": [214, 226],
                "tasks": {
                    "q0_freq": real_hfc["tasks"]["q0_freq"],
                    "q0_amp": real_hfc["tasks"]["q0_amp"],
                },
            }
            (cal_dir / hfc.DEFAULT_CAL_SUMMARY_NAME).write_text(json.dumps(seed_summary), encoding="utf-8")

            # Run w5_exchange flux scan on (0,1), then time scan on all 4 edges
            with contextlib.redirect_stdout(io.StringIO()):
                rc_fl = hfc.main(
                    [
                        "--task",
                        "w5_exchange",
                        "--w5-pairs",
                        "0-1",
                        "--w5-mode",
                        "flux",
                        "--w5-flux-deltas",
                        "-0.008,0.0,0.008",
                        "--w5-flux-idle-ns",
                        "55",
                        "--output-dir",
                        str(cal_dir),
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_fl, 0)
            cal_after_fl = json.loads((cal_dir / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            self.assertIn("w5_flux_0_1", cal_after_fl["tasks"]["w5_exchange"])
            self.assertIsNotNone(cal_after_fl["tasks"]["w5_exchange"]["w5_flux_0_1"]["implied_d_hi"])

            with contextlib.redirect_stdout(io.StringIO()):
                rc_tm = hfc.main(
                    [
                        "--task",
                        "w5_exchange",
                        "--w5-pairs",
                        "0-1,0-3,0-2,0-4",
                        "--w5-mode",
                        "time",
                        "--w5-swap-ns",
                        "18,45,85",
                        "--output-dir",
                        str(cal_dir),
                        "--max-q",
                        "10.0",
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_tm, 0)
            cal_after_tm = json.loads((cal_dir / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            # Verify (0,1) automatically reused saved_w5_flux!
            self.assertEqual(
                cal_after_tm["tasks"]["w5_exchange"]["w5_time_0_1"]["flux_source"],
                "saved_w5_flux",
            )

            # Dry-run with ZeroCostMockDevice (return_none_time=True) MUST spend 0 Q!
            zero_dev = ZeroCostMockDevice(return_none_time=True)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dry = s3w5.main(
                    [
                        "--cal-summary",
                        str(cal_dir / hfc.DEFAULT_CAL_SUMMARY_NAME),
                        "--output-dir",
                        str(w5_dir),
                        "--verify-pop",
                        "--submit",
                        "--dry-run",
                    ],
                    dev=zero_dev,
                )
            self.assertEqual(rc_dry, 0)
            self.assertEqual(zero_dev.run_calls, 0)

            # Verify circuit preserved exact measured Q0 params (not altered by simulator!)
            circ = json.loads((w5_dir / "w5_circuit.json").read_text(encoding="utf-8"))
            self.assertAlmostEqual(circ["q0_freq_ghz"], real_hfc["tasks"]["q0_freq"]["freq_ghz"], places=9)
            self.assertAlmostEqual(circ["q0_pi_amp"], real_hfc["tasks"]["q0_amp"]["pi_amp"], places=9)

            # Live --verify-pop then separate --submit (verify non-destructive merge!)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_pop = s3w5.main(
                    [
                        "--cal-summary",
                        str(cal_dir / hfc.DEFAULT_CAL_SUMMARY_NAME),
                        "--output-dir",
                        str(w5_dir),
                        "--verify-pop",
                        "--pop-shots",
                        "200",
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_pop, 0)

            with contextlib.redirect_stdout(io.StringIO()):
                rc_sub = s3w5.main(
                    [
                        "--cal-summary",
                        str(cal_dir / hfc.DEFAULT_CAL_SUMMARY_NAME),
                        "--output-dir",
                        str(w5_dir),
                        "--submit",
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_sub, 0)
            self.assertEqual(dev.submit_calls, 1)

            w5_sum = json.loads((w5_dir / "w5_verify_summary.json").read_text(encoding="utf-8"))
            self.assertIsNotNone(w5_sum["populations"])
            self.assertIsNotNone(w5_sum["submission"])
            self.assertGreater(w5_sum["populations"]["p_one_hot"], 0.80)
            self.assertGreater(w5_sum["submission"]["score"], 0.80)

            # Verify dashboard/parser.py compatibility
            pop_parsed = parse_uploaded_bytes(
                "w5_populations.json", (w5_dir / "w5_populations.json").read_bytes()
            )
            self.assertEqual(pop_parsed["detected_kind"], "experiment")

            sub_file = Path(w5_sum["submission"]["file"])
            sub_parsed = parse_uploaded_bytes(sub_file.name, sub_file.read_bytes())
            self.assertEqual(sub_parsed["detected_kind"], "task_submission")

            sum_parsed = parse_uploaded_bytes(
                "w5_verify_summary.json", (w5_dir / "w5_verify_summary.json").read_bytes()
            )
            self.assertNotEqual(sum_parsed["detected_kind"], "discovery_report")

    def test_q0_flux_cal_recovers_d0_and_blocks_noisy_saved_flux(self) -> None:
        m = ChipModel()
        m.freqs_ghz[0] = 5.458341
        m.pi_amps[0] = 0.400422
        m.squid_d[0] = 0.185  # hidden true d_0 to recover!

        dev = TwinMockDevice(m, self.clfs, seed=9001)
        real_hfc = json.loads(HFC_SUMMARY.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            # Seed summary with real q0_freq, q0_amp, and a NOISY w5_flux_0_1 (max_transfer_p1=0.0528)
            seed_summary = {
                "suite": "high_fidelity_cal",
                "query_numbers": [214, 226, 249],
                "tasks": {
                    "q0_freq": real_hfc["tasks"]["q0_freq"],
                    "q0_amp": real_hfc["tasks"]["q0_amp"],
                    "w5_exchange": {
                        "w5_flux_0_1": {
                            "pair": [0, 1],
                            "mode": "flux",
                            "best_flux": 0.158274,
                            "max_transfer_p1": 0.0528,
                        }
                    },
                },
            }
            (tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).write_text(json.dumps(seed_summary), encoding="utf-8")

            # 1. Dry-run spends 0 Q
            zdev = ZeroCostMockDevice(return_none_time=True)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dry = hfc.main(["--task", "q0_flux_cal", "--output-dir", tmp, "--dry-run"], dev=zdev)
            self.assertEqual(rc_dry, 0)
            self.assertEqual(zdev.run_calls, 0)

            # 2. Live synthetic q0_flux_cal recovers true d_0 = 0.185 cleanly
            with contextlib.redirect_stdout(io.StringIO()):
                rc_live = hfc.main(["--task", "q0_flux_cal", "--output-dir", tmp, "--yes"], dev=dev)
            self.assertEqual(rc_live, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            fc = summary["tasks"]["q0_flux_cal"]
            self.assertAlmostEqual(fc["d_0"], 0.185, delta=0.03)
            self.assertFalse(fc["near_nyquist_edge"])
            self.assertIn("0-1", fc["predicted_w5_fluxes"])

            # 3. Verify w5_exchange --w5-mode time ignores noisy 0.0528 saved flux and uses measured d_0!
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_w5 = hfc.main(
                    ["--task", "w5_exchange", "--w5-pairs", "0-1", "--w5-mode", "time", "--output-dir", tmp, "--dry-run"],
                    dev=zdev,
                )
            self.assertEqual(rc_w5, 0)
            out_txt = buf.getvalue()
            self.assertNotIn("0.1583", out_txt)
            self.assertIn("squid_analytic", out_txt)

    def test_q3_flux_cal_and_branch_q4_q3_zero_g03(self) -> None:
        m = ChipModel()
        m.freqs_ghz[0] = 5.458341
        m.pi_amps[0] = 0.400422
        m.squid_d[0] = 0.3811
        m.squid_d[3] = 0.3150  # true d_3 to recover
        # Exact Artifact X-5 XY couplings: g_03 = 0 (pure ZZ!), (3,4) coupled!
        m.xy_coupling_mhz = {(0, 1): 1.84, (0, 2): 1.72, (0, 4): 1.91, (3, 4): 1.80}

        dev = TwinMockDevice(m, self.clfs, seed=3434)
        zdev = ZeroCostMockDevice(return_none_time=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            # 1. Dry-run q3_flux_cal spends 0 Q
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dry = hfc.main(["--task", "q3_flux_cal", "--output-dir", tmp, "--dry-run"], dev=zdev)
            self.assertEqual(rc_dry, 0)
            self.assertEqual(zdev.run_calls, 0)

            # 2. Live synthetic q3_flux_cal recovers true d_3 = 0.3150
            with contextlib.redirect_stdout(io.StringIO()):
                rc_live = hfc.main(["--task", "q3_flux_cal", "--output-dir", tmp, "--yes"], dev=dev)
            self.assertEqual(rc_live, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            fc3 = summary["tasks"]["q3_flux_cal"]
            self.assertAlmostEqual(fc3["d_3"], 0.3150, delta=0.02)
            self.assertFalse(fc3["near_nyquist_edge"])
            self.assertIsNotNone(fc3["predicted_phi_34"])

            # 3. Verify branch_q4_q3 achieves >99.5% ideal / >96% noisy with g_03 = 0!
            edge_cals = {}
            for a, b in ((0, 4), (3, 4), (0, 2), (0, 1)):
                phi_ab = hfc.squid_flux_for_target_freq(
                    m.freqs_ghz[a], m.freqs_ghz[b], m.anharmonicity_ghz[a], m.squid_d[a]
                )
                edge_cals[(a, b)] = {"tuned_qubit": a, "phi_res": phi_ab, "g_mhz": m.xy_coupling_mhz[(a, b)]}
            ops_w5, recs = build_w5_iswap_ops(
                q0_freq_ghz=m.freqs_ghz[0],
                q0_pi_amp=m.pi_amps[0],
                edge_cals=edge_cals,
                tree="branch_q4_q3",
            )
            # Confirm step 2 tunes Q3 (not Q4!) down to Q4
            self.assertEqual(recs[1]["source_qubit"], 4)
            self.assertEqual(recs[1]["target_qubit"], 3)
            self.assertEqual(recs[1]["tuned_qubit"], 3)
            fid_ideal = w5_fidelity(simulate_ops(ops_w5, m, dt_ns=0.5, include_decoherence=False)["rho"])
            fid_noisy = w5_fidelity(simulate_ops(ops_w5, m, dt_ns=0.5, include_decoherence=True)["rho"])
            self.assertGreater(fid_ideal["fidelity"], 0.995)
            self.assertGreater(fid_noisy["fidelity"], 0.96)

    def test_discovery_report_draft_cleaned_and_valid(self) -> None:
        raw = DISCOVERY_DRAFT.read_bytes()
        parsed = parse_uploaded_bytes(DISCOVERY_DRAFT.name, raw)
        self.assertEqual(parsed["detected_kind"], "discovery_report")

        d = json.loads(raw.decode("utf-8"))
        self.assertAlmostEqual(d["estimates"]["q0.freq_ghz"]["value"], 5.458341, places=6)
        pairs = [sorted(p) for p in d["claims"]["coupled_pairs"]]
        self.assertNotIn([1, 3], pairs)
        self.assertNotIn([2, 3], pairs)
        self.assertEqual(pairs, [[0, 1], [0, 2], [0, 3], [0, 4], [3, 4]])
        # Ensure false Q3->Q0 flux crosstalk was removed and evidence <= 50
        for eff in d["claims"]["effects"]:
            self.assertNotEqual(eff["type"], "crosstalk")
            self.assertLessEqual(len(eff["evidence"]), 50)


if __name__ == "__main__":
    unittest.main()
