"""Gemini API client with automatic model downgrade fallback for Artifact X-5 analysis."""

from __future__ import annotations

import json
import os
import re
import re
import ssl
import urllib.error
import urllib.request
from typing import Any

import certifi

# Verified working fallback chain (preferred: Gemini 4 Hydrogen, then fast free-tier models)
MODEL_FALLBACK_CHAIN = [
    "gemini-4-hydrogen",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

ARTIFACT_X5_SYSTEM_PROMPT = """You are an expert experimental quantum physicist & quantum control engineer assisting a team in the QuTOHack 2026 "The Alien Quantum Chip — Artifact X-5" hackathon.

Key physical facts of Artifact X-5:
- 5 flux-tunable transmon qubits labeled 0..4 (labels are scrambled, physical topology is unknown).
- Weakly anharmonic oscillators (|0>, |1>, |2>, ...), negative anharmonicity alpha_q < 0.
- Operations:
  1. set_flux(qubit, flux in [-0.5, 0.5]): instant, persists until changed; f_q(phi) = (f_max - alpha) * [cos^2(pi*phi) + d_q^2 sin^2(pi*phi)]^(1/4) + alpha.
  2. pulse(qubit, amplitude in [-1, 1], frequency_ghz, duration_ns in [0.5, 1000], phase_rad=0..2pi, drag in [-5, 5]): lifted Gaussian (sigma=T/4), E(tau) = 2*pi*K_q*amp*[g(tau) + i*drag*dg/dtau]. Phase-continuous oscillators per drive frequency.
  3. cz(a, b, duration_ns=None): free evolution T/2 -> instant conditional phase exp(i*pi*T/T_nom) on |11> ONLY if (a,b) are physically coupled -> free evolution T/2. Uncoupled pairs only evolve freely.
  4. idle(duration_ns <= 200000): free evolution + Lindblad decoherence (T1 relaxation, T2 dephasing).
- Readout: simultaneous Z-basis readout returning raw 2D IQ clouds (I + 1j*Q), isotropic 2D Gaussian per level |0>, |1>, |2>.
- Scoring & Budget:
  - Query cost Q = max(shots/500, 0.2) * (1 + T/1000 ns) * (1 + 0.25*(n_meas - 1)), where idle counts at 0.02 weight.
  - Efficiency = 1 / (1 + Q / 600). Live Score = (350 * F'_ghz5 + 150 * F'_w5) * Efficiency.
  - Calibration report costs 3.0 Q; task submission costs 5.0 Q; discovery report is FREE.
  - Law Bonus (up to 175 pts, NOT multiplied by efficiency): rewards discovering true hidden non-textbook physical effects (types: crosstalk, dephasing, extra_decay, frequency_shift, leakage, readout, other), coupled_pairs, and accurate parameter estimates with calibrated uncertainties. Wrong/unsupported claims deduct points!

Always be concise, quantitative, cost-conscious (minimize Q!), and directly actionable for a hackathon team."""


def _ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=certifi.where())


def _call_gemini(
    prompt: str,
    *,
    system_instruction: str = ARTIFACT_X5_SYSTEM_PROMPT,
    temperature: float = 0.25,
    max_output_tokens: int = 2400,
    response_mime_type: str | None = None,
) -> tuple[str, str, list[str]]:
    """Call Gemini generateContent with automatic model downgrade fallback.

    Returns (model_used, response_text, errors_encountered).
    Raises RuntimeError if every model in the fallback chain fails.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured in .env")

    gen_cfg: dict[str, Any] = {
        "temperature": temperature,
        "maxOutputTokens": max_output_tokens,
    }
    if response_mime_type:
        gen_cfg["responseMimeType"] = response_mime_type

    payload = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": gen_cfg,
    }
    body = json.dumps(payload).encode("utf-8")
    ctx = _ssl_context()
    errors: list[str] = []

    for idx, model in enumerate(MODEL_FALLBACK_CHAIN):
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        timeout_s = 35 if idx == 0 else 25
        try:
            with urllib.request.urlopen(req, timeout=timeout_s, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            candidates = data.get("candidates") or []
            if not candidates:
                errors.append(f"{model}: empty candidates")
                continue
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            if not text:
                errors.append(f"{model}: empty text response")
                continue
            return model, text, errors
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            errors.append(f"{model}: HTTP {e.code} ({err_body})")
        except Exception as e:
            errors.append(f"{model}: {type(e).__name__}: {e}")

    raise RuntimeError("All Gemini models failed: " + " | ".join(errors))


def _extract_schematic_update(markdown_text: str) -> tuple[str, dict[str, Any]]:
    """Extract optional ```json:schematic_update ... ``` block from Gemini output."""
    pattern = re.compile(r"```json:schematic_update\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
    match = pattern.search(markdown_text)
    if not match:
        return markdown_text, {}
    try:
        parsed = json.loads(match.group(1))
        if not isinstance(parsed, dict):
            return markdown_text, {}
        cleaned = pattern.sub("", markdown_text).strip()
        return cleaned, parsed
    except Exception:
        return markdown_text, {}


def analyze_upload_with_gemini(
    digest_json: str,
    user_notes: str = "",
    schematic_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze a newly uploaded Alien Chip result file using Gemini."""
    schem_str = json.dumps(schematic_context or {}, indent=2)[:3500]
    prompt = f"""Analyze this newly uploaded Artifact X-5 experimental result file.

### Uploaded Data Digest
```json
{digest_json}
```

### Uploader Notes
{user_notes or "(none provided)"}

### Current Known Chip Schematic (for context)
```json
{schem_str}
```

Please provide a crisp, structured Markdown analysis with these exact sections:
1. **What Was Measured** — concise summary of experiment type, qubits, shots, and Q cost.
2. **Key Quantitative Findings** — extract frequencies, IQ center shifts, cloud separation/elongation (|0>/|1>/|2> indicators), calibration values, or sweep oscillations.
3. **Anomalies & Potential Hidden Alien Laws** — flag anything unusual (crosstalk on unaddressed qubits, unexpected frequency shifts, leakage to |2>, asymmetric decay, readout anomalies, etc.) and state which Discovery Report effect type it could correspond to (or explicitly note if behavior looks standard/textbook).
4. **Immediate Next Action (Low-Q)** — 1–2 concrete follow-up measurements or parameter updates to log in the schematic.

You may include a ```mermaid diagram if helpful (e.g., `flowchart LR` for qubit coupling or pulse sequence).

If this data gives concrete parameter values or coupling evidence to update our chip schematic, append at the very end a single fenced block in this exact format (omit fields you do not have evidence for):
```json:schematic_update
{{
  "qubits": {{
    "0": {{"freq_ghz": "...", "alpha_mhz": "...", "t1_us": "...", "t2_us": "...", "drive_k": "...", "flux_d": "...", "readout_notes": "...", "anomalies": "..."}}
  }},
  "pairs": [
    {{"q_a": 0, "q_b": 1, "status": "coupled|uncoupled|suspected", "notes": "..."}}
  ]
}}
```"""

    try:
        model, text, fallback_errs = _call_gemini(prompt, temperature=0.2, max_output_tokens=2200)
        cleaned_text, extracted = _extract_schematic_update(text)
        if fallback_errs:
            cleaned_text += f"\n\n---\n*Model fallback note: used `{model}` after earlier attempts failed ({len(fallback_errs)} fallback(s)).*"
        return {
            "status": "ok",
            "model": model,
            "analysis": cleaned_text,
            "extracted_findings": extracted,
            "error": "",
        }
    except Exception as exc:
        return {
            "status": "error",
            "model": "",
            "analysis": "",
            "extracted_findings": {},
            "error": str(exc),
        }


def synthesize_and_propose_with_gemini(
    *,
    uploads: list[dict[str, Any]],
    trials: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    schematic: dict[str, Any],
    focus_prompt: str = "",
) -> dict[str, Any]:
    """Synthesize ALL discoveries so far and propose a concrete new solution/experiment plan."""
    uploads_brief = []
    for u in uploads[:25]:
        uploads_brief.append(
            {
                "id": u["id"],
                "file": u["original_name"],
                "kind": u["detected_kind"],
                "qubits": u["qubits"],
                "queries": u["query_numbers"],
                "cost_q": u["cost"],
                "notes": u["notes"],
                "ai_analysis_excerpt": (u.get("gemini_analysis") or "")[:1200],
            }
        )

    trials_brief = [
        {
            "id": t["id"],
            "title": t["title"],
            "category": t["category"],
            "qubits": t["qubits"],
            "status": t["status"],
            "cost_q": t["cost_q"],
            "queries": t["query_numbers"],
            "params": t["parameters_text"][:300],
            "outcome": t["outcome_notes"][:400],
        }
        for t in trials[:30]
    ]

    checkpoints_brief = [
        {
            "id": c["id"],
            "title": c["title"],
            "ghz5_score": c["ghz5_score"],
            "w5_score": c["w5_score"],
            "total_q": c["total_q"],
            "pairs": c["discovered_pairs"],
            "findings": c["key_findings_text"][:500],
            "summary": c["summary"][:400],
        }
        for c in checkpoints[:15]
    ]

    context_blob = json.dumps(
        {
            "schematic": schematic,
            "checkpoints": checkpoints_brief,
            "trials": trials_brief,
            "uploads": uploads_brief,
        },
        indent=2,
    )[:26000]

    prompt = f"""You are reviewing our team's ENTIRE progress on **Artifact X-5 (The Alien Quantum Chip)** so far.

### Team Focus / Question
{focus_prompt or "Synthesize everything discovered so far and propose the highest-value, lowest-Q next experiment & strategy toward GHZ-5, W-5, and the Discovery Report."}

### Full Dashboard State
```json
{context_blob}
```

Produce a clear, executive-ready Markdown report with these exact sections:
1. **Executive Summary of Discovered Physics** — what we reliably know about Q0–Q4 (frequencies, anharmonicities, T1/T2, readout, drive strengths), confirmed/suspected coupled pairs, and suspected hidden alien laws.
2. **Critical Unknowns & Bottlenecks** — what is still blocking high-fidelity `ghz5` (350 pts), `w5` (150 pts), or high-value Discovery Report claims (175 pts).
3. **Proposed New Solution & Next Experiment Plan** — give 2–3 concrete, ordered steps with:
   - Exact `qhack_client` operation ideas (pulse/set_flux/cz/idle parameters, shots, measured qubits),
   - Rough $Q$ budget justification (remember $Q_0 = 600$, keep shots economical!),
   - What result will confirm or falsify the hypothesis.
4. **Discovery Report Readiness Check** — which claims/estimates look safe to submit vs. which need more evidence before risking wrong-claim penalties.
5. **Visual Topology / Circuit Diagram** — include a concise ```mermaid diagram (`graph LR` or `flowchart LR`) illustrating the current known 5-qubit connectivity and/or proposed GHZ-5 / W-5 entangling sequence.

At the very end of your response, append a single fenced block in this exact format containing all confirmed/updated qubit parameters and pair coupling statuses so the Overview & Schematic can auto-update (omit fields with no evidence):
```json:schematic_update
{{
  "qubits": {{
    "0": {{"freq_ghz": "...", "alpha_mhz": "...", "t1_us": "...", "t2_us": "...", "drive_k": "...", "flux_d": "...", "readout_notes": "...", "anomalies": "..."}}
  }},
  "pairs": [
    {{"q_a": 0, "q_b": 1, "status": "coupled|uncoupled|suspected", "notes": "..."}}
  ]
}}
```"""

    try:
        model, text, fallback_errs = _call_gemini(prompt, temperature=0.3, max_output_tokens=3200)
        cleaned_text, extracted = _extract_schematic_update(text)
        if fallback_errs:
            cleaned_text += f"\n\n---\n*Model fallback note: used `{model}` after {len(fallback_errs)} earlier model attempt(s) failed.*"
        return {
            "status": "ok",
            "model": model,
            "full_markdown": cleaned_text,
            "extracted_findings": extracted,
            "error": "",
        }
    except Exception as exc:
        return {
            "status": "error",
            "model": "",
            "full_markdown": "",
            "extracted_findings": {},
            "error": str(exc),
        }


def extract_schematic_from_report_with_gemini(report_markdown: str) -> dict[str, Any]:
    """Use Gemini to extract structured Q0-Q4 parameters and coupled pairs from an existing report."""
    # First check if the report already contains an embedded json:schematic_update block
    _, embedded = _extract_schematic_update(report_markdown)
    if embedded and (embedded.get("qubits") or embedded.get("pairs")):
        return {"status": "ok", "model": "embedded", "extracted_findings": embedded, "error": ""}

    prompt = f"""Extract all concrete Artifact X-5 qubit parameters (Q0..Q4) and coupled-pair statuses mentioned in the following report.

Return ONLY a single JSON object (inside ```json ... ``` or raw JSON) with this exact schema:
{{
  "qubits": {{
    "0": {{
      "freq_ghz": "...",
      "alpha_mhz": "...",
      "t1_us": "...",
      "t2_us": "...",
      "drive_k": "...",
      "flux_d": "...",
      "readout_notes": "...",
      "anomalies": "..."
    }}
  }},
  "pairs": [
    {{"q_a": 0, "q_b": 1, "status": "coupled|uncoupled|suspected", "notes": "..."}}
  ]
}}

Rules:
- Only include keys/qubits/pairs that have actual values stated in the report. Omit unknown/missing fields.
- Keep values concise (e.g. "5.480 GHz", "38.4 ± 2.5", "pi_amp=0.42 @ 40ns").

### Report Text
{report_markdown[:18000]}"""

    try:
        model, text, _ = _call_gemini(
            prompt,
            temperature=0.1,
            max_output_tokens=2400,
            response_mime_type="application/json",
        )
        m = re.search(r"```(?:json(?::schematic_update)?)?\s*(\{[\s\S]*?\})\s*```", text)
        raw_json = m.group(1) if m else text[text.find("{") : text.rfind("}") + 1]
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict):
            raise ValueError("Gemini did not return a JSON object")
        return {"status": "ok", "model": model, "extracted_findings": parsed, "error": ""}
    except Exception as exc:
        return {"status": "error", "model": "", "extracted_findings": {}, "error": str(exc)}
