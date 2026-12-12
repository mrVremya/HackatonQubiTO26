# Artifact X-5 — Full Phase 1 & Phase 2 Characterization Report

## Plain-Language Takeaway

We have finished **all of Phase 1 and Phase 2** (`182` queries total, **`78.67 Q`** spent out of `Q0 = 600`), keeping our **efficiency at `88.4%`** (very healthy—spending `600 Q` would cut our score in half).

- **What works cleanly:** All 5 qubits now have exact transition frequencies (down to `8–43 kHz`), calibrated single-qubit `π`-pulses, measured lifetimes ($T_1 \approx 40\text{–}86\,\mu\text{s}$), measured anharmonicities ($\alpha \approx -186$ to $-255\text{ MHz}$), a fully mapped **double-hub coupling graph** (`7` coupled pairs out of `10`), and flux-tuning curves ($d_q$).
- **Confirmed Alien Effect #1 (strong, high confidence):** **`Q0` and `Q3` have a massive static $ZZ$ frequency shift.** Exciting `Q0` from $|0\rangle$ to $|1\rangle$ pushes `Q3`'s frequency up by **`+20.10 ± 0.20 MHz`**, and exciting `Q3` pushes `Q0`'s frequency up by **`+13.3 ± 0.6 MHz`** (note the discrepancy below—worth a tiny verification!). All other 6 coupled pairs have **zero** significant $ZZ$ shift (all within `±0.09 MHz`, consistent with noise).
- **Three strong new leads (clues to check next before finalizing the discovery report):**
  1. **`Q0` behaves abnormally under driving:** its single $\pi$-pulse tops out around `~84%` excitation (with an elongated IQ cloud), while applying **`DRAG = -2.0 ns`** lifted its `3π` sequence from `P1_proj = 0.80` to **`0.98`** (`p1_2d: 0.80 → 0.89`).
  2. **Strong `Q3 → Q0` (and possibly `Q1/Q2 → Q0`) flux crosstalk signal:** biasing `Q3` to `flux = +0.25` for `100 ns` drove spectator `Q0` from near `0` to `s_Y = -0.907` (`Z = 11.0`, huge!). However, `Q0`'s `t_flux = 0` reference also had an unusual `s_Y = +0.429`, so we should run one quick 2-query check to pin down the exact sign and magnitude.
  3. **`Q0` and `Q1` Hahn Echo collapsed at `10 µs`:** while `Q2`, `Q3`, and `Q4` showed normal Hahn Echo decay (`c_echo = +0.67 to +0.75` at `10 µs`), **`Q0` and `Q1` both inverted to negative values (`-0.21` and `-0.28`)** at `10 µs` and fell near `0` at `25–55 µs`.

**Why this matters:**
- You already have **one major confirmed alien effect** (static $ZZ$ on `Q0–Q3`) plus strong leads pointing to 1–2 more hidden effects (worth roughly **7–20 unpenalized bonus points each**).
- You now have almost every physical number needed to build your **offline digital twin** (`0 Q`) and optimize `ghz5` (`350 pts`) and `w5` (`150 pts`).

---

## Quick Glossary of Metrics & Symbols

- **`Q` (query cost)** & **`efficiency`**: Every charged experiment adds to `Q`. Your live task score is multiplied by `efficiency = 1 / (1 + Q / 600)`. At `78.67 Q`, you keep **`88.4%`** of your task points.
- **`SNR` (signal-to-noise ratio)**: Separation between a qubit's $|0\rangle$ and $|1\rangle$ IQ readout clouds divided by their Gaussian spread $\sigma$. Values above `3.5` are healthy (`3.7–5.1` here).
- **`pi_amp` (hardware amplitude units, `0–1`)**: Amplitude of a `40 ns` Gaussian pulse that flips $|0\rangle \leftrightarrow |1\rangle$ (a $\pi$ rotation).
- **`T1` (energy relaxation time, in `µs`)**: How long a qubit stays in $|1\rangle$ before decaying to $|0\rangle$. Values of `40–90 µs` are healthy.
- **`T2*` (Ramsey dephasing time, in `µs`)**: How long a qubit keeps phase coherence during free evolution (no echo pulse).
- **`T2_echo` (Hahn Echo coherence time, in `µs`)**: Coherence time with a midpoint $\pi$-pulse that cancels slow, static frequency drifts.
- **Static $ZZ$ shift ($\zeta_{ij}$, in `MHz`)**: A state-dependent frequency shift where putting qubit $i$ in $|1\rangle$ shifts qubit $j$'s $0 \to 1$ frequency by $\zeta_{ij}$.
- **Anharmonicity ($\alpha_q = f_{12} - f_{01}$, in `MHz`)**: How far the $1 \to 2$ transition sits below $0 \to 1$. More negative means less risk of accidentally leaking into $|2\rangle$ during fast pulses (typical transmons are `-180` to `-300 MHz`).
- **`DRAG` (in `ns`)**: Derivative-pulse shaping added on the quadrature channel to suppress leakage into $|2\rangle$ and phase errors during short pulses.
- **SQUID asymmetry (`d_q`, `0–1`)**: Controls how steeply a qubit's frequency drops when you apply magnetic flux `φ`. Smaller `d_q` means steeper tuning.
- **`s_Y` (Y-quadrature Ramsey signal, `-1` to `+1`)**: Defined as `2 * P1 - 1` after a `π/2_X → idle → π/2_Y` sequence. On resonance with no phase shift it equals `0`.

---

## 1. Cost & Efficiency Summary (`182` Queries Total)

| Phase / Step | Queries | Cost (`Q`) | What It Delivered |
|---|---:|---:|---|
| Phase 1 Steps 0–6 | `32` | `19.568` | Initial IQ clouds, frequencies, `π`-amps, initial `T1`/`T2*` |
| Q3 isolate diagnostic | `6` | `1.298` | Proved Q3's collapse disappears when other qubits stay in `|0⟩` |
| Q3 spectator $ZZ$ test | `8` | `2.240` | Isolated the shift solely to `Q0` (not `Q1`, `Q2`, `Q4`) |
| `Q0–Q3` $ZZ$ characterization | `20` | `5.522` | Exact `f3(|0⟩) = 5.309746 GHz` and `ζ(0→3) = +20.10 ± 0.20 MHz` |
| Phase 2 Step 1: CZ topology | `10` | `6.400` | Complete 5-qubit coupling graph (`7` coupled, `3` uncoupled) |
| Phase 2 Step 2: Q3 recal | `5` | `1.088` | Resonant Q3 `π`-amp (`0.3727 ± 0.0018`, `100%` contrast) |
| Phase 2 Step 4: Crosstalk | `5` | `2.080` | 5×5 drive/readout crosstalk matrix; isolated `Q0` `84%` ceiling |
| Phase 2 Step 3: Coherence | `26` | `14.800` | Long `T1` (`0–160 µs`), long `T2*`, and Hahn Echo |
| Phase 2 Step 5: $ZZ$ all pairs | `20` | `7.826` | Confirmed `0` $ZZ$ on all 6 other coupled pairs + `Q3→Q0` check |
| Phase 2 Step 6: Flux probe | `28` | `9.835` | SQUID `d_q`, flux offset, flux dephasing, 5×5 flux crosstalk |
| Phase 2 Step 7: Leakage/DRAG | `22` | `8.008` | Anharmonicity `α_q`, `|2⟩` IQ clouds, `3π` DRAG sweep |
| **TOTAL** | **`182`** | **`78.665 Q`** | **Efficiency = `88.41%`** |

---

## 2. Complete 5-Qubit Parameter Table

| Qubit | $f_{01}$ at flux 0 (`GHz`) | `SNR` | `pi_amp` (`40 ns`) | $T_1$ (`µs`) | $T_2^*$ (`µs`) | $T_{2,\text{echo}}$ (`µs`) | $\alpha_q$ (`MHz`) | Best `DRAG` (`ns`) | SQUID `d_q` |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Q0** | `5.464976 ± 0.000021` | `3.66` | `0.376 ± 0.010` | `53.9 ± 8.6` | *unreliable (`7.4 ± 18.5`)* | *collapsed* | `-220.4` | **`-2.0`** *(huge boost)* | `~0.0` *(steepest)* |
| **Q1** | `5.171586 ± 0.000015` | `4.38` | `0.410 ± 0.008` | `68.9 ± 17.8` | *unconstrained (`> 50`)* | *collapsed* | `-255.5` | `-0.85` | `0.55 ± 0.05` |
| **Q2** | `5.061387 ± 0.000015` | `4.49` | `0.428 ± 0.007` | `55.1 ± 9.8` | `11.6 ± 7.4` | `13.9 ± 10.3` *(Gauss)* | `-219.8` | `+0.88` | `0.51 ± 0.05` |
| **Q3** | `5.309746 ± 0.000043` | `5.10` | `0.3727 ± 0.0018` | `40.2 ± 5.8` | `54.5 ± 25.1` | `43.6 ± 23.0` | `-199.1` | `0.0` | `0.36 ± 0.06` |
| **Q4** | `4.930193 ± 0.000008` | `5.01` | `0.1365 ± 0.0010` | `86.4 ± 16.8` | `34.7 ± 20.5` | `19.4 ± 6.9` | `-185.6` *(small)* | `0.0` | `0.60 ± 0.04` |

### Key Health Notes
- **Q0 & Q4 `T1` offset resolved:** The suspicious `B ≈ 0.15` offsets seen in Phase 1 disappeared completely when we added `90 µs` and `160 µs` points (`offset = -0.037` on Q0, `-0.082` on Q4). Those were fit artifacts, **not** thermal pumping—so we should **not** claim them as alien effects.
- **Q3 recalibration succeeded:** Re-measuring `Q3` at `5.309746 GHz` with `Q0` in `|0⟩` dropped its `pi_amp` from `0.484` to **`0.3727 ± 0.0018`** and jumped isolated `P1` from `0.48` to **`0.983`** (`1.007` at `t=0` in `T1`).
- **Drive/readout crosstalk is clean on all 20 off-diagonal pairs:** In Step 4, exciting any qubit left all other 4 qubits at `P1 ≈ 0.00` (all `|P1| ≤ 0.041`, all IQ shift Z-scores `≤ 2.35`).
- **No flux-offset asymmetry & no strong flux dephasing at `φ = +0.10`:** On all 5 qubits, `df(+0.05) ≈ df(-0.05)` within error bars (so `φ0 ≈ 0`), and visibility stayed healthy (`vis_ratio = 0.66–1.10`) after `2 µs` at `φ = +0.10`.
- **Clean `|2⟩` states:** All 5 qubits showed textbook `1 → 2` peaks (`peak_snr = 19–44`) with distinct third IQ clusters `c2`. Note that **Q4** has the smallest anharmonicity (`-185.6 MHz`), though its `3π` sequence at `drag = 0` still hit `0.96` (`p1_proj = 1.01`).

---

## 3. Coupling Graph (`coupled_pairs`)

From Phase 2 Step 1 (queries `#67–76`, `6.40 Q`, nominal `CZ` duration = `200 ns`):

- **7 Coupled Pairs:** `[0, 1]`, `[0, 2]`, `[0, 3]`, `[0, 4]`, `[1, 3]`, `[2, 3]`, `[3, 4]`
- **3 Uncoupled Pairs:** `[1, 2]`, `[1, 4]`, `[2, 4]`

This is a **double-hub graph**: both `Q0` and `Q3` connect to every other qubit, while `Q1`, `Q2`, and `Q4` only connect to `Q0` and `Q3`.

---

## 4. Detailed Findings & Anomalies to Investigate

### A. Confirmed Alien Effect: `(Q0, Q3)` Static $ZZ$ Shift
- **`Q0 → Q3` (queries `#47–66`):** `ζ(0→3) = +20.10 ± 0.20 MHz` (`f3(|0⟩) = 5.309746 GHz → f3(|1⟩) = 5.329844 GHz`).
- **`Q3 → Q0` (queries `#125–132`):** `ζ(3→0) = +13.29 ± 0.61 MHz` (`f0(|0⟩) = 5.464976 GHz → f0(|1⟩) = 5.478270 GHz`), with `Q3` cleanly in `|1⟩` (`ctrl_p1_mean = 0.997`).
- **All 6 other coupled pairs (queries `#113–124`):**
  - `(0, 1)`: `-0.04 ± 0.06 MHz`
  - `(0, 2)`: `-0.03 ± 0.05 MHz`
  - `(0, 4)`: `+0.01 ± 0.05 MHz`
  - `(3, 1)`: `+0.03 ± 0.05 MHz`
  - `(3, 2)`: `-0.09 ± 0.05 MHz`
  - `(3, 4)`: `+0.06 ± 0.05 MHz`
- **Important puzzle to check:** Physically, a pure static $ZZ$ term `2π ζ |11⟩⟨11|` must be **symmetric** (`ζ(0→3) == ζ(3→0)`). Seeing `+20.10 MHz` one way and `+13.29 MHz` the other is a **6.8 MHz mismatch** (`> 10σ`)—either:
  - `Q0`'s `40 ns` pulse / `20 MHz` fit had a slight amplitude/offset/phase effect (notice `ramsey_fit` gave `short_t2 = 0.30 µs` on `Q0` in `q#125–132`), OR
  - There is an **asymmetric / extra effect on `Q0`**, such as `Q0` leaking into `|2⟩` or experiencing a different shift during driving.

### B. Clue #2: `Q0` Driving Ceiling (`0.84`) & Huge `DRAG = -2.0 ns` Improvement
- In Step 4 (`q#82`, `drag = 0`), `Q0`'s single `π`-pulse reached only `P1 = 0.838` (`P0 = 0.26, P1 = 0.64, P2 = 0.10` in 3-state nearest-cluster classification), with an elongated cloud (`1.72`).
- In Step 7 (`drag_sweep_q0124`), changing `DRAG` on `Q0`'s `3π` sequence dramatically changed its result:
  - `drag = +2.0 ns`: `P0 = 0.44, P1 = 0.44, P2 = 0.12` (`p1_proj = 0.528`)
  - `drag =  0.0 ns`: `P0 = 0.20, P1 = 0.70, P2 = 0.10` (`p1_proj = 0.803`)
  - **`drag = -2.0 ns`**: **`P0 = 0.09, P1 = 0.84, P2 = 0.07`** (`p1_proj = 0.980`, `dist_from_c1` dropped **4.4×** from `0.251` to `0.057`)!
- **Why this matters:** Notice `drag` is still improving at the edge of our scan (`-2.0 ns`), and the handout allows `drag` from **`-5.0` to `+5.0 ns`**. `Q0` could be affected by an extra frequency shift under drive or a steep DRAG optimum below `-2.0 ns`.

### C. Clue #3: Strong Flux Crosstalk Into `Q0` (Especially `Q3 → Q0`)
- When applying `flux = +0.25` for `100 ns` to other qubits (`q#154–156`), spectator `Q0` shifted massively in `s_Y`:
  - **`Q3 → Q0` (`q#156`)**: `s_Y(Q0) = -0.907` (`Z = 11.0`, huge!)
  - `Q1 → Q0` (`q#154`): `s_Y(Q0) = -0.280` (`Z = 4.5` vs `sy_ref = +0.429`)
  - `Q2 → Q0` (`q#155`): `s_Y(Q0) = -0.058` (`Z = 3.0` vs `sy_ref = +0.429`)
- **Caveat before claiming:** `Q0`'s `t_flux = 0` reference (`q#134`) had an anomalous `s_Y = +0.429` (all other qubits were near `0`). Even comparing `Q3 → Q0` against `0.0`, **`s_Y = -0.907` is still unmistakable**—so flux crosstalk **`Q3 → Q0`** (and likely smaller leaks from `Q1/Q2/Q4`) is very likely real, especially since `Q0` has the steepest SQUID curve (`d_0 ≈ 0.0`).
- **Next check:** A tiny 2–4 query Flux-Ramsey (`X` & `Y` at `t_flux = 50 ns` and `100 ns` with `set_flux(3, +0.25)` and `flux=0` reference) will give the exact `Q3 → Q0` flux-crosstalk frequency shift and error bar for `submit_discovery`!

### D. Clue #4: `Q0` & `Q1` Hahn Echo Collapse at `10 µs`
- In Step 3 (`echo_q0124.json`):
  - `Q2` (`10 µs`): `c_echo = +0.693` (healthy)
  - `Q3` (`10 µs`): `c_echo = +0.667` (healthy)
  - `Q4` (`10 µs`): `c_echo = +0.752` (healthy)
  - **`Q0` (`10 µs`): `c_echo = -0.213`** (`p1 = 0.606`) -> then `+0.123`, `+0.116`
  - **`Q1` (`10 µs`): `c_echo = -0.280`** (`p1 = 0.640`) -> then `+0.184`, `+0.110`
- **Why this is unusual:** A textbook qubit's Hahn Echo cannot go negative (`p1 > 0.5`)! Something specific to `Q0` and `Q1` (possibly an extra phase error on the midpoint $\pi$-pulse, `Q0`/`Q1` coupling, or a fast non-Markovian / coherent beating effect) inverted their echo signal at `10 µs`.

---

## 5. Concrete Next Steps

1. **Draft discovery report created (free, safe to refine):**
   - See [discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json) — includes **only high-confidence, well-calibrated items** (all 5 `freq_ghz`, all 5 `t1_us`, `q2`/`q3`/`q4` `t2_us`, the `7` `coupled_pairs`, and the confirmed `(Q0, Q3)` static $ZZ$ effect).
   - **Do NOT add unconfirmed clues (`Q0/Q1` echo, `Q1/Q2` flux crosstalk) until verified**, because wrong claims lose points!
2. **Run a small, ultra-targeted confirmation batch (`~5–7 Q` total) before finalizing:**
   - **Q0 DRAG scan below `-2.0 ns`** (`drag = [-5, -4, -3, -2, -1]` ns, isolated `Q0`) + single-pulse check to see if `Q0` reaches `~99%` fidelity!
   - **Exact `Q3 → Q0` (and `Q1 → Q0`) flux crosstalk** (`X & Y` at `t_flux = 0, 20, 60 ns` with `set_flux(3, +0.25)` and `set_flux(1, +0.25)`).
   - **Resolve the `Q0` ↔ `Q3` $ZZ$ asymmetry (`20.1` vs `13.3 MHz`)** using a shorter/cleaner `Q0` Ramsey with `Q3 = 1` (and check if `Q0`'s `drag = -2.0` fixes it!).
   - **Tighten `Q0`/`Q1` `T2*` and check `Q0`/`Q1` Echo** at `[2, 5, 10] µs` to see why they went negative at `10 µs`.
3. **Offline Digital Twin & First Task Submissions (`phase3_ghz/`):**
   - Update `phase3_ghz/simulator.py` with the newly measured `alpha_q`, `d_q`, `Q0` DRAG, and confirmed `Q3 → Q0` flux crosstalk.
   - Optimize `ghz5` (`350 pts`) and `w5` (`150 pts`) completely offline (`0 Q`), then submit only the top verified candidates (`5 Q` each).
