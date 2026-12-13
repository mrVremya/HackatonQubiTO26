# Artifact X-5 `GHZ5` v2 & v3 Campaign Report (`#274 – #294`)

## Plain-Language Takeaway

Across **21 queries (`17.47 Q` total, `#274–#294`)**, we jumped `ghz5` from **`F' = 0.333` (`#213`) → `0.644` (`#288`) → `0.746` (`#294`)**, taking **#1 on the live leaderboard (`324.32` points, `+24.95` points ahead of #2 `G.M.O.` at `299.37`)** alongside our leaderboard-leading **`w5 F' = 0.917` (`#273`)** at **`Q = 137.514` (`81.35%` efficiency)**.

Along the way we uncovered **two major hidden physics laws** on Artifact X-5 (both verified quantitatively from live data):
1. **`Q1` Coherent Non-Markovian Revival (`f ≈ 2.04 MHz`, `T_rev ≈ 491 ns`):** `Q1`'s sharp `0.50–0.59` visibility drop around `~200 ns` was **not** caused by the built-in `CZ(0, 1)` gate — it also appeared with `Q0 = |0⟩` during `flux_cz01_cal` (`0.588`) and uncoupled `CZ(3, 1)` (`0.501`). Across all 8 resonant `Q1` Ramsey measurements (`183–2000 ns`), `Q1`'s coherence oscillates periodically ($\chi^2 = 22.2 \to 4.65$), dipping near `~200–250 ns` (`T_rev/2`) and reviving to **`0.80–1.00`** near **`~490–540 ns` (`1 × T_rev`)** and `2000 ns` (`4 × T_rev`), while Hahn Echo at `500 ns` anti-refocuses to `0.472`.
2. **`(Q0, Q1)` Correlated Non-Markovian Dephasing (`Z = +3.47σ`):** Across all 18 simultaneous Ramsey/Echo runs (`idle ≥ 150 ns`), `(Q0, Q1)` is the **only** pair besides `(Q0, Q3)` with significant shot-by-shot noise correlation (`χ² = 38.8`, `dof = 18`, `Z = +3.47σ`), and `Q0` and `Q1` are the **only** two qubits whose Hahn Echo goes negative at `10 µs` (`Q0 = -0.213`, `Q1 = -0.280`) and revives positive at `25–55 µs`. This cancels in `W5` (`|10⟩ + |01⟩` anti-parallel subspace → `0.917`) and amplifies in `GHZ5` (`|00⟩ + |11⟩` parallel subspace).

---

## Live Leaderboard Snapshot (`2026-12-13 01:38:49 UTC+1`)

| Rank | Team | `ghz5 F'` (`350` pts) | `w5 F'` (`150` pts) | `Q` | Efficiency | Live Score |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| **01** | **Pretty Entangled Tardigrades (US)** | **`0.746`** | **`0.917`** | **`137.5`** | **`81.4%`** | **`324.32`** |
| 02 | G.M.O. | `0.752` | `0.571` | `99.2` | `85.8%` | `299.37` |
| 03 | Poli<lnico | `0.685` | `0.646` | `149.2` | `80.1%` | `269.59` |
| 04 | Shpritz | `0.145` | `0.000` | `118.4` | `83.5%` | `42.38` |

*Note on `F'` vs physical fidelity `F`:* Per `participant_handout.md` §4.1, $F' = \max(0, (F - F_{\text{base}})/(1 - F_{\text{base}}))$ where $F_{\text{base}} \ge 0.50$ for `ghz5`. Thus **`ghz5 F' = 0.746`** corresponds to raw physical state fidelity **`F ≈ 0.873–0.886`** (up from `F ≈ 0.822` in v2 and `F ≈ 0.667` in v1!).

---

## Step-by-Step Query Log (`#274 – #294`)

### 1. Diabatic `|11⟩ ↔ |20⟩` Flux-`CZ(0, 1)` Exploration (`#274 – #282`, `2.454 Q`)
- **`flux_cz01_cal --flux-cz-mode dip` (`#274–#278`, `1.350 Q`, `idle = 48.0 ns`):**
  - Hit the `|11⟩ → |20⟩` resonance dead-center at **`φ_CZ ≈ 0.0785`** (`P₁(Q1)` dipped from `0.810` at `0.0717` to **`0.499`** at `0.0781`, while 3-state IQ unmixing on `Q0` showed direct `|2⟩` state population peaking at **`p₂ = 0.707`**!).
  - Implied true `Q0` anharmonicity: **`α₀ = -212.9 MHz`** (matching our `0 Q` correction `-213.8 MHz` to within `0.9 MHz`).
- **`flux_cz01_cal --flux-cz-mode phase` (`#279–#282`, `1.104 Q`, `φ = 0.0785`, `idle = 196.0 ns`, `40 ns` `Q1` pulses):**
  - `Q1` visibility with `Q0 = |0⟩` was still **`r_ctrl0 = 0.588`** (`r_ctrl1 = 0.571`), proving the `~0.55` visibility dip at `~200 ns` was **not** caused by built-in `CZ(0, 1)` at all, but by `Q1`'s intrinsic `~2.04 MHz` coherence dip around `T_rev / 2 ≈ 200–250 ns`!
  - `theta_01 = 1.056 rad` with `Q0` `p₂ = 0.23–0.27` (`~49%` of the `|11⟩` branch left in `|20⟩`, consistent with `T_CZ ≈ 156 ns` overshooting to `1.26` cycles).

### 2. Confirming `Q1` Coherence Revival Across `CZ(0, 1)` & `GHZ5` v2 (`#283 – #288`, `7.368 Q`)
- **`cz01_revival_cal` (`#283–#286`, `1.276 Q`, `CZ(0,1) = 169.02 ns + idle(281.0 ns)`, `t_cc = 490.0 ns`):**
  - `Q1` visibility jumped immediately from `~0.55` to **`r_ctrl0 = 0.767`** and **`r_ctrl1 = 0.801`** (`post-sel = 0.790`), with **`theta_01 = 3.011 rad`** (`ps = 3.027 rad`, auto-refined to `CZ(0,1) = 175.42 ns`, `pad_idle = 274.6 ns`, `phase2 = -3.0466 rad`).
- **`GHZ5` v2 Population Check (`#287`, `1.092 Q`, `150` shots, `12 ops`, `1089.87 ns`):**
  - `P(00000) = 48.67%`, `P(11111) = 32.00%` (`P(GHZ) = 80.67% ± 3.22%` raw, `~88%` pre-readout after `6.0%` `01111` `Q0` readout misreads).
  - `Q1` flip errors (`01000 + 10111`) dropped from `14.67%` (`#206`) to **`9.33%`**.
  - Pairwise agreement: `Q3 ↔ Q4 = 99.3%`, `Q2 ↔ Q4 = 98.7%`, `Q2 ↔ Q3 = 98.0%`.
- **`GHZ5` v2 Submission (`#288`, `5.000 Q`):**
  - **`ghz5 F' = 0.644`** (nearly **2×** our old `0.333`!), lifting us to `#1` (`298.4` pts).

### 3. `789.8 ns` Interleaved `GHZ5` v3 Campaign (`#289 – #294`, `7.646 Q`)
To eliminate all `274.6 ns` of idle wait and slash `Q0, Q2, Q3, Q4` dephasing (`-300 ns` total duration!), we re-architected the circuit so long-lived `Q4` (`T2* = 34.7 µs`) runs first, then `Q1` opens and wraps **`Q2 [CZ(0,2)] + Q3 [80 ns CNOT] + CZ(0,1)`** inside `Q1`'s revival window (`0 ns` idle, `Q1` closes at the very end!).
- **`cz01_interleaved_cal` (`#289–#292`, `1.572 Q`, `t_idle = 471.3 ns`, `t_cc = 511.3 ns`):**
  - `Q0` control: **`0.940 / 0.925`** (`0.029 / -0.015` when `|0⟩`).
  - `Q1` visibility: **`r_ctrl0 = 0.801`**, **`r_ctrl1 = 1.006` (`post-sel Q0=1 = 1.034` — saturated at `100%`!)**.
  - Conditional phase: **`theta_01 = 3.210 rad`** (`err = +0.068 rad`, auto-trimmed to `CZ(0,1) = 169.94 ns`), **`phase2 = +3.0738 rad`** (catching a `+0.163 rad` in-context shift!).
- **`GHZ5` v3 Population Check (`#293`, `1.074 Q`, `150` shots, `11 ops`, `789.79 ns`):**
  - `P(00000) = 43.33%`, `P(11111) = 38.67%` (`P(GHZ) = 82.00% ± 3.14%` raw, **`~90–92%` pre-readout** with exact **50/50** balance once `4.67%` `01111` `Q0` readout misreads are accounted for!).
  - **`Q1` flip errors (`01000 + 10111`) slashed to `5.33%`** (down from `9.33%` in `#287` and `14.67%` in `#206`!).
  - Pairwise agreement: `Q3 ↔ Q4 = 99.3%`, `Q2 ↔ Q4 = 96.0%`, `Q1 ↔ Q4 = 94.0%`, `Q0 ↔ Q4 = 92.0%`.
- **`GHZ5` v3 Submission (`#294`, `5.000 Q`):**
  - **`ghz5 F' = 0.746`** (`+0.102` jump!), **`Q = 137.514` (`eff = 81.35%`)**, **`SCORE = 324.32` (#1 overall by `+24.95` points!)**.

---

## Saved Artifacts & Files

- Circuit, populations & submissions:
  - v2 (`1089.9 ns`, `F' = 0.644`): `results/phase3_ghz/ghz5_v2/` (`ghz5_v2_circuit.json`, `ghz5_v2_populations.json`, `ghz5_v2_summary.json`, `task_ghz5_q288.json`)
  - v3 (`789.8 ns`, `F' = 0.746`): `results/phase3_ghz/ghz5_v3/` (`ghz5_v2_circuit.json`, `ghz5_v2_populations.json`, `ghz5_v2_summary.json`, `task_ghz5_q294.json`)
- Calibration data: `results/phase3_ghz/high_fidelity_cal/` (`flux_cz01_dip.json`, `flux_cz01_phase_{x,y}.json`, `cz01_revival_{x,y}.json`, `cz01_interleaved_{x,y}.json`, `high_fidelity_cal_summary.json`)
- Code & offline tests: `phase3_ghz/simulator.py`, `phase3_ghz/high_fidelity_cal.py`, `phase3_ghz/step4_ghz5_v2_verify_and_submit.py`, `tests/test_ghz5_v2_pipeline.py`
