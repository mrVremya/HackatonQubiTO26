# Artifact X-5 — Contingency & Discovery Action Roadmap

**Prepared:** Sunday, 2026-12-13 (`08:15 UTC+1`, `~3h 45m` before the `12:00` chip lock)  
**Baseline Standing:** **`#1` Live (`308.36` pts)** · `ghz5 = 0.746` (`350` pts) · `w5 = 0.917` (`150` pts) · `Q = 175.682` (`eff = 77.35%`) · **Discovery Report Submitted (`0 Q`, `14` estimates / `10` claims = `5` pairs + `5` laws)**

This roadmap is our break-glass playbook if the live leaderboard tightens or flips before `12:00`. Every test is ranked by **expected net final-score ROI**, enforces strict `Q0/Q3` isolation and `--max-q` guards, and puts **zero-cost (`0 Q`) offline checks first**.

---

## 1. Scoreboard Decision Matrix (When to Pull Which Trigger)

At `Q = 175.682` (`task_points = 398.65`, `eff = 0.77351`), every **`1.0 Q`** spent lowers our live score by **`0.396` points** (`5.0 Q` costs **`-1.97` live pts**; `10.0 Q` costs **`-3.92` live pts**). By contrast, each newly discovered and characterized alien effect adds **`+7 to +20` UNPENALIZED bonus points** at the final reveal.

| Leaderboard Situation | Recommended Action | Budget Cap (`Q`) | Expected Net Final-Score Gain |
| :--- | :--- | :---: | :---: |
| **Case 1:** Still `#1` (or behind by `< 2` pts) | Run **Track A (`0 Q` offline audits)** ONLY. Do not spend `Q` unless Track A reveals a confirmed `readout` law (then update Discovery Report for `0 Q`!). | **`0.0 Q`** | **`0` to `+15` pts** (zero downside!) |
| **Case 2:** Rival leads by `2–5` pts (e.g., `G.M.O.` climbs to `311–314`) | Run **Track A (`0 Q`)**, then **Track C high-ROI probes (`C1`, `C2`, `C5` = `~3.4 Q`)** for unpenalized bonus points, and optionally **Track B (`W5` v2 `Q4`-first, `5.6 Q`)** ONLY if its `0.63 Q` population gate hits `≥ 93.5%`. | **`3.5 – 9.0 Q`** | **`+8 to +25` pts** |
| **Case 3:** Rival breaks `ghz5 > 0.80` (leads by `> 8` pts) | Run **Track C (`C1–C5`)** for unpenalized discovery cushion + **Track D (`GHZ5 v5b` with `t_cc = 495 ns`)** strictly gated by `P(GHZ) ≥ 84%` before spending `5 Q`. | **`7.0 – 10.0 Q`** | **`+15 to +35` pts** |
| **Hard Stop Rule (`11:45` or `Q ≥ 195`)** | Stop all charged queries, re-validate and re-submit [results/discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json) (`0 Q`) before the `12:00` HTTP 403 cutoff. | **`0.0 Q`** | Protects efficiency & locks final `law_bonus` |

---

## 2. Track A — Zero-Cost (`0.000 Q`) Offline Forensic Discovery Audits (Run First!)

Before spending any `Q`, audit our already-saved raw IQ clouds for **three unclaimed alien-effect signatures** (`type: "readout"` and `type: "crosstalk"`):

### Test A1 — `Q0` Asymmetric Readout Decay / Assignment Flip (`type: "readout"`) — *Highest-Probability `0 Q` Lead*
- **Why it is suspicious:** On resonant `Q0` (`#222–226`, `#349`), the unbiased linear projection `p1_proj` (which is mathematically immune to symmetric Gaussian `SNR = 3.66` overlap!) stays flat at **`~0.938–0.958`** across `1π, 3π, 5π` pulses (no decay with pulse count, so not a pulse error!), whereas `Q2, Q3, Q4` hit `0.983–1.008`. Meanwhile `Q0` shows `4.7–7.3%` `01111` errors in `GHZ5` and `ANOMALOUS_RO_P10[0] ≈ 8.6%`.
- **Exact offline test (`0 Q`):**
  1. Pool all resonant `|1⟩`-prepared `Q0` shots from `results/phase3_ghz/high_fidelity_cal/q0_rabi_refined.json` (`#223–226`), `results/phase3_ghz/ghz5_v5_cal/q0_drag30_check.json` (`#349`), and `t = 0` `T₁` points (do the same control test on `Q1, Q2, Q3, Q4`).
  2. Compare two models via log-likelihood ratio & BIC on the 2D IQ distribution:
     - **Null (textbook):** Single isotropic 2D Gaussian $\mathcal{N}(c_1, \sigma^2 I)$ (pure overlap error $\Phi(-\text{SNR}/2) = 3.36\%$).
     - **Alien (`readout` decay):** Bimodal mixture $(1 - p_{10})\,\mathcal{N}(c_1, \sigma^2 I) + p_{10}\,\mathcal{N}(c_0, \sigma^2 I)$ (discrete $|1\rangle \to |0\rangle$ jump during readout, or $T_1$-during-readout tail along the $c_1 \to c_0$ segment!).
- **Go/No-Go Discovery Claim Gate:** Claim `type: "readout"` on `Q0` **only if** $p_{10} > 0.04$ with $\Delta\text{BIC} > 10$ ($> 4\sigma$) AND `Q2, Q3, Q4` show $p_{10} < 0.015$. (If marginal, a single `0.21 Q` `500`-shot isolated `|1⟩` vs `|0⟩` readout on `Q0` settles it definitively!)

### Test A2 — State-Dependent Readout Crosstalk (`type: "readout"` / `"crosstalk"`)
- **Hypothesis:** Exciting neighbor qubit $j$ shifts spectator qubit $i$'s readout IQ center ($c_i(|1\rangle_j) \ne c_i(|0\rangle_j)$) or broadens its spread $\sigma_i$ due to dispersive resonator crosstalk.
- **Exact offline test (`0 Q`):** Across `results/phase2/run_01/step4_crosstalk/crosstalk_scan.json`, `results/phase3_ghz/w5_run_01/w5_populations.json`, and `results/phase3_ghz/ghz5_v3/ghz5_v2_populations.json`, partition each qubit $i$'s IQ points by neighbor $j$'s classified state (`0` vs `1`) and compute the 2D Hotelling $T^2$ / Z-score of $\Delta c_{i|j}$ across all 20 directed pairs.
- **Gate:** Flag any pair with $Z > 4.0$ (Bonferroni-corrected for 20 pairs) for a `0.4 Q` dedicated confirmation.

### Test A3 — Ground-State Thermal Excitation (`|1⟩` Population at `t = 0`)
- **Exact offline test (`0 Q`):** Pool all zero-pulse `|0⟩` calibration shots on `Q0..Q4` and fit $(1 - p_{\text{th}})\,\mathcal{N}(c_0, \sigma^2 I) + p_{\text{th}}\,\mathcal{N}(c_1, \sigma^2 I)$.
- **Gate:** Claim only if any qubit shows $p_{\text{th}} > 0.03$ at $> 4\sigma$ (consistent with `T₁` steady-state offset).

---

## 3. Track B — `W5` v2 Upgrade (`0.917 → ~0.95–0.96`, `5.6 Q` Total, Zero New Calibration!)

### 3.1 Why `W5` v1 (`0.917`, `#273`) Left `~0.03–0.05` on the Table
Comparing `#272` (`W5` v1 populations) against our newer `#352–354` (`sqrt_iswap04_cal`) and `#345–346` (`Q0` high-flux dephasing) data pinpoints **two exact, already-solved error sources**:
1. **`g₀₄` under-transfer into `(Q3, Q4)`:** In `#273`, we used `t₀₄ = 57.056 ns` assuming `g₀₄ = 1.910 MHz` (`40%` split). However, `#352–354` measured the true resonant rate at `φ₀ = 0.210832` to be **`g₀₄ = 1.805 MHz`** (`t₅₀ = 69.2 ns`) — so `57.056 ns` only transferred **`36.1%`**, directly explaining why `Q3` (`14.0%`) + `Q4` (`14.0%`) summed to `28%` instead of `40%` in `#272`!
2. **Unnecessary `Q0` and `Q3` exposure:** Starting on `Q0` (`40 ns` pulse) forced `Q0` (`T₂* = 7.4 µs`, our most dephasing-prone hub) to sit in superposition for `261 ns` — including **`79 ns` waiting idly** while `Q4 ↔ Q3` swapped — and kept `Q3` tuned to `φ = 0.1787` for `79 ns`.

### 3.2 Exact `W5` v2 (`branch_q4_start`) Sequence — `13` Ops, **`283.2 ns`**
Start the single excitation on **`Q4`** (longest lifetime `T₁ = 86.4 µs`, strongest drive `pi_amp = 0.1365` → clean `20 ns` $\pi$-pulse at `amp = 0.273`, and healthy `T₂* = 34.7 µs`):

| Step | Operations | Split | Duration (`ns`) | State Populations `(Q0, Q1, Q2, Q3, Q4)` | Why It Wins |
| :---: | :--- | :---: | :---: | :---: | :--- |
| 1 | `pulse(4, amp=0.2729, f=4.930193, dur=20.0)` | `1` | `20.0` | `(0, 0, 0, 0, 1)` | `-20 ns` vs `40 ns X(Q0)`; `Q0, Q1` untouched! |
| 2 | `set_flux(3, 0.178713)` → `idle(46.60)` → `set_flux(3, 0.0)` | `1/5` → `Q3` | `46.60` | `(0, 0, 0, 1/5, 4/5)` | `arcsin(√(1/5)) / (2π·1.582 MHz) = 46.60 ns` (`-32.4 ns` less `Q3` flux time, `Q0 = |0⟩`!) |
| 3 | `set_flux(0, 0.210832)` → `idle(92.34)` → `set_flux(0, 0.0)` | `3/4` of `4/5` → `Q0` | `92.34` | `(3/5, 0, 0, 1/5, 1/5)` | `arcsin(√(3/4)) / (2π·1.805 MHz) = 92.34 ns` (uses refined `#352–354` `g₀₄`!) |
| 4 | `set_flux(0, 0.182550)` → `idle(56.95)` → `set_flux(0, 0.0)` | `1/3` of `3/5` → `Q2` | `56.95` | `(2/5, 0, 1/5, 1/5, 1/5)` | Exact calibrated `g₀₂ = 1.720 MHz` (`99.8%` swap!) |
| 5 | `set_flux(0, 0.155020)` → `idle(67.94)` → `set_flux(0, 0.0)` | `1/2` of `2/5` → `Q1` | `67.94` | **`(1/5, 1/5, 1/5, 1/5, 1/5)`** | Exact calibrated `g₀₁ = 1.840 MHz`; `Q1` last! |

- **Key improvements over `W5 v1` (`300.96 ns`):**
  - Total duration drops `301.0 → 283.8 ns`.
  - **`Q0` active superposition exposure drops `-91 ns`** (`261 → 170 ns`, cutting `Q0` low-freq dephasing by `~58%`!).
  - **`Q3` flux exposure drops `-32 ns`** (`79.0 → 46.6 ns`).
  - **Still 100% cycle-free spanning tree, zero `CZ` gates, zero `|11⟩`, zero phase calibration!**

### 3.3 Execution Protocol & Strict Stop Gate
1. **Offline digital-twin check (`0 Q`):** Simulate `branch_q4_start` vs `branch_q4_q3` in [phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py) (including fixed-frame `Q0` static noise `σ_f = 85 kHz`) to confirm noisy fidelity improves by `≥ +0.01`.
2. **Live Z-basis population verification (`0.63 Q`, `150` shots, `measure=[0,1,2,3,4]`):**
   - **STOP GATE before `5.0 Q` submit:** Proceed to `dev.submit_task("w5", ops)` **ONLY IF**:
     - Raw `P(one-hot) ≥ 93.0%` (beating `#272`'s `91.33%`), AND
     - Every individual qubit sits in `[15%, 25%]` (`balance_spread ≤ 0.08`, fixing `#272`'s `14%/24%` spread!), AND
     - `P(00000) ≤ 4.0%`.
   - *(If `Q3` or `Q4` is still slightly off `20%`, spend `0.45 Q` on a 2-point fine check of `Q3↔Q4` before submitting — never submit blind!)*

---

## 4. Track C — Targeted Live Alien-Effect Discovery Probes (`+7 to +20` Unpenalized Pts Each!)

Ranked strictly in order of **Expected Discovery Payoff per `Q` Spent**:

### Probe C1 — `CZ(3, 4)` Exact Conditional Phase & Visibility (`~1.0 Q`, 4 queries) — *Priority #1*
- **Why:** `(3, 4)` is the **only** coupled edge in our verified 5-edge graph whose `CZ` conditional phase has never been quantitatively calibrated (Phase 2 Step 1 only ran a binary topology check). Since Law #4 proved `CZ(0, 1)` over-rotates by `+14.5%` (`174.9 ns` vs `200 ns`), `CZ(3, 4)` could either (a) reveal a second `CZ` over/under-rotation or extra decay (`type: "other"` / `"dephasing"`), or (b) confirm `CZ(0, 1)` is uniquely anomalous!
- **Sequence (`4` queries, `shots = 100`, `measure = [3, 4]`, `Q0 = |0⟩` strictly!):**
  - Control `Q3` in `|0⟩` vs `|1⟩` (`40 ns X(Q3)` at `5.309746 GHz`), target `Q4` quadrature Ramsey (`X` & `Y`) across nominal `cz(3, 4)` (`200 ns`).
  - Cost: `4 × 0.2 × (1 + 0.32) × 1.25 = 1.32 Q` (or `0.95 Q` with `20 ns` `Q4` pulses!).
- **Discovery Trigger:** `|θ₃₄ - π| > 0.15 rad` (`> 4σ` from `200 ns` nominal) OR `Q4` visibility drops below `0.70` across `CZ(3, 4)`.

### Probe C2 — Microwave Drive AC-Stark / Off-Resonant `crosstalk` (`~1.8–2.4 Q`, 8 queries) — *Priority #2*
- **Why:** We have ruled out resonant `P₁` drive crosstalk (`step4`, `#82–86`) and linear flux crosstalk (`step7`, `#335–342`), leaving **off-resonant microwave drive crosstalk (AC Stark phase shift)** as the #1 untested mechanism for `type: "crosstalk"`! Phase 2's `P₁`-only scan cannot see phase shifts on spectators.
- **Smart `Q0/Q3`-isolated Differential Echo Sequence (`8` batches, identical isolation to Step 7, `shots = 100`):**
  - Spectators `S` run a symmetric Hahn Echo: `π/2_X(S) → [Half 1: 150 ns] → π_X(S) → [Half 2: 150 ns] → π/2_Y(S)`.
  - During **Half 1 ONLY**, apply a strong, off-resonant drive on aggressor `a`: `pulse(a, amp=0.95, freq = f_a + 0.060 GHz, duration_ns=150.0)` (detuned by `+60 MHz` so aggressor `a` stays safely in `|0⟩`, avoiding any `ZZ` contamination!).
  - During **Half 2**, `idle(150.0 ns)` (drive OFF).
  - **Physics:** All static detunings on spectators cancel identically; any drive-induced AC Stark shift $\Delta f_{s,a}$ during Half 1 produces a clean linear `s_Y = sin(2π Δf · 150 ns)` — sensitive down to **`|Δf| ≥ 0.25 MHz` (`> 4σ`)** across all 20 directed pairs!
- **Discovery Trigger:** Any pair `(a → s)` with `|s_Y| / se ≥ 4.0` (excluding `Q1` echo baseline, verified by comparing across `N = 3` vs `N = 4` batches!) → follow up with a 2-point amplitude/detuning check (`0.5 Q`) to lock the crosstalk coupling ratio $\epsilon_{sa}$ (`type: "crosstalk"`).

### Probe C3 — `Q3` TLS Coherent vs. Incoherent Dynamics (`~0.64 Q`, 3 queries) — *Priority #3 (Parameter Booster for Law #5!)*
- **Why:** Law #5 (`Q3` dark TLS at `f_TLS = 5.1424 GHz`, `φ = 0.118`) is already confirmed, but we only measured at `idle = 1, 2, 10 µs`. If the dark TLS is **coherent** (coupling $g_{\text{TLS}} \sim 1–5\text{ MHz}$), `P₁(t)` at short times will show **vacuum-Rabi oscillations** — letting us add `coupling_mhz` (`g_tls_mhz`) to Law #5's discovery parameters for extra bonus points! If it decays monotonically, we sharpen `T₁_min` by `3×`.
- **Sequence (`3` queries, `shots = 100`, `measure = [3]` ONLY!):**
  - `X(Q3) → set_flux(3, 0.118) → idle(t) → set_flux(3, 0.0)` at `t = [60, 180, 450] ns`.
  - Cost: `3 × 0.2 × 1.05 × 1.0 = 0.63 Q`!

### Probe C4 — `Q1` Revival Flux-Dependence (`~0.85 Q`, 4 queries) — *Priority #4 (Mechanism Booster for Law #2!)*
- **Why:** Remember in Phase 2 `step6_flux_probe`, `Q1`'s `2 µs` visibility dropped from `0.889` at `φ = 0` to `0.551` at `φ = +0.10`. Testing whether `Q1`'s `2.04 MHz` (`491 ns`) revival shifts in frequency when `Q1` is flux-tuned to `φ = +0.15` distinguishes a **flux-coupled fluctuator / dark TLS** from a **flux-independent spin/charge fluctuator**, deepening our Law #2 model & parameters.
- **Sequence (`4` queries, `shots = 100`, `measure = [1]` ONLY!):**
  - `Q1` quadrature Ramsey (`X` & `Y`) at `φ₁ = +0.15` for `idle = 220 ns` (former trough) and `idle = 470 ns` (former peak).
  - Cost: `4 × 0.2 × 1.09 × 1.0 = 0.87 Q`!

### Probe C5 — High-Amplitude Fast-Pulse `leakage` & Nonlinear Stark Probe (`~1.3 Q`, 5 queries) — *Priority #5*
- **Why:** `type: "leakage"` is still unclaimed. Our Phase 2 `step7` DRAG scan used gentle `40 ns` pulses (`amp ≈ 0.37–0.43`). Driving fast `10 ns` pulses near hardware ceiling (`amp = 0.90–1.0`, `drag = 0`, 3× consecutive pulses) on `[0, 1, 2, 4]` and `[3]` and classifying into `{|0⟩, |1⟩, |2⟩}` (using our calibrated `c2` IQ centers) checks for anomalous `|2⟩` leakage or non-transmon anharmonicity collapse beyond the textbook `|α_q|` prediction (`simulator.py` baseline comparison!).

### Probe C6 — Mid-Flux `T₁(φ)` Gap Scan on `Q0, Q1, Q2, Q4` (*Low Priority — Only If Needed*)
- **Caveat:** Because `Q3`'s TLS was only `7.6 MHz` wide (`Δφ ≈ 0.003`), blindly scanning `1.5 GHz` on four other qubits at `0.005` resolution would cost `> 60 Q` (terrible ROI). Only scan specific intermediate fluxes (`φ = 0.06, 0.18, 0.30, 0.40` on `spokes [1,2,4]` = `4` queries = `1.7 Q`) if we want one cheap extra roll of the dice for a broad Purcell/TLS hotspot.

---

## 5. Track D — Emergency `GHZ5 v5b` (`t_cc = 495 ns`, Only If Rival Exceeds `0.80`)

Do **not** run Track D unless a rival overtakes us decisively via `ghz5 > 0.80`!
- **Why colleague's `v5` (`#364`, `0.726`) fell short of `v3` (`0.746`):** It actually gained `~+2.6%` coherence `C` from being `-143 ns` shorter + `Q0` Hahn Echo, but `t_cc(Q1) = 529.6 ns` overshot `Q1`'s `491 ns` peak (`r_ctrl0 = 0.699`), costing `-4.7%` population.
- **Exact surgical fix (reusing all existing `v5` calibrations — zero `Q0`, `√iSWAP`, or `CZ(0,2)` re-cal!):**
  - Shorten `Q2` pulses `16 → 12 ns` (`-8 ns`, DRAG `0.3621`), `CZ(0,2)` `202.56 → 195 ns` (`-7.5 ns`), `CNOT(0→3)` `70 → 58 ns` (`-12 ns`), and `CZ(0,1)` `175 → 170 ns` (`-5 ns`) → pulls `t_cc(Q1)` from `529.6 ns` straight onto **`497 ns`** (dead-center on `Q1`'s revival peak!).
  - **Execution & Hard Gate:** Run `4`-query `Q1` cal (`1.3 Q`) + `1`-query `150`-shot pop check (`0.95 Q`). **HARD RULE:** Do **NOT** spend `5.0 Q` submitting unless `r_ctrl0 ≥ 0.85`, `P(GHZ) ≥ 84.0%`, and `Q1` flips `≤ 4.5%`!

---

## 6. Pre-Cutoff Checklist (Before `12:00` Italian Time)

1. **After ANY new discovery or parameter refinement:**
   - Update [results/discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json) (verify parameter names end in valid units `_ghz/_mhz/_us/_ns`, `evidence` lists `≤ 50` queries, and only include statistically proven effects!).
   - Validate offline (`0 Q`): `python phase3_ghz/submit_discovery_report.py --dry-run`
   - Re-submit for free (`0 Q`): `python phase3_ghz/submit_discovery_report.py --submit --yes`
   - Verify [results/discovery_report_ack.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_ack.json) shows `"status": "received"` with the updated `n_claims`.
2. **After ANY final live change:**
   - Re-run `python presentation/generate_figures.py` and refresh [presentation/index.html](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/presentation/index.html) so the 12:00 slides reflect our final live standing!
