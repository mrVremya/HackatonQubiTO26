# HackatonQubiTO26 — Artifact X-5 Dashboard & Tools

Team workspace and LAN web dashboard for **QuTOHack 2026: The Alien Quantum Chip (Artifact X-5)**.

---

## Saving Results from Python Scripts (for Dashboard Upload)

The dashboard automatically parses `.json` files (as well as `.csv`, `.npz`, `.txt`) and runs Gemini AI analysis on them. Below are copy-paste snippets for saving each type of `qhack_client` output.

### 1. Single Experiment (`dev.run(...)`)

```python
import json
from qhack_client import Device, pulse

dev = Device()
ops = [pulse(0, amplitude=0.35, frequency_ghz=5.12, duration_ns=40)]
res = dev.run(ops, measure=[0], shots=500)

payload = {
    "query_number": res.query_number,
    "cost": res.cost,
    "query_cost_total": res.query_cost_total,
    "operations": ops,
    "result": {
        "qubits": res.qubits,
        "i": res.i.tolist(),
        "q": res.q.tolist(),
    },
}
with open(f"exp_q{res.query_number}.json", "w") as f:
    json.dump(payload, f, indent=2)
```

### 2. Parameter Sweep (e.g. Rabi, Ramsey, Spectroscopy, Flux)

Save a dict with the sweep axis (`amplitudes`, `frequencies_ghz`, `durations_ns`, `fluxes`, `phases_rad`, or `x`) and a `results` list — the dashboard will automatically plot mean I/Q vs the sweep axis:

```python
import json
import numpy as np
from qhack_client import Device, pulse

dev = Device()
amps = np.linspace(0.0, 1.0, 21)
results = []

for amp in amps:
    ops = [pulse(0, amplitude=float(amp), frequency_ghz=5.12, duration_ns=40)]
    res = dev.run(ops, measure=[0], shots=200)
    results.append({
        "query_number": res.query_number,
        "cost": res.cost,
        "x": float(amp),
        "result": {
            "qubits": res.qubits,
            "i": res.i.tolist(),
            "q": res.q.tolist(),
        },
    })

with open("rabi_sweep_q0.json", "w") as f:
    json.dump({"amplitudes": amps.tolist(), "results": results}, f, indent=2)
```

### 3. Calibration Report (`dev.calibration(...)`)

`dev.calibration()` already returns a JSON-serializable dict:

```python
import json
from qhack_client import Device

dev = Device()
cal = dev.calibration("q0.t1_us")
with open(f"cal_q{cal['query_number']}.json", "w") as f:
    json.dump(cal, f, indent=2)
```

### 4. Device Info (`dev.info()`) & Task Submissions (`dev.submit_task(...)`)

```python
import json
from qhack_client import Device

dev = Device()

with open("device_info.json", "w") as f:
    json.dump(dev.info(), f, indent=2)

# Task submission:
# task_res = dev.submit_task("ghz5", ops)
# with open(f"task_ghz5_q{task_res['query_number']}.json", "w") as f:
#     json.dump(task_res, f, indent=2)
```

---

## Running the LAN Dashboard

1. Copy `.env.example` to `.env` and fill in `QHACK_API_KEY`, `GEMINI_API_KEY`, and `DASHBOARD_PASSWORD`.
2. Start the server:
   ```bash
   ./run_dashboard.sh
   ```
3. Open the printed **LAN URL** (e.g. `http://<your-ip>:8000`) from any browser on the same network and sign in with `DASHBOARD_PASSWORD`.

---

## Phase 1: Core Single-Qubit Calibration (`phase1/`)

The Phase 1 calibration suite characterizes all 5 qubits in parallel (IQ readout classifiers, exact flux-0 frequencies via anti-aliased quadrature Ramsey, error-amplified $\pi$/$\pi/2$ pulse amplitudes, $T_1$, $T_2^*$, and anomaly diagnostics) using only Python standard library + NumPy.

### Per-Step Code & Result Layout

Each calibration step is isolated in its own module under `phase1/steps/` and saves dashboard-compatible JSON files into its own per-step folder under `results/phase1/run_YYYYMMDD_HHMMSS/`:

| Step | Module | Output File(s) under `results/phase1/run_YYYYMMDD_HHMMSS/` |
|---|---|---|
| 0 | `phase1/steps/step0_recon.py` | `step0_recon/device_info.json` |
| 1 | `phase1/steps/step1_ground.py` | `step1_ground/ground_baseline.json` |
| 2 (+2b) | `phase1/steps/step2_rabi_coarse.py` | `step2_rabi_coarse/rabi_coarse.json` (plus `freq_search_q<k>.json` & `rabi_reprobe.json` if a qubit is flat/detuned) |
| 3 | `phase1/steps/step3_excited.py` | `step3_excited/excited_baseline.json` |
| 4 | `phase1/steps/step4_ramsey.py` | `step4_ramsey/ramsey_x.json`, `step4_ramsey/ramsey_y.json` (idle `[0, 10, 40, 180, 900, 4500]` ns, ±50 MHz Nyquist) |
| 5 | `phase1/steps/step5_rabi_refined.py` | `step5_rabi_refined/rabi_refined.json` |
| 6 | `phase1/steps/step6_t1.py` | `step6_t1/t1_decay.json` |
| Summary | `phase1/run_phase1.py` | `phase1_summary.json` (at the run root) |

Shared pure-NumPy fitting routines live in `phase1/analysis.py`, shared atomic JSON storage & resume loaders in `phase1/storage.py`, and shared budget-guarded context in `phase1/context.py`.

### Running Phase 1

1. **Free Dry-Run (0 Q — always run first!):**
   Quotes every planned query and simulation time via free endpoints (`dev.info`, `dev.pricing`, `dev.status`, `dev.quote`, `dev.quote_time`) and verifies `delta Q == 0`:
   ```bash
   .venv/bin/python phase1/run_phase1.py --dry-run
   ```
   (`--dry` is also accepted as a shorthand alias.)

2. **Live Calibration Run (charged, ~19.57 Q nominal):**
   Prints the quote & safety table and prompts `[y/N]` before spending any Q (pass `--yes` to skip the prompt):
   ```bash
   .venv/bin/python phase1/run_phase1.py --max-q 35
   ```

3. **Running a Subset of Steps or Resuming After an Interruption:**
   Every experiment and sweep point is saved atomically immediately after completion. If a run is interrupted or you want to run additional steps without re-spending Q:
   ```bash
   .venv/bin/python phase1/run_phase1.py --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
   .venv/bin/python phase1/run_phase1.py --steps 4,5,6 --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
   ```

4. **Running Unit Tests (100% offline, 0 Q):**
   ```bash
   .venv/bin/python -m unittest discover -s tests -v
   ```

---

## Phase 2: Precision Coherence & Alien-Physics Surveillance (`phase2/`)

Phase 2 builds directly on the Phase 1 calibrated parameters (`results/phase1/run_01/phase1_summary.json` + exact Q3 $|0\rangle_0$ frequency from `q0_q3_zz_summary.json`, and automatically chains Q3's recalibrated $\pi$/$\pi/2$ amplitudes from Step 2 into Steps 3–7). Every script uses only Python standard library + NumPy, saves dashboard-compatible JSON sweeps atomically after every query, enforces pre-query `--max-q` guards, never retries after `ConnectionLost`, and supports `--dry-run` / `--dry` (0 Q) and `--resume`.

### Per-Step Code & Result Layout

Shared helpers live in `phase2/common.py`. Each experiment has its own dedicated script and output directory under `results/phase2/run_01/`:

| Step | Script | Nominal Cost (100 shots) | Output Directory (`results/phase2/run_01/...`) & Key Files |
|---|---|---|---|
| 1 | `phase2/step1_cz_topology.py` | 10 queries (~6.40 Q) | `step1_cz_topology/` (`cz_ctrl0.json`, `cz_ctrl1.json`, `cz_topology_summary.json`) |
| 2 | `phase2/step2_q3_recal.py` | 5 queries (~1.09 Q) | `step2_q3_recal/` (`q3_rabi_refined.json`, `q3_recal_summary.json`) |
| 3 | `phase2/step3_coherence_long.py` | 26 queries (~14.80 Q) | `step3_coherence_long/` (`t1_long_{q0124,q3}.json`, `t2_long_q0124_{x,y}.json`, `t2_long_q3_{x,y}.json`, `echo_{q0124,q3}.json`, `coherence_summary.json`) |
| 4 | `phase2/step4_crosstalk_scan.py` | 5 queries (~2.08 Q) | `step4_crosstalk/` (`crosstalk_scan.json`, `crosstalk_summary.json`) |
| 5 | `phase2/step5_zz_all_pairs.py` | 20 queries (~7.83 Q) | `step5_zz_all_pairs/` (`zz_spokes_{base,q0,q3}_{x,y}.json`, `zz_sym_q0_q3_{x,y}.json`, `zz_all_pairs_summary.json`) |
| 6 | `phase2/step6_flux_probe.py` | 28 queries (~9.84 Q) | `step6_flux_probe/` (`flux_curve_{q0124,q3}_{x,y}.json`, `flux_dephasing_{q0124,q3}.json`, `flux_crosstalk_{main,q3}.json`, `flux_probe_summary.json`) |
| 7 | `phase2/step7_leakage_drag.py` | 22 queries (~8.01 Q) | `step7_leakage_drag/` (`ef_spectroscopy_{q0124,q3}.json`, `drag_sweep_{q0124,q3}.json`, `leakage_drag_summary.json`) |

### Running Phase 2 (Always `--dry-run` First!)

```bash
# Step 2: Recalibrate isolated Q3 pi/pi2 amplitudes at true f_3(|0>_0) (~1.09 Q)
.venv/bin/python phase2/step2_q3_recal.py --dry-run
.venv/bin/python phase2/step2_q3_recal.py --max-q 3

# Step 3: Q0/Q3-isolated long-window T1 (up to 160 us), T2* & Hahn Echo (~14.80 Q)
# Supports `--substeps t1,t2,echo` to run any subset independently
.venv/bin/python phase2/step3_coherence_long.py --dry-run
.venv/bin/python phase2/step3_coherence_long.py --max-q 18

# Step 4: 5x5 drive/readout crosstalk & |2> leakage scan (~2.08 Q)
.venv/bin/python phase2/step4_crosstalk_scan.py --dry-run
.venv/bin/python phase2/step4_crosstalk_scan.py --max-q 4

# Step 5: Static ZZ on all 6 hub-spoke pairs + (Q3 -> Q0) symmetry check (~7.83 Q)
.venv/bin/python phase2/step5_zz_all_pairs.py --dry-run
.venv/bin/python phase2/step5_zz_all_pairs.py --max-q 12

# Step 6: SQUID flux curves, flux-dependent dephasing & 5x5 flux crosstalk (~9.84 Q)
# Supports `--substeps curve,dephasing,crosstalk`
.venv/bin/python phase2/step6_flux_probe.py --dry-run
.venv/bin/python phase2/step6_flux_probe.py --max-q 14

# Step 7: Q0/Q3-isolated 1->2 anharmonicity spectroscopy & 2D-metric 3*pi DRAG (~8.01 Q)
# Supports `--substeps ef,drag`
.venv/bin/python phase2/step7_leakage_drag.py --dry-run
.venv/bin/python phase2/step7_leakage_drag.py --max-q 12
```

Add `--resume` to any Step 2–7 command to skip already-saved sweep points without re-spending Q, or `--yes` (`-y`) to skip the interactive `[y/N]` prompt.

---

## Phase 3: `ghz5` Calibration, Offline Twin & Verification (`phase3_ghz/`)

Phase 3 turns the confirmed Artifact X-5 physics (Double-Hub topology with `+20.10 MHz` static $ZZ$ on `(Q0, Q3)` and `~17%` `Q0` readout decay) into an **Alien-Aware Selective-CNOT `ghz5`** circuit (`~960 ns`, zero `CZ(0,3)`, zero `Q0–Q3` $ZZ$ phase scrambling) using pure NumPy + standard library.

### Modules & Result Layout

| Module | Cost | Output Directory (`results/phase3_ghz/run_01/...`) & Key Files |
|---|---|---|
| `phase3_ghz/simulator.py` | **0 Q** (offline) | Exact 5-qubit Lindblad density-matrix twin ($\rho \in \mathbb{C}^{32\times 32}$), `ghz5` builders, selective-pulse optimizer & broadband parity simulator |
| `phase3_ghz/step1_cz_and_cnot_cal.py` | 8 queries (~3.7 Q: ~2.6 Q `cz` + ~1.1 Q `cnot`) | `step1_cz_cnot_cal/` (`cz_star_{x,y}.json`, `cnot_sel_q0_{0,1}.json`, `cz_cnot_cal_summary.json`) |
| `phase3_ghz/step2_ghz_verify_and_submit.py` | 0 Q (`--sim-only`), ~2.4 Q (`--verify-pop`), ~5.2 Q (`--verify-parity`), 5.0 Q (`--submit`) | `step2_ghz5/` (`ghz5_circuit.json`, `ghz5_sim_comparison.json`, `ghz5_populations.json`, `ghz5_parity.json`, `ghz5_verify_summary.json`, `task_ghz5_q<N>.json`) |

### Running Phase 3

```bash
# 1. Run 0-Q offline 5-qubit Lindblad digital twin comparison (Selective-CNOT vs Textbook 4-CZ)
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --sim-only

# 2. Step 1: In-context Q0-star CZ phase & Selective CNOT(0->3) calibration (~3.7 Q)
.venv/bin/python phase3_ghz/step1_cz_and_cnot_cal.py --dry-run
.venv/bin/python phase3_ghz/step1_cz_and_cnot_cal.py --max-q 6

# 3. Step 2: Live Z-population & broadband 15 ns (+ZZ-revival) parity verification (~7.6 Q)
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --verify-pop --verify-parity --dry-run
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --verify-pop --verify-parity --max-q 10

# 4. Step 2: Submit `ghz5` task (5.0 Q, OFF by default; always dry-run first!)
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --submit --dry-run
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --submit --max-q 6
```
