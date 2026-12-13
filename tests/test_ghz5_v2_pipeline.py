"""Offline unit tests for `flux_cz01_cal` and `step4_ghz5_v2_verify_and_submit.py`.

NEVER calls live server endpoints; uses pure stdlib + NumPy and mock Devices.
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
from phase3_ghz import step4_ghz5_v2_verify_and_submit as s4ghz
from phase3_ghz import step5_diagnostics as s5diag
from phase3_ghz import submit_discovery_report as sdisc
from phase3_ghz.simulator import ChipModel, build_ghz5_v2_ops, ghz5_fidelity, simulate_ops
from tests.test_high_fidelity_cal import TwinMockDevice, ZeroCostMockDevice

PHASE1_SUMMARY = REPO_ROOT / "results/phase1/run_01/phase1_summary.json"
ZZ_SUMMARY = REPO_ROOT / "results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json"
Q3_RECAL = REPO_ROOT / "results/phase2/run_01/step2_q3_recal/q3_recal_summary.json"
HFC_SUMMARY = REPO_ROOT / "results/phase3_ghz/high_fidelity_cal/high_fidelity_cal_summary.json"


class GHZ5SubmitMockDevice(TwinMockDevice):
    def __init__(self, model: ChipModel, clfs: dict[int, dict[str, Any]]) -> None:
        super().__init__(model, clfs, seed=5555, initial_q=120.046)
        self.submit_calls = 0

    def submit_task(self, task_id: str, ops: Sequence[dict[str, Any]]) -> dict[str, Any]:
        self.submit_calls += 1
        assert task_id == "ghz5"
        self.q_total += 5.0
        qn = self.next_qn
        self.next_qn += 1
        return {
            "task_id": "ghz5",
            "score": 0.842,
            "best_score": 0.842,
            "query_number": qn,
            "cost": 5.0,
            "query_cost_total": self.q_total,
        }


class TestGHZ5V2Pipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.qparams, _ = load_calibrated_params(
            PHASE1_SUMMARY, zz_summary_path=ZZ_SUMMARY, q3_recal_path=Q3_RECAL
        )
        self.clfs = {q: self.qparams[q]["clf"] for q in range(5)}

    def test_ast_no_scipy_or_matplotlib(self) -> None:
        for path in (
            REPO_ROOT / "phase3_ghz/step4_ghz5_v2_verify_and_submit.py",
            REPO_ROOT / "tests/test_ghz5_v2_pipeline.py",
        ):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith(("scipy", "matplotlib")))
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith(("scipy", "matplotlib")))

    def test_build_ghz5_v2_ordering_and_zz_safety(self) -> None:
        m = ChipModel()
        m.freqs_ghz[0] = 5.458341
        m.pi_amps[0] = 0.400422
        m.t2_us[1] = 20.0
        ops_flux = build_ghz5_v2_ops(
            m.params_dict(),
            mode="flux_cz01",
            flux_cz01_phi=0.0781,
            flux_cz01_idle_ns=96.1,
            cz_durations_ns={4: 200.0, 2: 191.85},
            spoke_phase2_rad={4: -3.018, 2: 2.964, 1: math.pi},
        )
        # Zero CZ(0,1) and zero CZ(0,3)!
        cz_edges = [sorted(o["qubits"]) for o in ops_flux if o["op"] == "cz"]
        self.assertNotIn([0, 1], cz_edges)
        self.assertNotIn([0, 3], cz_edges)
        self.assertEqual(cz_edges, [[0, 4], [0, 2]])
        # CRITICAL: Q3 pulse (selective CNOT) MUST come AFTER set_flux(0, 0.0) so Q3=|0> during flux-CZ!
        q3_idx = [i for i, o in enumerate(ops_flux) if o.get("op") == "pulse" and o.get("qubit") == 3][0]
        flux_indices = [i for i, o in enumerate(ops_flux) if o.get("op") == "set_flux"]
        self.assertGreater(q3_idx, max(flux_indices), "Q3 MUST stay in |0> during flux-CZ(0,1)!")

        # Verify fallback mode achieves >99.5% ideal / >93% noisy on healthy twin
        ops_fb = build_ghz5_v2_ops(
            m.params_dict(),
            mode="cz01_fallback",
            cz_durations_ns={4: 200.0, 2: 200.0, 1: 200.0},
            spoke_phase2_rad={4: math.pi, 2: math.pi, 1: math.pi},
        )
        fid_ideal = ghz5_fidelity(simulate_ops(ops_fb, m, dt_ns=1.0, include_decoherence=False)["rho"])
        fid_noisy = ghz5_fidelity(simulate_ops(ops_fb, m, dt_ns=1.0, include_decoherence=True)["rho"])
        self.assertGreater(fid_ideal["fidelity"], 0.995)
        self.assertGreater(fid_noisy["fidelity"], 0.93)

    def test_flux_cz01_cal_dry_run_and_step4_end_to_end(self) -> None:
        zdev = ZeroCostMockDevice(return_none_time=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cal_copy = tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME
            cal_copy.write_text(HFC_SUMMARY.read_text(encoding="utf-8"), encoding="utf-8")

            # 1. Dry-run flux_cz01_cal dip mode (0 Q)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dip = hfc.main(
                    ["--task", "flux_cz01_cal", "--flux-cz-mode", "dip", "--output-dir", tmp, "--dry-run"],
                    dev=zdev,
                )
            self.assertEqual(rc_dip, 0)
            self.assertEqual(zdev.run_calls, 0)

            # 2. Dry-run flux_cz01_cal phase mode with explicit --flux-cz-phi (0 Q)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_ph = hfc.main(
                    [
                        "--task",
                        "flux_cz01_cal",
                        "--flux-cz-mode",
                        "phase",
                        "--flux-cz-phi",
                        "0.0781",
                        "--output-dir",
                        tmp,
                        "--dry-run",
                    ],
                    dev=zdev,
                )
            self.assertEqual(rc_ph, 0)
            self.assertEqual(zdev.run_calls, 0)

            # 3. Step 4 dry-run & synthetic verify-pop + submit (merge & dashboard compatibility)
            out_dir = tmp_p / "ghz5_v2"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_s4_dry = s4ghz.main(
                    [
                        "--cal-summary",
                        str(cal_copy),
                        "--mode",
                        "flux_cz01",
                        "--flux-cz-phi",
                        "0.0781",
                        "--flux-cz-idle-ns",
                        "96.1",
                        "--output-dir",
                        str(out_dir),
                        "--verify-pop",
                        "--submit",
                        "--dry-run",
                    ],
                    dev=zdev,
                )
            self.assertEqual(rc_s4_dry, 0)
            self.assertEqual(zdev.run_calls, 0)

            # Live synthetic fallback verify-pop + submit
            m = ChipModel()
            m.freqs_ghz[0] = 5.458341
            m.pi_amps[0] = 0.400422
            m.t2_us[1] = 20.0
            dev = GHZ5SubmitMockDevice(m, self.clfs)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_pop = s4ghz.main(
                    [
                        "--cal-summary",
                        str(cal_copy),
                        "--mode",
                        "cz01_fallback",
                        "--output-dir",
                        str(out_dir),
                        "--verify-pop",
                        "--pop-shots",
                        "150",
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_pop, 0)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_sub = s4ghz.main(
                    [
                        "--cal-summary",
                        str(cal_copy),
                        "--mode",
                        "cz01_fallback",
                        "--output-dir",
                        str(out_dir),
                        "--submit",
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_sub, 0)
            self.assertEqual(dev.submit_calls, 1)

            summ = json.loads((out_dir / "ghz5_v2_summary.json").read_text(encoding="utf-8"))
            self.assertIsNotNone(summ["populations"])
            self.assertIsNotNone(summ["submission"])
            self.assertEqual(summ["submission"]["score"], 0.842)

            pop_p = parse_uploaded_bytes(
                "ghz5_v2_populations.json", (out_dir / "ghz5_v2_populations.json").read_bytes()
            )
            self.assertEqual(pop_p["detected_kind"], "experiment")
            sub_f = Path(summ["submission"]["file"])
            sub_p = parse_uploaded_bytes(sub_f.name, sub_f.read_bytes())
            self.assertEqual(sub_p["detected_kind"], "task_submission")

    def test_cz01_revival_cal_and_step4_revival_mode(self) -> None:
        zdev = ZeroCostMockDevice(return_none_time=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cal_copy = tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME
            cal_copy.write_text(HFC_SUMMARY.read_text(encoding="utf-8"), encoding="utf-8")

            # 1. 0-Q dry-run for cz01_revival_cal
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dry = hfc.main(
                    ["--task", "cz01_revival_cal", "--output-dir", tmp, "--dry-run"],
                    dev=zdev,
                )
            self.assertEqual(rc_dry, 0)
            self.assertEqual(zdev.run_calls, 0)

            # 2. Synthetic live cz01_revival_cal -> auto-loaded by step4 --mode cz01_revival
            m = ChipModel()
            m.freqs_ghz[0] = 5.458341
            m.pi_amps[0] = 0.400422
            m.t2_us[1] = 20.0
            dev = GHZ5SubmitMockDevice(m, self.clfs)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_cal = hfc.main(
                    [
                        "--task",
                        "cz01_revival_cal",
                        "--cz01-duration-ns",
                        "200.0",
                        "--cz01-pad-idle-ns",
                        "250.0",
                        "--output-dir",
                        tmp,
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_cal, 0)
            cal_updated = json.loads(cal_copy.read_text(encoding="utf-8"))
            rev = cal_updated["tasks"]["cz01_revival_cal"]
            self.assertTrue(rev["revival_confirmed"])
            self.assertGreater(rev["r_ctrl0"], 0.75)
            self.assertAlmostEqual(rev["t_center_to_center_ns"], 490.0, places=1)

            # 3. step4 --mode cz01_revival --sim-only auto-loads cz01_revival_cal & places idle after CZ(0,1)
            out_dir = tmp_p / "ghz5_rev"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_sim = s4ghz.main(
                    [
                        "--cal-summary",
                        str(cal_copy),
                        "--mode",
                        "cz01_revival",
                        "--output-dir",
                        str(out_dir),
                        "--sim-only",
                    ]
                )
            self.assertEqual(rc_sim, 0)
            circ = json.loads((out_dir / "ghz5_v2_circuit.json").read_text(encoding="utf-8"))
            ops = circ["operations"]
            self.assertEqual(circ["mode"], "cz01_revival")
            self.assertEqual(len(ops), 12)
            # Last 4 ops must be: Q1 pi/2 -> CZ(0,1) -> idle(pad) -> Q1 pi/2
            self.assertEqual(ops[-4]["op"], "pulse")
            self.assertEqual(ops[-4]["qubit"], 1)
            self.assertEqual(ops[-3]["op"], "cz")
            self.assertEqual(sorted(ops[-3]["qubits"]), [0, 1])
            self.assertEqual(ops[-2]["op"], "idle")
            self.assertGreater(ops[-2]["duration_ns"], 0.0)
            self.assertEqual(ops[-1]["op"], "pulse")
            self.assertEqual(ops[-1]["qubit"], 1)

    def test_cz01_interleaved_cal_and_795ns_circuit(self) -> None:
        zdev = ZeroCostMockDevice(return_none_time=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cal_copy = tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME
            cal_copy.write_text(HFC_SUMMARY.read_text(encoding="utf-8"), encoding="utf-8")

            # 1. 0-Q dry-run for cz01_interleaved_cal
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dry = hfc.main(
                    ["--task", "cz01_interleaved_cal", "--output-dir", tmp, "--dry-run"],
                    dev=zdev,
                )
            self.assertEqual(rc_dry, 0)
            self.assertEqual(zdev.run_calls, 0)

            # 2. Synthetic live cz01_interleaved_cal -> auto-loaded by step4 --mode cz01_interleaved
            m = ChipModel()
            m.freqs_ghz[0] = 5.458341
            m.pi_amps[0] = 0.400422
            m.t2_us[1] = 20.0
            dev = GHZ5SubmitMockDevice(m, self.clfs)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_cal = hfc.main(
                    [
                        "--task",
                        "cz01_interleaved_cal",
                        "--cz01-duration-ns",
                        "200.0",
                        "--output-dir",
                        tmp,
                        "--yes",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc_cal, 0)
            cal_updated = json.loads(cal_copy.read_text(encoding="utf-8"))
            il = cal_updated["tasks"]["cz01_interleaved_cal"]
            self.assertTrue(il["revival_confirmed"])
            self.assertGreater(il["r_ctrl0"], 0.75)

            # 3. Verify 795 ns interleaved circuit (11 ops, zero idle, Q1 wraps Q2+Q3+CZ(0,1), ideal F > 0.99)
            out_dir = tmp_p / "ghz5_v3"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_sim = s4ghz.main(
                    [
                        "--cal-summary",
                        str(cal_copy),
                        "--mode",
                        "cz01_interleaved",
                        "--cz01-duration-ns",
                        "175.42",
                        "--output-dir",
                        str(out_dir),
                        "--sim-only",
                    ]
                )
            self.assertEqual(rc_sim, 0)
            circ = json.loads((out_dir / "ghz5_v2_circuit.json").read_text(encoding="utf-8"))
            ops = circ["operations"]
            self.assertEqual(circ["mode"], "cz01_interleaved")
            self.assertEqual(len(ops), 11)
            self.assertAlmostEqual(circ["total_duration_ns"], 795.27, places=1)
            self.assertNotIn("idle", [o["op"] for o in ops])
            self.assertEqual(ops[4]["qubit"], 1)   # Q1 opens right after Q4
            self.assertEqual(ops[-1]["qubit"], 1)  # Q1 closes very last

            # Exact ideal fidelity check on clean twin
            ops_ideal = build_ghz5_v2_ops(
                m.params_dict(),
                mode="cz01_interleaved",
                q0_pulse_ns=20.0,
                cz_durations_ns={4: 200.0, 2: 200.0, 1: 200.0},
                spoke_phase2_rad={4: math.pi, 2: math.pi, 1: math.pi},
            )
            fid_id = ghz5_fidelity(simulate_ops(ops_ideal, m, dt_ns=1.0, include_decoherence=False)["rho"])
            self.assertGreater(fid_id["fidelity"], 0.99)

    def test_step5_diagnostics_dry_run_and_synthetic_live(self) -> None:
        zdev = ZeroCostMockDevice(return_none_time=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            # 1. 0-Q dry-run for all 3 diagnostics
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dry = s5diag.main(["--output-dir", tmp, "--dry-run"], dev=zdev)
            self.assertEqual(rc_dry, 0)
            self.assertEqual(zdev.run_calls, 0)

            # 2. Synthetic live run on twin where (2,3) is NOT coupled
            m = ChipModel()
            m.freqs_ghz[0] = 5.458341
            m.pi_amps[0] = 0.400422
            m.coupled_pairs.discard((2, 3))
            m.t2_us[1] = 20.0
            dev = GHZ5SubmitMockDevice(m, self.clfs)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_live = s5diag.main(["--output-dir", tmp, "--yes"], dev=dev)
            self.assertEqual(rc_live, 0)
            summ = json.loads((tmp_p / "step5_diagnostics_summary.json").read_text(encoding="utf-8"))
            self.assertFalse(summ["tasks"]["cz23_check"]["coupled"])
            self.assertGreater(summ["tasks"]["q0_echo_800"]["ramsey_vis"], 0.70)
            self.assertGreater(summ["tasks"]["q01_dfs_bell"]["parallel"]["coherence_raw"], 0.50)
            self.assertGreater(summ["tasks"]["q01_dfs_bell"]["antiparallel"]["coherence_raw"], 0.50)

    def test_cz01_cpmg_echo_and_discovery_validator(self) -> None:
        m = ChipModel()
        m.freqs_ghz[0] = 5.458341
        m.pi_amps[0] = 0.400422
        m.t2_us[1] = 20.0
        ops = build_ghz5_v2_ops(
            m.params_dict(),
            mode="cz01_cpmg_echo",
            q0_pulse_ns=20.0,
            q0_echo_pulse_ns=20.0,
            cz_durations_ns={4: 200.0, 2: 200.0, 1: 200.0},
            spoke_phase2_rad={4: math.pi, 2: math.pi, 1: math.pi},
        )
        self.assertEqual(len(ops), 13)
        # Both X_echo(Q0) pulses MUST precede Q3's selective CNOT so Q3=|0> (zero ZZ)!
        q0_idxs = [i for i, o in enumerate(ops) if o.get("op") == "pulse" and o.get("qubit") == 0]
        q3_idx = [i for i, o in enumerate(ops) if o.get("op") == "pulse" and o.get("qubit") == 3][0]
        self.assertEqual(len(q0_idxs), 3)
        self.assertLess(max(q0_idxs), q3_idx, "All Q0 pulses must run while Q3=|0>!")
        self.assertEqual(ops[-1]["qubit"], 1)  # Q1 closes very last

        fid_id = ghz5_fidelity(simulate_ops(ops, m, dt_ns=1.0, include_decoherence=False)["rho"])
        self.assertGreater(fid_id["fidelity"], 0.999)

        # Verify cz01_cpmg_cal (0-Q dry-run + synthetic live -> auto-loaded into step4 --mode cz01_cpmg_echo!)
        zdev = ZeroCostMockDevice(return_none_time=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cal_copy = tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME
            cal_copy.write_text(HFC_SUMMARY.read_text(encoding="utf-8"), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc_dry = hfc.main(["--task", "cz01_cpmg_cal", "--output-dir", tmp, "--dry-run"], dev=zdev)
            self.assertEqual(rc_dry, 0)
            self.assertEqual(zdev.run_calls, 0)

            dev = GHZ5SubmitMockDevice(m, self.clfs)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_live = hfc.main(
                    ["--task", "cz01_cpmg_cal", "--cz01-duration-ns", "200.0", "--output-dir", tmp, "--yes"],
                    dev=dev,
                )
            self.assertEqual(rc_live, 0)
            cal_upd = json.loads(cal_copy.read_text(encoding="utf-8"))
            cp = cal_upd["tasks"]["cz01_cpmg_cal"]
            self.assertTrue(cp["revival_confirmed"])
            self.assertTrue(cp["q1_phase2_already_flipped"])
            # phase2_comp_rad on clean twin with flipped Q0 should be near 0.0 (not pi)!
            self.assertLess(abs(cp["phase2_comp_rad"]), 0.4)

            out_dir = tmp_p / "ghz5_v4"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_sim = s4ghz.main(
                    [
                        "--cal-summary",
                        str(cal_copy),
                        "--mode",
                        "cz01_cpmg_echo",
                        "--output-dir",
                        str(out_dir),
                        "--sim-only",
                    ]
                )
            self.assertEqual(rc_sim, 0)
            circ = json.loads((out_dir / "ghz5_v2_circuit.json").read_text(encoding="utf-8"))
            self.assertEqual(circ["n_operations"], 13)
            self.assertEqual(circ["operations"][4]["qubit"], 0)   # X_echo #1 BEFORE Q1 opens!
            self.assertEqual(circ["operations"][5]["qubit"], 1)   # Q1 opens right after X_echo #1!

        # Discovery validator dry-run (0 Q)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = sdisc.main(["--dry-run"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
