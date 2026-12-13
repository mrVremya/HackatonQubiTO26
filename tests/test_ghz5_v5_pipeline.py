"""Pure stdlib + NumPy unit tests for GHZ5 v5 sequential calibration & launch pipeline (0 Q, offline)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import tempfile
import unittest
from typing import Any, Mapping, Sequence

import numpy as np

from phase2.common import load_calibrated_params
from phase3_ghz.step6_ghz5_v5_cal import (
    ALL_V5_CAL_TASKS,
    analyze_cz01_v5_peak_cal,
    analyze_cz02_20ns_cal,
    analyze_q0_drag30_check,
    analyze_q1_ramsey_550_probe,
    analyze_sqrt_iswap04_cal,
    build_cz01_v5_peak_cal_groups,
    build_cz02_20ns_cal_groups,
    build_q0_drag30_check_groups,
    build_q1_ramsey_550_probe_groups,
    build_sqrt_iswap04_cal_groups,
    main as step6_main,
)
from phase3_ghz.step7_ghz5_v5_verify_and_submit import (
    ALL_V5_MODES,
    analyze_ghz5_v5_populations,
    build_ghz5_v5_ops,
    main as step7_main,
)
from qhack_client import Result


class _MockDevice:
    """Zero-network mock Device enforcing dry-run & quote safety invariants."""

    def __init__(self, *, qparams: Mapping[int, Mapping[str, Any]], quote_time_none: bool = False) -> None:
        self.qparams = qparams
        self.quote_time_none = quote_time_none
        self.run_calls: list[dict[str, Any]] = []
        self.submit_calls: list[dict[str, Any]] = []
        self.q_total = 148.94
        self.q_num = 310

    def status(self) -> dict[str, Any]:
        return {
            "query_cost_total": self.q_total,
            "query_cost_cap": 5000.0,
            "efficiency": 1.0 / (1.0 + self.q_total / 600.0),
        }

    def pricing(self) -> dict[str, Any]:
        return {"Q0": 600.0}

    def quote(self, ops: Sequence[Mapping[str, Any]], measure: Sequence[int], shots: int = 100) -> float:
        return round(0.15 + 0.001 * len(ops) + 0.002 * shots, 4)

    def quote_time(self, ops: Sequence[Mapping[str, Any]], measure: Sequence[int], shots: int = 100) -> float | None:
        return None if self.quote_time_none else 0.42

    def _iq_for_state(self, q: int, state: int, shots: int) -> tuple[list[float], list[float]]:
        clf = self.qparams[q]["clf"]
        ci = float(clf["c1_i"] if state == 1 else clf["c0_i"])
        cq = float(clf["c1_q"] if state == 1 else clf["c0_q"])
        return [ci] * shots, [cq] * shots

    def run(self, ops: Sequence[Mapping[str, Any]], measure: Sequence[int], shots: int = 100) -> Result:
        self.run_calls.append({"ops": list(ops), "measure": list(measure), "shots": int(shots)})
        self.q_num += 1
        cost = self.quote(ops, measure, shots)
        self.q_total += cost
        # Deterministic clean synthetic IQ matching GHZ5 or calibration states
        i_mat, q_mat = [], []
        if list(measure) == [0, 1, 2, 3, 4]:
            # Half |00000>, half |11111> -> P(GHZ) = 100%
            half = shots // 2
            for q in measure:
                clf = self.qparams[q]["clf"]
                i_row = [float(clf["c0_i"])] * half + [float(clf["c1_i"])] * (shots - half)
                q_row = [float(clf["c0_q"])] * half + [float(clf["c1_q"])] * (shots - half)
                i_mat.append(i_row)
                q_mat.append(q_row)
        else:
            for q in measure:
                i_row, q_row = self._iq_for_state(q, 1 if q == 0 else 0, shots)
                i_mat.append(i_row)
                q_mat.append(q_row)
        iq = np.asarray(i_mat, dtype=np.float64) + 1j * np.asarray(q_mat, dtype=np.float64)
        return Result(
            qubits=list(measure),
            iq=iq,
            cost=cost,
            query_number=self.q_num,
        )

    def submit_task(self, task_id: str, ops: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        self.submit_calls.append({"task_id": task_id, "ops": list(ops)})
        self.q_num += 1
        self.q_total += 5.0
        return {
            "task_id": task_id,
            "score": 0.912,
            "best_score": 0.912,
            "query_number": self.q_num,
            "cost": 5.0,
            "query_cost_total": self.q_total,
        }


def _make_pt(
    qparams: Mapping[int, Mapping[str, Any]],
    x_val: float,
    p1_by_q: Mapping[int, float],
    shots: int = 100,
    qnum: int = 400,
) -> dict[str, Any]:
    """Build a synthetic sweep point dict matching phase1.storage schema."""
    qs = sorted(p1_by_q.keys())
    i_mat, q_mat = [], []
    for q in qs:
        clf = qparams[q]["clf"]
        n1 = int(round(max(0.0, min(1.0, float(p1_by_q[q]))) * shots))
        n0 = shots - n1
        i_mat.append([float(clf["c1_i"])] * n1 + [float(clf["c0_i"])] * n0)
        q_mat.append([float(clf["c1_q"])] * n1 + [float(clf["c0_q"])] * n0)
    return {
        "x": float(x_val),
        "query_number": qnum,
        "result": {"qubits": qs, "shots": shots, "i": i_mat, "q": q_mat},
    }


class TestGHZ5V5Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qparams, _ = load_calibrated_params(
            Path("results/phase1/run_01/phase1_summary.json"),
            zz_summary_path=Path("results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json"),
            q3_recal_path=Path("results/phase2/run_01/step2_q3_recal/q3_recal_summary.json"),
        )
        cls.params = {q: dict(cls.qparams[q]) for q in range(5)}
        cls.params[0]["freq_ghz"] = 5.45834105
        cls.params[0]["pi_amp"] = 0.400422
        cls.params[0]["pi2_amp"] = 0.200211

    def _assert_ops_hardware_safe(self, ops: Sequence[Mapping[str, Any]]) -> None:
        self.assertLessEqual(len(ops), 25)
        tot = 0.0
        for op in ops:
            k = op["op"]
            if k == "idle":
                self.assertGreater(float(op["duration_ns"]), 0.0)
                tot += float(op["duration_ns"])
            elif k == "pulse":
                self.assertGreater(float(op["duration_ns"]), 0.0)
                self.assertGreaterEqual(float(op["amplitude"]), 0.005)
                self.assertLessEqual(float(op["amplitude"]), 1.0)
                tot += float(op["duration_ns"])
            elif k == "cz":
                tot += float(op.get("duration_ns", 200.0))
        self.assertLess(tot, 70200.0)

    def test_step6_group_builders_hardware_safe(self) -> None:
        g1 = build_q0_drag30_check_groups(q0_freq_ghz=5.458341, q0_pi_amp=0.400422)
        g2 = build_sqrt_iswap04_cal_groups(q0_freq_ghz=5.458341, q0_pi_amp=0.400422)
        g3 = build_cz02_20ns_cal_groups(self.params, q0_freq_ghz=5.458341, q0_pi_amp=0.400422)
        g4 = build_cz01_v5_peak_cal_groups(self.params, q0_freq_ghz=5.458341, q0_pi_amp=0.400422)
        g5 = build_q1_ramsey_550_probe_groups(self.params)

        for grp in (g1, g2, g3, g4, g5):
            for entry in grp.values():
                for sp in entry["specs"]:
                    self._assert_ops_hardware_safe(sp["ops"])

        # Check exact Q1 center-to-center timing in cz01_v5_peak_cal (~519 ns right on #305-308 peak!)
        t_cc = g4["cz01_v5_peak_x"]["metadata"]["t_center_to_center_ns"]
        self.assertAlmostEqual(t_cc, 518.85, places=1)
        # Check Branch A (final_ctrl=0) has initial X(Q0) + midpoint X(Q0), Branch B (final_ctrl=1) has only midpoint X(Q0)
        ops_b0 = g4["cz01_v5_peak_x"]["specs"][0]["ops"]
        ops_b1 = g4["cz01_v5_peak_x"]["specs"][1]["ops"]
        self.assertEqual(sum(1 for o in ops_b0 if o["op"] == "pulse" and o["qubit"] == 0), 2)
        self.assertEqual(sum(1 for o in ops_b1 if o["op"] == "pulse" and o["qubit"] == 0), 1)

    def test_step6_analyzers(self) -> None:
        # 1. q0_drag30_check picks +0.3738 when it beats drag=0 by >1%
        pts_d = [
            _make_pt(self.params, 0.0, {0: 0.90}, qnum=311),
            _make_pt(self.params, 0.3738, {0: 0.96}, qnum=312),
            _make_pt(self.params, -0.3738, {0: 0.85}, qnum=313),
        ]
        rd = analyze_q0_drag30_check(pts_d, self.params[0]["clf"], q0_pulse_ns=30.0)
        self.assertTrue(rd["pulse_clean"])
        self.assertAlmostEqual(rd["recommended_q0_drag_ns"], 0.3738, places=4)

        # 2. sqrt_iswap04_cal locks exact t_50 near 67 ns for g=1.86 MHz
        g_true = 1.86
        pts_sw = []
        for idx, t in enumerate((62.0, 66.0, 70.0)):
            p4 = math.sin(2.0 * math.pi * g_true * t * 1e-3) ** 2
            pts_sw.append(_make_pt(self.params, t, {0: 1.0 - p4, 4: p4}, qnum=314 + idx))
        rsw = analyze_sqrt_iswap04_cal(pts_sw, self.params, phi_04=0.210832, q0_pulse_ns=30.0, q0_drag_ns=0.3738)
        self.assertTrue(rsw["healthy"])
        self.assertAlmostEqual(rsw["recommended_t_50_ns"], 125.0 / g_true, delta=0.8)

        # 3. cz02_20ns_cal extracts exact theta=pi and closing phases
        # phi0 = 0 (sX=+1 -> p1=1.0, sY=0 -> p1=0.5); phi1 = pi (sX=-1 -> p1=0.0, sY=0 -> p1=0.5)
        pts_x = [_make_pt(self.params, 0.0, {0: 0.0, 2: 1.0}, qnum=317), _make_pt(self.params, 1.0, {0: 1.0, 2: 0.0}, qnum=318)]
        pts_y = [_make_pt(self.params, 0.0, {0: 0.0, 2: 0.5}, qnum=319), _make_pt(self.params, 1.0, {0: 1.0, 2: 0.5}, qnum=320)]
        rc2 = analyze_cz02_20ns_cal(pts_x, pts_y, self.params, used_cz02_duration_ns=191.85, q2_pulse_ns=16.0, q2_drag_ns=0.3621)
        self.assertTrue(rc2["healthy"])
        self.assertAlmostEqual(rc2["theta_02_rad"], math.pi, delta=0.05)
        self.assertAlmostEqual(rc2["phase2_comp_parallel_rad"], math.pi, delta=0.05)
        self.assertAlmostEqual(rc2["phase2_comp_antiparallel_rad"], 0.0, delta=0.05)

        # 4. cz01_v5_peak_cal extracts exact theta=pi & in-context Q0/Q2/Q3 diagnostics
        pts1_x = [
            _make_pt(self.params, 0.0, {0: 0.0, 1: 1.0, 2: 0.0, 3: 0.0}, qnum=321),
            _make_pt(self.params, 1.0, {0: 1.0, 1: 0.0, 2: 1.0, 3: 1.0}, qnum=322),
        ]
        pts1_y = [
            _make_pt(self.params, 0.0, {0: 0.0, 1: 0.5, 2: 0.0, 3: 0.0}, qnum=323),
            _make_pt(self.params, 1.0, {0: 1.0, 1: 0.5, 2: 1.0, 3: 1.0}, qnum=324),
        ]
        rc1 = analyze_cz01_v5_peak_cal(
            pts1_x, pts1_y, self.params, used_cz01_duration_ns=175.0, q1_pulse_ns=20.0, q1_drag_ns=0.3115, t_cc_ns=518.85
        )
        self.assertTrue(rc1["healthy"])
        self.assertAlmostEqual(rc1["theta_01_rad"], math.pi, delta=0.05)
        self.assertAlmostEqual(rc1["phase2_comp_rad"], math.pi, delta=0.05)

        # 5. q1_ramsey_550_probe
        pr_x = [_make_pt(self.params, 515.0, {1: 0.96}, qnum=325), _make_pt(self.params, 555.0, {1: 0.95}, qnum=326)]
        pr_y = [_make_pt(self.params, 515.0, {1: 0.5}, qnum=327), _make_pt(self.params, 555.0, {1: 0.5}, qnum=328)]
        rp = analyze_q1_ramsey_550_probe(pr_x, pr_y, self.params[1]["clf"], q1_pulse_ns=20.0)
        self.assertTrue(rp["plan_b_viable"])

    def test_step7_all_modes_build_and_timings(self) -> None:
        for mode in ALL_V5_MODES:
            ops, timing = build_ghz5_v5_ops(
                self.params,
                mode=mode,
                q0_pulse_ns=30.0,
                q0_drag_ns=0.3738,
                phi_04=0.210832,
                t50_04_ns=66.0,
                phi_01=0.155020,
                t50_01_ns=67.935,
                cz04_duration_ns=200.0,
                q4_phase2_par_rad=-3.01785,
                q4_pulse_ns=12.0,
                q4_drag_ns=0.4287,
                cz02_duration_ns=191.85,
                q2_phase2_par_rad=2.96353,
                q2_pulse_ns=16.0,
                q2_drag_ns=0.3621,
                cz01_duration_ns=175.0,
                q1_phase2_rad=3.07378,
                q1_pulse_ns=20.0 if "echo" in mode else 40.0,
                q1_drag_ns=0.3115,
                cnot_duration_ns=70.0,
                f3_q0_1_ghz=5.329844,
            )
            self._assert_ops_hardware_safe(ops)
            if mode == "sqrt_iswap04_echo":
                self.assertEqual(len(ops), 12)
                self.assertLess(timing["q0_unechoed_delta_ns"], 20.0)
                self.assertAlmostEqual(timing["q1_t_cc_ns"], 518.85, delta=1.0)
                self.assertLess(timing["total_duration_ns"], 645.0)
                # Must contain ZERO CZ(0,4)
                self.assertFalse(any(o["op"] == "cz" and set(o["qubits"]) == {0, 4} for o in ops))
            elif mode == "sqrt_iswap01_echo":
                # Must contain ZERO CZ(0,1)
                self.assertFalse(any(o["op"] == "cz" and set(o["qubits"]) == {0, 1} for o in ops))

    def test_dry_run_zero_cost_and_quote_time_none(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_cal = Path(td) / "cal"
            out_v5 = Path(td) / "v5"
            dev = _MockDevice(qparams=self.params, quote_time_none=True)

            # Step 6 dry-run across all tasks -> ZERO dev.run calls
            for t in ALL_V5_CAL_TASKS:
                rc = step6_main(["--tasks", t, "--output-dir", str(out_cal), "--dry-run"], dev=dev)
                self.assertEqual(rc, 0)
            self.assertEqual(len(dev.run_calls), 0)

            # Step 7 build-only (no dev needed!) and dry-run -> ZERO dev.run / submit calls
            rc_bo = step7_main(["--mode", "sqrt_iswap04_echo", "--output-dir", str(out_v5), "--build-only"])
            self.assertEqual(rc_bo, 0)
            self.assertTrue((out_v5 / "ghz5_v5_circuit.json").exists())

            rc_dr = step7_main(
                ["--mode", "sqrt_iswap04_echo", "--output-dir", str(out_v5), "--verify-pop", "--submit", "--dry-run"],
                dev=dev,
            )
            self.assertEqual(rc_dr, 0)
            self.assertEqual(len(dev.run_calls), 0)
            self.assertEqual(len(dev.submit_calls), 0)

    def test_sequential_summary_merging_step6_and_step7(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_cal = Path(td) / "cal"
            out_v5 = Path(td) / "v5"
            dev = _MockDevice(qparams=self.params)

            # Run Step 6 Task 1 then Task 2 sequentially -> summary must retain BOTH tasks
            self.assertEqual(step6_main(["--tasks", "q0_drag30_check", "--output-dir", str(out_cal), "--yes"], dev=dev), 0)
            self.assertEqual(step6_main(["--tasks", "sqrt_iswap04_cal", "--output-dir", str(out_cal), "--yes"], dev=dev), 0)
            cal_sum = json.loads((out_cal / "ghz5_v5_cal_summary.json").read_text())
            self.assertEqual(cal_sum["completed_tasks"], ["q0_drag30_check", "sqrt_iswap04_cal"])

            # Run Step 7 --verify-pop first, then --submit --resume -> summary must retain BOTH populations & submission!
            self.assertEqual(
                step7_main(
                    [
                        "--mode",
                        "sqrt_iswap04_echo",
                        "--v5-cal-summary",
                        str(out_cal / "ghz5_v5_cal_summary.json"),
                        "--output-dir",
                        str(out_v5),
                        "--verify-pop",
                        "--yes",
                    ],
                    dev=dev,
                ),
                0,
            )
            n_runs_after_pop = len(dev.run_calls)
            self.assertEqual(
                step7_main(
                    [
                        "--mode",
                        "sqrt_iswap04_echo",
                        "--v5-cal-summary",
                        str(out_cal / "ghz5_v5_cal_summary.json"),
                        "--output-dir",
                        str(out_v5),
                        "--submit",
                        "--resume",
                        "--yes",
                    ],
                    dev=dev,
                ),
                0,
            )
            self.assertEqual(len(dev.run_calls), n_runs_after_pop)  # --submit did NOT re-run pop
            self.assertEqual(len(dev.submit_calls), 1)
            v5_sum = json.loads((out_v5 / "ghz5_v5_summary.json").read_text())
            self.assertIsNotNone(v5_sum["populations"])
            self.assertIsNotNone(v5_sum["submission"])
            self.assertEqual(v5_sum["populations"]["ghz_population"], 1.0)
            self.assertEqual(v5_sum["submission"]["score"], 0.912)


if __name__ == "__main__":
    unittest.main()
