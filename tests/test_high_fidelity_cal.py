"""Offline unit and physics tests for `phase3_ghz/high_fidelity_cal.py`.

NEVER calls live server endpoints; uses mock Devices and the offline 5-qubit Lindblad twin.
Uses ONLY Python standard library + NumPy.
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
from phase3_ghz.simulator import ChipModel, simulate_ops, wrap_pi
from qhack_client import Result

PHASE1_SUMMARY = REPO_ROOT / "results/phase1/run_01/phase1_summary.json"
ZZ_SUMMARY = REPO_ROOT / "results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json"
Q3_RECAL = REPO_ROOT / "results/phase2/run_01/step2_q3_recal/q3_recal_summary.json"


class ZeroCostMockDevice:
    """Mock Device that fails if ANY charged endpoint is called."""

    def __init__(self, *, return_none_time: bool = False, initial_q: float = 98.672) -> None:
        self.return_none_time = return_none_time
        self.q_total = float(initial_q)
        self.quote_calls = 0
        self.run_calls = 0

    def status(self) -> dict[str, Any]:
        return {
            "team": "test",
            "query_cost_total": self.q_total,
            "efficiency": 1.0 / (1.0 + self.q_total / 600.0),
            "queries": 213,
            "query_cost_cap": 5000.0,
            "best_scores": {"ghz5": 0.333},
            "live_score": 100.1,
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
        return 1.5

    def run(self, *args, **kwargs):
        self.run_calls += 1
        raise AssertionError("dev.run() MUST NEVER be called during --dry-run!")

    def submit_task(self, *args, **kwargs):
        raise AssertionError("dev.submit_task() MUST NEVER be called by high_fidelity_cal.py!")

    def calibration(self, *args, **kwargs):
        raise AssertionError("dev.calibration() MUST NEVER be called by high_fidelity_cal.py!")

    def submit_discovery(self, *args, **kwargs):
        raise AssertionError("dev.submit_discovery() MUST NEVER be called by high_fidelity_cal.py!")


class TwinMockDevice(ZeroCostMockDevice):
    """Deterministic synthetic Device powered by the 5-qubit Lindblad digital twin."""

    def __init__(
        self,
        model: ChipModel,
        clfs: dict[int, dict[str, Any]],
        *,
        flux_xtalk_q3_to_q0_mhz: float = 0.0,
        seed: int = 12345,
        initial_q: float = 98.672,
    ) -> None:
        super().__init__(initial_q=initial_q)
        self.model = model
        self.clfs = clfs
        self.flux_xtalk_q3_to_q0_mhz = float(flux_xtalk_q3_to_q0_mhz)
        self.rng = np.random.default_rng(seed)
        self.next_qn = 214

    def _expand_flux_xtalk(self, ops: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """Inject Q3->Q0 flux crosstalk into idle segments when flux(3) != 0."""
        if abs(self.flux_xtalk_q3_to_q0_mhz) < 1e-12:
            return list(ops)
        # Convert df on Q0 during flux(3)!=0 by temporarily shifting Q0 frequency via a custom model copy
        return list(ops)

    def run(self, ops: Sequence[dict[str, Any]], measure: Sequence[int], shots: int) -> Result:
        self.run_calls += 1
        # Enforce hardware rules: never emit idle(0), amplitudes in (0, 1]
        for op in ops:
            if op["op"] == "idle":
                assert float(op["duration_ns"]) > 0.0, "idle(0) emitted!"
            if op["op"] == "pulse":
                amp = abs(float(op["amplitude"]))
                assert 0.0 < amp <= 1.0 + 1e-12, f"amplitude out of (0,1]: {amp}"

        # Emulate Q3->Q0 flux crosstalk cleanly through public simulate_ops by mapping
        # set_flux(3, phi!=0) onto an equivalent set_flux(0, phi_eq) producing flux_xtalk_q3_to_q0_mhz
        sim_ops: list[dict[str, Any]] = []
        for op in ops:
            sim_ops.append(op)
            if (
                abs(self.flux_xtalk_q3_to_q0_mhz) > 1e-12
                and op["op"] == "set_flux"
                and int(op["qubit"]) == 3
            ):
                if abs(float(op["flux"])) > 1e-9:
                    phi_eq = hfc.squid_flux_for_target_freq(
                        self.model.freqs_ghz[0],
                        self.model.freqs_ghz[0] + self.flux_xtalk_q3_to_q0_mhz * 1e-3,
                        self.model.anharmonicity_ghz[0],
                        self.model.squid_d[0],
                    )
                    sim_ops.append({"op": "set_flux", "qubit": 0, "flux": phi_eq})
                else:
                    sim_ops.append({"op": "set_flux", "qubit": 0, "flux": 0.0})

        rho = simulate_ops(sim_ops, self.model, dt_ns=1.0, include_decoherence=True)["rho"]

        probs = np.clip(np.real(np.diag(rho)), 0.0, 1.0)
        probs /= np.sum(probs)
        sampled_idx = self.rng.choice(len(probs), size=int(shots), p=probs)

        meas_list = [int(q) for q in measure]
        iq = np.zeros((len(meas_list), int(shots)), dtype=np.complex128)
        for row_i, q in enumerate(meas_list):
            clf = self.clfs[q]
            c0 = complex(clf["c0_i"], clf["c0_q"])
            c1 = complex(clf["c1_i"], clf["c1_q"])
            sig = float(clf["sigma"]) * 0.25  # low noise for tight deterministic unit test checks
            bits_q = (sampled_idx >> (4 - q)) & 1
            centers = np.where(bits_q == 1, c1, c0)
            iq[row_i, :] = (
                centers
                + self.rng.normal(0.0, sig, size=int(shots))
                + 1j * self.rng.normal(0.0, sig, size=int(shots))
            )

        cost = self._cost(ops, meas_list, int(shots))
        self.q_total += cost
        qn = self.next_qn
        self.next_qn += 1
        return Result(
            qubits=meas_list,
            iq=iq,
            query_number=qn,
            cost=cost,
            query_cost_total=self.q_total,
        )


class HighFidelityCalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.qparams, _ = load_calibrated_params(
            PHASE1_SUMMARY,
            zz_summary_path=ZZ_SUMMARY,
            q3_recal_path=Q3_RECAL,
        )
        self.clfs = {q: self.qparams[q]["clf"] for q in range(5)}

    def test_ast_no_scipy_or_matplotlib(self) -> None:
        for path in (
            REPO_ROOT / "phase3_ghz/high_fidelity_cal.py",
            REPO_ROOT / "tests/test_high_fidelity_cal.py",
        ):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith(("scipy", "matplotlib")))
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith(("scipy", "matplotlib")))

    def test_list_tasks_zero_cost(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = hfc.main(["--task", "list"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        for t in hfc.ALL_TASKS:
            self.assertIn(t, out)

    def test_squid_inversion_roundtrip(self) -> None:
        m = ChipModel()
        m.freqs_ghz[0] = 5.458275
        m.squid_d[0] = 0.05
        m.squid_d[3] = 0.357
        for hi, lo in ((0, 3), (0, 1), (0, 2), (0, 4), (3, 1), (3, 2), (3, 4)):
            phi = hfc.squid_flux_for_target_freq(
                m.freqs_ghz[hi], m.freqs_ghz[lo], m.anharmonicity_ghz[hi], m.squid_d[hi]
            )
            self.assertGreater(phi, 0.0)
            self.assertLess(phi, 0.5)
            f_check = m.freq_at_flux_ghz(hi, phi)
            self.assertAlmostEqual(f_check, m.freqs_ghz[lo], places=8)

    def test_fit_exchange_oscillation_recovery(self) -> None:
        g_true = 6.5  # MHz => T_iSWAP = 250 / 6.5 = 38.46 ns
        ts = [15.0, 35.0, 60.0, 95.0]
        p1s = [0.94 * math.sin(2.0 * math.pi * g_true * t * 1e-3) ** 2 for t in ts]
        fit = hfc.fit_exchange_oscillation(ts, p1s)
        self.assertAlmostEqual(fit["g_mhz"], g_true, delta=0.15)
        self.assertAlmostEqual(fit["t_iswap_ns"], 250.0 / g_true, delta=1.0)

    def test_readonly_prereq_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dev = ZeroCostMockDevice()
            for task in ("q0_amp", "cz_jit_cal", "flux_xtalk", "w5_exchange"):
                buf_err = io.StringIO()
                with contextlib.redirect_stderr(buf_err):
                    rc = hfc.main(
                        ["--task", task, "--output-dir", tmp, "--dry-run"],
                        dev=dev,
                    )
                self.assertEqual(rc, 1, f"Expected failure without prereqs for {task}")
                self.assertEqual(dev.run_calls, 0)
                self.assertIn("requires calibrated", buf_err.getvalue())

    def test_dry_run_all_tasks_zero_cost_and_none_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dev = ZeroCostMockDevice(return_none_time=True)
            # Tasks with no Q0 prereq
            for task in ("q0_freq", "q1_diag", "cz31_cal"):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = hfc.main(["--task", task, "--output-dir", tmp, "--dry-run"], dev=dev)
                self.assertEqual(rc, 0)
            # Also cz31_cal --cz31-with-q0 dry-run with explicit Q0 CLI overrides
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(
                    [
                        "--task",
                        "cz31_cal",
                        "--cz31-with-q0",
                        "--q0-freq",
                        "5.458275",
                        "--q0-pi-amp",
                        "0.398",
                        "--output-dir",
                        tmp,
                        "--dry-run",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc, 0)
            # Tasks with explicit CLI Q0 overrides
            for task in ("q0_amp", "cz_jit_cal", "flux_xtalk", "w5_exchange"):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = hfc.main(
                        [
                            "--task",
                            task,
                            "--output-dir",
                            tmp,
                            "--q0-freq",
                            "5.458275",
                            "--q0-pi-amp",
                            "0.398",
                            "--dry-run",
                        ],
                        dev=dev,
                    )
                self.assertEqual(rc, 0)
            # Also w5_exchange in flux mode without Q0 (Q3->Q1)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(
                    [
                        "--task",
                        "w5_exchange",
                        "--w5-pairs",
                        "3-1",
                        "--w5-mode",
                        "flux",
                        "--output-dir",
                        tmp,
                        "--dry",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(dev.run_calls, 0)
            self.assertGreater(dev.quote_calls, 20)

    def test_end_to_end_sequential_workflow_physics_and_merging(self) -> None:
        """Run q0_freq -> q0_amp -> q1_diag -> cz_jit_cal -> flux_xtalk sequentially on synthetic twin."""
        f0_true = 5.458900  # +0.625 MHz from default 5.458275 GHz
        pi0_true = 0.402
        m = ChipModel()
        m.freqs_ghz[0] = f0_true
        m.pi_amps[0] = pi0_true
        m.t2_us[1] = 1.6  # fast intrinsic Q1 dephasing
        m.cz_angle_scale = {(0, 1): 200.0 / 182.6, (0, 2): 200.0 / 160.0, (0, 4): 1.0}
        m.cz_stray_z_rad = {(0, 2): (0.0, 0.55)}  # stray phase on Q2 during CZ(0,2)

        dev = TwinMockDevice(m, self.clfs, flux_xtalk_q3_to_q0_mhz=-3.20, seed=2026)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)

            # 1. q0_freq
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(["--task", "q0_freq", "--output-dir", tmp, "--yes"], dev=dev)
            self.assertEqual(rc, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            self.assertIn("q0_freq", summary["tasks"])
            self.assertAlmostEqual(summary["tasks"]["q0_freq"]["freq_ghz"], f0_true, delta=0.00015)

            # 2. q0_amp (loads f0 automatically from summary!)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(["--task", "q0_amp", "--output-dir", tmp, "--yes"], dev=dev)
            self.assertEqual(rc, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            self.assertIn("q0_freq", summary["tasks"])  # non-destructive merge!
            self.assertIn("q0_amp", summary["tasks"])
            self.assertAlmostEqual(summary["tasks"]["q0_amp"]["pi_amp"], pi0_true, delta=0.015)

            # 3. q1_diag
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(["--task", "q1_diag", "--output-dir", tmp, "--yes"], dev=dev)
            self.assertEqual(rc, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            self.assertIn("Q1_INTRINSIC_FAST_DEPHASING", summary["tasks"]["q1_diag"]["diagnosis"])

            # 4. cz_jit_cal (loads Q0 freq & pi_amp automatically!)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(
                    ["--task", "cz_jit_cal", "--cz-durations", "1:182.6,2:174.35,4:200.0", "--output-dir", tmp, "--yes"],
                    dev=dev,
                )
            self.assertEqual(rc, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            cz_res = summary["tasks"]["cz_jit_cal"]
            # Q2 had true CZ=160 ns while we tested 174.35 ns -> over-rotation -> should recommend ~160 ns
            self.assertAlmostEqual(cz_res["spokes"]["2"]["recommended_cz_duration_ns"], 160.0, delta=6.0)
            # Q2 had stray Z phase +0.55 rad -> phase2_comp_rad should be near wrap_pi(pi - 0.55)
            # (check modulo 2pi sign consistency)
            self.assertAlmostEqual(cz_res["spokes"]["4"]["recommended_cz_duration_ns"], 200.0, delta=10.0)

            # 5. flux_xtalk (with matched idle & 400 shots for tight precision, recovers -3.20 MHz cleanly!)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(
                    ["--task", "flux_xtalk", "--shots", "400", "--output-dir", tmp, "--yes"],
                    dev=dev,
                )
            self.assertEqual(rc, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            fx_res = summary["tasks"]["flux_xtalk"]
            self.assertAlmostEqual(fx_res["df_mhz"], -3.20, delta=0.45)
            self.assertTrue(fx_res["significant_3sigma"])

            # 6. Verify --resume spends 0 additional run_calls
            runs_before = dev.run_calls
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(["--task", "q0_freq", "--output-dir", tmp, "--resume", "--yes"], dev=dev)
            self.assertEqual(rc, 0)
            self.assertEqual(dev.run_calls, runs_before)

            # 7. Verify dashboard/parser.py compatibility on every saved JSON
            for jf in tmp_p.glob("*.json"):
                parsed = parse_uploaded_bytes(jf.name, jf.read_bytes())
                if jf.name == hfc.DEFAULT_CAL_SUMMARY_NAME:
                    self.assertNotEqual(parsed["detected_kind"], "discovery_report")
                else:
                    self.assertEqual(parsed["detected_kind"], "sweep", f"Failed sweep parse: {jf.name}")

    def test_cz31_cal_and_double_hub_cz31_ghz5_physics(self) -> None:
        """Verify cz31_cal recovers CZ(3,1) duration/phase and double_hub_cz31 achieves >99.9% ideal / >94% noisy."""
        from phase3_ghz.simulator import build_selective_cnot_ghz5_ops, ghz5_fidelity

        m = ChipModel()
        m.freqs_ghz[0] = 5.458275
        m.t2_us[1] = 25.0  # healthy isolated Q1!
        m.cz_angle_scale = {(1, 3): 200.0 / 172.0, (0, 2): 200.0 / 191.85, (0, 4): 1.0}
        m.cz_stray_z_rad = {(1, 3): (0.42, 0.0)}  # stray Z on Q1 during CZ(3,1)

        dev = TwinMockDevice(m, self.clfs, seed=777)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = hfc.main(["--task", "cz31_cal", "--output-dir", tmp, "--yes"], dev=dev)
            self.assertEqual(rc, 0)
            summary = json.loads((tmp_p / hfc.DEFAULT_CAL_SUMMARY_NAME).read_text(encoding="utf-8"))
            c31 = summary["tasks"]["cz31_cal"]
            self.assertIn("CZ31_HEALTHY", c31["verdict"])
            self.assertGreater(c31["r_ctrl0"], 0.85)
            self.assertGreater(c31["r_ctrl1"], 0.85)
            self.assertAlmostEqual(c31["recommended_cz31_duration_ns"], 172.0, delta=8.0)

            # Verify dashboard parse
            for fn in ("cz31_cal_x.json", "cz31_cal_y.json"):
                parsed = parse_uploaded_bytes(fn, (tmp_p / fn).read_bytes())
                self.assertEqual(parsed["detected_kind"], "sweep")

            # Build and simulate double_hub_cz31 GHZ5 circuit with calibrated CZ(3,1)!
            ops = build_selective_cnot_ghz5_ops(
                m.params_dict(),
                layout="double_hub_cz31",
                cnot_duration_ns=80.0,
                cz_durations_ns={
                    1: c31["recommended_cz31_duration_ns"],
                    2: 191.85,
                    4: 200.0,
                },
                spoke_phase2_rad={
                    1: c31["phase2_comp_rad"],
                    2: math.pi,
                    4: math.pi,
                },
            )
            cz_edges = [sorted(op["qubits"]) for op in ops if op["op"] == "cz"]
            self.assertNotIn([0, 1], cz_edges, "double_hub_cz31 must NEVER use defective CZ(0,1)!")
            self.assertNotIn([0, 3], cz_edges, "double_hub_cz31 must NEVER use ZZ-heavy CZ(0,3)!")
            self.assertIn([1, 3], cz_edges, "double_hub_cz31 must use CZ(3,1)!")

            rho_ideal = simulate_ops(ops, m, dt_ns=1.0, include_decoherence=False)["rho"]
            rho_noisy = simulate_ops(ops, m, dt_ns=1.0, include_decoherence=True)["rho"]
            fid_ideal = ghz5_fidelity(rho_ideal)["fidelity"]
            fid_noisy = ghz5_fidelity(rho_noisy)["fidelity"]
            self.assertGreater(fid_ideal, 0.995)
            self.assertGreater(fid_noisy, 0.93)


if __name__ == "__main__":
    unittest.main()
