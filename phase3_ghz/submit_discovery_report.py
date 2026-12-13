"""Validate and (optionally) submit the Artifact X-5 discovery report (0 Q, free!).

Enforces every Handout §5 constraint offline on `--dry-run` before touching the server:
  - Allowed estimate names (`q<k>.freq_ghz`, `q<k>.t1_us`, `q<k>.t2_us`)
  - Valid `coupled_pairs` (distinct qubits in 0..4, max 20)
  - Valid `effect.type` enum (`crosstalk`, `dephasing`, `extra_decay`, `frequency_shift`,
    `leakage`, `readout`, `other`)
  - Parameter names ending in valid unit suffixes (`_ghz`, `_mhz`, `_khz`, `_hz`, `_s`, `_ms`, `_us`, `_ns`)
  - Limits: <= 100 estimates, <= 30 effects, <= 10 params/effect, <= 50 evidence queries/effect,
    <= 2000 chars for condition/description, all numbers finite.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import math
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from phase1.storage import sanitize_for_json, save_json_atomic
from phase2.common import init_device, load_json, resolve_path, setup_env
from qhack_client import Device, QHackError

DEFAULT_DRAFT_PATH = Path("results/discovery_report_draft.json")
DEFAULT_ACK_PATH = Path("results/discovery_report_ack.json")

ALLOWED_ESTIMATES = {
    f"q{q}.{m}" for q in range(5) for m in ("freq_ghz", "t1_us", "t2_us")
}
ALLOWED_EFFECT_TYPES = {
    "crosstalk",
    "dephasing",
    "extra_decay",
    "frequency_shift",
    "leakage",
    "readout",
    "other",
}
ALLOWED_UNIT_SUFFIXES = ("_ghz", "_mhz", "_khz", "_hz", "_s", "_ms", "_us", "_ns")


def validate_discovery_report(report: Mapping[str, Any]) -> list[str]:
    """Return list of schema errors (empty list == 100% valid per Handout §5)."""
    errs: list[str] = []
    estimates = report.get("estimates")
    claims = report.get("claims")
    if not isinstance(estimates, Mapping):
        errs.append("Missing or invalid 'estimates' object")
    else:
        if len(estimates) > 100:
            errs.append(f"Too many estimates ({len(estimates)} > 100)")
        for name, val in estimates.items():
            if name not in ALLOWED_ESTIMATES:
                errs.append(f"Unsupported estimate name {name!r}")
            if not isinstance(val, Mapping) or "value" not in val or "uncertainty" not in val:
                errs.append(f"Estimate {name!r} must have 'value' and 'uncertainty'")
            else:
                v, u = float(val["value"]), float(val["uncertainty"])
                if not math.isfinite(v) or not math.isfinite(u) or u <= 0.0:
                    errs.append(f"Estimate {name!r} has non-finite value or non-positive uncertainty ({v}, {u})")

    if not isinstance(claims, Mapping):
        errs.append("Missing or invalid 'claims' object")
    else:
        pairs = claims.get("coupled_pairs", [])
        if not isinstance(pairs, list) or len(pairs) > 20:
            errs.append("Invalid or too many 'coupled_pairs'")
        else:
            seen: set[tuple[int, int]] = set()
            for pr in pairs:
                if not isinstance(pr, list) or len(pr) != 2:
                    errs.append(f"Invalid pair {pr!r}")
                    continue
                a, b = int(pr[0]), int(pr[1])
                if a == b or a not in range(5) or b not in range(5):
                    errs.append(f"Invalid qubit indices in pair {pr!r}")
                canon = (min(a, b), max(a, b))
                if canon in seen:
                    errs.append(f"Duplicate coupled pair {pr!r}")
                seen.add(canon)

        effects = claims.get("effects", [])
        if not isinstance(effects, list) or len(effects) > 30:
            errs.append("Invalid or too many 'effects'")
        else:
            for idx, eff in enumerate(effects):
                if not isinstance(eff, Mapping):
                    errs.append(f"Effect #{idx} is not an object")
                    continue
                qs = eff.get("qubits", [])
                if not isinstance(qs, list) or not qs or any(int(q) not in range(5) for q in qs):
                    errs.append(f"Effect #{idx} has invalid 'qubits': {qs!r}")
                etype = eff.get("type")
                if etype not in ALLOWED_EFFECT_TYPES:
                    errs.append(f"Effect #{idx} has invalid type {etype!r}; allowed: {sorted(ALLOWED_EFFECT_TYPES)}")
                for field in ("condition", "description"):
                    txt = eff.get(field, "")
                    if not isinstance(txt, str) or not txt.strip():
                        errs.append(f"Effect #{idx} missing non-empty '{field}'")
                    elif len(txt) > 2000:
                        errs.append(f"Effect #{idx} '{field}' exceeds 2000 chars ({len(txt)})")
                params = eff.get("parameters", {})
                if not isinstance(params, Mapping) or len(params) > 10:
                    errs.append(f"Effect #{idx} has invalid 'parameters'")
                else:
                    for pname, pval in params.items():
                        if not any(str(pname).endswith(sfx) for sfx in ALLOWED_UNIT_SUFFIXES):
                            errs.append(f"Effect #{idx} parameter {pname!r} missing unit suffix {ALLOWED_UNIT_SUFFIXES}")
                        if not isinstance(pval, Mapping) or "value" not in pval or "uncertainty" not in pval:
                            errs.append(f"Effect #{idx} parameter {pname!r} missing value/uncertainty")
                        else:
                            v, u = float(pval["value"]), float(pval["uncertainty"])
                            if not math.isfinite(v) or not math.isfinite(u) or u <= 0.0:
                                errs.append(f"Effect #{idx} parameter {pname!r} invalid ({v}, {u})")
                ev = eff.get("evidence", [])
                if not isinstance(ev, list) or not ev or len(ev) > 50:
                    errs.append(f"Effect #{idx} 'evidence' must have 1..50 query numbers (got {len(ev) if isinstance(ev, list) else ev!r})")
    return errs


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Validate and submit Artifact X-5 discovery report (0 Q).")
    ap.add_argument("--report", type=Path, default=DEFAULT_DRAFT_PATH)
    ap.add_argument("--ack-out", type=Path, default=DEFAULT_ACK_PATH)
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true", help="Validate offline only (0 Q).")
    ap.add_argument("--submit", action="store_true", help="Submit via free dev.submit_discovery(...).")
    ap.add_argument("--yes", action="store_true", help="Skip interactive [y/N] confirmation.")
    return ap


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    rep_path = resolve_path(args.report)
    if not rep_path.exists():
        print(f"Error: report file not found: {rep_path}", file=sys.stderr)
        return 1
    report = load_json(rep_path)
    errs = validate_discovery_report(report)

    print("=" * 80)
    print("Artifact X-5 Discovery Report Validation (0 Q)")
    print("=" * 80)
    print(f"  File           : {rep_path}")
    print(f"  Estimates      : {len(report.get('estimates', {}))} parameters")
    print(f"  Coupled pairs  : {report.get('claims', {}).get('coupled_pairs', [])}")
    print(f"  Effects        : {len(report.get('claims', {}).get('effects', []))}")
    for i, eff in enumerate(report.get("claims", {}).get("effects", []), start=1):
        print(
            f"    #{i}: qubits={eff.get('qubits')}, type={eff.get('type')!r}, "
            f"params={list(eff.get('parameters', {}).keys())}, evidence={len(eff.get('evidence', []))} queries"
        )
    if errs:
        print("\n[VALIDATION FAILED]")
        for e in errs:
            print(f"  - {e}")
        return 1
    print("  Schema check   : PASS (100% compliant with Handout §5)")
    print("=" * 80)

    if args.dry_run or not args.submit:
        print("[DRY-RUN] 0 Q spent. Pass --submit to send via free dev.submit_discovery(...).")
        return 0

    if not args.yes:
        ans = input("Submit this discovery report via free dev.submit_discovery(...) (0 Q)? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted by user.")
            return 0

    device = init_device(dev)
    if device is None:
        return 1

    # Convert estimates {"value", "uncertainty"} to (value, uncertainty) tuples expected by client
    est_tuples = {
        k: (float(v["value"]), float(v["uncertainty"]))
        for k, v in report["estimates"].items()
    }
    try:
        ack = device.submit_discovery(estimates=est_tuples, claims=report["claims"])
    except QHackError as exc:
        print(f"[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    ack_payload = {
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "report_path": str(rep_path),
        "ack": ack,
    }
    ack_path = resolve_path(args.ack_out)
    save_json_atomic(ack_path, sanitize_for_json(ack_payload))
    print(f"\n[SUBMITTED — 0 Q] Server ack: {ack}")
    print(f"Saved ack to   : {ack_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
