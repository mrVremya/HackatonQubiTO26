"""Export (secret-redacted) agent transcripts into conversations/ as Markdown.

Usage: python conversations/export_conversations.py
Reads Antigravity transcript.jsonl files for the main coordinator chat and all
subagents, redacts API keys / passwords, and writes readable Markdown.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

BRAIN = Path.home() / ".gemini/antigravity/brain"
REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "conversations"

MAIN = ("4ea399b8-b631-42de-9a9b-9080eacd1a2b", "Main Coordinator Conversation")
FOLLOWUPS = [
    ("bf7d28e8-851c-424f-9bc3-92f4264f6e49", "GHZ5 Diagnosis & JIT Q1-Last Conversation", "bf7d28e8_conversation.md"),
    ("00982dd2-9a6c-4691-99c2-77d5e3ccca32", "High-Fidelity Cal & Q1 Decisive Test Conversation", "00982dd2_conversation.md"),
    ("6ecaa3e9-7d1b-43ce-b5ba-3c7d1b0cb1dc", "W5 Strategy, Simulator & Calibration Prep Conversation", "6ecaa3e9_conversation.md"),
    ("e7cdc824-4e24-4fd0-906c-9495145f45ef", "W5 Live Calibration & 0.917 Submission Conversation", "e7cdc824_conversation.md"),
    ("b1103838-e63a-4094-a1d3-aa7de064e6a2", "Flux Alien-Effect Discovery (Q3 TLS & High-Flux Probes) Conversation", "b1103838_conversation.md"),
    ("c8ce4e7c-910e-4855-a2ca-7d2fb2e0bfc1", "GHZ5 Review, v5 Pipeline Design & Strategy Conversation", "c8ce4e7c_conversation.md"),
    ("5ce5c26e-279e-4911-b1aa-ae10a39413ac", "GHZ5 v5 Live Calibration (#349-#364) & Discovery Update Conversation", "5ce5c26e_conversation.md"),
]
AGENTS = [
    ("50b49b12-bafb-48b5-84fc-dc0d0df7f9a1", "phase1-coder", "Phase 1 Coding Engineer"),
    ("3b94e059-f6c2-4fc8-b273-3ab08b6cfb51", "phase1-verifier", "Phase 1 Logic & Physics Verifier"),
    ("086ba5c8-c0f8-4f6d-ba8a-9ad2f9d345ea", "phase1-coder", "Phase 2 Coding Engineer"),
    ("17199e31-9b8e-4e6b-bb20-ba1bf30c231a", "phase1-verifier", "Phase 2 Logic & Physics Verifier"),
    ("d3df5592-8e18-4990-9fb9-495184196f27", "phase1-coder", "Phase 3 GHZ Coding Engineer"),
    ("74c793d6-1cd6-49f0-b9bf-1faff2c363f4", "phase1-verifier", "Phase 3 GHZ Logic & Physics Verifier"),
    ("9cfb1442-8876-416e-b9a1-2b1635030b31", "phase1-verifier", "Phase 3 GHZ Re-Verifier"),
]
MAX_TOOL_OUTPUT = 4000

PATTERNS = [
    re.compile(r"qh_[A-Za-z0-9]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"(?i)((?:API_KEY|PASSWORD|SECRET|TOKEN)[\"']?\s*[:=]\s*[\"']?)([^\s\"'\\,]{6,})"),
]


def _env_secrets() -> list[str]:
    vals = []
    env = REPO / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line and any(k in line.upper() for k in ("KEY", "PASSWORD", "SECRET", "TOKEN")):
                v = line.split("=", 1)[1].strip().strip("\"'")
                if len(v) >= 6:
                    vals.append(v)
    return vals


ENV_SECRETS = _env_secrets()


def redact(text: str) -> str:
    for s in ENV_SECRETS:
        text = text.replace(s, "[REDACTED]")
    text = PATTERNS[0].sub("[REDACTED_QHACK_KEY]", text)
    text = PATTERNS[1].sub("[REDACTED_GOOGLE_KEY]", text)
    text = PATTERNS[2].sub(lambda m: m.group(1) + "[REDACTED]", text)
    return text


def _fmt(v) -> str:
    if isinstance(v, str):
        return v
    return json.dumps(v, indent=2, ensure_ascii=False)


def convert(conv_id: str, title: str) -> str | None:
    path = BRAIN / conv_id / ".system_generated/logs/transcript.jsonl"
    if not path.exists():
        return None
    lines = [f"# {title}", "", f"Conversation ID: `{conv_id}`", ""]
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            step = json.loads(raw)
        except ValueError:
            continue
        typ = step.get("type", "")
        ts = step.get("created_at", "")
        content = step.get("content")
        if typ == "USER_INPUT":
            lines += [f"## User ({ts})", "", _fmt(content or ""), ""]
        elif typ == "PLANNER_RESPONSE":
            if content:
                lines += [f"## Assistant ({ts})", "", _fmt(content), ""]
            for tc in step.get("tool_calls", []) or []:
                name = tc.get("name", "tool")
                args = tc.get("args", tc.get("arguments", {}))
                lines += [f"**Tool call: `{name}`**", "", "```json", _fmt(args)[:MAX_TOOL_OUTPUT], "```", ""]
        elif content:
            body = _fmt(content)
            if len(body) > MAX_TOOL_OUTPUT:
                body = body[:MAX_TOOL_OUTPUT] + f"\n... [truncated {len(body) - MAX_TOOL_OUTPUT} chars]"
            lines += [f"<details><summary>{typ or 'step'} ({ts})</summary>", "", "```", body, "```", "", "</details>", ""]
    return redact("\n".join(lines))


def main() -> None:
    (OUT / "agents").mkdir(parents=True, exist_ok=True)
    rows = []
    md = convert(*MAIN)
    if md:
        (OUT / "00_main_conversation.md").write_text(md, encoding="utf-8")
    for cid, title, fname in FOLLOWUPS:
        try:
            fmd = convert(cid, title)
        except PermissionError:
            fmd = None
        if fmd:
            (OUT / fname).write_text(fmd, encoding="utf-8")
    for i, (cid, typ, role) in enumerate(AGENTS, 1):
        md = convert(cid, f"{role} ({typ})")
        if md is None:
            print(f"skip (missing): {role}")
            continue
        slug = re.sub(r"[^a-z0-9]+", "_", f"{typ}_{role}".lower()).strip("_")
        fname = f"{i:02d}_{slug}.md"
        (OUT / "agents" / fname).write_text(md, encoding="utf-8")
        rows.append(f"| {i} | {role} | `{typ}` | [{fname}](agents/{fname}) |")
    readme = [
        "# AI Agent Conversations & Plans",
        "",
        "Exported, secret-redacted transcripts of the main coordinator conversation, all subagents, and planning artifacts for **HackatonQubiTO26 (Artifact X-5)**.",
        "",
        "> **Security note:** API keys and passwords are automatically redacted (`conversations/export_conversations.py`).",
        "",
        "## Start here",
        "",
        "- [PROGRESS_REPORT.md](../PROGRESS_REPORT.md) — how we got from Q=0 to the first ghz5 submission.",
        "- [Main Coordinator Conversation](00_main_conversation.md)",
        "",
        "## Subagent Conversations (coder / independent verifier pairs)",
        "",
        "| # | Role | Agent Type | Transcript |",
        "|---:|---|---|---|",
        *rows,
        "",
        "## Planning & Reference Artifacts",
        "",
        "- [implementation_plan.md](artifacts/implementation_plan.md)",
        "",
    ]
    (OUT / "README.md").write_text("\n".join(readme), encoding="utf-8")
    print(f"Exported main + {len(rows)} subagent transcripts to {OUT}")


if __name__ == "__main__":
    main()
