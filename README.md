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
