# Artifact X-5 — Complete `W5` Flux-Exchange Characterization & `F' = 0.917` Submission Report

## Plain-Language Takeaway

In **29 queries (`#245–#273`, `12.48 Q` total including the `5.0 Q` task submission)**, we fully characterized the chip's SQUID flux curves and transverse `iSWAP` couplings, built a **13-operation, `300.96 ns` native partial-`iSWAP` `W5` circuit (`branch_q4_q3`) with zero `CZ` gates**, verified **`91.33%` raw one-hot population** on live hardware (`#272`), and achieved **`w5 F' = 0.917` on our very first submission (`#273`)**!

- **Leaderboard jump (`00:38`):** Lifted our live score by **`+112.91` points** in one attempt (`98.83 → 211.74`), beating #1 `G.M.O.`'s `w5 F' = 0.571` by **`+0.346`** and #2 `Poli<lnico`'s `w5 F' = 0.646` by **`+0.271`** — while keeping cumulative **`Q = 120.046`** (**`83.33%` efficiency**, healthier than #2's `80.1%`!).
- **Major physics breakthroughs captured in this campaign:**
  1. **True `Q0` & `Q3` SQUID asymmetries locked:** `d_0 = 0.3811 ± 0.0006` (fixing the old detuned `step6` `0.0` bias that missed `W5` resonances by `+48 to +85 MHz`) and `d_3 = 0.3517 ± 0.0060` (10× sharper than Phase 2).
  2. **Four clean, fast transverse couplers calibrated (`g ≈ 1.58 – 1.91 MHz`, `T_iSWAP ≈ 131 – 158 ns`):** `(0,1)`, `(0,2)`, `(0,4)`, and `(3,4)` all reached **`88.3% – 99.8%` single-excitation swap** with **`sum = 0.94 – 1.05`** (zero anomalous loss on `Q1` and zero high-flux damping even at `φ_0 = 0.2108`!).
  3. **Confirmed Alien Coupling Property on `(Q0, Q3)` — Pure Longitudinal `ZZ` (`g_03 ≈ 0`, Zero `XY` Exchange!):** Even though `d_0 = 0.3811` hit `(0,1)`, `(0,2)`, and `(0,4)` to `< 0.5 MHz`, tuning `Q0` straight onto `Q3` (`φ = 0.111482`) produced **zero swap** across non-commensurate delays `10, 35, 95 ns` (`#258–260`).
  4. **Direct path to #1 overall on `GHZ5` (`350` pts):** Because `Q0 ↔ Q1` swaps cleanly at `g_01 = 1.840 MHz` with zero `Q1` loss, a diabatic `|11⟩ ↔ |20⟩` flux-`CZ(0,1)` sits at gentle **`φ_0 = 0.07445`** and takes only **`~96.1 ns`** — nearly 2× faster than the defective `169 ns` `cz(0,1)` gate! Upgrading `ghz5` from `0.333` to `0.75–0.85+` will lift our live score to **`330–360+`** (`+60 to +90` points clear of #1!).

---

## Glossary of Metrics & Symbols

- **`F'` (normalized task score, `0` to `1`)**: Score above the unpublished textbook fidelity $F_{\text{base}}$: $F' = \max(0, (F - F_{\text{base}})/(1 - F_{\text{base}}))$. `w5` is worth `150` task points (`0.917 × 150 = 137.55` task points).
- **`Q` (query cost)** & **`efficiency`**: Total paid query cost (`120.046 Q`) and multiplier `1 / (1 + Q / 600) = 0.8333`.
- **SQUID asymmetry (`d_q`, `0` to `1`)**: Governs frequency tuning $f_q(\phi) = (f_{\max,q} - \alpha_q)[\cos^2(\pi\phi) + d_q^2\sin^2(\pi\phi)]^{1/4} + \alpha_q$. Larger $d_q$ gives a gentler slope $|df/d\phi|$ and lower flux-noise sensitivity.
- **Transverse coupling ($g_{ab}$, MHz)**: Resonant excitation-exchange rate under $H_{XY} = 2\pi g_{ab}(|10\rangle\langle 01| + |01\rangle\langle 10|)$. On resonance, $P_{\text{swap}}(t) = A\sin^2(2\pi g_{ab} t)$ with full `iSWAP` at $T_{\text{iSWAP}} = 250 / g_{\text{MHz}}\,\text{ns}$.
- **One-hot population (`P(one-hot)`)**: Sum of the 5 target single-excitation probabilities `P(10000) + P(01000) + P(00100) + P(00010) + P(00001)`.

---

## 1. Complete Flux-Pair & SQUID Calibration Log (`#245 – #271`)

All raw sweeps and merged summaries live in [high_fidelity_cal_summary.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/high_fidelity_cal/high_fidelity_cal_summary.json).

### 1.1 SQUID Asymmetry Locks (`q0_flux_cal` & `q3_flux_cal`)

| Qubit | Queries | Cost (`Q`) | Probe Flux $\phi$ | `idle` (`ns`) | Visibility `r` | Measured $\Delta f$ (`MHz`) | Locked $d_q$ |
|---:|---|---:|---:|---:|---:|---:|---:|
| **Q0** | `#250–251` (+ `#255–257` peak) | `0.432` | `0.1550` | `10.0` | `0.933` | `-281.72 ± 1.82` | **`0.3811 ± 0.0006`** *(refined via `#255–257`; `0.3987 ± 0.0063` from `#250–251` alone)* |
| **Q3** | `#267–268` | `0.432` | `0.1650` | `10.0` | `0.991` | `-323.68 ± 1.70` | **`0.3517 ± 0.0060`** |

### 1.2 All Five Tested Coupled Pairs (`#245 – #271`)

| Edge `(hi → lo)` | Queries | $\Delta f$ (`MHz`) | Calibrated $\phi_{\text{res}}$ | Measured $g$ (`MHz`) | Full `iSWAP` (`ns`) | Peak Transfer (`P1`) | Pop Sum | Fit Notes & `W5` Role |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **`Q0 → Q4`** | `#264–266` | `-528.1` | `0.210832` | **`1.910`** | `130.89` | **`97.6%`** (`125 ns`) | `0.91–0.97` | `A = 0.980, rmse = 0.0128`. **Step 1 (`2/5`):** `57.06 ns`. |
| **`Q3 → Q4`** | `#269–271` | `-379.6` | `0.178713` | **`1.582`** | `158.03` | **`89.7%`** (`125 ns`) | `0.98–1.02` | Fundamental fit on `Avg(P1_Q4, 1-P1_Q3)`: `A = 0.998, rmse = 0.0019` (avoided `+20 MHz` alias `21.54 MHz`). **Step 2 (`1/2`):** `79.01 ns`. |
| **`Q0 → Q2`** | `#261–263` | `-397.0` | `0.182550` | **`1.720`** | `145.35` | **`99.8%`** (`125 ns`) | `0.94–1.05` | `A = 1.047, rmse = 0.0030`. **Step 3 (`1/3`):** `56.95 ns`. |
| **`Q0 → Q1`** | `#245–249, #252–257` | `-286.8` | `0.155020` | **`1.840 ± 0.065`** | `135.87` | **`88.3%`** (`110 ns`) | `0.91–1.02` | Exact 7-point joint fit (`χ² = 8.35`, avoided off-resonant `#252–254` alias `20.09 MHz`). Zero `Q1` loss! **Step 4 (`1/2`, last):** `67.94 ns`. |
| **`Q0 → Q3`** | `#258–260` | `-148.6` | `0.111482` | **`≈ 0`** | `N/A` | `< 3.2%` (`10, 35, 95 ns`) | `0.87–0.94` | **Pure `ZZ` coupler (`+20.10 MHz`, no `XY` swap!)** — bypassed cleanly via `Q4 → Q3`. |

---

## 2. Submitted `W5` Circuit (`branch_q4_q3`), Verification (`#272`) & Score (`#273`)

Files saved in [results/phase3_ghz/w5_run_01/](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/w5_run_01): [w5_circuit.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/w5_run_01/w5_circuit.json), [w5_populations.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/w5_run_01/w5_populations.json), [task_w5_q273.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/w5_run_01/task_w5_q273.json), [w5_verify_summary.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/w5_run_01/w5_verify_summary.json).

### 2.1 Submitted 13-Operation Native Sequence (`300.96 ns` total, `0` `CZ` gates)
1. `pulse(0, amplitude=0.400422, frequency_ghz=5.458341, duration_ns=40.0, phase_rad=0.0, drag=0.0)` → `|10000⟩`
2. `set_flux(0, 0.210832)` → `idle(57.056)` → `set_flux(0, 0.0)` *(splits `2/5` onto `Q4`, `3/5` remains on `Q0`)*
3. `set_flux(3, 0.178713)` → `idle(79.014)` → `set_flux(3, 0.0)` *(splits `1/2` of `Q4` onto `Q3` → `1/5` on `Q4`, `1/5` on `Q3`)*
4. `set_flux(0, 0.182550)` → `idle(56.952)` → `set_flux(0, 0.0)` *(splits `1/3` of `Q0` onto `Q2` → `1/5` on `Q2`, `2/5` on `Q0`)*
5. `set_flux(0, 0.155020)` → `idle(67.935)` → `set_flux(0, 0.0)` *(splits `1/2` of `Q0` onto `Q1` → `1/5` on `Q1`, `1/5` on `Q0`)*

*Why it scored so high:* Strictly 1-excitation spanning tree (zero cycles → all local Z-phases factor automatically into the free `W5` phases $\phi_0 \dots \phi_4$), zero `CZ` gates, zero `|11⟩` population (100% immune to `+20.10 MHz` `ZZ(0,3)`), and `Q1` stays untouched at `flux = 0` until the final `67.9 ns`.

### 2.2 Live Verification (`#272`, `0.627 Q`, `150` shots) & Task Submission (`#273`, `5.0 Q`)
- **Offline read-only digital twin preview:** `ideal F = 0.99858`, `noisy F = 0.98697` (`P_one_hot = 0.9950`).
- **Live Z-basis populations (`#272`, raw before readout error):**
  - **`P(one-hot) = 91.33% ± 2.30%`** (`diag F upper bound = 0.9032`)
  - Per-qubit one-hot breakdown: `Q0 = 20.0%` (`30/150`), `Q1 = 19.3%` (`29/150`), `Q2 = 24.0%` (`36/150`), `Q3 = 14.0%` (`21/150`), `Q4 = 14.0%` (`21/150`).
  - `P(00000) = 4.67%` (`7/150`), `P(multi-exc) = 4.00%` (`6/150`, consistent with 5-qubit Gaussian readout overlap).
- **Live Task Score (`#273`, `5.0 Q`):**
  - **`w5 F' = 0.917`** (**`+137.55` task points**, cumulative **`Q = 120.046`**, **`efficiency = 83.33%`**, **`live_score = 211.74`**!).

---

## 3. Next High-ROI Steps to Take #1 Overall

Current leaderboard (`00:38`): `#1 G.M.O.` (`271.47`, `ghz5 = 0.636`, `w5 = 0.571`, `Q = 81.3`), `#2 Poli<lnico` (`269.59`, `ghz5 = 0.685`, `w5 = 0.646`, `Q = 149.2`), **`#3 Us` (`211.74`, `ghz5 = 0.333`, `w5 = 0.917`, `Q = 120.0`)**.

1. **Upgrade `GHZ5` using the `|11⟩ ↔ |20⟩` flux-`CZ(0, 1)` bypass (`~7–8 Q` total):**
   - Calibrate the diabatic `|11⟩ ↔ |20⟩` flux-`CZ` on `(Q0, Q1)` near **`φ_0 = 0.07445`**, **`T_CZ ≈ 96.1 ns`** (`~1.5–2.0 Q`), leaving `Q1` at `flux = 0` and never calling the defective `cz(0,1)` gate!
   - Combine with resonant `Q0` (`5.458341 GHz, drag=0`), `80 ns` selective `CNOT(0→3)` (`98%`), `CZ(0,4) = 200 ns`, and `CZ(0,2) = 191.85 ns`, run 1 population check (`~1.0 Q`), and submit `ghz5` (`5.0 Q`).
   - **Target:** `ghz5 F' = 0.78 – 0.88` → **`live_score ≈ 335 – 365`** (**`+65 to +95` points ahead of #1!**).
2. **Final Discovery Polish & Free Submission (`~0.5–1.5 Q` optional + `0 Q` submit):**
   - Run a 2-query check (`~0.5 Q`) on **`(2, 3)`** with `Q0 = |0⟩` to confirm `coupled_pairs` with 100% certainty.
   - Update [results/discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json) with `(0,3)`'s `g_03 ≈ 0` pure-`ZZ` observation and `Q1`'s `CZ`-triggered coherence drop, then submit via free `dev.submit_discovery(...)` (up to `175` unpenalized bonus points!).
