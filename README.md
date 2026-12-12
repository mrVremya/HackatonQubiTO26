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
