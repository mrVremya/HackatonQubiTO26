# Phase 1 Logic & Physics Verifier (phase1-verifier)

Conversation ID: `3b94e059-f6c2-4fc8-b273-3ab08b6cfb51`

<details><summary>SYSTEM_MESSAGE (2026-12-12T13:29:26Z)</summary>

```
The following is a <SYSTEM_MESSAGE> not actually sent by the user. It is provided by the system as important information to pay attention to.

<SYSTEM_MESSAGE>
[Message] timestamp=2026-12-12T13:29:26Z sender=4ea399b8-b631-42de-9a9b-9080eacd1a2b priority=MESSAGE_PRIORITY_HIGH content=Perform a thorough, independent logic, physics, and semantic audit of the newly implemented Phase 1 Core Calibration suite in `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26`.

Read ALL of the following files completely (do NOT skim):
Reference specs:
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/participant_handout.md` (§2, §3, §4, §6)
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/qhack_client.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/dashboard/parser.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/requirements.txt`

Implemented code & docs to audit:
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/__init__.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/storage.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/__init__.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step0_recon.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step1_ground.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step2_rabi_coarse.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step3_excited.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step4_ramsey.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step5_rabi_refined.py`
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step6_t1.py`
- `/Users/lorenzociocca/Desktop/Hackato
<truncated 504 bytes>
 2b frequency search + re-probe logic, Step 3 EM classifier separation, Step 5 error-amplified `1pi/3pi/5pi` fit (especially how `amplitudes` axis and effective pulse counts are mapped and whether `pulse` phase/amplitude/duration constraints are always satisfied!), and Step 6 `T1` exponential fit + error bars.
2. **Zero-Cost `--dry-run` & Cost Safety:**
   - Trace EVERY branch under `--dry-run` / `--dry`: prove it NEVER calls `dev.run`, `dev.calibration`, `dev.submit_task`, `dev.submit_discovery`, handles `quote_time() -> None`, checks `< 120 s` per query, checks `delta Q == 0`, and prints accurate Q/efficiency/time estimates.
   - Trace live mode: `--max-q` budget guard (does it check BEFORE spending?), confirmation prompt (`[y/N]` / `--yes`), `ConnectionLost` handling (no blind retries), incremental saving, and `--resume-dir` (especially partial sweep resume + running subsets via `--steps`!).
3. **API Bounds & Edge Cases:**
   - Check every generated `pulse` / `idle` / `measure` / `shots` against server limits (`amplitude in [-1, 1]`, `duration_ns in [0.5, 1000]`, `shots in [1, 2000]`, `ops <= 500`, total time `<= 200_000 ns`, all finite / no NaN/Inf).
   - Check qubit indexing (`res[q]` vs `res.i[idx]`) when `measure` is a list of qubits.
4. **Dashboard Parser Compatibility:**
   - Cross-check EVERY JSON file produced by `storage.py` and Steps 0–6 against `dashboard/parser.py` (`_parse_json_payload`) to ensure exact `detected_kind` (`device_info`, `experiment`, `sweep`) and clean UI plotting (no collisions, valid `x` values, valid `i`/`q` shapes).
5. **README & Dependencies:**
   - Verify README accurately reflects the actual directory layout, CLI flags, and result filenames.
   - Verify no undeclared third-party imports (only stdlib + `requirements.txt`).

Return a structured report with:
- `VERDICT: PASS` or `VERDICT: NEEDS_FIXES`
- Numbered findings categorized as `CRITICAL`, `HIGH`, `MEDIUM`, 
... [truncated 113 chars]
```

</details>

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/participant_handout.md\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/qhack_client.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/dashboard/parser.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/requirements.txt\""
}
```

<details><summary>GENERIC (2026-12-12T13:29:30Z)</summary>

```
Created At: 2026-12-12T14:29:30+01:00
Completed At: 2026-12-12T14:29:30+01:00
Showing lines 1-660 of 660
1: # The Alien Quantum Chip: participant handout
2: 
3: > A chip of alien origin has been recovered. It holds **5 qubits** that respond to microwave pulses, much like a
4: > superconducting processor. Nobody knows how its qubits are connected, and the labels we gave them say nothing about
5: > where they sit. It obeys laws no textbook describes. **Figure out how it works, then make it do what we ask.**
6: 
7: You operate the chip remotely, like a real lab: you send pulse sequences, it sends back raw readout data. Your score
8: depends on what you make the chip do (**tasks**), on how few queries you needed (**efficiency**) and, revealed only at
9: the end, on what you understood about it (**discovery report**).
10: 
11: **At a glance**
12: - One chip, the same for every team: 5 qubits, labels 0–4. Which qubits interact is not published.
13: - You send an **experiment** (operations + which qubits to read + number of shots) and get back **raw IQ points**, one
14:   per measured qubit per shot. There are no bits: you build your own classifier.
15: - Every charged query adds to your **query cost Q**, and Q shrinks your whole score: `efficiency = 1 / (1 + Q/Q0)`.
16:   Prices are public and quotes are free. Think before you probe.
17: - **Tasks:** you submit operation sequences and get a score F' between 0 and 1. Unlimited attempts, each one costs.
18: - **Discovery report:** what you found out about the chip, with error bars. Free, graded at the end, adds a bonus.
19: - The server is the only source of information: there is no offline simulator.
20: - The chip is open from **Saturday 12:00 to Sunday 12:00** (§8). Information, prices, quotes and your past results
21:   stay free at any time.
22: 
23: Sections: 1 Quickstart · 2 The chip · 3 Physics background · 4 Scoring · 5 Discovery report · 6 Python client ·
24: 7 HTTP API · 8 Rules · 9 Help · 10 Optional: a real chip, Lagrange

<truncated 34892 bytes>
Lagrange's qubits are not the alien chip's: Qiskit maps your circuit
610: onto its own qubits and gates. The fidelity to a GHZ state, with any phase φ as in the task, is
611: 
612: ```
613: F = (P(00000) + P(11111)) / 2 + C / 2
614: ```
615: 
616: with the populations from a plain readout, and the coherence C from parity oscillations: rotate every qubit by
617: Rz(−φ) then H before the readout, and the parity (+1 for an even number of 1s, −1 for odd) oscillates as C·cos(5φ + θ).
618: 
619: ```py
620: N = 5
621: 
622: 
623: def my_ghz():
624:     qc = QuantumCircuit(N)
625:     qc.h(0)
626:     for k in range(1, N):
627:         qc.cx(0, k)  # replace with your own circuit
628:     return qc
629: 
630: 
631: def readout(phi=None):
632:     qc = my_ghz()
633:     if phi is not None:  # for the parity: measure each qubit along cos(phi) X + sin(phi) Y
634:         for k in range(N):
635:             qc.rz(-phi, k)
636:             qc.h(k)
637:     qc.measure_all()
638:     return qc
639: 
640: 
641: phis = 2 * np.pi * np.arange(8) / (8 * N)  # 5 phi covers one period in 8 steps
642: shots = 2000
643: job = backend.run(
644:     transpile([readout()] + [readout(phi) for phi in phis], backend=backend), shots=shots
645: )
646: print(job.job_id())
647: counts = job.result().get_counts()
648: 
649: populations = (counts[0].get("0" * N, 0) + counts[0].get("1" * N, 0)) / shots
650: parity = np.array([sum(n * (-1) ** b.count("1") for b, n in c.items()) / shots for c in counts[1:]])
651: coherence = 2 * abs(
652:     np.mean(parity * np.exp(1j * N * phis))
653: )  # the amplitude C of C cos(5 phi + theta)
654: print(
655:     f"populations {populations:.3f}  coherence {coherence:.3f}  fidelity {(populations + coherence) / 2:.3f}"
656: )
657: ```
658: 
659: The difference from the alien chip: Lagrange takes gate-level circuits (Qiskit compiles them to its native gates) a
... [truncated 100 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:30Z)</summary>

```
Created At: 2026-12-12T14:29:30+01:00
Completed At: 2026-12-12T14:29:30+01:00
Showing lines 1-401 of 401
1: """qhack_client: a small Python client for The Alien Quantum Chip.
2: 
3: One file, Python >= 3.9, needs only NumPy. Put it next to your code and:
4: 
5:     from qhack_client import Device, pulse, cz, idle, set_flux
6: 
7:     dev = Device()                  # reads QHACK_URL and QHACK_API_KEY from the environment
8:     info = dev.info()               # what you may know about the chip (free)
9:     f0 = info["approx_frequencies_ghz"][0]
10:     ops = [pulse(0, amplitude=0.3, frequency_ghz=f0, duration_ns=40)]
11:     dev.quote(ops, measure=[0], shots=500)         # price an experiment (free)
12:     res = dev.run(ops, measure=[0], shots=500)     # run it: adds its cost to your Q
13:     res[0]                          # complex IQ points of qubit 0, one per shot: I + 1j*Q
14: 
15: Charged: run, calibration, submit_task. Free: info, pricing, quote, quote_time, status, history,
16: last_queries, result (re-download), leaderboard, submit_discovery.
17: 
18: Two safety rules are built in:
19: - A charged call is never retried when its answer is lost: it may already have been charged. You
20:   get a ConnectionLost error; look at dev.last_queries() and, for an experiment, download its
21:   result again for free with dev.result(query_number).
22: - "429 too many requests" is never charged, so the client waits a little and retries by itself.
23: """
24: 
25: from __future__ import annotations
26: 
27: import http.client
28: import json
29: import os
30: import sys
31: import time
32: import urllib.error
33: import urllib.parse
34: import urllib.request
35: from dataclasses import dataclass
36: 
37: import numpy as np
38: 
39: __version__ = "0.1.0"
40: __all__ = ["ConnectionLost", "Device", "QHackError", "Result", "cz", "idle", "pulse", "set_flux"]
41: 
42: _PAGE = 100  # history page size (the server's maximum)
43: _GATEWAY_ERRORS = (502, 503, 504)  # a proxy in front 
<truncated 14998 bytes>
e], "shots": int(shots)}
353: 
354: 
355: def _estimate(v) -> dict:
356:     if isinstance(v, dict):
357:         return v
358:     value, uncertainty = v
359:     return {"value": float(value), "uncertainty": float(uncertainty)}
360: 
361: 
362: def _jsonable(o):
363:     """Let NumPy numbers and arrays go into requests (json can't encode e.g. np.int64)."""
364:     if isinstance(o, np.generic):
365:         return o.item()
366:     if isinstance(o, np.ndarray):
367:         return o.tolist()
368:     raise TypeError(f"{type(o).__name__} is not JSON serializable")
369: 
370: 
371: def _detail(err: urllib.error.HTTPError) -> str:
372:     try:
373:         raw = err.read()
374:     except (OSError, http.client.HTTPException):  # the connection broke while the body came
375:         return str(err.reason)
376:     finally:
377:         err.close()
378:     try:
379:         body = json.loads(raw or b"null")
380:     except ValueError:
381:         return str(err.reason)
382:     detail = body.get("detail", body) if isinstance(body, dict) else body
383:     if isinstance(detail, list):  # request validation errors: where + what
384:         return "; ".join(
385:             ".".join(str(x) for x in e.get("loc", [])[1:]) + ": " + str(e.get("msg"))
386:             for e in detail
387:             if isinstance(e, dict)
388:         )
389:     return str(detail)
390: 
391: 
392: def _lost(what: str, charged: bool) -> str:
393:     msg = f"no answer from the server ({what})"
394:     if charged:
395:         return (
396:             msg + ". The request MAY have been charged: don't just retry. Check dev.last_queries():"
397:             " 'pending' = still running, look again later; 'ok' = done, and an experiment's result"
398:             " can be downloaded again for free with dev.result(query_number); 'error' = it failed"
399:             " and was
... [truncated 121 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:30Z)</summary>

```
Created At: 2026-12-12T14:29:30+01:00
Completed At: 2026-12-12T14:29:30+01:00
Showing lines 1-403 of 403
1: """Smart parser for Artifact X-5 Alien Quantum Chip result files (JSON, CSV, NPZ, TXT)."""
2: 
3: from __future__ import annotations
4: 
5: import csv
6: import io
7: import json
8: import math
9: from typing import Any
10: 
11: import numpy as np
12: 
13: MAX_SCATTER_PTS = 400
14: 
15: 
16: def _clean_float(val: Any) -> float | None:
17:     try:
18:         f = float(val)
19:         return f if math.isfinite(f) else None
20:     except Exception:
21:         return None
22: 
23: 
24: def _compute_iq_stats(i_arr: np.ndarray, q_arr: np.ndarray) -> dict[str, Any]:
25:     """Compute compact physical statistics for a 1D array of IQ shots."""
26:     i_vals = np.asarray(i_arr, dtype=float).ravel()
27:     q_vals = np.asarray(q_arr, dtype=float).ravel()
28:     n = int(min(len(i_vals), len(q_vals)))
29:     if n == 0:
30:         return {"shots": 0}
31:     i_vals = i_vals[:n]
32:     q_vals = q_vals[:n]
33: 
34:     mean_i = float(np.mean(i_vals))
35:     mean_q = float(np.mean(q_vals))
36:     std_i = float(np.std(i_vals))
37:     std_q = float(np.std(q_vals))
38:     mag = np.hypot(i_vals, q_vals)
39:     mean_mag = float(np.mean(mag))
40:     phase_rad = float(np.arctan2(mean_q, mean_i))
41: 
42:     # 2D covariance eigenvalue ratio (detects elongation / bimodal |0>-|1> separation)
43:     elongation = 1.0
44:     if n >= 5:
45:         pts = np.vstack([i_vals - mean_i, q_vals - mean_q])
46:         cov = np.cov(pts)
47:         eigvals = np.linalg.eigvalsh(cov)
48:         if eigvals[0] > 1e-12:
49:             elongation = float(math.sqrt(max(eigvals[1], 0.0) / eigvals[0]))
50: 
51:     # Downsample scatter points for fast UI rendering
52:     step = max(1, n // MAX_SCATTER_PTS)
53:     scatter_i = [round(float(x), 5) for x in i_vals[::step][:MAX_SCATTER_PTS]]
54:     scatter_q = [round(float(x), 5) for x in q_vals[::step][:MAX_SCATTER_PTS]]
55: 
56:     return {
57:         "shots": n,
58:         "mean
<truncated 13444 bytes>
    try:
355:         data = json.loads(text)
356:         parsed = _parse_json_payload(data)
357:         parsed["file_type"] = "json"
358:         return parsed
359:     except Exception:
360:         pass
361: 
362:     return {
363:         "file_type": "text",
364:         "detected_kind": "text_log",
365:         "qubits": [],
366:         "query_numbers": [],
367:         "cost": None,
368:         "shots": None,
369:         "summary": {
370:             "kind": "text_log",
371:             "char_count": len(text),
372:             "preview": text[:6000],
373:         },
374:         "auto_knowledge": {},
375:     }
376: 
377: 
378: def build_compact_digest_for_ai(parsed: dict[str, Any], filename: str) -> str:
379:     """Create a token-efficient summary of parsed data (stripping huge raw scatter arrays)."""
380:     summary = json.loads(json.dumps(parsed.get("summary", {})))
381:     # Strip scatter_i / scatter_q from per_qubit so Gemini gets clean stats without 800-float bloat
382:     if isinstance(summary, dict) and isinstance(summary.get("per_qubit"), dict):
383:         for q, st in summary["per_qubit"].items():
384:             if isinstance(st, dict):
385:                 st.pop("scatter_i", None)
386:                 st.pop("scatter_q", None)
387:     if isinstance(summary, dict) and isinstance(summary.get("sweep_points"), list):
388:         pts = summary["sweep_points"]
389:         if len(pts) > 60:
390:             step = max(1, len(pts) // 60)
391:             summary["sweep_points"] = pts[::step]
392:             summary["note"] = f"Downsampled from {len(pts)} points for prompt efficiency"
393: 
394:     payload = {
395:         "filename": filename,
396:         "detected_kind": parsed.get("detected_kind"),
397:         "qubits": parsed.get("qubits"),
398:         "query_numbers": parsed.get("query_numbers"),
399:         "cost_q": parsed.get("cost"),
400:         "shots
... [truncated 121 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:30Z)</summary>

```
Created At: 2026-12-12T14:29:30+01:00
Completed At: 2026-12-12T14:29:30+01:00
Showing lines 1-6 of 6
1: numpy
2: python-dotenv
3: fastapi
4: uvicorn
5: python-multipart
6: certifi
```

</details>

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/__init__.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/storage.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/__init__.py\""
}
```

<details><summary>GENERIC (2026-12-12T13:29:33Z)</summary>

```
Created At: 2026-12-12T14:29:33+01:00
Completed At: 2026-12-12T14:29:35+01:00
Showing lines 1-48 of 48
1: """Phase 1 Core Single-Qubit Calibration suite for Artifact X-5."""
2: 
3: from .analysis import (
4:     classify_iq,
5:     fit_freq_peak,
6:     fit_iq_classifier,
7:     fit_quadrature_ramsey,
8:     fit_rabi_cosine,
9:     fit_refined_rabi,
10:     fit_t1_decay,
11:     project_iq,
12: )
13: from .context import BudgetExceededError, Phase1Context
14: from .steps import STEP_MODULES
15: from .storage import (
16:     RECOGNIZED_SWEEP_AXES,
17:     load_device_info,
18:     load_experiment,
19:     load_sweep,
20:     make_sweep_point,
21:     save_device_info,
22:     save_json_atomic,
23:     save_single_experiment,
24:     save_sweep,
25: )
26: 
27: __all__ = [
28:     "BudgetExceededError",
29:     "Phase1Context",
30:     "RECOGNIZED_SWEEP_AXES",
31:     "STEP_MODULES",
32:     "classify_iq",
33:     "fit_freq_peak",
34:     "fit_iq_classifier",
35:     "fit_quadrature_ramsey",
36:     "fit_rabi_cosine",
37:     "fit_refined_rabi",
38:     "fit_t1_decay",
39:     "load_device_info",
40:     "load_experiment",
41:     "load_sweep",
42:     "make_sweep_point",
43:     "project_iq",
44:     "save_device_info",
45:     "save_json_atomic",
46:     "save_single_experiment",
47:     "save_sweep",
48: ]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:33Z)</summary>

```
Created At: 2026-12-12T14:29:33+01:00
Completed At: 2026-12-12T14:29:35+01:00
Showing lines 1-286 of 286
1: """Dashboard-compatible atomic JSON storage and resume loaders for Phase 1 calibration.
2: 
3: All output schemas match `dashboard/parser.py`:
4: - `save_device_info`       -> Case 4 (`detected_kind == "device_info"`)
5: - `save_single_experiment` -> Case 1 (`detected_kind == "experiment"`)
6: - `save_sweep`             -> Case 7 (`detected_kind == "sweep"`)
7: """
8: 
9: from __future__ import annotations
10: 
11: import json
12: import math
13: import os
14: import tempfile
15: from pathlib import Path
16: from typing import Any, Sequence
17: 
18: import numpy as np
19: 
20: from qhack_client import Result
21: 
22: RECOGNIZED_SWEEP_AXES = (
23:     "amplitudes",
24:     "frequencies_ghz",
25:     "frequencies",
26:     "durations_ns",
27:     "durations",
28:     "fluxes",
29:     "phases_rad",
30:     "x",
31: )
32: 
33: # Top-level keys that trigger other parser branches in dashboard/parser.py
34: _FORBIDDEN_SWEEP_TOP_KEYS = frozenset(
35:     {"result", "qubits", "i", "q", "report", "approx_frequencies_ghz", "task_id", "score", "estimates", "claims"}
36: )
37: 
38: 
39: def _jsonable(obj: Any) -> Any:
40:     """Convert NumPy scalars/arrays and Path objects into JSON-serializable Python types."""
41:     if isinstance(obj, np.generic):
42:         val = obj.item()
43:         if isinstance(val, float) and not math.isfinite(val):
44:             raise ValueError(f"Non-finite float cannot be serialized to JSON: {val!r}")
45:         return val
46:     if isinstance(obj, np.ndarray):
47:         return obj.tolist()
48:     if isinstance(obj, complex):
49:         return {"real": float(obj.real), "imag": float(obj.imag)}
50:     if isinstance(obj, Path):
51:         return str(obj)
52:     raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")
53: 
54: 
55: def sanitize_for_json(obj: Any) -> Any:
56:     """Recursively convert NumPy/complex/Path values and replace non-finite float
<truncated 7299 bytes>
 file and reconstruct Result objects for each completed point."""
236:     with Path(path).open("r", encoding="utf-8") as fh:
237:         data = json.load(fh)
238:     if not isinstance(data, dict) or not isinstance(data.get("results"), list):
239:         raise ValueError(f"{path} is not a valid sweep JSON file")
240: 
241:     axis_name = "x"
242:     axis_values: list[float] = []
243:     for candidate in RECOGNIZED_SWEEP_AXES:
244:         if isinstance(data.get(candidate), list):
245:             axis_name = candidate
246:             axis_values = [float(v) for v in data[candidate]]
247:             break
248: 
249:     raw_points: list[dict[str, Any]] = data["results"]
250:     parsed_points: list[dict[str, Any]] = []
251:     for idx, item in enumerate(raw_points):
252:         iq_block = item.get("result")
253:         if not isinstance(iq_block, dict):
254:             raise ValueError(f"{path}: point {idx} missing 'result' IQ block")
255:         res = Result.from_json(
256:             iq_block,
257:             query_number=item.get("query_number"),
258:             cost=item.get("cost"),
259:             query_cost_total=item.get("query_cost_total"),
260:         )
261:         x_val = (
262:             axis_values[idx]
263:             if idx < len(axis_values)
264:             else float(item.get("x", idx))
265:         )
266:         parsed_points.append(
267:             {
268:                 "x": float(x_val),
269:                 "result": res,
270:                 "operations": item.get("operations", []),
271:                 "point_meta": item.get("point_meta", {}),
272:                 "raw": item,
273:             }
274:         )
275: 
276:     if not axis_values:
277:         axis_values = [pt["x"] for pt in parsed_points]
278: 
279:     return {
280:         "axis_name": axis_name,
281:         "axis_values": axis_values,
282:         "points": parsed_points,
283:  
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:34Z)</summary>

```
Created At: 2026-12-12T14:29:34+01:00
Completed At: 2026-12-12T14:29:35+01:00
Showing lines 1-800 of 1137
1: """Pure-NumPy physics analysis and fitting routines for Phase 1 Single-Qubit Calibration.
2: 
3: Uses ONLY Python standard library + NumPy (no scipy or matplotlib).
4: 
5: Physics conventions follow `participant_handout.md` §3:
6: - Time in ns (or us where explicitly suffixed `_us`), frequency in GHz, angles in rad.
7: - §3.2 Ramsey sign convention:
8:   In the drive frame at f_d, free evolution is 2*pi*(f_q - f_d)*|1><1|, so the Bloch vector
9:   rotates clockwise about +Z when df = f_q - f_d > 0.
10:   With first pulse R_X(pi/2) (phase_rad=0) and second pulse at phase_rad = phi2:
11:     P_1(t_idle; phi2=0)    = (1 + A * exp(-t/T2) * cos(2*pi*df*t + theta0)) / 2  -> s_X = +A*exp(-t/T2)*cos(theta)
12:     P_1(t_idle; phi2=pi/2) = (1 - A * exp(-t/T2) * sin(2*pi*df*t + theta0)) / 2  -> s_Y = -A*exp(-t/T2)*sin(theta)
13:   Therefore:
14:     Z(t) = s_X(t) - 1j * s_Y(t) = A * exp(-t/T2) * exp(+1j * (2*pi*df*t + theta0))
15:   so freq_ghz = f_drive_ghz + df.
16: """
17: 
18: from __future__ import annotations
19: 
20: import math
21: from typing import Any, Callable, Sequence
22: 
23: import numpy as np
24: 
25: 
26: # ---------------------------------------------------------------------------
27: # Pure-NumPy nonlinear least squares (projected Levenberg-Marquardt)
28: # ---------------------------------------------------------------------------
29: 
30: 
31: def _wrap_pi(angle: float | np.ndarray) -> float | np.ndarray:
32:     """Wrap angle(s) into (-pi, pi]."""
33:     wrapped = (np.asarray(angle) + math.pi) % (2.0 * math.pi) - math.pi
34:     if np.ndim(wrapped) == 0:
35:         val = float(wrapped)
36:         return math.pi if val == -math.pi else val
37:     return np.where(wrapped == -math.pi, math.pi, wrapped)
38: 
39: 
40: def _lm_fit(
41:     residual_and_jac: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]],
42:     p0: np.ndarray,
43:     lower: np.ndarray,
44:     upper: np.ndarray,
45:  
<truncated 29914 bytes>
53:     as_mf = float(as_grid[best_mf_idx])
754:     b0_mf = float(
755:         np.clip(
756:             y_mean - ac_mf * float(vc_mean[best_mf_idx]) - as_mf * float(vs_mean[best_mf_idx]),
757:             -0.95,
758:             0.95,
759:         )
760:     )
761:     a_mf = float(np.clip(math.hypot(ac_mf, as_mf), 0.02, 1.5))
762:     th0_mf = float(math.atan2(as_mf, ac_mf))
763: 
764:     # Multi-scale sequential phase unwrapping on DC-removed signal (diagnostic + secondary seed)
765:     Z_dc_removed = (s_x - b0_mf) - 1j * (s_y - b0_mf)
766:     df_unwrap, th0_unwrap, unwrapped_phases, valid_indices = _unwrap_multiscale_phase(
767:         t_ns, Z_dc_removed, se_avg
768:     )
769: 
770:     # Compare matched-filter candidate vs unwrapped-phase candidate
771:     # Include shared DC offset b0 (exact symmetry for detuned or imperfect pi/2 pulses):
772:     #   s_X(t) = b0 + A * exp(-t/T2) * cos(2*pi*df*t + th0)
773:     #   s_Y(t) = b0 - A * exp(-t/T2) * sin(2*pi*df*t + th0)
774:     def _joint_res_and_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
775:         df_v, th0_v, a_v, t2_v, b0_v = (
776:             float(p[0]),
777:             float(p[1]),
778:             float(p[2]),
779:             float(p[3]),
780:             float(p[4]),
781:         )
782:         env = np.exp(-t_ns / t2_v)
783:         ang = 2.0 * math.pi * df_v * t_ns + th0_v
784:         cos_a = np.cos(ang)
785:         sin_a = np.sin(ang)
786: 
787:         pred_x = b0_v + a_v * env * cos_a
788:         pred_y = b0_v - a_v * env * sin_a
789: 
790:         rx = (pred_x - s_x) / se_x
791:         ry = (pred_y - s_y) / se_y
792:         r = np.concatenate([rx, ry])
793: 
794:         # Analytical derivatives of pred_x and pred_y w.r.t. [df, th0, A, T2, b0]
795:         two_pi_t = 2.0 * math.pi * t_ns
796:         dpx_ddf = -a_v * env * sin_a * two_pi_t
797:         dpx_dth0 = -a_v * env * sin_a
798:         dpx_da
... [truncated 119 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:34Z)</summary>

```
Created At: 2026-12-12T14:29:34+01:00
Completed At: 2026-12-12T14:29:35+01:00
Showing lines 1-296 of 296
1: """Shared calibration state, budget guard, and pulse builders for Phase 1 step modules."""
2: 
3: from __future__ import annotations
4: 
5: import datetime as _dt
6: import sys
7: from pathlib import Path
8: from typing import Any, Sequence
9: 
10: from qhack_client import ConnectionLost, Result, pulse
11: 
12: from phase1.storage import load_sweep, sanitize_for_json, save_json_atomic
13: 
14: DEFAULT_PULSE_NS = 40.0
15: BASELINE_SHOTS = 300
16: SWEEP_SHOTS = 100
17: MAX_SIM_SECONDS_LIMIT = 120.0
18: ALL_STEPS = (0, 1, 2, 3, 4, 5, 6)
19: 
20: 
21: class BudgetExceededError(RuntimeError):
22:     """Raised before sending a charged query that would exceed --max-q."""
23: 
24: 
25: def clamp_amp(amp: float, lo: float = 0.01, hi: float = 1.0) -> float:
26:     """Clamp hardware drive amplitude safely inside (0, 1]."""
27:     return float(max(lo, min(hi, float(amp))))
28: 
29: 
30: def extract_q0(pricing: dict[str, Any]) -> float:
31:     """Extract Q0 efficiency constant from dev.pricing()."""
32:     for key in ("Q0", "q0", "efficiency_q0"):
33:         val = pricing.get(key)
34:         if isinstance(val, (int, float)) and val > 0:
35:             return float(val)
36:     return 600.0
37: 
38: 
39: def efficiency_from_q(q_total: float, q0: float) -> float:
40:     """Compute efficiency = 1 / (1 + Q / Q0)."""
41:     return 1.0 / (1.0 + max(0.0, float(q_total)) / max(float(q0), 1e-9))
42: 
43: 
44: def build_parallel_pulses(
45:     qubits: Sequence[int],
46:     amps: dict[int, float],
47:     freqs_ghz: dict[int, float],
48:     duration_ns: float = DEFAULT_PULSE_NS,
49:     phase_rad: float = 0.0,
50: ) -> list[dict[str, Any]]:
51:     """Build sequential single-qubit Gaussian pulses across all target qubits."""
52:     return [
53:         pulse(
54:             int(q),
55:             amplitude=clamp_amp(amps[int(q)]),
56:             frequency_ghz=float(freqs_ghz[int(q)]),
57:             duration_ns=f
<truncated 9198 bytes>
ey:
255:                 discovery_draft[f"q{q}.freq_ghz"] = {
256:                     "value": float(ramsey["freq_ghz"]),
257:                     "uncertainty": max(float(ramsey["freq_err_ghz"]), 1e-6),
258:                 }
259:                 discovery_draft[f"q{q}.t2_us"] = {
260:                     "value": float(ramsey["t2_us"]),
261:                     "uncertainty": max(float(ramsey["t2_err_us"]), 0.05),
262:                 }
263:             if t1:
264:                 discovery_draft[f"q{q}.t1_us"] = {
265:                     "value": float(t1["t1_us"]),
266:                     "uncertainty": max(float(t1["t1_err_us"]), 0.1),
267:                 }
268: 
269:         eff = (
270:             efficiency_from_q(self.last_query_cost_total, self.q0)
271:             if self.last_query_cost_total is not None
272:             else None
273:         )
274:         return sanitize_for_json(
275:             {
276:                 "phase": "phase1",
277:                 "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
278:                 "output_dir": str(self.output_dir),
279:                 "completed_steps": list(self.completed_steps),
280:                 "aborted_reason": aborted_reason,
281:                 "query_numbers": sorted(self.query_numbers),
282:                 "cost_summary": {
283:                     "spent_this_run_q": round(self.spent_this_run_q, 6),
284:                     "query_cost_total": self.last_query_cost_total,
285:                     "q0": self.q0,
286:                     "efficiency": eff,
287:                     "max_q_guard": self.max_q,
288:                 },
289:                 "qubits": qubits_summary,
290:                 "discovery_estimates_draft": discovery_draft,
291:             }
292:         )
293: 
294:     def save_summary(self, *, aborted_reason: str | None = None) -> Path:
295:         summary = self.build_summa
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:34Z)</summary>

```
Created At: 2026-12-12T14:29:34+01:00
Completed At: 2026-12-12T14:29:35+01:00
Showing lines 1-543 of 543
1: #!/usr/bin/env python3
2: """Phase 1 Core Single-Qubit Calibration CLI for Artifact X-5 (The Alien Quantum Chip).
3: 
4: Orchestrates the per-step modules in `phase1/steps/` and writes per-step outputs under
5: `results/phase1/run_YYYYMMDD_HHMMSS/` (or `--output-dir`):
6:   Step 0: `phase1/steps/step0_recon.py`        -> `step0_recon/device_info.json`
7:   Step 1: `phase1/steps/step1_ground.py`       -> `step1_ground/ground_baseline.json`
8:   Step 2: `phase1/steps/step2_rabi_coarse.py`  -> `step2_rabi_coarse/rabi_coarse.json`
9:                                                   (+ `freq_search_q<k>.json`, `rabi_reprobe.json` if 2b triggers)
10:   Step 3: `phase1/steps/step3_excited.py`      -> `step3_excited/excited_baseline.json`
11:   Step 4: `phase1/steps/step4_ramsey.py`       -> `step4_ramsey/ramsey_x.json`, `ramsey_y.json`
12:   Step 5: `phase1/steps/step5_rabi_refined.py` -> `step5_rabi_refined/rabi_refined.json`
13:   Step 6: `phase1/steps/step6_t1.py`           -> `step6_t1/t1_decay.json`
14:   Summary                                      -> `phase1_summary.json`
15: 
16: Run `--dry-run` (or `--dry`) first (100% free, 0 Q) to inspect exact server quotes and sim times.
17: """
18: 
19: from __future__ import annotations
20: 
21: import argparse
22: import datetime as _dt
23: import os
24: import sys
25: from pathlib import Path
26: from typing import Any, Sequence
27: 
28: # Allow running directly as `python phase1/run_phase1.py` or `python -m phase1.run_phase1`
29: REPO_ROOT = Path(__file__).resolve().parent.parent
30: if str(REPO_ROOT) not in sys.path:
31:     sys.path.insert(0, str(REPO_ROOT))
32: 
33: # Optionally load .env from repo root (never log or expose secrets)
34: try:
35:     from dotenv import load_dotenv
36: 
37:     load_dotenv(REPO_ROOT / ".env")
38: except ImportError:
39:     pass
40: 
41: # Ensure macOS Python trusts HTTPS certificates when run standalone
42: if not os.environ.g
<truncated 17598 bytes>
          return 1
482:         dev = Device()
483: 
484:     if args.dry_run:
485:         run_dry_run(
486:             dev,
487:             args.steps,
488:             output_dir,
489:             args.max_q,
490:             pulse_ns=args.pulse_duration_ns,
491:             resume_dir=resume_dir,
492:         )
493:         return 0
494: 
495:     # Live mode: print free dry-run quote table first and confirm before spending any Q
496:     dry_info = run_dry_run(
497:         dev,
498:         args.steps,
499:         output_dir,
500:         args.max_q,
501:         pulse_ns=args.pulse_duration_ns,
502:         resume_dir=resume_dir,
503:     )
504:     nominal_cost = float(dry_info["plan"]["total_cost_q"])
505:     if nominal_cost > args.max_q + 1e-9:
506:         print(
507:             f"Aborting: nominal cost {nominal_cost:.4f} Q exceeds --max-q {args.max_q:.4f} Q.",
508:             file=sys.stderr,
509:         )
510:         return 2
511: 
512:     if not args.yes:
513:         try:
514:             answer = input("Proceed with LIVE execution (charged)? [y/N]: ").strip().lower()
515:         except EOFError:
516:             answer = ""
517:         if answer not in ("y", "yes"):
518:             print("Aborted by user. 0 Q spent.")
519:             return 0
520: 
521:     runner = Phase1Runner(
522:         dev,
523:         output_dir,
524:         resume_dir=resume_dir,
525:         max_q=args.max_q,
526:         pulse_ns=args.pulse_duration_ns,
527:     )
528:     runner.execute(args.steps)
529:     return 0
530: 
531: 
532: if __name__ == "__main__":
533:     try:
534:         sys.exit(main())
535:     except BudgetExceededError as exc:
536:         print(f"Budget guard triggered: {exc}", file=sys.stderr)
537:         sys.exit(2)
538:     except ConnectionLost as exc:
539:         print(f"ConnectionLost: {exc}", file=sys.stderr)
540:         sys.exit(3)
541:     except QHackEr
... [truncated 121 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:34Z)</summary>

```
Created At: 2026-12-12T14:29:34+01:00
Completed At: 2026-12-12T14:29:35+01:00
Showing lines 1-32 of 32
1: """Per-step calibration modules for Phase 1 Core Single-Qubit Calibration."""
2: 
3: from . import (
4:     step0_recon,
5:     step1_ground,
6:     step2_rabi_coarse,
7:     step3_excited,
8:     step4_ramsey,
9:     step5_rabi_refined,
10:     step6_t1,
11: )
12: 
13: STEP_MODULES = {
14:     0: step0_recon,
15:     1: step1_ground,
16:     2: step2_rabi_coarse,
17:     3: step3_excited,
18:     4: step4_ramsey,
19:     5: step5_rabi_refined,
20:     6: step6_t1,
21: }
22: 
23: __all__ = [
24:     "STEP_MODULES",
25:     "step0_recon",
26:     "step1_ground",
27:     "step2_rabi_coarse",
28:     "step3_excited",
29:     "step4_ramsey",
30:     "step5_rabi_refined",
31:     "step6_t1",
32: ]
```

</details>

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py\"",
  "StartLine": "801"
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step0_recon.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step1_ground.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step2_rabi_coarse.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step3_excited.py\""
}
```

<details><summary>GENERIC (2026-12-12T13:29:38Z)</summary>

```
Created At: 2026-12-12T14:29:38+01:00
Completed At: 2026-12-12T14:29:39+01:00
Showing lines 801-1137 of 1137
801: 
802:         dpy_ddf = -a_v * env * cos_a * two_pi_t
803:         dpy_dth0 = -a_v * env * cos_a
804:         dpy_da = -env * sin_a
805:         dpy_dt2 = -a_v * env * (t_ns / (t2_v * t2_v)) * sin_a
806: 
807:         Jx = np.column_stack([dpx_ddf, dpx_dth0, dpx_da, dpx_dt2, ones]) / se_x[:, None]
808:         Jy = np.column_stack([dpy_ddf, dpy_dth0, dpy_da, dpy_dt2, ones]) / se_y[:, None]
809:         J = np.vstack([Jx, Jy])
810:         return r, J
811: 
812:     lower = np.array([-f_nyq_ghz, -4.0 * math.pi, 0.02, 20.0, -0.95], dtype=float)
813:     upper = np.array([f_nyq_ghz, 4.0 * math.pi, 1.5, 500000.0, 0.95], dtype=float)
814: 
815:     candidates = [
816:         np.array([df_mf, th0_mf, a_mf, t2_init, b0_mf], dtype=float),
817:     ]
818:     if -f_nyq_ghz <= df_unwrap <= f_nyq_ghz:
819:         candidates.append(np.array([df_unwrap, th0_unwrap, a_mf, t2_init, b0_mf], dtype=float))
820: 
821:     best_opt: tuple[np.ndarray, np.ndarray, np.ndarray, float] | None = None
822:     for p0 in candidates:
823:         p_opt, r_opt, J_opt, _ = _lm_fit(_joint_res_and_jac, p0, lower, upper)
824:         c_val = float(np.dot(r_opt, r_opt))
825:         if best_opt is None or c_val < best_opt[3]:
826:             best_opt = (p_opt, r_opt, J_opt, c_val)
827: 
828:     assert best_opt is not None
829:     p_opt, r_opt, J_opt, _ = best_opt
830:     errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=True)
831: 
832:     df_opt = float(p_opt[0])
833:     th0_opt = float(_wrap_pi(float(p_opt[1])))
834:     a_opt = float(p_opt[2])
835:     t2_ns_opt = float(p_opt[3])
836:     b0_opt = float(p_opt[4])
837: 
838:     df_err_ghz = float(errs[0])
839:     t2_err_ns = float(errs[3])
840: 
841:     # Compute unweighted RMSE on (s_X, s_Y) and compare exponential vs Gaussian envelope
842:     env_opt = np.exp(-t_ns / t2_ns_opt)
843:     ang_opt = 2.0 * math.pi * df_opt * t_ns + th0_opt
844:     pred_x = b0_opt + a
<truncated 10760 bytes>
e]
1091:         )
1092:         return r, J
1093: 
1094:     lower = np.array([0.0, -0.1, 0.1], dtype=float)
1095:     upper = np.array([1.2, 0.5, 1000.0], dtype=float)
1096:     p_opt, r_opt, J_opt, _ = _lm_fit(_res_and_jac, best_p0, lower, upper)
1097:     errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=is_weighted)
1098: 
1099:     A_opt, B_opt, t1_opt = float(p_opt[0]), float(p_opt[1]), float(p_opt[2])
1100:     t1_err = float(errs[2])
1101: 
1102:     pred = A_opt * np.exp(-t_us / t1_opt) + B_opt
1103:     rmse = float(math.sqrt(np.mean((pred - y) ** 2)))
1104:     ss_res = float(np.sum((pred - y) ** 2))
1105:     ss_tot = float(np.sum((y - np.mean(y)) ** 2))
1106:     r_squared = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 0.0
1107: 
1108:     anomalies: list[str] = []
1109:     if B_opt > 0.12:
1110:         anomalies.append(f"elevated_t1_offset (B={B_opt:.3f}): possible thermal equilibrium or pumping")
1111:     if rmse > 0.08:
1112:         anomalies.append(f"high_t1_rmse ({rmse:.3f}): possible non-exponential decay or leakage")
1113:     t_max_us = float(np.max(t_us))
1114:     if t1_opt > 3.0 * max(t_max_us, 1.0):
1115:         anomalies.append(f"t1_exceeds_window (T1={t1_opt:.1f} us > 3x max_idle={t_max_us:.1f} us)")
1116: 
1117:     order = np.argsort(t_us)
1118:     y_ord = y[order]
1119:     se_ord = se[order]
1120:     for k in range(n - 1):
1121:         jump = float(y_ord[k + 1] - y_ord[k])
1122:         thresh = max(0.15, 3.0 * math.sqrt(float(se_ord[k] ** 2 + se_ord[k + 1] ** 2)))
1123:         if jump > thresh:
1124:             anomalies.append(
1125:                 f"non_monotonic_t1_revival (+{jump:.2f} at t={t_us[order[k + 1]]:.1f} us): possible swap/coupling"
1126:             )
1127:             break
1128: 
1129:     return {
1130:         "t1_us": t1_opt,
1131:         "t1_err_us": t1_err,
1132:         "amplitude": A_opt,
1133:         "offset": B_opt,
1
... [truncated 121 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:38Z)</summary>

```
Created At: 2026-12-12T14:29:38+01:00
Completed At: 2026-12-12T14:29:39+01:00
Showing lines 1-71 of 71
1: """Phase 1 Step 0: Free device reconnaissance (`dev.info()` -> `step0_recon/device_info.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any
7: 
8: from phase1.context import (
9:     DEFAULT_PULSE_NS,
10:     Phase1Context,
11:     exists_artifact,
12:     extract_qubits_and_approx_freqs,
13: )
14: from phase1.storage import load_device_info, save_device_info
15: 
16: STEP_ID = 0
17: STEP_NAME = "step0_recon"
18: STEP_LABEL = "Device info (free)"
19: DEVICE_INFO_REL = f"{STEP_NAME}/device_info.json"
20: REL_PATHS = (DEVICE_INFO_REL,)
21: 
22: 
23: def build_dry_run_specs(
24:     info: dict[str, Any],
25:     *,
26:     pulse_ns: float = DEFAULT_PULSE_NS,
27:     resume_dir: Path | None = None,
28: ) -> dict[str, Any]:
29:     """Build free dry-run specification for Step 0 (0 charged queries)."""
30:     del pulse_ns
31:     qubits, _ = extract_qubits_and_approx_freqs(info)
32:     done = 1 if exists_artifact(resume_dir, DEVICE_INFO_REL) else 0
33:     return {
34:         "step": str(STEP_ID),
35:         "name": STEP_NAME,
36:         "label": STEP_LABEL,
37:         "shots": 0,
38:         "measure": qubits,
39:         "ops_list": [],
40:         "skipped_queries": done,
41:         "files": list(REL_PATHS),
42:         "is_free_step": True,
43:     }
44: 
45: 
46: def has_saved_artifacts(ctx: Phase1Context) -> bool:
47:     return ctx.find_resume_file(DEVICE_INFO_REL) is not None
48: 
49: 
50: def run_step(ctx: Phase1Context) -> dict[str, Any]:
51:     """Fetch (or resume) public chip info and initialize qubit frequency/amplitude maps."""
52:     existing = ctx.find_resume_file(DEVICE_INFO_REL)
53:     if existing is not None:
54:         info = load_device_info(existing)
55:         print(f"[Step 0] Loaded device_info from {existing}")
56:     else:
57:         info = ctx.dev.info()
58:         out_path = save_device_info(ctx.step_output_path(DEVICE_INFO_REL), info)
59:         print(f"[Step 0] Saved device_info to {out_path}")
60: 
61:     qubits, approx_freqs = extract_qubits_and_approx_freqs(info)
62:     ctx.info = info
63:     ctx.qubits = qubits
64:     ctx.approx_freqs = dict(approx_freqs)
65:     ctx.working_freqs = dict(approx_freqs)
66:     ctx.calibrated_freqs = dict(approx_freqs)
67:     ctx.pi_amp_coarse = {q: 0.4 for q in qubits}
68:     ctx.pi_amp = {q: 0.4 for q in qubits}
69:     ctx.pi2_amp = {q: 0.2 for q in qubits}
70:     ctx.mark_step_completed("0")
71:     return {"info": info, "qubits": qubits}
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:38Z)</summary>

```
Created At: 2026-12-12T14:29:38+01:00
Completed At: 2026-12-12T14:29:39+01:00
Showing lines 1-81 of 81
1: """Phase 1 Step 1: |0> ground-state readout baseline (`step1_ground/ground_baseline.json`)."""
2: 
3: from __future__ import annotations
4: 
5: import math
6: from pathlib import Path
7: from typing import Any
8: 
9: import numpy as np
10: 
11: from phase1.context import (
12:     BASELINE_SHOTS,
13:     DEFAULT_PULSE_NS,
14:     Phase1Context,
15:     exists_artifact,
16:     extract_qubits_and_approx_freqs,
17: )
18: from phase1.storage import load_experiment, save_single_experiment
19: 
20: STEP_ID = 1
21: STEP_NAME = "step1_ground"
22: STEP_LABEL = "|0> baseline"
23: GROUND_REL = f"{STEP_NAME}/ground_baseline.json"
24: REL_PATHS = (GROUND_REL,)
25: 
26: 
27: def build_dry_run_specs(
28:     info: dict[str, Any],
29:     *,
30:     pulse_ns: float = DEFAULT_PULSE_NS,
31:     resume_dir: Path | None = None,
32: ) -> dict[str, Any]:
33:     """Build free dry-run quote specification for Step 1."""
34:     del pulse_ns
35:     qubits, _ = extract_qubits_and_approx_freqs(info)
36:     done = 1 if exists_artifact(resume_dir, GROUND_REL) else 0
37:     return {
38:         "step": str(STEP_ID),
39:         "name": STEP_NAME,
40:         "label": STEP_LABEL,
41:         "shots": BASELINE_SHOTS,
42:         "measure": qubits,
43:         "ops_list": [] if done else [[]],
44:         "skipped_queries": done,
45:         "files": list(REL_PATHS),
46:     }
47: 
48: 
49: def has_saved_artifacts(ctx: Phase1Context) -> bool:
50:     return ctx.find_resume_file(GROUND_REL) is not None
51: 
52: 
53: def run_step(ctx: Phase1Context) -> dict[str, Any]:
54:     """Measure |0> IQ clouds across all qubits (300 shots) and compute per-qubit centers/spreads."""
55:     existing = ctx.find_resume_file(GROUND_REL)
56:     if existing is not None:
57:         loaded = load_experiment(existing)
58:         res = loaded["result"]
59:         ctx.record_query_number(res.query_number)
60:         print(f"[Step 1] Resumed |0> baseline from {existing} (query #{res.query_number})")
61:     else:
62:         ops: list[dict[str, Any]] = []
63:         res = ctx.guarded_run(ops, ctx.qubits, BASELINE_SHOTS)
64:         out_path = save_single_experiment(
65:             ctx.step_output_path(GROUND_REL),
66:             res,
67:             ops,
68:             metadata={"step": STEP_ID, "label": "ground_baseline", "shots": BASELINE_SHOTS},
69:         )
70:         print(f"[Step 1] Saved |0> baseline to {out_path}")
71: 
72:     ctx.res_ground = res
73:     for q in ctx.qubits:
74:         z0 = res[q]
75:         ctx.c0[q] = complex(np.mean(z0))
76:         var_i = float(np.var(z0.real, ddof=1)) if len(z0) > 1 else 0.0
77:         var_q = float(np.var(z0.imag, ddof=1)) if len(z0) > 1 else 0.0
78:         ctx.sigma0[q] = math.sqrt(max(0.5 * (var_i + var_q), 0.0))
79: 
80:     ctx.mark_step_completed("1")
81:     return {"result": res, "c0": dict(ctx.c0), "sigma0": dict(ctx.sigma0)}
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:39Z)</summary>

```
Created At: 2026-12-12T14:29:39+01:00
Completed At: 2026-12-12T14:29:39+01:00
Showing lines 1-246 of 246
1: """Phase 1 Step 2 (+ adaptive Step 2b): Coarse parallel Rabi & conditional frequency search.
2: 
3: Saves under `step2_rabi_coarse/`:
4: - `step2_rabi_coarse/rabi_coarse.json`
5: - `step2_rabi_coarse/freq_search_q<k>.json` (only if qubit k is flagged `is_flat`)
6: - `step2_rabi_coarse/rabi_reprobe.json` (only if Step 2b re-centered any flat qubit)
7: """
8: 
9: from __future__ import annotations
10: 
11: from pathlib import Path
12: from typing import Any
13: 
14: import numpy as np
15: 
16: from qhack_client import Result, pulse
17: 
18: from phase1.analysis import fit_freq_peak, fit_rabi_cosine
19: from phase1.context import (
20:     DEFAULT_PULSE_NS,
21:     SWEEP_SHOTS,
22:     Phase1Context,
23:     build_parallel_pulses,
24:     completed_sweep_count,
25:     extract_qubits_and_approx_freqs,
26: )
27: from phase1.storage import load_sweep, make_sweep_point, save_sweep
28: 
29: STEP_ID = 2
30: STEP_NAME = "step2_rabi_coarse"
31: STEP_LABEL = "Coarse parallel Rabi"
32: RABI_COARSE_REL = f"{STEP_NAME}/rabi_coarse.json"
33: RABI_REPROBE_REL = f"{STEP_NAME}/rabi_reprobe.json"
34: REL_PATHS = (RABI_COARSE_REL,)
35: 
36: COARSE_RABI_AMPS = [float(x) for x in np.linspace(0.125, 1.0, 8)]
37: FREQ_SEARCH_OFFSETS_GHZ = [float(x) for x in np.linspace(-0.10, 0.10, 11)]
38: FREQ_SEARCH_AMP = 0.5
39: REPROBE_RABI_AMPS = [0.20, 0.45, 0.70, 0.95]
40: 
41: 
42: def freq_search_rel(qubit: int) -> str:
43:     return f"{STEP_NAME}/freq_search_q{int(qubit)}.json"
44: 
45: 
46: def build_dry_run_specs(
47:     info: dict[str, Any],
48:     *,
49:     pulse_ns: float = DEFAULT_PULSE_NS,
50:     resume_dir: Path | None = None,
51: ) -> dict[str, Any]:
52:     """Build free dry-run quote specification for Step 2 (plus representative Step 2b op)."""
53:     qubits, freqs = extract_qubits_and_approx_freqs(info)
54:     done = min(completed_sweep_count(resume_dir, RABI_COARSE_REL), len(COARSE_RABI_AMPS))
55:     ops_list = [
56
<truncated 6335 bytes>
7: 
198:     meta = {
199:         "step": STEP_ID,
200:         "label": "rabi_coarse",
201:         "pulse_duration_ns": ctx.pulse_ns,
202:         "drive_frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
203:         "planned_amplitudes": COARSE_RABI_AMPS,
204:     }
205: 
206:     for idx in range(len(points), len(COARSE_RABI_AMPS)):
207:         amp = COARSE_RABI_AMPS[idx]
208:         ops = build_parallel_pulses(
209:             ctx.qubits,
210:             {q: amp for q in ctx.qubits},
211:             ctx.working_freqs,
212:             duration_ns=ctx.pulse_ns,
213:         )
214:         res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
215:         points.append(make_sweep_point(amp, res, ops))
216:         results_list.append(res)
217:         save_sweep(out_path, "amplitudes", COARSE_RABI_AMPS, points, metadata=meta)
218: 
219:     flat_qubits: list[int] = []
220:     for q in ctx.qubits:
221:         iq_means = [complex(np.mean(r[q])) for r in results_list]
222:         fit = fit_rabi_cosine(
223:             COARSE_RABI_AMPS,
224:             iq_means,
225:             iq0_center=ctx.c0.get(q),
226:             sigma0=ctx.sigma0.get(q),
227:             shots=SWEEP_SHOTS,
228:         )
229:         ctx.rabi_coarse_fits[q] = fit
230:         ctx.pi_amp_coarse[q] = float(fit["pi_amp"])
231:         ctx.pi_amp[q] = float(fit["pi_amp"])
232:         ctx.pi2_amp[q] = float(fit["pi2_amp"])
233:         if fit["is_flat"]:
234:             flat_qubits.append(q)
235:         print(
236:             f"  q{q}: coarse pi_amp={fit['pi_amp']:.4f}, pi2_amp={fit['pi2_amp']:.4f}, "
237:             f"contrast_snr={fit['contrast_snr']:.1f}, is_flat={fit['is_flat']}"
238:         )
239: 
240:     ctx.mark_step_completed("2")
241: 
242:     if flat_qubits:
243:         print(f"[Step 2b] Flat Rabi detected on qubits {flat_qubits}; running adaptive frequency search.")
244:      
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:39Z)</summary>

```
Created At: 2026-12-12T14:29:39+01:00
Completed At: 2026-12-12T14:29:39+01:00
Showing lines 1-93 of 93
1: """Phase 1 Step 3: |1> excited-state baseline & 2D Gaussian IQ classifiers (`step3_excited/excited_baseline.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any
7: 
8: from phase1.analysis import fit_iq_classifier
9: from phase1.context import (
10:     BASELINE_SHOTS,
11:     DEFAULT_PULSE_NS,
12:     Phase1Context,
13:     build_parallel_pulses,
14:     exists_artifact,
15:     extract_qubits_and_approx_freqs,
16: )
17: from phase1.storage import load_experiment, save_single_experiment
18: 
19: STEP_ID = 3
20: STEP_NAME = "step3_excited"
21: STEP_LABEL = "|1> baseline"
22: EXCITED_REL = f"{STEP_NAME}/excited_baseline.json"
23: REL_PATHS = (EXCITED_REL,)
24: 
25: 
26: def build_dry_run_specs(
27:     info: dict[str, Any],
28:     *,
29:     pulse_ns: float = DEFAULT_PULSE_NS,
30:     resume_dir: Path | None = None,
31: ) -> dict[str, Any]:
32:     """Build free dry-run quote specification for Step 3."""
33:     qubits, freqs = extract_qubits_and_approx_freqs(info)
34:     done = 1 if exists_artifact(resume_dir, EXCITED_REL) else 0
35:     nom_pi = {q: 0.4 for q in qubits}
36:     ops_list = [] if done else [build_parallel_pulses(qubits, nom_pi, freqs, duration_ns=pulse_ns)]
37:     return {
38:         "step": str(STEP_ID),
39:         "name": STEP_NAME,
40:         "label": STEP_LABEL,
41:         "shots": BASELINE_SHOTS,
42:         "measure": qubits,
43:         "ops_list": ops_list,
44:         "skipped_queries": done,
45:         "files": list(REL_PATHS),
46:     }
47: 
48: 
49: def has_saved_artifacts(ctx: Phase1Context) -> bool:
50:     return ctx.find_resume_file(EXCITED_REL) is not None
51: 
52: 
53: def run_step(ctx: Phase1Context) -> dict[str, Any]:
54:     """Run (or resume) |1> baseline with coarse pi-pulses and fit per-qubit IQ classifiers."""
55:     if ctx.res_ground is None:
56:         raise RuntimeError("Step 3 requires Step 1 (|0> baseline) results.")
57: 
58:     existing = ctx.find_resume_file(EXCITED_REL)
59:     if existing is not None:
60:         loaded = load_experiment(existing)
61:         res = loaded["result"]
62:         ctx.record_query_number(res.query_number)
63:         print(f"[Step 3] Resumed |1> baseline from {existing} (query #{res.query_number})")
64:     else:
65:         ops = build_parallel_pulses(
66:             ctx.qubits, ctx.pi_amp, ctx.working_freqs, duration_ns=ctx.pulse_ns
67:         )
68:         res = ctx.guarded_run(ops, ctx.qubits, BASELINE_SHOTS)
69:         out_path = save_single_experiment(
70:             ctx.step_output_path(EXCITED_REL),
71:             res,
72:             ops,
73:             metadata={
74:                 "step": STEP_ID,
75:                 "label": "excited_baseline",
76:                 "shots": BASELINE_SHOTS,
77:                 "pi_amps": {str(q): ctx.pi_amp[q] for q in ctx.qubits},
78:                 "frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
79:             },
80:         )
81:         print(f"[Step 3] Saved |1> baseline to {out_path}")
82: 
83:     ctx.res_excited = res
84:     for q in ctx.qubits:
85:         clf = fit_iq_classifier(ctx.res_ground[q], ctx.res_excited[q])
86:         ctx.iq_classifiers[q] = clf
87:         print(
88:             f"  q{q} IQ classifier: SNR={clf['snr']:.2f}, sep={clf['sep']:.4f}, "
89:             f"sigma={clf['sigma']:.4f}, elong=({clf['elongation_0']:.2f}, {clf['elongation_1']:.2f})"
90:         )
91: 
92:     ctx.mark_step_completed("3")
93:     return {"result": res, "iq_classifiers": dict(ctx.iq_classifiers)}
```

</details>

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step4_ramsey.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step5_rabi_refined.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step6_t1.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase1.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/README.md\""
}
```

<details><summary>GENERIC (2026-12-12T13:29:43Z)</summary>

```
Created At: 2026-12-12T14:29:43+01:00
Completed At: 2026-12-12T14:29:44+01:00
Showing lines 1-170 of 170
1: """Phase 1 Step 4: Anti-aliased quadrature Ramsey (`step4_ramsey/ramsey_x.json`, `ramsey_y.json`)."""
2: 
3: from __future__ import annotations
4: 
5: import math
6: from pathlib import Path
7: from typing import Any, Sequence
8: 
9: from qhack_client import Result, idle
10: 
11: from phase1.analysis import classify_iq, fit_quadrature_ramsey
12: from phase1.context import (
13:     DEFAULT_PULSE_NS,
14:     SWEEP_SHOTS,
15:     Phase1Context,
16:     build_parallel_pulses,
17:     completed_sweep_count,
18:     extract_qubits_and_approx_freqs,
19: )
20: from phase1.storage import load_sweep, make_sweep_point, save_sweep
21: 
22: STEP_ID = 4
23: STEP_NAME = "step4_ramsey"
24: STEP_LABEL = "Quadrature Ramsey (X+Y)"
25: RAMSEY_X_REL = f"{STEP_NAME}/ramsey_x.json"
26: RAMSEY_Y_REL = f"{STEP_NAME}/ramsey_y.json"
27: REL_PATHS = (RAMSEY_X_REL, RAMSEY_Y_REL)
28: 
29: RAMSEY_IDLE_NS = [0.0, 20.0, 80.0, 300.0, 1200.0, 5000.0]
30: 
31: 
32: def build_ramsey_ops(
33:     qubits: Sequence[int],
34:     pi2_amps: dict[int, float],
35:     freqs_ghz: dict[int, float],
36:     t_idle_ns: float,
37:     phase2_rad: float,
38:     duration_ns: float = DEFAULT_PULSE_NS,
39: ) -> list[dict[str, Any]]:
40:     """Build parallel 5-qubit quadrature Ramsey sequence (Handout §3.2).
41: 
42:     Every qubit is pulsed in the same order in both layers so all qubits experience
43:     the identical start-to-start spacing `len(qubits)*duration_ns + t_idle_ns`.
44:     Never emits idle(0).
45:     """
46:     ops = build_parallel_pulses(qubits, pi2_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=0.0)
47:     if t_idle_ns > 0.0:
48:         ops.append(idle(float(t_idle_ns)))
49:     ops.extend(
50:         build_parallel_pulses(
51:             qubits, pi2_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=float(phase2_rad)
52:         )
53:     )
54:     return ops
55: 
56: 
57: def build_dry_run_specs(
58:     info: dict[str, Any
<truncated 2725 bytes>
ion_ns": ctx.pulse_ns,
126:             "drive_frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
127:             "pi2_amps": {str(q): ctx.pi2_amp[q] for q in ctx.qubits},
128:             "planned_durations_ns": RAMSEY_IDLE_NS,
129:         }
130: 
131:         for idx in range(len(points), len(RAMSEY_IDLE_NS)):
132:             t_idle = RAMSEY_IDLE_NS[idx]
133:             ops = build_ramsey_ops(
134:                 ctx.qubits,
135:                 ctx.pi2_amp,
136:                 ctx.working_freqs,
137:                 t_idle,
138:                 phase2,
139:                 duration_ns=ctx.pulse_ns,
140:             )
141:             res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
142:             points.append(make_sweep_point(t_idle, res, ops))
143:             results_list.append(res)
144:             save_sweep(out_path, "durations_ns", RAMSEY_IDLE_NS, points, metadata=meta)
145: 
146:         quad_results[quad_label] = results_list
147: 
148:     for q in ctx.qubits:
149:         clf = ctx.iq_classifiers[q]
150:         cls_x = [classify_iq(r[q], clf) for r in quad_results["X"]]
151:         cls_y = [classify_iq(r[q], clf) for r in quad_results["Y"]]
152:         fit = fit_quadrature_ramsey(
153:             RAMSEY_IDLE_NS,
154:             [c["p1"] for c in cls_x],
155:             [c["p1"] for c in cls_y],
156:             ctx.working_freqs[q],
157:             p1_x_se=[c["p1_se"] for c in cls_x],
158:             p1_y_se=[c["p1_se"] for c in cls_y],
159:             shots=SWEEP_SHOTS,
160:         )
161:         ctx.ramsey_fits[q] = fit
162:         ctx.calibrated_freqs[q] = float(fit["freq_ghz"])
163:         ctx.freq_err_ghz[q] = float(fit["freq_err_ghz"])
164:         print(
165:             f"  q{q} Ramsey: df={fit['df_mhz']:+.3f} +- {fit['df_err_mhz']:.3f} MHz, "
166:             f"f_q={fit['freq_ghz']:.6f} GHz, T2*={fit['t2_us']:.2f} +- {fit['t2_err_u
... [truncated 119 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:43Z)</summary>

```
Created At: 2026-12-12T14:29:43+01:00
Completed At: 2026-12-12T14:29:44+01:00
Showing lines 1-181 of 181
1: """Phase 1 Step 5: Resonant Rabi refinement & error-amplified 3pi/5pi (`step5_rabi_refined/rabi_refined.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any, Sequence
7: 
8: from qhack_client import Result, pulse
9: 
10: from phase1.analysis import classify_iq, fit_refined_rabi
11: from phase1.context import (
12:     DEFAULT_PULSE_NS,
13:     SWEEP_SHOTS,
14:     Phase1Context,
15:     clamp_amp,
16:     completed_sweep_count,
17:     extract_qubits_and_approx_freqs,
18: )
19: from phase1.storage import load_sweep, make_sweep_point, save_sweep
20: 
21: STEP_ID = 5
22: STEP_NAME = "step5_rabi_refined"
23: STEP_LABEL = "Refined Rabi (fine+3pi+5pi)"
24: RABI_REFINED_REL = f"{STEP_NAME}/rabi_refined.json"
25: REL_PATHS = (RABI_REFINED_REL,)
26: 
27: REFINED_RABI_AXIS = [0.92, 1.00, 1.08, 3.00, 5.00]
28: REFINED_RABI_COUNTS = [1, 1, 1, 3, 5]
29: REFINED_RABI_SCALES = [0.92, 1.00, 1.08, 1.00, 1.00]
30: 
31: 
32: def compute_refined_rabi_point_amps(
33:     qubits: Sequence[int],
34:     pi_amps: dict[int, float],
35:     point_idx: int,
36: ) -> dict[int, float]:
37:     """Compute safe hardware amplitudes in (0, 1] for each qubit at Step 5 point `point_idx`."""
38:     scale = REFINED_RABI_SCALES[point_idx]
39:     out: dict[int, float] = {}
40:     for q in qubits:
41:         base = clamp_amp(pi_amps[int(q)])
42:         if point_idx < 3 and 1.08 * base > 1.0:
43:             shifted = [0.84, 0.92, 1.00][point_idx]
44:             out[int(q)] = clamp_amp(shifted * base)
45:         else:
46:             out[int(q)] = clamp_amp(scale * base)
47:     return out
48: 
49: 
50: def build_refined_rabi_ops(
51:     qubits: Sequence[int],
52:     point_amps: dict[int, float],
53:     freqs_ghz: dict[int, float],
54:     n_pulses: int,
55:     duration_ns: float = DEFAULT_PULSE_NS,
56: ) -> list[dict[str, Any]]:
57:     """Build Step 5 pulses: back-to-back `n_p
<truncated 3408 bytes>
    "planned_amplitudes": REFINED_RABI_AXIS,
137:     }
138: 
139:     for idx in range(len(points), len(REFINED_RABI_COUNTS)):
140:         n_pulses = REFINED_RABI_COUNTS[idx]
141:         x_val = REFINED_RABI_AXIS[idx]
142:         pt_amps = compute_refined_rabi_point_amps(ctx.qubits, ctx.pi_amp, idx)
143:         ops = build_refined_rabi_ops(
144:             ctx.qubits,
145:             pt_amps,
146:             ctx.calibrated_freqs,
147:             n_pulses=n_pulses,
148:             duration_ns=ctx.pulse_ns,
149:         )
150:         res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
151:         pm = {
152:             "n_pulses": n_pulses,
153:             "scale_factor": REFINED_RABI_SCALES[idx],
154:             "amplitudes_by_qubit": {str(q): pt_amps[q] for q in ctx.qubits},
155:         }
156:         points.append(make_sweep_point(x_val, res, ops, point_meta=pm))
157:         results_list.append(res)
158:         point_amps_history.append(pt_amps)
159:         save_sweep(out_path, "amplitudes", REFINED_RABI_AXIS, points, metadata=meta)
160: 
161:     for q in ctx.qubits:
162:         clf = ctx.iq_classifiers[q]
163:         cls_pts = [classify_iq(r[q], clf) for r in results_list]
164:         amps_q = [point_amps_history[idx][q] for idx in range(len(REFINED_RABI_COUNTS))]
165:         fit = fit_refined_rabi(
166:             REFINED_RABI_COUNTS,
167:             amps_q,
168:             [c["p1"] for c in cls_pts],
169:             init_pi_amp=ctx.pi_amp[q],
170:             p1_se=[c["p1_se"] for c in cls_pts],
171:         )
172:         ctx.refined_rabi_fits[q] = fit
173:         ctx.pi_amp[q] = float(fit["pi_amp"])
174:         ctx.pi2_amp[q] = float(fit["pi2_amp"])
175:         print(
176:             f"  q{q} Refined Rabi: pi_amp={fit['pi_amp']:.4f} +- {fit['pi_amp_err']:.4f}, "
177:             f"pi2_amp={fit['pi2_amp']:.4f}, contrast={fit['contrast']:.3f}, rmse={fit['rmse'
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:44Z)</summary>

```
Created At: 2026-12-12T14:29:44+01:00
Completed At: 2026-12-12T14:29:45+01:00
Showing lines 1-130 of 130
1: """Phase 1 Step 6: Parallel T1 energy relaxation decay (`step6_t1/t1_decay.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any, Sequence
7: 
8: from qhack_client import Result, idle
9: 
10: from phase1.analysis import classify_iq, fit_t1_decay
11: from phase1.context import (
12:     DEFAULT_PULSE_NS,
13:     SWEEP_SHOTS,
14:     Phase1Context,
15:     build_parallel_pulses,
16:     completed_sweep_count,
17:     extract_qubits_and_approx_freqs,
18: )
19: from phase1.storage import load_sweep, make_sweep_point, save_sweep
20: 
21: STEP_ID = 6
22: STEP_NAME = "step6_t1"
23: STEP_LABEL = "Parallel T1 decay"
24: T1_REL = f"{STEP_NAME}/t1_decay.json"
25: REL_PATHS = (T1_REL,)
26: 
27: T1_IDLE_NS = [0.0, 5000.0, 15000.0, 35000.0, 70000.0]
28: 
29: 
30: def build_t1_ops(
31:     qubits: Sequence[int],
32:     pi_amps: dict[int, float],
33:     freqs_ghz: dict[int, float],
34:     t_idle_ns: float,
35:     duration_ns: float = DEFAULT_PULSE_NS,
36: ) -> list[dict[str, Any]]:
37:     """Build Step 6 T1 decay ops: parallel pi-pulses followed by idle(t_idle_ns) if > 0."""
38:     ops = build_parallel_pulses(qubits, pi_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=0.0)
39:     if t_idle_ns > 0.0:
40:         ops.append(idle(float(t_idle_ns)))
41:     return ops
42: 
43: 
44: def build_dry_run_specs(
45:     info: dict[str, Any],
46:     *,
47:     pulse_ns: float = DEFAULT_PULSE_NS,
48:     resume_dir: Path | None = None,
49: ) -> dict[str, Any]:
50:     """Build free dry-run quote specification for Step 6."""
51:     qubits, freqs = extract_qubits_and_approx_freqs(info)
52:     nom_pi = {q: 0.4 for q in qubits}
53:     done = min(completed_sweep_count(resume_dir, T1_REL), len(T1_IDLE_NS))
54:     ops_list = [
55:         build_t1_ops(qubits, nom_pi, freqs, t_idle, duration_ns=pulse_ns)
56:         for t_idle in T1_IDLE_NS[done:]
57:     ]
58:     return
<truncated 770 bytes>
    results_list: list[Result] = []
82: 
83:     existing = ctx.find_resume_file(T1_REL)
84:     if existing is not None:
85:         sw = load_sweep(existing)
86:         points = list(sw["raw_points"])
87:         results_list = [pt["result"] for pt in sw["points"]]
88:         for r in results_list:
89:             ctx.record_query_number(r.query_number)
90:         print(f"[Step 6] Resumed {len(points)}/{len(T1_IDLE_NS)} T1 points from {existing}")
91: 
92:     meta = {
93:         "step": STEP_ID,
94:         "label": "t1_decay",
95:         "pulse_duration_ns": ctx.pulse_ns,
96:         "calibrated_frequencies_ghz": {str(q): ctx.calibrated_freqs[q] for q in ctx.qubits},
97:         "calibrated_pi_amps": {str(q): ctx.pi_amp[q] for q in ctx.qubits},
98:         "planned_durations_ns": T1_IDLE_NS,
99:     }
100: 
101:     for idx in range(len(points), len(T1_IDLE_NS)):
102:         t_idle = T1_IDLE_NS[idx]
103:         ops = build_t1_ops(
104:             ctx.qubits,
105:             ctx.pi_amp,
106:             ctx.calibrated_freqs,
107:             t_idle,
108:             duration_ns=ctx.pulse_ns,
109:         )
110:         res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
111:         points.append(make_sweep_point(t_idle, res, ops))
112:         results_list.append(res)
113:         save_sweep(out_path, "durations_ns", T1_IDLE_NS, points, metadata=meta)
114: 
115:     for q in ctx.qubits:
116:         clf = ctx.iq_classifiers[q]
117:         cls_pts = [classify_iq(r[q], clf) for r in results_list]
118:         fit = fit_t1_decay(
119:             T1_IDLE_NS,
120:             [c["p1"] for c in cls_pts],
121:             p1_se=[c["p1_se"] for c in cls_pts],
122:         )
123:         ctx.t1_fits[q] = fit
124:         print(
125:             f"  q{q} T1 decay: T1={fit['t1_us']:.2f} +- {fit['t1_err_us']:.2f} us, "
126:             f"A={fit['amplitude']:.3f}, B={fit['offset']:.3f}, rmse={f
... [truncated 119 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:44Z)</summary>

```
Created At: 2026-12-12T14:29:44+01:00
Completed At: 2026-12-12T14:29:45+01:00
Showing lines 1-651 of 651
1: """Comprehensive synthetic unit tests for Phase 1 Core Single-Qubit Calibration.
2: 
3: NEVER calls live server endpoints; uses pure-NumPy physics simulators and mock Device objects.
4: """
5: 
6: from __future__ import annotations
7: 
8: import json
9: import math
10: import sys
11: import tempfile
12: import unittest
13: from pathlib import Path
14: from typing import Any
15: 
16: import numpy as np
17: 
18: REPO_ROOT = Path(__file__).resolve().parent.parent
19: if str(REPO_ROOT) not in sys.path:
20:     sys.path.insert(0, str(REPO_ROOT))
21: 
22: from dashboard.parser import parse_uploaded_bytes
23: from phase1.analysis import (
24:     classify_iq,
25:     fit_freq_peak,
26:     fit_iq_classifier,
27:     fit_quadrature_ramsey,
28:     fit_rabi_cosine,
29:     fit_refined_rabi,
30:     fit_t1_decay,
31:     project_iq,
32: )
33: from phase1.context import BudgetExceededError
34: from phase1.run_phase1 import (
35:     Phase1Runner,
36:     main as cli_main,
37:     run_dry_run,
38: )
39: from phase1.steps import STEP_MODULES
40: from phase1.steps.step4_ramsey import RAMSEY_IDLE_NS
41: from phase1.steps.step6_t1 import T1_IDLE_NS
42: from phase1.storage import (
43:     load_device_info,
44:     load_experiment,
45:     load_sweep,
46:     make_sweep_point,
47:     save_device_info,
48:     save_single_experiment,
49:     save_sweep,
50: )
51: from qhack_client import ConnectionLost, Result
52: 
53: 
54: # ---------------------------------------------------------------------------
55: # Exact 2x2 Unitary + Lindblad-like Simulator for Handout §3.2 Verification
56: # ---------------------------------------------------------------------------
57: 
58: 
59: def _matrix_exp_2x2_anti_hermitian(H: np.ndarray, dt: float) -> np.ndarray:
60:     """Exact 2x2 unitary exp(-i * H * dt) for Hermitian 2x2 matrix H via eigendecomposition."""
61:     evals, evecs = np.linalg.eigh(H)
62:     return (evecs * np.exp(-1j * 
<truncated 28549 bytes>
sh_dev, out_dir, max_q=35.0)
619:             with self.assertRaises(ConnectionLost):
620:                 runner.execute([0, 1, 2])
621: 
622:             # Confirm NO retry occurred (exactly 4 run calls) and 2/8 sweep points were saved atomically!
623:             self.assertEqual(crash_dev.run_calls, 4)
624:             coarse_path = out_dir / "step2_rabi_coarse" / "rabi_coarse.json"
625:             sw_partial = load_sweep(coarse_path)
626:             self.assertEqual(len(sw_partial["points"]), 2)
627:             # Partial sweep must ALSO parse cleanly in dashboard/parser.py!
628:             parsed_partial = parse_uploaded_bytes(coarse_path.name, coarse_path.read_bytes())
629:             self.assertEqual(parsed_partial["detected_kind"], "sweep")
630:             self.assertEqual(parsed_partial["summary"]["n_points"], 2)
631: 
632:             # Resume from crash_dir: should run ONLY remaining 6 points of Step 2!
633:             resume_dev = SyntheticChipMockDevice(seed=7, make_q4_detuned=False)
634:             runner2 = Phase1Runner(resume_dev, out_dir, resume_dir=out_dir, max_q=35.0)
635:             runner2.execute([0, 1, 2])
636:             self.assertEqual(resume_dev.run_calls, 6)
637:             self.assertEqual(len(load_sweep(coarse_path)["points"]), 8)
638: 
639:             # Test --max-q budget guard aborts before exceeding cap
640:             tight_dir = Path(tmp) / "run_budget"
641:             budget_dev = SyntheticChipMockDevice(seed=7, make_q4_detuned=False)
642:             budget_runner = Phase1Runner(budget_dev, tight_dir, max_q=2.0)
643:             with self.assertRaises(BudgetExceededError):
644:                 budget_runner.execute([0, 1, 2])
645:             # Step 1 (1.20 Q) + Step 2 pt 0 (0.48 Q) = 1.68 Q <= 2.0; pt 1 (+0.48 = 2.16 > 2.0) aborts!
646:             self.assertLessEqual(budget_runner.spent_this_run_q, 2.0)
647:             self.assertTrue((tigh
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:29:44Z)</summary>

```
Created At: 2026-12-12T14:29:44+01:00
Completed At: 2026-12-12T14:29:45+01:00
Showing lines 1-157 of 157
1: # HackatonQubiTO26 — Artifact X-5 Dashboard & Tools
2: 
3: Team workspace and LAN web dashboard for **QuTOHack 2026: The Alien Quantum Chip (Artifact X-5)**.
4: 
5: ---
6: 
7: ## Saving Results from Python Scripts (for Dashboard Upload)
8: 
9: The dashboard automatically parses `.json` files (as well as `.csv`, `.npz`, `.txt`) and runs Gemini AI analysis on them. Below are copy-paste snippets for saving each type of `qhack_client` output.
10: 
11: ### 1. Single Experiment (`dev.run(...)`)
12: 
13: ```python
14: import json
15: from qhack_client import Device, pulse
16: 
17: dev = Device()
18: ops = [pulse(0, amplitude=0.35, frequency_ghz=5.12, duration_ns=40)]
19: res = dev.run(ops, measure=[0], shots=500)
20: 
21: payload = {
22:     "query_number": res.query_number,
23:     "cost": res.cost,
24:     "query_cost_total": res.query_cost_total,
25:     "operations": ops,
26:     "result": {
27:         "qubits": res.qubits,
28:         "i": res.i.tolist(),
29:         "q": res.q.tolist(),
30:     },
31: }
32: with open(f"exp_q{res.query_number}.json", "w") as f:
33:     json.dump(payload, f, indent=2)
34: ```
35: 
36: ### 2. Parameter Sweep (e.g. Rabi, Ramsey, Spectroscopy, Flux)
37: 
38: Save a dict with the sweep axis (`amplitudes`, `frequencies_ghz`, `durations_ns`, `fluxes`, `phases_rad`, or `x`) and a `results` list — the dashboard will automatically plot mean I/Q vs the sweep axis:
39: 
40: ```python
41: import json
42: import numpy as np
43: from qhack_client import Device, pulse
44: 
45: dev = Device()
46: amps = np.linspace(0.0, 1.0, 21)
47: results = []
48: 
49: for amp in amps:
50:     ops = [pulse(0, amplitude=float(amp), frequency_ghz=5.12, duration_ns=40)]
51:     res = dev.run(ops, measure=[0], shots=200)
52:     results.append({
53:         "query_number": res.query_number,
54:         "cost": res.cost,
55:         "x": float(amp),
56:         "result": {
57:             "qubits": res.qubi
<truncated 2438 bytes>
abi_coarse/rabi_coarse.json` (plus `freq_search_q<k>.json` & `rabi_reprobe.json` if a qubit is flat/detuned) |
124: | 3 | `phase1/steps/step3_excited.py` | `step3_excited/excited_baseline.json` |
125: | 4 | `phase1/steps/step4_ramsey.py` | `step4_ramsey/ramsey_x.json`, `step4_ramsey/ramsey_y.json` |
126: | 5 | `phase1/steps/step5_rabi_refined.py` | `step5_rabi_refined/rabi_refined.json` |
127: | 6 | `phase1/steps/step6_t1.py` | `step6_t1/t1_decay.json` |
128: | Summary | `phase1/run_phase1.py` | `phase1_summary.json` (at the run root) |
129: 
130: Shared pure-NumPy fitting routines live in `phase1/analysis.py`, shared atomic JSON storage & resume loaders in `phase1/storage.py`, and shared budget-guarded context in `phase1/context.py`.
131: 
132: ### Running Phase 1
133: 
134: 1. **Free Dry-Run (0 Q — always run first!):**
135:    Quotes every planned query and simulation time via free endpoints (`dev.info`, `dev.pricing`, `dev.status`, `dev.quote`, `dev.quote_time`) and verifies `delta Q == 0`:
136:    ```bash
137:    .venv/bin/python phase1/run_phase1.py --dry-run
138:    ```
139:    (`--dry` is also accepted as a shorthand alias.)
140: 
141: 2. **Live Calibration Run (charged, ~19.6 Q nominal):**
142:    Prints the quote & safety table and prompts `[y/N]` before spending any Q (pass `--yes` to skip the prompt):
143:    ```bash
144:    .venv/bin/python phase1/run_phase1.py --max-q 35
145:    ```
146: 
147: 3. **Running a Subset of Steps or Resuming After an Interruption:**
148:    Every experiment and sweep point is saved atomically immediately after completion. If a run is interrupted or you want to run additional steps without re-spending Q:
149:    ```bash
150:    .venv/bin/python phase1/run_phase1.py --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
151:    .venv/bin/python phase1/run_phase1.py --steps 4,5,6 --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
152:    ```
153: 
154: 4. **Running Unit 
... [truncated 114 chars]
```

</details>

**Tool call: `send_message`**

```json
{
  "Message": "\"## Phase 1 Core Calibration Suite — Independent Verification Audit\\n\\n**VERDICT: NEEDS_FIXES**\\n\\n---\\n\\n### Summary of Passed Areas\\n- **Ramsey Sign Convention & Analytical Model (Handout §3.2):** Verified from first principles. Under $H_{\\\\text{rot}} = 2\\\\pi(f_q - f_d)|1\\\\rangle\\\\langle 1| + \\\\frac{1}{2}\\\\Omega(\\\\tau)(\\\\cos\\\\phi\\\\,\\\\sigma_x + \\\\sin\\\\phi\\\\,\\\\sigma_y)$, starting in $|0\\\\rangle$ with $\\\\phi_1=0$ gives $s_X = b_0 + A e^{-t/T_2}\\\\cos(2\\\\pi\\\\,df\\\\,t + \\\\theta_0)$, $s_Y = b_0 - A e^{-t/T_2}\\\\sin(2\\\\pi\\\\,df\\\\,t + \\\\theta_0)$, $Z = s_X - i s_Y \\\\propto e^{+i(2\\\\pi\\\\,df\\\\,t + \\\\theta_0)}$, and `freq_ghz = f_drive_ghz + df` (exact shared DC offset $b_0$ even for detuned/imperfect pulses). Matched-filter normal equations and all analytical Jacobian derivatives in `fit_quadrature_ramsey`, `fit_rabi_cosine`, `fit_refined_rabi`, and `fit_t1_decay` are mathematically exact.\\n- **Zero-Cost `--dry-run` / `--dry` Guarantee:** Traced every branch; ZERO calls to `dev.run`, `dev.calibration`, `dev.submit_task`, or `dev.submit_discovery`. Handles `quote_time() -> None`, checks `delta Q == 0`, and nominal cost (`19.5856 Q`) matches Handout §4.2 to 4 decimal places.\\n- **Live Safety (`--max-q`, prompt, `ConnectionLost`):** 100% of charged calls route through `ctx.guarded_run()`, which calls free `dev.quote()` before `dev.run()`, aborts cleanly before exceeding `--max-q`, prompts `[y/N]` unless `--yes`, saves atomically after every point, and never retries on `ConnectionLost`.\\n- **API Limits & Qubit Indexing:** All generated ops satisfy server limits (no `idle(0)`, amplitudes in `(0, 1]`, ops $\\\\le 25$, duration $\\\\le 70.2\\\\ \\\\mu\\\\text{s}$, shots $\\\\in \\\\{100, 300\\\\}$). Every step indexes IQ data via `res[q]` (never raw `res.i[idx]`).\\n- **Dashboard Parser Compatibility:** Every JSON schema emitted by `phase1/storage.py` matches `dashboard/parser.py` (`device_info`, `experiment`, `sweep` with recognized axes and zero top-level key collisions; `phase1_summary.json` safely avoids falsely triggering `discovery_report\n<truncated 12074 bytes>",
  "Recipient": "\"4ea399b8-b631-42de-9a9b-9080eacd1a2b\""
}
```

<details><summary>GENERIC (2026-12-12T13:34:21Z)</summary>

```
Created At: 2026-12-12T14:34:21+01:00
Completed At: 2026-12-12T14:34:26+01:00
Message sent to "4ea399b8-b631-42de-9a9b-9080eacd1a2b".
```

</details>

## Assistant (2026-12-12T13:34:26Z)

Audit complete and report sent to the caller (`VERDICT: NEEDS_FIXES`, with 2 HIGH, 4 MEDIUM, and 3 LOW findings).

<details><summary>SYSTEM_MESSAGE (2026-12-12T13:41:08Z)</summary>

```
The following is a <SYSTEM_MESSAGE> not actually sent by the user. It is provided by the system as important information to pay attention to.

<SYSTEM_MESSAGE>
[Message] timestamp=2026-12-12T13:41:08Z sender=4ea399b8-b631-42de-9a9b-9080eacd1a2b priority=MESSAGE_PRIORITY_HIGH content=`phase1-coder` has implemented all 9 of your findings and expanded the unit test suite to 13 tests (all passing).

Please re-read the modified files in `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26` (`phase1/analysis.py`, `phase1/context.py`, `phase1/run_phase1.py`, `phase1/steps/step0_recon.py`..`step6_t1.py`, `tests/test_phase1.py`, `README.md`) and verify:
1. Every one of the 9 findings is cleanly and completely resolved without introducing any new bugs, sign errors, NaN/Inf issues, or dry-run/budget regressions.
2. Especially double-check the new `gamma2_per_us` parameterization, its analytical Jacobian derivatives, and delta-method error propagation (`t2_err_us = gamma2_err / gamma2**2`) in `fit_quadrature_ramsey`, plus the `allow_live=False` paths across all steps.

Reply with your final `VERDICT: PASS` or `VERDICT: NEEDS_FIXES` and any remaining issues.
</SYSTEM_MESSAGE>
```

</details>

**Tool call: `read_file`**

```json
{
  "EndLine": "800",
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py\"",
  "StartLine": "1"
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py\"",
  "StartLine": "801"
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py\""
}
```

<details><summary>GENERIC (2026-12-12T13:41:12Z)</summary>

```
Created At: 2026-12-12T14:41:12+01:00
Completed At: 2026-12-12T14:41:13+01:00
Showing lines 1-800 of 1174
1: """Pure-NumPy physics analysis and fitting routines for Phase 1 Single-Qubit Calibration.
2: 
3: Uses ONLY Python standard library + NumPy (no scipy or matplotlib).
4: 
5: Physics conventions follow `participant_handout.md` §3:
6: - Time in ns (or us where explicitly suffixed `_us`), frequency in GHz, angles in rad.
7: - §3.2 Ramsey sign convention:
8:   In the drive frame at f_d, free evolution is 2*pi*(f_q - f_d)*|1><1|, so the Bloch vector
9:   rotates clockwise about +Z when df = f_q - f_d > 0.
10:   With first pulse R_X(pi/2) (phase_rad=0) and second pulse at phase_rad = phi2:
11:     P_1(t_idle; phi2=0)    = (1 + A * exp(-t/T2) * cos(2*pi*df*t + theta0)) / 2  -> s_X = +A*exp(-t/T2)*cos(theta)
12:     P_1(t_idle; phi2=pi/2) = (1 - A * exp(-t/T2) * sin(2*pi*df*t + theta0)) / 2  -> s_Y = -A*exp(-t/T2)*sin(theta)
13:   Therefore:
14:     Z(t) = s_X(t) - 1j * s_Y(t) = A * exp(-t/T2) * exp(+1j * (2*pi*df*t + theta0))
15:   so freq_ghz = f_drive_ghz + df.
16: """
17: 
18: from __future__ import annotations
19: 
20: import math
21: from typing import Any, Callable, Sequence
22: 
23: import numpy as np
24: 
25: 
26: # ---------------------------------------------------------------------------
27: # Pure-NumPy nonlinear least squares (projected Levenberg-Marquardt)
28: # ---------------------------------------------------------------------------
29: 
30: 
31: def _wrap_pi(angle: float | np.ndarray) -> float | np.ndarray:
32:     """Wrap angle(s) into (-pi, pi]."""
33:     wrapped = (np.asarray(angle) + math.pi) % (2.0 * math.pi) - math.pi
34:     if np.ndim(wrapped) == 0:
35:         val = float(wrapped)
36:         return math.pi if val == -math.pi else val
37:     return np.where(wrapped == -math.pi, math.pi, wrapped)
38: 
39: 
40: def _lm_fit(
41:     residual_and_jac: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]],
42:     p0: np.ndarray,
43:     lower: np.ndarray,
44:     upper: np.ndarray,
45:  
<truncated 30361 bytes>
t = vc - vc_mean[:, None]
755:     vs_t = vs - vs_mean[:, None]
756: 
757:     # Exact 2x2 weighted normal equations for (a_c, a_s) at every df on the grid
758:     g11 = np.sum(vc_t * vc_t * w_xy[None, :], axis=1)
759:     g22 = np.sum(vs_t * vs_t * w_xy[None, :], axis=1)
760:     g12 = np.sum(vc_t * vs_t * w_xy[None, :], axis=1)
761:     r1 = vc_t @ wy_tilde
762:     r2 = vs_t @ wy_tilde
763: 
764:     det = np.maximum(g11 * g22 - g12 * g12, 1e-18)
765:     ac_grid = (g22 * r1 - g12 * r2) / det
766:     as_grid = (-g12 * r1 + g11 * r2) / det
767:     # Reduction in weighted SSE = r1*ac + r2*as
768:     explained = ac_grid * r1 + as_grid * r2
769:     best_mf_idx = int(np.argmax(explained))
770: 
771:     df_mf = float(df_grid[best_mf_idx])
772:     ac_mf = float(ac_grid[best_mf_idx])
773:     as_mf = float(as_grid[best_mf_idx])
774:     b0_mf = float(
775:         np.clip(
776:             y_mean - ac_mf * float(vc_mean[best_mf_idx]) - as_mf * float(vs_mean[best_mf_idx]),
777:             -0.95,
778:             0.95,
779:         )
780:     )
781:     a_mf = float(np.clip(math.hypot(ac_mf, as_mf), 0.02, 1.5))
782:     th0_mf = float(_wrap_pi(math.atan2(as_mf, ac_mf)))
783: 
784:     # Multi-scale sequential phase unwrapping on DC-removed signal (diagnostic + secondary seed)
785:     Z_dc_removed = (s_x - b0_mf) - 1j * (s_y - b0_mf)
786:     df_unwrap, th0_unwrap, unwrapped_phases, valid_indices = _unwrap_multiscale_phase(
787:         t_ns, Z_dc_removed, se_avg
788:     )
789:     th0_unwrap = float(_wrap_pi(th0_unwrap))
790: 
791:     # 3. Joint nonlinear LM fit in well-conditioned O(1) natural units:
792:     #    p = [df_mhz, th0_rad, A, gamma2_per_us, b0], with t_us = t_ns / 1000.0
793:     #    and T2* (us) = 1 / gamma2_per_us.
794:     t_us = t_ns / 1000.0
795:     f_nyq_mhz = f_nyq_ghz * 1000.0
796:     two_pi_t_us = 2.0 * math.pi * t_us
797:     ones = np.ones_like(t_us)
798: 
799:    
... [truncated 119 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:13Z)</summary>

```
Created At: 2026-12-12T14:41:13+01:00
Completed At: 2026-12-12T14:41:13+01:00
Showing lines 801-1174 of 1174
801:             float(p[0]),
802:             float(p[1]),
803:             float(p[2]),
804:             float(p[3]),
805:             float(p[4]),
806:         )
807:         env = np.exp(-gam_v * t_us)
808:         ang = two_pi_t_us * df_m + th0_v
809:         cos_a = np.cos(ang)
810:         sin_a = np.sin(ang)
811: 
812:         pred_x = b0_v + a_v * env * cos_a
813:         pred_y = b0_v - a_v * env * sin_a
814: 
815:         rx = (pred_x - s_x) / se_x
816:         ry = (pred_y - s_y) / se_y
817:         r = np.concatenate([rx, ry])
818: 
819:         # Analytical derivatives w.r.t. [df_mhz, th0_rad, A, gamma2_per_us, b0]
820:         dpx_ddf = -a_v * env * sin_a * two_pi_t_us
821:         dpx_dth0 = -a_v * env * sin_a
822:         dpx_da = env * cos_a
823:         dpx_dgam = -a_v * t_us * env * cos_a
824: 
825:         dpy_ddf = -a_v * env * cos_a * two_pi_t_us
826:         dpy_dth0 = -a_v * env * cos_a
827:         dpy_da = -env * sin_a
828:         dpy_dgam = a_v * t_us * env * sin_a
829: 
830:         Jx = np.column_stack([dpx_ddf, dpx_dth0, dpx_da, dpx_dgam, ones]) / se_x[:, None]
831:         Jy = np.column_stack([dpy_ddf, dpy_dth0, dpy_da, dpy_dgam, ones]) / se_y[:, None]
832:         J = np.vstack([Jx, Jy])
833:         return r, J
834: 
835:     gamma2_min = 1.0 / 500.0  # T2 <= 500 us
836:     gamma2_max = 1.0 / 0.02   # T2 >= 0.02 us (20 ns)
837:     gamma2_init = float(np.clip(1000.0 / t2_init, gamma2_min, gamma2_max))
838: 
839:     lower = np.array([-f_nyq_mhz, -4.0 * math.pi, 0.02, gamma2_min, -0.95], dtype=float)
840:     upper = np.array([f_nyq_mhz, 4.0 * math.pi, 1.5, gamma2_max, 0.95], dtype=float)
841: 
842:     candidates = [
843:         np.array([df_mf * 1000.0, th0_mf, a_mf, gamma2_init, b0_mf], dtype=float),
844:     ]
845:     if -f_nyq_ghz <= df_unwrap <= f_nyq_ghz:
846:         candidates.append(
847:             np.array([df_unwrap * 1000.0, th0_unwrap, a_mf, gamma2_init
<truncated 12204 bytes>
e]
1128:         )
1129:         return r, J
1130: 
1131:     lower = np.array([0.0, -0.1, 0.1], dtype=float)
1132:     upper = np.array([1.2, 0.5, 1000.0], dtype=float)
1133:     p_opt, r_opt, J_opt, _ = _lm_fit(_res_and_jac, best_p0, lower, upper)
1134:     errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=is_weighted)
1135: 
1136:     A_opt, B_opt, t1_opt = float(p_opt[0]), float(p_opt[1]), float(p_opt[2])
1137:     t1_err = float(errs[2])
1138: 
1139:     pred = A_opt * np.exp(-t_us / t1_opt) + B_opt
1140:     rmse = float(math.sqrt(np.mean((pred - y) ** 2)))
1141:     ss_res = float(np.sum((pred - y) ** 2))
1142:     ss_tot = float(np.sum((y - np.mean(y)) ** 2))
1143:     r_squared = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 0.0
1144: 
1145:     anomalies: list[str] = []
1146:     if B_opt > 0.12:
1147:         anomalies.append(f"elevated_t1_offset (B={B_opt:.3f}): possible thermal equilibrium or pumping")
1148:     if rmse > 0.08:
1149:         anomalies.append(f"high_t1_rmse ({rmse:.3f}): possible non-exponential decay or leakage")
1150:     t_max_us = float(np.max(t_us))
1151:     if t1_opt > 3.0 * max(t_max_us, 1.0):
1152:         anomalies.append(f"t1_exceeds_window (T1={t1_opt:.1f} us > 3x max_idle={t_max_us:.1f} us)")
1153: 
1154:     order = np.argsort(t_us)
1155:     y_ord = y[order]
1156:     se_ord = se[order]
1157:     for k in range(n - 1):
1158:         jump = float(y_ord[k + 1] - y_ord[k])
1159:         thresh = max(0.15, 3.0 * math.sqrt(float(se_ord[k] ** 2 + se_ord[k + 1] ** 2)))
1160:         if jump > thresh:
1161:             anomalies.append(
1162:                 f"non_monotonic_t1_revival (+{jump:.2f} at t={t_us[order[k + 1]]:.1f} us): possible swap/coupling"
1163:             )
1164:             break
1165: 
1166:     return {
1167:         "t1_us": t1_opt,
1168:         "t1_err_us": t1_err,
1169:         "amplitude": A_opt,
1170:         "offset": B_opt,
1
... [truncated 121 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:13Z)</summary>

```
Created At: 2026-12-12T14:41:13+01:00
Completed At: 2026-12-12T14:41:13+01:00
Showing lines 1-301 of 301
1: """Shared calibration state, budget guard, and pulse builders for Phase 1 step modules."""
2: 
3: from __future__ import annotations
4: 
5: import datetime as _dt
6: import sys
7: from pathlib import Path
8: from typing import Any, Sequence
9: 
10: from qhack_client import ConnectionLost, Result, pulse
11: 
12: from phase1.storage import load_sweep, sanitize_for_json, save_json_atomic
13: 
14: DEFAULT_PULSE_NS = 40.0
15: BASELINE_SHOTS = 300
16: SWEEP_SHOTS = 100
17: MAX_SIM_SECONDS_LIMIT = 120.0
18: ALL_STEPS = (0, 1, 2, 3, 4, 5, 6)
19: 
20: 
21: class BudgetExceededError(RuntimeError):
22:     """Raised before sending a charged query that would exceed --max-q."""
23: 
24: 
25: def clamp_amp(amp: float, lo: float = 0.005, hi: float = 1.0) -> float:
26:     """Clamp hardware drive amplitude safely inside (0, 1]."""
27:     return float(max(lo, min(hi, float(amp))))
28: 
29: 
30: def extract_q0(pricing: dict[str, Any]) -> float:
31:     """Extract Q0 efficiency constant from dev.pricing()."""
32:     for key in ("Q0", "q0", "efficiency_q0"):
33:         val = pricing.get(key)
34:         if isinstance(val, (int, float)) and val > 0:
35:             return float(val)
36:     return 600.0
37: 
38: 
39: def efficiency_from_q(q_total: float, q0: float) -> float:
40:     """Compute efficiency = 1 / (1 + Q / Q0)."""
41:     return 1.0 / (1.0 + max(0.0, float(q_total)) / max(float(q0), 1e-9))
42: 
43: 
44: def build_parallel_pulses(
45:     qubits: Sequence[int],
46:     amps: dict[int, float],
47:     freqs_ghz: dict[int, float],
48:     duration_ns: float = DEFAULT_PULSE_NS,
49:     phase_rad: float = 0.0,
50: ) -> list[dict[str, Any]]:
51:     """Build sequential single-qubit Gaussian pulses across all target qubits."""
52:     return [
53:         pulse(
54:             int(q),
55:             amplitude=clamp_amp(amps[int(q)]),
56:             frequency_ghz=float(freqs_ghz[int(q)]),
57:             duration_ns=
<truncated 9447 bytes>
ey:
260:                 discovery_draft[f"q{q}.freq_ghz"] = {
261:                     "value": float(ramsey["freq_ghz"]),
262:                     "uncertainty": max(float(ramsey["freq_err_ghz"]), 1e-6),
263:                 }
264:                 discovery_draft[f"q{q}.t2_us"] = {
265:                     "value": float(ramsey["t2_us"]),
266:                     "uncertainty": max(float(ramsey["t2_err_us"]), 0.05),
267:                 }
268:             if t1:
269:                 discovery_draft[f"q{q}.t1_us"] = {
270:                     "value": float(t1["t1_us"]),
271:                     "uncertainty": max(float(t1["t1_err_us"]), 0.1),
272:                 }
273: 
274:         eff = (
275:             efficiency_from_q(self.last_query_cost_total, self.q0)
276:             if self.last_query_cost_total is not None
277:             else None
278:         )
279:         return sanitize_for_json(
280:             {
281:                 "phase": "phase1",
282:                 "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
283:                 "output_dir": str(self.output_dir),
284:                 "completed_steps": list(self.completed_steps),
285:                 "aborted_reason": aborted_reason,
286:                 "query_numbers": sorted(self.query_numbers),
287:                 "cost_summary": {
288:                     "spent_this_run_q": round(self.spent_this_run_q, 6),
289:                     "query_cost_total": self.last_query_cost_total,
290:                     "q0": self.q0,
291:                     "efficiency": eff,
292:                     "max_q_guard": self.max_q,
293:                 },
294:                 "qubits": qubits_summary,
295:                 "discovery_estimates_draft": discovery_draft,
296:             }
297:         )
298: 
299:     def save_summary(self, *, aborted_reason: str | None = None) -> Path:
300:         summary = self.build_summa
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:13Z)</summary>

```
Created At: 2026-12-12T14:41:13+01:00
Completed At: 2026-12-12T14:41:13+01:00
Showing lines 1-559 of 559
1: #!/usr/bin/env python3
2: """Phase 1 Core Single-Qubit Calibration CLI for Artifact X-5 (The Alien Quantum Chip).
3: 
4: Orchestrates the per-step modules in `phase1/steps/` and writes per-step outputs under
5: `results/phase1/run_YYYYMMDD_HHMMSS/` (or `--output-dir`):
6:   Step 0: `phase1/steps/step0_recon.py`        -> `step0_recon/device_info.json`
7:   Step 1: `phase1/steps/step1_ground.py`       -> `step1_ground/ground_baseline.json`
8:   Step 2: `phase1/steps/step2_rabi_coarse.py`  -> `step2_rabi_coarse/rabi_coarse.json`
9:                                                   (+ `freq_search_q<k>.json`, `rabi_reprobe.json` if 2b triggers)
10:   Step 3: `phase1/steps/step3_excited.py`      -> `step3_excited/excited_baseline.json`
11:   Step 4: `phase1/steps/step4_ramsey.py`       -> `step4_ramsey/ramsey_x.json`, `ramsey_y.json`
12:   Step 5: `phase1/steps/step5_rabi_refined.py` -> `step5_rabi_refined/rabi_refined.json`
13:   Step 6: `phase1/steps/step6_t1.py`           -> `step6_t1/t1_decay.json`
14:   Summary                                      -> `phase1_summary.json`
15: 
16: Run `--dry-run` (or `--dry`) first (100% free, 0 Q) to inspect exact server quotes and sim times.
17: """
18: 
19: from __future__ import annotations
20: 
21: import argparse
22: import datetime as _dt
23: import os
24: import sys
25: from pathlib import Path
26: from typing import Any, Sequence
27: 
28: # Allow running directly as `python phase1/run_phase1.py` or `python -m phase1.run_phase1`
29: REPO_ROOT = Path(__file__).resolve().parent.parent
30: if str(REPO_ROOT) not in sys.path:
31:     sys.path.insert(0, str(REPO_ROOT))
32: 
33: # Optionally load .env from repo root (never log or expose secrets)
34: try:
35:     from dotenv import load_dotenv
36: 
37:     load_dotenv(REPO_ROOT / ".env")
38: except ImportError:
39:     pass
40: 
41: # Ensure macOS Python trusts HTTPS certificates when run standalone
42: if not os.environ.g
<truncated 18473 bytes>
first and confirm before spending any Q
503:     dry_info = run_dry_run(
504:         dev,
505:         args.steps,
506:         output_dir,
507:         args.max_q,
508:         pulse_ns=args.pulse_duration_ns,
509:         resume_dir=resume_dir,
510:     )
511:     nominal_cost = float(dry_info["plan"]["total_cost_q"])
512:     if nominal_cost > args.max_q + 1e-9:
513:         print(
514:             f"Aborting: nominal cost {nominal_cost:.4f} Q exceeds --max-q {args.max_q:.4f} Q.",
515:             file=sys.stderr,
516:         )
517:         return 2
518: 
519:     max_single_sec = dry_info["plan"]["max_single_query_seconds"]
520:     if max_single_sec is not None and max_single_sec >= MAX_SIM_SECONDS_LIMIT:
521:         print(
522:             f"Aborting: max single-query sim time {max_single_sec:.2f} s >= "
523:             f"{MAX_SIM_SECONDS_LIMIT:.0f} s server limit.",
524:             file=sys.stderr,
525:         )
526:         return 2
527: 
528:     if not args.yes:
529:         try:
530:             answer = input("Proceed with LIVE execution (charged)? [y/N]: ").strip().lower()
531:         except EOFError:
532:             answer = ""
533:         if answer not in ("y", "yes"):
534:             print("Aborted by user. 0 Q spent.")
535:             return 0
536: 
537:     runner = Phase1Runner(
538:         dev,
539:         output_dir,
540:         resume_dir=resume_dir,
541:         max_q=args.max_q,
542:         pulse_ns=args.pulse_duration_ns,
543:     )
544:     runner.execute(args.steps)
545:     return 0
546: 
547: 
548: if __name__ == "__main__":
549:     try:
550:         sys.exit(main())
551:     except BudgetExceededError as exc:
552:         print(f"Budget guard triggered: {exc}", file=sys.stderr)
553:         sys.exit(2)
554:     except ConnectionLost as exc:
555:         print(f"ConnectionLost: {exc}", file=sys.stderr)
556:         sys.exit(3)
557:     except QHackEr
... [truncated 121 chars]
```

</details>

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step0_recon.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step1_ground.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step2_rabi_coarse.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step3_excited.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step4_ramsey.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step5_rabi_refined.py\""
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step6_t1.py\""
}
```

<details><summary>GENERIC (2026-12-12T13:41:26Z)</summary>

```
Created At: 2026-12-12T14:41:26+01:00
Completed At: 2026-12-12T14:41:28+01:00
Showing lines 1-72 of 72
1: """Phase 1 Step 0: Free device reconnaissance (`dev.info()` -> `step0_recon/device_info.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any
7: 
8: from phase1.context import (
9:     DEFAULT_PULSE_NS,
10:     Phase1Context,
11:     exists_artifact,
12:     extract_qubits_and_approx_freqs,
13: )
14: from phase1.storage import load_device_info, save_device_info
15: 
16: STEP_ID = 0
17: STEP_NAME = "step0_recon"
18: STEP_LABEL = "Device info (free)"
19: DEVICE_INFO_REL = f"{STEP_NAME}/device_info.json"
20: REL_PATHS = (DEVICE_INFO_REL,)
21: 
22: 
23: def build_dry_run_specs(
24:     info: dict[str, Any],
25:     *,
26:     pulse_ns: float = DEFAULT_PULSE_NS,
27:     resume_dir: Path | None = None,
28: ) -> dict[str, Any]:
29:     """Build free dry-run specification for Step 0 (0 charged queries)."""
30:     del pulse_ns
31:     qubits, _ = extract_qubits_and_approx_freqs(info)
32:     done = 1 if exists_artifact(resume_dir, DEVICE_INFO_REL) else 0
33:     return {
34:         "step": str(STEP_ID),
35:         "name": STEP_NAME,
36:         "label": STEP_LABEL,
37:         "shots": 0,
38:         "measure": qubits,
39:         "ops_list": [],
40:         "skipped_queries": done,
41:         "files": list(REL_PATHS),
42:         "is_free_step": True,
43:     }
44: 
45: 
46: def has_saved_artifacts(ctx: Phase1Context) -> bool:
47:     return ctx.find_resume_file(DEVICE_INFO_REL) is not None
48: 
49: 
50: def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
51:     """Fetch (or resume) public chip info and initialize qubit frequency/amplitude maps."""
52:     del allow_live  # Step 0 (dev.info) is always free
53:     existing = ctx.find_resume_file(DEVICE_INFO_REL)
54:     if existing is not None:
55:         info = load_device_info(existing)
56:         print(f"[Step 0] Loaded device_info from {existing}")
57:     else:
58:         info = ctx.dev.info()
59:         out_path = save_device_info(ctx.step_output_path(DEVICE_INFO_REL), info)
60:         print(f"[Step 0] Saved device_info to {out_path}")
61: 
62:     qubits, approx_freqs = extract_qubits_and_approx_freqs(info)
63:     ctx.info = info
64:     ctx.qubits = qubits
65:     ctx.approx_freqs = dict(approx_freqs)
66:     ctx.working_freqs = dict(approx_freqs)
67:     ctx.calibrated_freqs = dict(approx_freqs)
68:     ctx.pi_amp_coarse = {q: 0.4 for q in qubits}
69:     ctx.pi_amp = {q: 0.4 for q in qubits}
70:     ctx.pi2_amp = {q: 0.2 for q in qubits}
71:     ctx.mark_step_completed("0")
72:     return {"info": info, "qubits": qubits}
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:27Z)</summary>

```
Created At: 2026-12-12T14:41:27+01:00
Completed At: 2026-12-12T14:41:28+01:00
Showing lines 1-85 of 85
1: """Phase 1 Step 1: |0> ground-state readout baseline (`step1_ground/ground_baseline.json`)."""
2: 
3: from __future__ import annotations
4: 
5: import math
6: from pathlib import Path
7: from typing import Any
8: 
9: import numpy as np
10: 
11: from phase1.context import (
12:     BASELINE_SHOTS,
13:     DEFAULT_PULSE_NS,
14:     Phase1Context,
15:     exists_artifact,
16:     extract_qubits_and_approx_freqs,
17: )
18: from phase1.storage import load_experiment, save_single_experiment
19: 
20: STEP_ID = 1
21: STEP_NAME = "step1_ground"
22: STEP_LABEL = "|0> baseline"
23: GROUND_REL = f"{STEP_NAME}/ground_baseline.json"
24: REL_PATHS = (GROUND_REL,)
25: 
26: 
27: def build_dry_run_specs(
28:     info: dict[str, Any],
29:     *,
30:     pulse_ns: float = DEFAULT_PULSE_NS,
31:     resume_dir: Path | None = None,
32: ) -> dict[str, Any]:
33:     """Build free dry-run quote specification for Step 1."""
34:     del pulse_ns
35:     qubits, _ = extract_qubits_and_approx_freqs(info)
36:     done = 1 if exists_artifact(resume_dir, GROUND_REL) else 0
37:     return {
38:         "step": str(STEP_ID),
39:         "name": STEP_NAME,
40:         "label": STEP_LABEL,
41:         "shots": BASELINE_SHOTS,
42:         "measure": qubits,
43:         "ops_list": [] if done else [[]],
44:         "skipped_queries": done,
45:         "files": list(REL_PATHS),
46:     }
47: 
48: 
49: def has_saved_artifacts(ctx: Phase1Context) -> bool:
50:     return ctx.find_resume_file(GROUND_REL) is not None
51: 
52: 
53: def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
54:     """Measure |0> IQ clouds across all qubits (300 shots) and compute per-qubit centers/spreads."""
55:     existing = ctx.find_resume_file(GROUND_REL)
56:     if existing is not None:
57:         loaded = load_experiment(existing)
58:         res = loaded["result"]
59:         ctx.record_query_number(res.query_number)
60:         print(f"[Step 1] Resumed |0> baseline from {existing} (query #{res.query_number})")
61:     else:
62:         if not allow_live:
63:             raise RuntimeError(
64:                 f"Prerequisite Step 1 ({GROUND_REL}) is missing; cannot execute in read-only mode."
65:             )
66:         ops: list[dict[str, Any]] = []
67:         res = ctx.guarded_run(ops, ctx.qubits, BASELINE_SHOTS)
68:         out_path = save_single_experiment(
69:             ctx.step_output_path(GROUND_REL),
70:             res,
71:             ops,
72:             metadata={"step": STEP_ID, "label": "ground_baseline", "shots": BASELINE_SHOTS},
73:         )
74:         print(f"[Step 1] Saved |0> baseline to {out_path}")
75: 
76:     ctx.res_ground = res
77:     for q in ctx.qubits:
78:         z0 = res[q]
79:         ctx.c0[q] = complex(np.mean(z0))
80:         var_i = float(np.var(z0.real, ddof=1)) if len(z0) > 1 else 0.0
81:         var_q = float(np.var(z0.imag, ddof=1)) if len(z0) > 1 else 0.0
82:         ctx.sigma0[q] = math.sqrt(max(0.5 * (var_i + var_q), 0.0))
83: 
84:     ctx.mark_step_completed("1")
85:     return {"result": res, "c0": dict(ctx.c0), "sigma0": dict(ctx.sigma0)}
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:27Z)</summary>

```
Created At: 2026-12-12T14:41:27+01:00
Completed At: 2026-12-12T14:41:28+01:00
Showing lines 1-267 of 267
1: """Phase 1 Step 2 (+ adaptive Step 2b): Coarse parallel Rabi & conditional frequency search.
2: 
3: Saves under `step2_rabi_coarse/`:
4: - `step2_rabi_coarse/rabi_coarse.json`
5: - `step2_rabi_coarse/freq_search_q<k>.json` (only if qubit k is flagged `is_flat`)
6: - `step2_rabi_coarse/rabi_reprobe.json` (only if Step 2b re-centered any flat qubit)
7: """
8: 
9: from __future__ import annotations
10: 
11: from pathlib import Path
12: from typing import Any
13: 
14: import numpy as np
15: 
16: from qhack_client import Result, pulse
17: 
18: from phase1.analysis import fit_freq_peak, fit_rabi_cosine
19: from phase1.context import (
20:     DEFAULT_PULSE_NS,
21:     SWEEP_SHOTS,
22:     Phase1Context,
23:     build_parallel_pulses,
24:     completed_sweep_count,
25:     extract_qubits_and_approx_freqs,
26: )
27: from phase1.storage import load_sweep, make_sweep_point, save_sweep
28: 
29: STEP_ID = 2
30: STEP_NAME = "step2_rabi_coarse"
31: STEP_LABEL = "Coarse parallel Rabi"
32: RABI_COARSE_REL = f"{STEP_NAME}/rabi_coarse.json"
33: RABI_REPROBE_REL = f"{STEP_NAME}/rabi_reprobe.json"
34: REL_PATHS = (RABI_COARSE_REL,)
35: 
36: COARSE_RABI_AMPS = [float(x) for x in np.linspace(0.125, 1.0, 8)]
37: FREQ_SEARCH_OFFSETS_GHZ = [float(x) for x in np.linspace(-0.10, 0.10, 11)]
38: FREQ_SEARCH_AMP = 0.5
39: REPROBE_RABI_AMPS = [0.20, 0.45, 0.70, 0.95]
40: 
41: 
42: def freq_search_rel(qubit: int) -> str:
43:     return f"{STEP_NAME}/freq_search_q{int(qubit)}.json"
44: 
45: 
46: def build_dry_run_specs(
47:     info: dict[str, Any],
48:     *,
49:     pulse_ns: float = DEFAULT_PULSE_NS,
50:     resume_dir: Path | None = None,
51: ) -> dict[str, Any]:
52:     """Build free dry-run quote specification for Step 2 (plus representative Step 2b op)."""
53:     qubits, freqs = extract_qubits_and_approx_freqs(info)
54:     done = min(completed_sweep_count(resume_dir, RABI_COARSE_REL), len(COARSE_RABI_AMPS))
55:     ops_list = [
56
<truncated 7540 bytes>
20:         "step": STEP_ID,
221:         "label": "rabi_coarse",
222:         "pulse_duration_ns": ctx.pulse_ns,
223:         "drive_frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
224:         "planned_amplitudes": COARSE_RABI_AMPS,
225:     }
226: 
227:     for idx in range(len(points), len(COARSE_RABI_AMPS)):
228:         amp = COARSE_RABI_AMPS[idx]
229:         ops = build_parallel_pulses(
230:             ctx.qubits,
231:             {q: amp for q in ctx.qubits},
232:             ctx.working_freqs,
233:             duration_ns=ctx.pulse_ns,
234:         )
235:         res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
236:         points.append(make_sweep_point(amp, res, ops))
237:         results_list.append(res)
238:         save_sweep(out_path, "amplitudes", COARSE_RABI_AMPS, points, metadata=meta)
239: 
240:     flat_qubits: list[int] = []
241:     for q in ctx.qubits:
242:         iq_means = [complex(np.mean(r[q])) for r in results_list]
243:         fit = fit_rabi_cosine(
244:             COARSE_RABI_AMPS,
245:             iq_means,
246:             iq0_center=ctx.c0.get(q),
247:             sigma0=ctx.sigma0.get(q),
248:             shots=SWEEP_SHOTS,
249:         )
250:         ctx.rabi_coarse_fits[q] = fit
251:         ctx.pi_amp_coarse[q] = float(fit["pi_amp"])
252:         ctx.pi_amp[q] = float(fit["pi_amp"])
253:         ctx.pi2_amp[q] = float(fit["pi2_amp"])
254:         if fit["is_flat"]:
255:             flat_qubits.append(q)
256:         print(
257:             f"  q{q}: coarse pi_amp={fit['pi_amp']:.4f}, pi2_amp={fit['pi2_amp']:.4f}, "
258:             f"contrast_snr={fit['contrast_snr']:.1f}, is_flat={fit['is_flat']}"
259:         )
260: 
261:     ctx.mark_step_completed("2")
262: 
263:     if flat_qubits:
264:         print(f"[Step 2b] Flat Rabi detected on qubits {flat_qubits}; running adaptive frequency search.")
265:         _run_step_2b(ctx, fl
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:27Z)</summary>

```
Created At: 2026-12-12T14:41:27+01:00
Completed At: 2026-12-12T14:41:28+01:00
Showing lines 1-97 of 97
1: """Phase 1 Step 3: |1> excited-state baseline & 2D Gaussian IQ classifiers (`step3_excited/excited_baseline.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any
7: 
8: from phase1.analysis import fit_iq_classifier
9: from phase1.context import (
10:     BASELINE_SHOTS,
11:     DEFAULT_PULSE_NS,
12:     Phase1Context,
13:     build_parallel_pulses,
14:     exists_artifact,
15:     extract_qubits_and_approx_freqs,
16: )
17: from phase1.storage import load_experiment, save_single_experiment
18: 
19: STEP_ID = 3
20: STEP_NAME = "step3_excited"
21: STEP_LABEL = "|1> baseline"
22: EXCITED_REL = f"{STEP_NAME}/excited_baseline.json"
23: REL_PATHS = (EXCITED_REL,)
24: 
25: 
26: def build_dry_run_specs(
27:     info: dict[str, Any],
28:     *,
29:     pulse_ns: float = DEFAULT_PULSE_NS,
30:     resume_dir: Path | None = None,
31: ) -> dict[str, Any]:
32:     """Build free dry-run quote specification for Step 3."""
33:     qubits, freqs = extract_qubits_and_approx_freqs(info)
34:     done = 1 if exists_artifact(resume_dir, EXCITED_REL) else 0
35:     nom_pi = {q: 0.4 for q in qubits}
36:     ops_list = [] if done else [build_parallel_pulses(qubits, nom_pi, freqs, duration_ns=pulse_ns)]
37:     return {
38:         "step": str(STEP_ID),
39:         "name": STEP_NAME,
40:         "label": STEP_LABEL,
41:         "shots": BASELINE_SHOTS,
42:         "measure": qubits,
43:         "ops_list": ops_list,
44:         "skipped_queries": done,
45:         "files": list(REL_PATHS),
46:     }
47: 
48: 
49: def has_saved_artifacts(ctx: Phase1Context) -> bool:
50:     return ctx.find_resume_file(EXCITED_REL) is not None
51: 
52: 
53: def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
54:     """Run (or resume) |1> baseline with coarse pi-pulses and fit per-qubit IQ classifiers."""
55:     if ctx.res_ground is None:
56:         raise RuntimeError("Step 3 requires Step 1 (|0> baseline) results.")
57: 
58:     existing = ctx.find_resume_file(EXCITED_REL)
59:     if existing is not None:
60:         loaded = load_experiment(existing)
61:         res = loaded["result"]
62:         ctx.record_query_number(res.query_number)
63:         print(f"[Step 3] Resumed |1> baseline from {existing} (query #{res.query_number})")
64:     else:
65:         if not allow_live:
66:             raise RuntimeError(
67:                 f"Prerequisite Step 3 ({EXCITED_REL}) is missing; cannot execute in read-only mode."
68:             )
69:         ops = build_parallel_pulses(
70:             ctx.qubits, ctx.pi_amp, ctx.working_freqs, duration_ns=ctx.pulse_ns
71:         )
72:         res = ctx.guarded_run(ops, ctx.qubits, BASELINE_SHOTS)
73:         out_path = save_single_experiment(
74:             ctx.step_output_path(EXCITED_REL),
75:             res,
76:             ops,
77:             metadata={
78:                 "step": STEP_ID,
79:                 "label": "excited_baseline",
80:                 "shots": BASELINE_SHOTS,
81:                 "pi_amps": {str(q): ctx.pi_amp[q] for q in ctx.qubits},
82:                 "frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
83:             },
84:         )
85:         print(f"[Step 3] Saved |1> baseline to {out_path}")
86: 
87:     ctx.res_excited = res
88:     for q in ctx.qubits:
89:         clf = fit_iq_classifier(ctx.res_ground[q], ctx.res_excited[q])
90:         ctx.iq_classifiers[q] = clf
91:         print(
92:             f"  q{q} IQ classifier: SNR={clf['snr']:.2f}, sep={clf['sep']:.4f}, "
93:             f"sigma={clf['sigma']:.4f}, elong=({clf['elongation_0']:.2f}, {clf['elongation_1']:.2f})"
94:         )
95: 
96:     ctx.mark_step_completed("3")
97:     return {"result": res, "iq_classifiers": dict(ctx.iq_classifiers)}
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:27Z)</summary>

```
Created At: 2026-12-12T14:41:27+01:00
Completed At: 2026-12-12T14:41:28+01:00
Showing lines 1-176 of 176
1: """Phase 1 Step 4: Anti-aliased quadrature Ramsey (`step4_ramsey/ramsey_x.json`, `ramsey_y.json`)."""
2: 
3: from __future__ import annotations
4: 
5: import math
6: from pathlib import Path
7: from typing import Any, Sequence
8: 
9: from qhack_client import Result, idle
10: 
11: from phase1.analysis import classify_iq, fit_quadrature_ramsey
12: from phase1.context import (
13:     DEFAULT_PULSE_NS,
14:     SWEEP_SHOTS,
15:     Phase1Context,
16:     build_parallel_pulses,
17:     completed_sweep_count,
18:     extract_qubits_and_approx_freqs,
19: )
20: from phase1.storage import load_sweep, make_sweep_point, save_sweep
21: 
22: STEP_ID = 4
23: STEP_NAME = "step4_ramsey"
24: STEP_LABEL = "Quadrature Ramsey (X+Y)"
25: RAMSEY_X_REL = f"{STEP_NAME}/ramsey_x.json"
26: RAMSEY_Y_REL = f"{STEP_NAME}/ramsey_y.json"
27: REL_PATHS = (RAMSEY_X_REL, RAMSEY_Y_REL)
28: 
29: RAMSEY_IDLE_NS = [0.0, 10.0, 40.0, 180.0, 900.0, 4500.0]
30: 
31: 
32: def build_ramsey_ops(
33:     qubits: Sequence[int],
34:     pi2_amps: dict[int, float],
35:     freqs_ghz: dict[int, float],
36:     t_idle_ns: float,
37:     phase2_rad: float,
38:     duration_ns: float = DEFAULT_PULSE_NS,
39: ) -> list[dict[str, Any]]:
40:     """Build parallel 5-qubit quadrature Ramsey sequence (Handout §3.2).
41: 
42:     Every qubit is pulsed in the same order in both layers so all qubits experience
43:     the identical start-to-start spacing `len(qubits)*duration_ns + t_idle_ns`.
44:     Never emits idle(0).
45:     """
46:     ops = build_parallel_pulses(qubits, pi2_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=0.0)
47:     if t_idle_ns > 0.0:
48:         ops.append(idle(float(t_idle_ns)))
49:     ops.extend(
50:         build_parallel_pulses(
51:             qubits, pi2_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=float(phase2_rad)
52:         )
53:     )
54:     return ops
55: 
56: 
57: def build_dry_run_specs(
58:     info: dict[str, Any]
<truncated 3067 bytes>
ion_ns": ctx.pulse_ns,
132:             "drive_frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
133:             "pi2_amps": {str(q): ctx.pi2_amp[q] for q in ctx.qubits},
134:             "planned_durations_ns": RAMSEY_IDLE_NS,
135:         }
136: 
137:         for idx in range(len(points), len(RAMSEY_IDLE_NS)):
138:             t_idle = RAMSEY_IDLE_NS[idx]
139:             ops = build_ramsey_ops(
140:                 ctx.qubits,
141:                 ctx.pi2_amp,
142:                 ctx.working_freqs,
143:                 t_idle,
144:                 phase2,
145:                 duration_ns=ctx.pulse_ns,
146:             )
147:             res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
148:             points.append(make_sweep_point(t_idle, res, ops))
149:             results_list.append(res)
150:             save_sweep(out_path, "durations_ns", RAMSEY_IDLE_NS, points, metadata=meta)
151: 
152:         quad_results[quad_label] = results_list
153: 
154:     for q in ctx.qubits:
155:         clf = ctx.iq_classifiers[q]
156:         cls_x = [classify_iq(r[q], clf) for r in quad_results["X"]]
157:         cls_y = [classify_iq(r[q], clf) for r in quad_results["Y"]]
158:         fit = fit_quadrature_ramsey(
159:             RAMSEY_IDLE_NS,
160:             [c["p1"] for c in cls_x],
161:             [c["p1"] for c in cls_y],
162:             ctx.working_freqs[q],
163:             p1_x_se=[c["p1_se"] for c in cls_x],
164:             p1_y_se=[c["p1_se"] for c in cls_y],
165:             shots=SWEEP_SHOTS,
166:         )
167:         ctx.ramsey_fits[q] = fit
168:         ctx.calibrated_freqs[q] = float(fit["freq_ghz"])
169:         ctx.freq_err_ghz[q] = float(fit["freq_err_ghz"])
170:         print(
171:             f"  q{q} Ramsey: df={fit['df_mhz']:+.3f} +- {fit['df_err_mhz']:.3f} MHz, "
172:             f"f_q={fit['freq_ghz']:.6f} GHz, T2*={fit['t2_us']:.2f} +- {fit['t2_err_u
... [truncated 119 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:27Z)</summary>

```
Created At: 2026-12-12T14:41:27+01:00
Completed At: 2026-12-12T14:41:28+01:00
Showing lines 1-193 of 193
1: """Phase 1 Step 5: Resonant Rabi refinement & error-amplified 3pi/5pi (`step5_rabi_refined/rabi_refined.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any, Sequence
7: 
8: from qhack_client import Result, pulse
9: 
10: from phase1.analysis import classify_iq, fit_refined_rabi
11: from phase1.context import (
12:     DEFAULT_PULSE_NS,
13:     SWEEP_SHOTS,
14:     Phase1Context,
15:     clamp_amp,
16:     completed_sweep_count,
17:     extract_qubits_and_approx_freqs,
18: )
19: from phase1.storage import load_sweep, make_sweep_point, save_sweep
20: 
21: STEP_ID = 5
22: STEP_NAME = "step5_rabi_refined"
23: STEP_LABEL = "Refined Rabi (fine+3pi+5pi)"
24: RABI_REFINED_REL = f"{STEP_NAME}/rabi_refined.json"
25: REL_PATHS = (RABI_REFINED_REL,)
26: 
27: REFINED_RABI_AXIS = [0.92, 1.00, 1.08, 3.00, 5.00]
28: REFINED_RABI_COUNTS = [1, 1, 1, 3, 5]
29: REFINED_RABI_SCALES = [0.92, 1.00, 1.08, 1.00, 1.00]
30: 
31: 
32: def compute_refined_rabi_point_amps(
33:     qubits: Sequence[int],
34:     pi_amps: dict[int, float],
35:     point_idx: int,
36: ) -> dict[int, float]:
37:     """Compute safe hardware amplitudes in (0, 1] for each qubit at Step 5 point `point_idx`."""
38:     scale = REFINED_RABI_SCALES[point_idx]
39:     out: dict[int, float] = {}
40:     for q in qubits:
41:         base = clamp_amp(pi_amps[int(q)])
42:         if point_idx < 3 and 1.08 * base > 1.0:
43:             shifted = [0.84, 0.92, 1.00][point_idx]
44:             out[int(q)] = clamp_amp(shifted * base)
45:         else:
46:             out[int(q)] = clamp_amp(scale * base)
47:     return out
48: 
49: 
50: def build_refined_rabi_ops(
51:     qubits: Sequence[int],
52:     point_amps: dict[int, float],
53:     freqs_ghz: dict[int, float],
54:     n_pulses: int,
55:     duration_ns: float = DEFAULT_PULSE_NS,
56: ) -> list[dict[str, Any]]:
57:     """Build Step 5 pulses: back-to-back `n_p
<truncated 4080 bytes>
"planned_amplitudes": REFINED_RABI_AXIS,
149:     }
150: 
151:     for idx in range(len(points), len(REFINED_RABI_COUNTS)):
152:         n_pulses = REFINED_RABI_COUNTS[idx]
153:         x_val = REFINED_RABI_AXIS[idx]
154:         pt_amps = compute_refined_rabi_point_amps(ctx.qubits, init_pi_amps, idx)
155:         ops = build_refined_rabi_ops(
156:             ctx.qubits,
157:             pt_amps,
158:             ctx.calibrated_freqs,
159:             n_pulses=n_pulses,
160:             duration_ns=ctx.pulse_ns,
161:         )
162:         res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
163:         pm = {
164:             "n_pulses": n_pulses,
165:             "scale_factor": REFINED_RABI_SCALES[idx],
166:             "amplitudes_by_qubit": {str(q): pt_amps[q] for q in ctx.qubits},
167:         }
168:         points.append(make_sweep_point(x_val, res, ops, point_meta=pm))
169:         results_list.append(res)
170:         point_amps_history.append(pt_amps)
171:         save_sweep(out_path, "amplitudes", REFINED_RABI_AXIS, points, metadata=meta)
172: 
173:     for q in ctx.qubits:
174:         clf = ctx.iq_classifiers[q]
175:         cls_pts = [classify_iq(r[q], clf) for r in results_list]
176:         amps_q = [point_amps_history[idx][q] for idx in range(len(REFINED_RABI_COUNTS))]
177:         fit = fit_refined_rabi(
178:             REFINED_RABI_COUNTS,
179:             amps_q,
180:             [c["p1"] for c in cls_pts],
181:             init_pi_amp=init_pi_amps[q],
182:             p1_se=[c["p1_se"] for c in cls_pts],
183:         )
184:         ctx.refined_rabi_fits[q] = fit
185:         ctx.pi_amp[q] = float(fit["pi_amp"])
186:         ctx.pi2_amp[q] = float(fit["pi2_amp"])
187:         print(
188:             f"  q{q} Refined Rabi: pi_amp={fit['pi_amp']:.4f} +- {fit['pi_amp_err']:.4f}, "
189:             f"pi2_amp={fit['pi2_amp']:.4f}, contrast={fit['contrast']:.3f}, rmse={fit['rmse'
... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:28Z)</summary>

```
Created At: 2026-12-12T14:41:28+01:00
Completed At: 2026-12-12T14:41:28+01:00
Showing lines 1-136 of 136
1: """Phase 1 Step 6: Parallel T1 energy relaxation decay (`step6_t1/t1_decay.json`)."""
2: 
3: from __future__ import annotations
4: 
5: from pathlib import Path
6: from typing import Any, Sequence
7: 
8: from qhack_client import Result, idle
9: 
10: from phase1.analysis import classify_iq, fit_t1_decay
11: from phase1.context import (
12:     DEFAULT_PULSE_NS,
13:     SWEEP_SHOTS,
14:     Phase1Context,
15:     build_parallel_pulses,
16:     completed_sweep_count,
17:     extract_qubits_and_approx_freqs,
18: )
19: from phase1.storage import load_sweep, make_sweep_point, save_sweep
20: 
21: STEP_ID = 6
22: STEP_NAME = "step6_t1"
23: STEP_LABEL = "Parallel T1 decay"
24: T1_REL = f"{STEP_NAME}/t1_decay.json"
25: REL_PATHS = (T1_REL,)
26: 
27: T1_IDLE_NS = [0.0, 5000.0, 15000.0, 35000.0, 70000.0]
28: 
29: 
30: def build_t1_ops(
31:     qubits: Sequence[int],
32:     pi_amps: dict[int, float],
33:     freqs_ghz: dict[int, float],
34:     t_idle_ns: float,
35:     duration_ns: float = DEFAULT_PULSE_NS,
36: ) -> list[dict[str, Any]]:
37:     """Build Step 6 T1 decay ops: parallel pi-pulses followed by idle(t_idle_ns) if > 0."""
38:     ops = build_parallel_pulses(qubits, pi_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=0.0)
39:     if t_idle_ns > 0.0:
40:         ops.append(idle(float(t_idle_ns)))
41:     return ops
42: 
43: 
44: def build_dry_run_specs(
45:     info: dict[str, Any],
46:     *,
47:     pulse_ns: float = DEFAULT_PULSE_NS,
48:     resume_dir: Path | None = None,
49: ) -> dict[str, Any]:
50:     """Build free dry-run quote specification for Step 6."""
51:     qubits, freqs = extract_qubits_and_approx_freqs(info)
52:     nom_pi = {q: 0.4 for q in qubits}
53:     done = min(completed_sweep_count(resume_dir, T1_REL), len(T1_IDLE_NS))
54:     ops_list = [
55:         build_t1_ops(qubits, nom_pi, freqs, t_idle, duration_ns=pulse_ns)
56:         for t_idle in T1_IDLE_NS[done:]
57:     ]
58:     return
<truncated 1076 bytes>
   for r in results_list:
89:             ctx.record_query_number(r.query_number)
90:         print(f"[Step 6] Resumed {len(points)}/{len(T1_IDLE_NS)} T1 points from {existing}")
91: 
92:     if not allow_live and len(points) < len(T1_IDLE_NS):
93:         raise RuntimeError(
94:             f"Prerequisite Step 6 ({T1_REL}) is incomplete "
95:             f"({len(points)}/{len(T1_IDLE_NS)} points); cannot execute in read-only mode."
96:         )
97: 
98:     meta = {
99:         "step": STEP_ID,
100:         "label": "t1_decay",
101:         "pulse_duration_ns": ctx.pulse_ns,
102:         "calibrated_frequencies_ghz": {str(q): ctx.calibrated_freqs[q] for q in ctx.qubits},
103:         "calibrated_pi_amps": {str(q): ctx.pi_amp[q] for q in ctx.qubits},
104:         "planned_durations_ns": T1_IDLE_NS,
105:     }
106: 
107:     for idx in range(len(points), len(T1_IDLE_NS)):
108:         t_idle = T1_IDLE_NS[idx]
109:         ops = build_t1_ops(
110:             ctx.qubits,
111:             ctx.pi_amp,
112:             ctx.calibrated_freqs,
113:             t_idle,
114:             duration_ns=ctx.pulse_ns,
115:         )
116:         res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
117:         points.append(make_sweep_point(t_idle, res, ops))
118:         results_list.append(res)
119:         save_sweep(out_path, "durations_ns", T1_IDLE_NS, points, metadata=meta)
120: 
121:     for q in ctx.qubits:
122:         clf = ctx.iq_classifiers[q]
123:         cls_pts = [classify_iq(r[q], clf) for r in results_list]
124:         fit = fit_t1_decay(
125:             T1_IDLE_NS,
126:             [c["p1"] for c in cls_pts],
127:             p1_se=[c["p1_se"] for c in cls_pts],
128:         )
129:         ctx.t1_fits[q] = fit
130:         print(
131:             f"  q{q} T1 decay: T1={fit['t1_us']:.2f} +- {fit['t1_err_us']:.2f} us, "
132:             f"A={fit['amplitude']:.3f}, B={fit['offset']:.3f}, rmse={
... [truncated 120 chars]
```

</details>

**Tool call: `read_file`**

```json
{
  "EndLine": "800",
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase1.py\"",
  "StartLine": "1"
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase1.py\"",
  "StartLine": "801"
}
```

**Tool call: `read_file`**

```json
{
  "Path": "\"/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/README.md\""
}
```

<details><summary>GENERIC (2026-12-12T13:41:32Z)</summary>

```
Created At: 2026-12-12T14:41:32+01:00
Completed At: 2026-12-12T14:41:33+01:00
Showing lines 1-757 of 757
1: """Comprehensive synthetic unit tests for Phase 1 Core Single-Qubit Calibration.
2: 
3: NEVER calls live server endpoints; uses pure-NumPy physics simulators and mock Device objects.
4: """
5: 
6: from __future__ import annotations
7: 
8: import json
9: import math
10: import sys
11: import tempfile
12: import unittest
13: from pathlib import Path
14: from typing import Any
15: 
16: import numpy as np
17: 
18: REPO_ROOT = Path(__file__).resolve().parent.parent
19: if str(REPO_ROOT) not in sys.path:
20:     sys.path.insert(0, str(REPO_ROOT))
21: 
22: from dashboard.parser import parse_uploaded_bytes
23: from phase1.analysis import (
24:     classify_iq,
25:     fit_freq_peak,
26:     fit_iq_classifier,
27:     fit_quadrature_ramsey,
28:     fit_rabi_cosine,
29:     fit_refined_rabi,
30:     fit_t1_decay,
31:     project_iq,
32: )
33: from phase1.context import BudgetExceededError, Phase1Context
34: from phase1.run_phase1 import (
35:     Phase1Runner,
36:     main as cli_main,
37:     run_dry_run,
38: )
39: from phase1.steps import STEP_MODULES
40: from phase1.steps.step4_ramsey import RAMSEY_IDLE_NS
41: from phase1.steps.step6_t1 import T1_IDLE_NS
42: from phase1.storage import (
43:     load_device_info,
44:     load_experiment,
45:     load_sweep,
46:     make_sweep_point,
47:     save_device_info,
48:     save_single_experiment,
49:     save_sweep,
50: )
51: from qhack_client import ConnectionLost, Result
52: 
53: 
54: # ---------------------------------------------------------------------------
55: # Exact 2x2 Unitary + Lindblad-like Simulator for Handout §3.2 Verification
56: # ---------------------------------------------------------------------------
57: 
58: 
59: def _matrix_exp_2x2_anti_hermitian(H: np.ndarray, dt: float) -> np.ndarray:
60:     """Exact 2x2 unitary exp(-i * H * dt) for Hermitian 2x2 matrix H via eigendecomposition."""
61:     evals, evecs = np.linalg.eigh(H)
62:     return (evecs 
<truncated 35359 bytes>
isolation(self) -> None:
721:         """Fresh runs (resume_dir=None) ignore pre-existing files; resumed runs prefer output_dir."""
722:         with tempfile.TemporaryDirectory() as tmp:
723:             out_dir = Path(tmp) / "out"
724:             res_dir = Path(tmp) / "res"
725:             (out_dir / "step0_recon").mkdir(parents=True)
726:             (res_dir / "step0_recon").mkdir(parents=True)
727:             f_out = out_dir / "step0_recon" / "device_info.json"
728:             f_res = res_dir / "step0_recon" / "device_info.json"
729:             f_out.write_text("{}", encoding="utf-8")
730:             f_res.write_text("{}", encoding="utf-8")
731: 
732:             guard_dev = ZeroCostGuardMockDevice()
733:             # Fresh run (resume_dir=None) must NOT silently pick up files in output_dir
734:             ctx_fresh = Phase1Context(guard_dev, out_dir, resume_dir=None)
735:             self.assertIsNone(ctx_fresh.find_resume_file("step0_recon/device_info.json"))
736: 
737:             # Resumed run prefers newer progress in output_dir over older resume_dir
738:             ctx_resumed = Phase1Context(guard_dev, out_dir, resume_dir=res_dir)
739:             self.assertEqual(ctx_resumed.find_resume_file("step0_recon/device_info.json"), f_out)
740:             f_out.unlink()
741:             self.assertEqual(ctx_resumed.find_resume_file("step0_recon/device_info.json"), f_res)
742: 
743:     def test_live_cli_aborts_if_sim_time_exceeds_limit(self) -> None:
744:         """Live mode must abort before charging if any quoted query >= 120 s."""
745: 
746:         class SlowMockDevice(ZeroCostGuardMockDevice):
747:             def quote_time(self, ops, measure, shots) -> float:
748:                 return 125.0
749: 
750:         with tempfile.TemporaryDirectory() as tmp:
751:             slow_dev = SlowMockDevice()
752:             rc = cli_main(["--yes", "--output-dir", tmp], dev=slow_dev)

... [truncated 120 chars]
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:32Z)</summary>

```
Created At: 2026-12-12T14:41:32+01:00
Completed At: 2026-12-12T14:41:33+01:00
Showing lines 757-757 of 757
757:     unittest.main(verbosity=2)
```

</details>

<details><summary>GENERIC (2026-12-12T13:41:32Z)</summary>

```
Created At: 2026-12-12T14:41:32+01:00
Completed At: 2026-12-12T14:41:33+01:00
Showing lines 1-157 of 157
1: # HackatonQubiTO26 — Artifact X-5 Dashboard & Tools
2: 
3: Team workspace and LAN web dashboard for **QuTOHack 2026: The Alien Quantum Chip (Artifact X-5)**.
4: 
5: ---
6: 
7: ## Saving Results from Python Scripts (for Dashboard Upload)
8: 
9: The dashboard automatically parses `.json` files (as well as `.csv`, `.npz`, `.txt`) and runs Gemini AI analysis on them. Below are copy-paste snippets for saving each type of `qhack_client` output.
10: 
11: ### 1. Single Experiment (`dev.run(...)`)
12: 
13: ```python
14: import json
15: from qhack_client import Device, pulse
16: 
17: dev = Device()
18: ops = [pulse(0, amplitude=0.35, frequency_ghz=5.12, duration_ns=40)]
19: res = dev.run(ops, measure=[0], shots=500)
20: 
21: payload = {
22:     "query_number": res.query_number,
23:     "cost": res.cost,
24:     "query_cost_total": res.query_cost_total,
25:     "operations": ops,
26:     "result": {
27:         "qubits": res.qubits,
28:         "i": res.i.tolist(),
29:         "q": res.q.tolist(),
30:     },
31: }
32: with open(f"exp_q{res.query_number}.json", "w") as f:
33:     json.dump(payload, f, indent=2)
34: ```
35: 
36: ### 2. Parameter Sweep (e.g. Rabi, Ramsey, Spectroscopy, Flux)
37: 
38: Save a dict with the sweep axis (`amplitudes`, `frequencies_ghz`, `durations_ns`, `fluxes`, `phases_rad`, or `x`) and a `results` list — the dashboard will automatically plot mean I/Q vs the sweep axis:
39: 
40: ```python
41: import json
42: import numpy as np
43: from qhack_client import Device, pulse
44: 
45: dev = Device()
46: amps = np.linspace(0.0, 1.0, 21)
47: results = []
48: 
49: for amp in amps:
50:     ops = [pulse(0, amplitude=float(amp), frequency_ghz=5.12, duration_ns=40)]
51:     res = dev.run(ops, measure=[0], shots=200)
52:     results.append({
53:         "query_number": res.query_number,
54:         "cost": res.cost,
55:         "x": float(amp),
56:         "result": {
57:             "qubits": res.qubi
<truncated 2497 bytes>
& `rabi_reprobe.json` if a qubit is flat/detuned) |
124: | 3 | `phase1/steps/step3_excited.py` | `step3_excited/excited_baseline.json` |
125: | 4 | `phase1/steps/step4_ramsey.py` | `step4_ramsey/ramsey_x.json`, `step4_ramsey/ramsey_y.json` (idle `[0, 10, 40, 180, 900, 4500]` ns, ±50 MHz Nyquist) |
126: | 5 | `phase1/steps/step5_rabi_refined.py` | `step5_rabi_refined/rabi_refined.json` |
127: | 6 | `phase1/steps/step6_t1.py` | `step6_t1/t1_decay.json` |
128: | Summary | `phase1/run_phase1.py` | `phase1_summary.json` (at the run root) |
129: 
130: Shared pure-NumPy fitting routines live in `phase1/analysis.py`, shared atomic JSON storage & resume loaders in `phase1/storage.py`, and shared budget-guarded context in `phase1/context.py`.
131: 
132: ### Running Phase 1
133: 
134: 1. **Free Dry-Run (0 Q — always run first!):**
135:    Quotes every planned query and simulation time via free endpoints (`dev.info`, `dev.pricing`, `dev.status`, `dev.quote`, `dev.quote_time`) and verifies `delta Q == 0`:
136:    ```bash
137:    .venv/bin/python phase1/run_phase1.py --dry-run
138:    ```
139:    (`--dry` is also accepted as a shorthand alias.)
140: 
141: 2. **Live Calibration Run (charged, ~19.57 Q nominal):**
142:    Prints the quote & safety table and prompts `[y/N]` before spending any Q (pass `--yes` to skip the prompt):
143:    ```bash
144:    .venv/bin/python phase1/run_phase1.py --max-q 35
145:    ```
146: 
147: 3. **Running a Subset of Steps or Resuming After an Interruption:**
148:    Every experiment and sweep point is saved atomically immediately after completion. If a run is interrupted or you want to run additional steps without re-spending Q:
149:    ```bash
150:    .venv/bin/python phase1/run_phase1.py --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
151:    .venv/bin/python phase1/run_phase1.py --steps 4,5,6 --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
152:    ```
153: 
154: 4. **Running Unit T
... [truncated 113 chars]
```

</details>

**Tool call: `send_message`**

```json
{
  "Message": "\"## Phase 1 Core Calibration Suite — Re-Verification Audit\\n\\n**VERDICT: PASS**\\n\\nAll 9 findings from the initial audit have been completely and cleanly resolved with zero regressions:\\n\\n1. **[HIGH #1 — Resolved]** `phase1/analysis.py`:\\n   - `fit_quadrature_ramsey` now fits in well-conditioned O(1) natural units `p = [df_mhz, th0_rad, A, gamma2_per_us, b0]` with `t_us = t_ns / 1000.0` (so `2*pi*df_mhz*t_us == 2*pi*df_ghz*t_ns`).\\n   - Verified all 10 analytical Jacobian entries (including `d(pred_x)/d(gam) = -a*t_us*env*cos_a` and `d(pred_y)/d(gam) = +a*t_us*env*sin_a`), bounds (`gamma2 in [1/500, 1/0.02]`, guaranteed strictly positive), wrapped `th0_unwrap` seed, and exact delta-method error propagation `t2_err_us = gamma2_err / (gamma2_opt ** 2)`.\\n   - `_lm_fit` uses scale-invariant column-norm Marquardt damping (`Js = J / col_scale`, `step = step_s / col_scale`) and per-parameter relative step convergence.\\n   - `_param_errors_from_jac` uses column-normalized SVD of `J` (`diag_cov = (sum((vt.T**2) * inv_s2) / col_norms**2) * scale`), eliminating condition-number squaring and `inf`/`nan` risks (including safe zero-column handling).\\n2. **[HIGH #2 — Resolved]** `phase1/run_phase1.py` & `phase1/steps/step0..6`:\\n   - `_load_prereqs_for_subset` calls `mod.run_step(self.ctx, allow_live=False)`.\\n   - Every charged step (`step1_ground`, `step2_rabi_coarse` including `_run_step_2b` freq search + reprobe, `step3_excited`, `step4_ramsey` X & Y with `or` check in `has_saved_artifacts`, `step5_rabi_refined`, `step6_t1`) enforces `allow_live=False` before any `ctx.guarded_run()` call, raising a clear `RuntimeError` on missing/incomplete prerequisites with 0 Q spent.\\n3. **[MEDIUM #3 — Resolved]** `phase1/analysis.py` (`fit_iq_classifier`):\\n   - EM separation now checks `w0_sum >= 5.0`, `sigma0_em < 1.5 * sigma0`, and `c0_em_shift < 1.2 * sigma0`, preventing false lock-on to distant $|2\\\\rangle$ leakage clouds while preserving genuine $|0\\\\rangle + |1\\\\rangle$ separation.\\n4. **[MEDIUM #4 — Resolved]** `phas\n<truncated 1305 bytes>",
  "Recipient": "\"4ea399b8-b631-42de-9a9b-9080eacd1a2b\""
}
```

<details><summary>GENERIC (2026-12-12T13:42:23Z)</summary>

```
Created At: 2026-12-12T14:42:23+01:00
Completed At: 2026-12-12T14:42:24+01:00
Message sent to "4ea399b8-b631-42de-9a9b-9080eacd1a2b".
```

</details>

## Assistant (2026-12-12T13:42:24Z)

Re-verification complete and `VERDICT: PASS` sent to the caller.
