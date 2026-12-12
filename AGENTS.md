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
- **Leakage-Aware DRAG & Short-Delay Coherence:** Select DRAG by minimizing 2D IQ distance to `|1>` / `|2>` leakage (never maximize linear `p1_proj`, which rewards `|2>` projection > 1). Always include short delays (`0.5–2 us`) in Ramsey/Echo sweeps—a `10 us` minimum delay missed Q1's `~1.4 us` decay and produced a bogus `500 us` fit.
- **Digital Twin & Summary Merging:** Keep `phase3_ghz/simulator.py` synchronized with the latest chip discoveries (`T2(Q1)`, `Q0` DRAG, calibrated `CZ` angles) before trusting `digital_twin_predicted`. Merge summary JSONs across substeps (`--substeps cz` + `cnot`, `--verify-pop` + `--verify-parity` + `--submit`) so later runs never overwrite earlier metrics with `null`.

## 3. Artifact X-5 Chip Findings
- **Double-Hub Topology (`7` Coupled Pairs):** `[0,1], [0,2], [0,3], [0,4], [1,3], [2,3], [3,4]`; `Q1, Q2, Q4` are mutually uncoupled spokes.
- **Q0–Q3 Strong Static $ZZ$ (`+20.10 ± 0.20 MHz`):** `f_3(|0>_0) = 5.309746 GHz`, `f_3(|1>_0) = 5.329844 GHz` (all other 6 pairs `< 0.09 MHz`). Replace slow `CZ(0,3)` with a frequency-selective `CNOT(0->3)` (`120 ns`, `93.8%` contrast), and use `15 ns` broadband pulses + `~32.5 ns` $ZZ$-revival wait on `(Q0, Q3)` for parity tomography.
- **Q3 → Q0 Flux Crosstalk:** `set_flux(3, +0.25)` shifts `Q0` by `-6.28 ± 0.42 MHz`.
- **Q0 DRAG & Readout Error:** `Q0` needs `drag = -2.5 ns` (lifts `3pi` excitation from `~80%` to `95.2%`) and has `~17.4%` `|1> -> |0>` readout assignment error (does not penalize `submit_task`, only local verification unless mitigated).
- **Q1 Fast Dephasing (`T2 ~ 1.3–1.5 us`):** `Q1` dephases ~30× faster than other qubits (`c_echo = 0.27` at `2 us`). In `ghz5`, entangle `Q1` **last** (after `CZ(0,2)`, `CZ(0,4)`, and `CNOT(0->3)`) to cut `Q1`'s active superposition time from `912 ns` to `257 ns`.
- **Calibrated `CZ` Durations & Lifetimes:** `CZ(0,1) = 177.39 ns`, `CZ(0,2) = 174.35 ns`, `CZ(0,4) = 200.0 ns`; $T_1 \in [40.2, 86.4]\,\mu\text{s}$ across Q0–Q4.

## 4. Code & Dashboard Conventions
- Keep `phase1/` and `tests/` pure Python stdlib + NumPy (no `scipy` or `matplotlib` imports).
- Ensure all saved JSON schemas match `dashboard/parser.py` (`device_info`, `experiment`, `sweep`), and keep summary files free of keys that falsely trigger `discovery_report`.
