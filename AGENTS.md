# HackatonQubiTO26 — Agent Guidelines & Learned Best Practices

Distilled from Phase 1–3 engineering, physics verification audits, and Artifact X-5 diagnostic/progress reports (`conversations/agents/`, `PROGRESS_REPORT.md`, `results/`).

## 1. Q-Budget, Dry-Run, & API Safety
- **Always Ask Before Launching on Server:** Never launch any live server command (`dev.run`, `dev.submit_task`, `dev.calibration`, or even live CLI executions against the server) without explicitly asking the user first.
- **Zero-Cost Dry Runs:** `--dry-run` / `--dry` must make **zero** calls to `dev.run`, `dev.calibration`, `dev.submit_task`, or `dev.submit_discovery`. Handle `quote_time() -> None`.
- **Pre-Query Guards:** Route every charged `dev.run()` through `ctx.guarded_run()`, calling free `dev.quote()` first, enforcing `--max-q`, and prompting `[y/N]` unless `--yes` is passed. Abort locally before charging if `quote_time() >= 120.0` seconds.
- **No Retries & Atomic Saves:** Never retry on `ConnectionLost`. Save every sweep point atomically (`sibling-temp` + `os.replace`) so `--resume-dir` can recover mid-sweep.
- **Read-Only Prerequisite Loading:** When running a `--steps` subset with `--resume-dir`, load prerequisites with `allow_live=False` and raise `RuntimeError` if any required artifact or sweep point is missing—never silently execute or charge excluded steps.
- **Resume Precedence:** `find_resume_file` must return `None` if `resume_dir is None` (never silently resume from `output_dir`). When `resume_dir` is set, check `output_dir` before `resume_dir` so newer progress isn't shadowed by stale partial sweeps.
- **Hardware & API Limits:** Never emit `idle(0)`. Keep pulse amplitudes in `(0, 1]` (align `pi2_amp` and `clamp_amp` to `[0.005, 1.0]`), ops `<= 25`, total duration `<= 70.2 us`. Always index IQ data via `res[q]`, never raw `res.i[idx]`.

## 2. Physics, Fitting, & Numerical Conditioning
- **Ramsey Sign Convention (Handout §3.2):**
  $s_X = b_0 + A e^{-t/T_2}\cos(2\pi\,df\,t + \theta_0)$, $s_Y = b_0 - A e^{-t/T_2}\sin(2\pi\,df\,t + \theta_0)$, so $Z = s_X - i s_Y \propto e^{+i(2\pi\,df\,t + \theta_0)}$ with exact shared DC offset $b_0$ and `freq_ghz = f_drive_ghz + df`.
- **O(1) Natural Units & SVD Covariances:** Never fit `df` in GHz with `t` and `T2` in ns ($\kappa(J^T J) \sim 10^{18}\text{–}10^{20}$). Parameterize Ramsey fits in $O(1)$ natural units (`t_us`, `df_mhz`, `gamma2_per_us = 1/t2_us`), wrap `th0` into $(-\pi, \pi]$, use column-norm scaling in `_lm_fit`, and compute uncertainties via column-normalized SVD of `J` (never `inv(J.T @ J)`), propagating `t2_err_us = gamma2_err / gamma2^2`.
- **Ramsey Nyquist Window:** Keep minimum delay spacing small enough to avoid aliasing off-resonant qubits that aren't flat in Step 2 (e.g., `RAMSEY_IDLE_NS = [0, 10, 40, 180, 900, 4500]` gives $\pm 50\text{ MHz}$ Nyquist). Flag `near_ramsey_nyquist_limit` if $|df| > 0.85\,f_{\text{nyq}}$, and initialize amplitude from `mags[argmin(t_ns)]` rather than `mags[0]`.
- **EM `|1>` Separation Guard:** When using 2-component EM to separate a partially excited `|0> + |1>` cloud, verify component 0 still matches `|0>` (`w0_sum >= 5.0`, `sigma0_em < 1.5 * sigma0`, `c0_em_shift < 1.2 * sigma0`) so EM cannot falsely lock onto a distant `|2>` leakage cluster.
- **Refined Rabi Bounds:** Off-resonant Rabi oscillates faster ($\Omega_{\text{eff}} > \Omega$), causing coarse Step 2 to underestimate `pi_amp`; use `[0.60, 1.65] * init_pi_amp` (clamped to `[0.01, 1.50]`).
- **Q0/Q3 Sequential Isolation:** Never drive Q0 into `|1>` before Q3's $\pi$-pulse or leave both in `|1>` during `T1`, `ef` ($1\to 2$) spectroscopy, or coherence sweeps—split into Q0/Q3-isolated groups (`[0,1,2,4]` vs `[3]`).
- **Leakage-Aware DRAG & Short-Delay Coherence:** Select DRAG by minimizing 2D IQ distance to `|1>` / `|2>` leakage (never maximize linear `p1_proj`, which rewards `|2>` projection > 1). Always include short delays (`0.2–2 us`) in Ramsey/Echo sweeps—a `10 us` minimum delay misses non-Markovian revivals (`Q1` `491 ns` revival period).
- **Digital Twin & Summary Merging:** Keep `phase3_ghz/simulator.py` synchronized with `high_fidelity_cal_summary.json` (true `Q0` freq/amp, SQUID `d_0`/`d_3`, `XY` `g_ab`, and calibrated `CZ` angles). Merge summary JSONs across substeps (`--substeps cz` + `cnot`, `--verify-pop` + `--verify-parity` + `--submit`) so later runs never overwrite earlier metrics with `null`.
- **Verify Hypotheses Before Spending 5 Q:** Use targeted `~1–2 Q` diagnostics (`step5_diagnostics.py`) to falsify hypotheses (e.g., `(2,3)` coupling, `(Q0,Q1)` anti-parallel DFS) before submitting tasks or discovery claims.

## 3. Artifact X-5 Chip Findings (Verified Across 310 Queries)
- **Exact 5-Edge Topology (`coupled_pairs`):** `[[0,1], [0,2], [0,3], [0,4], [3,4]]`. Pairs `(1,3)` (`#236–239`) and `(2,3)` (`#295–296`, `Q0=|0>`) were explicitly disproved (earlier Phase 2 Step 1 hits were `Q0=|1>` `ZZ` artifacts).
- **Calibrated Qubit Parameters (flux 0, isolated):**
  - `Q0`: `f = 5.458341 ± 0.000049 GHz`, `pi_amp = 0.4004 ± 0.0111` (`drag = 0.0`, flat `93.8%` `1π–5π`), `T1 = 53.9 ± 8.6 µs`, `T2* = 7.4 ± 2.5 µs`, `α0 = -212.9 MHz`, `d0 = 0.3811 ± 0.0006`.
  - `Q1`: `f = 5.171586 ± 0.000020 GHz`, `pi_amp = 0.4105`, `T1 = 68.9 ± 17.8 µs`, non-Markovian `T2` (omit from `estimates`), `α1 = -255.5 MHz`, `d1 = 0.55`.
  - `Q2`: `f = 5.061387 ± 0.000020 GHz`, `pi_amp = 0.4278`, `T1 = 55.1 ± 9.8 µs`, `T2* = 11.6 ± 7.4 µs`, `α2 = -219.8 MHz`, `d2 = 0.51`.
  - `Q3`: `f = 5.309746 ± 0.000050 GHz`, `pi_amp = 0.3727`, `T1 = 40.2 ± 5.8 µs`, `T2* = 54.5 ± 25.1 µs`, `α3 = -199.1 MHz`, `d3 = 0.3517 ± 0.0060`.
  - `Q4`: `f = 4.930193 ± 0.000015 GHz`, `pi_amp = 0.1365`, `T1 = 86.4 ± 16.8 µs`, `T2* = 34.7 ± 20.5 µs`, `α4 = -185.6 MHz`, `d4 = 0.60`.
- **Transverse `XY` Couplings (`g_ab`):** `(0,4) = 1.910 MHz`, `(0,1) = 1.840 MHz`, `(0,2) = 1.720 MHz`, `(3,4) = 1.582 MHz`; **`(0,3): g_03 = 0.0 ± 0.3 MHz`** (pure longitudinal `ZZ` coupler!).
- **4 Confirmed Alien Laws (Submitted in Discovery Report, `0 Q`, `14` estimates / `9` claims):**
  1. **`(Q0, Q3)` Symmetric Pure Static `ZZ` (`+20.10 ± 0.25 MHz`, `g_03 ≈ 0`):** `f_3(|1>_0) = 5.329844 GHz` (`+20.10 MHz`) and `f_0(|1>_3) = 5.478270 GHz` (`+19.93 MHz`); all other coupled pairs `< 0.09 MHz`. Enables `70–80 ns` selective `CNOT(0->3)` (`98%` flip).
  2. **`Q1` Non-Markovian Coherence Revival (`f_rev = 2.04 ± 0.15 MHz`, `T_rev = 491 ± 35 ns`):** Ramsey visibility dips to `0.50–0.59` at `~200–250 ns` (`T_rev/2`) regardless of `CZ`/`flux-CZ`, revives to `0.77–1.00` at `490–540 ns` (`1×T_rev`) and `2040 ns` (`4×T_rev`), while Hahn Echo anti-refocuses at `500 ns` (`0.472`) and inverts at `10 µs` (`-0.280`).
  3. **`Q0` Non-Markovian Low-Frequency Dephasing:** Hahn Echo refocuses completely at `800 ns` (`1.028` vs Ramsey `0.915`), stays high at `2 µs` (`0.899`), inverts negative at `10 ± 2 µs` (`-0.213`), and revives at `25–55 µs` (`vis = 0.323` at `55 µs`).
  4. **Native `CZ(0, 1)` `+14.5% ± 1.6%` Over-Rotation (`> 9σ`):** Reaches $\pi$ at `T_π = 174.9 ± 5.0 ns` (vs nominal `200 ns`) across 5 independent calibrations, despite idle `ZZ(0,1) ≈ 0`; `CZ(0,4) = 200.0 ns`, `CZ(0,2) = 191.9 ns`.
- **Disproved Mirages (Do NOT Claim):** `Q0` `17%` readout error, `Q0` `drag = -2.5 ns`, `ZZ(0->3) ≠ ZZ(3->0)` asymmetry, `Q3 -> Q0` flux crosstalk (`+0.36 ± 0.42 MHz` = 0 once `Q0` was on resonance), `(1,3)` & `(2,3)` coupling, `Q0/Q4` `T1` thermal offset, and `(Q0,Q1)` anti-parallel DFS (`#300–303`).
- **Best Live Submissions (`Q = 148.94`, `eff = 80.11%`, `#1` Live = `319.36`):** `w5 F' = 0.917` (`#273`, `300.96 ns` zero-`CZ` `branch_q4_q3`), `ghz5 F' = 0.746` (`#294`, `789.8 ns` interleaved `Q1`-revival v3; `v4` CPMG-2 got `0.725`).

## 4. Code & Dashboard Conventions
- Keep `phase1/` and `tests/` pure Python stdlib + NumPy (no `scipy` or `matplotlib` imports).
- Ensure all saved JSON schemas match `dashboard/parser.py` (`device_info`, `experiment`, `sweep`), and keep summary files free of keys that falsely trigger `discovery_report`.
