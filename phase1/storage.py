"""Dashboard-compatible atomic JSON storage and resume loaders for Phase 1 calibration.

All output schemas match `dashboard/parser.py`:
- `save_device_info`       -> Case 4 (`detected_kind == "device_info"`)
- `save_single_experiment` -> Case 1 (`detected_kind == "experiment"`)
- `save_sweep`             -> Case 7 (`detected_kind == "sweep"`)
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from qhack_client import Result

RECOGNIZED_SWEEP_AXES = (
    "amplitudes",
    "frequencies_ghz",
    "frequencies",
    "durations_ns",
    "durations",
    "fluxes",
    "phases_rad",
    "x",
)

# Top-level keys that trigger other parser branches in dashboard/parser.py
_FORBIDDEN_SWEEP_TOP_KEYS = frozenset(
    {"result", "qubits", "i", "q", "report", "approx_frequencies_ghz", "task_id", "score", "estimates", "claims"}
)


def _jsonable(obj: Any) -> Any:
    """Convert NumPy scalars/arrays and Path objects into JSON-serializable Python types."""
    if isinstance(obj, np.generic):
        val = obj.item()
        if isinstance(val, float) and not math.isfinite(val):
            raise ValueError(f"Non-finite float cannot be serialized to JSON: {val!r}")
        return val
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, complex):
        return {"real": float(obj.real), "imag": float(obj.imag)}
    if isinstance(obj, Path):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def sanitize_for_json(obj: Any) -> Any:
    """Recursively convert NumPy/complex/Path values and replace non-finite floats with None."""
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, np.generic):
        return sanitize_for_json(obj.item())
    if isinstance(obj, np.ndarray):
        return [sanitize_for_json(v) for v in obj.tolist()]
    if isinstance(obj, complex):
        return {
            "real": sanitize_for_json(float(obj.real)),
            "imag": sanitize_for_json(float(obj.imag)),
        }
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_for_json(v) for v in obj]
    return obj


def save_json_atomic(path: str | Path, payload: Any, *, indent: int = 2) -> Path:
    """Atomically write a JSON file using a sibling temporary file + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = fh.name
            json.dump(payload, fh, indent=indent, allow_nan=False, default=_jsonable)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        return target
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def result_to_iq_dict(res: Result) -> dict[str, Any]:
    """Serialize a qhack_client.Result IQ matrix to {'qubits', 'i', 'q'}."""
    return {
        "qubits": [int(q) for q in res.qubits],
        "i": res.i.tolist(),
        "q": res.q.tolist(),
    }


def make_sweep_point(
    x_val: float,
    res: Result,
    ops: Sequence[dict[str, Any]],
    point_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a single point dict for a dashboard-compatible sweep JSON."""
    item: dict[str, Any] = {
        "query_number": res.query_number,
        "cost": float(res.cost) if res.cost is not None else None,
        "query_cost_total": (
            float(res.query_cost_total) if res.query_cost_total is not None else None
        ),
        "x": float(x_val),
        "operations": sanitize_for_json(list(ops)),
        "result": result_to_iq_dict(res),
    }
    if point_meta:
        item["point_meta"] = sanitize_for_json(point_meta)
    return item


def save_device_info(path: str | Path, info: dict[str, Any]) -> Path:
    """Save dev.info() payload (dashboard parser Case 4: detected_kind == 'device_info')."""
    if "approx_frequencies_ghz" not in info:
        raise ValueError("device_info payload must contain 'approx_frequencies_ghz'")
    return save_json_atomic(path, sanitize_for_json(info))


def save_single_experiment(
    path: str | Path,
    res: Result,
    ops: Sequence[dict[str, Any]],
    metadata: dict[str, Any] | None = None,
) -> Path:
    """Save a single dev.run() result (dashboard parser Case 1: detected_kind == 'experiment')."""
    payload: dict[str, Any] = {
        "query_number": res.query_number,
        "cost": float(res.cost) if res.cost is not None else None,
        "query_cost_total": (
            float(res.query_cost_total) if res.query_cost_total is not None else None
        ),
        "operations": sanitize_for_json(list(ops)),
        "result": result_to_iq_dict(res),
    }
    if metadata:
        payload["metadata"] = sanitize_for_json(metadata)
    return save_json_atomic(path, payload)


def save_sweep(
    path: str | Path,
    axis_name: str,
    axis_values: Sequence[float],
    points: Sequence[dict[str, Any]],
    metadata: dict[str, Any] | None = None,
) -> Path:
    """Save a parameter sweep incrementally (dashboard parser Case 7: detected_kind == 'sweep').

    `axis_name` should be one of `RECOGNIZED_SWEEP_AXES` (e.g. 'amplitudes',
    'frequencies_ghz', 'durations_ns', 'fluxes', 'phases_rad', 'x').
    Only the axis values corresponding to completed `points` are stored in the top-level
    axis list so partial sweeps stay aligned for dashboard plotting; the full planned axis
    can be stored in `metadata`.
    """
    if axis_name not in RECOGNIZED_SWEEP_AXES:
        raise ValueError(
            f"axis_name {axis_name!r} is not recognized by dashboard/parser.py; "
            f"choose one of {RECOGNIZED_SWEEP_AXES}"
        )
    if axis_name in _FORBIDDEN_SWEEP_TOP_KEYS:
        raise ValueError(f"axis_name {axis_name!r} collides with parser top-level keys")

    n_pts = len(points)
    aligned_axis = [float(v) for v in list(axis_values)[:n_pts]]
    if len(aligned_axis) < n_pts:
        aligned_axis = [float(pt.get("x", idx)) for idx, pt in enumerate(points)]

    payload: dict[str, Any] = {
        axis_name: aligned_axis,
        "results": sanitize_for_json(list(points)),
    }
    if metadata:
        payload["metadata"] = sanitize_for_json(metadata)
    return save_json_atomic(path, payload)


def load_device_info(path: str | Path) -> dict[str, Any]:
    """Load a previously saved device_info.json file."""
    with Path(path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "approx_frequencies_ghz" not in data:
        raise ValueError(f"{path} is not a valid device_info JSON file")
    return data


def load_experiment(path: str | Path) -> dict[str, Any]:
    """Load a single experiment JSON file and reconstruct its qhack_client.Result."""
    with Path(path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("result"), dict):
        raise ValueError(f"{path} is not a valid single-experiment JSON file")
    res = Result.from_json(
        data["result"],
        query_number=data.get("query_number"),
        cost=data.get("cost"),
        query_cost_total=data.get("query_cost_total"),
    )
    return {
        "result": res,
        "operations": data.get("operations", []),
        "metadata": data.get("metadata", {}),
        "raw": data,
    }


def load_sweep(path: str | Path) -> dict[str, Any]:
    """Load a sweep JSON file and reconstruct Result objects for each completed point."""
    with Path(path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ValueError(f"{path} is not a valid sweep JSON file")

    axis_name = "x"
    axis_values: list[float] = []
    for candidate in RECOGNIZED_SWEEP_AXES:
        if isinstance(data.get(candidate), list):
            axis_name = candidate
            axis_values = [float(v) for v in data[candidate]]
            break

    raw_points: list[dict[str, Any]] = data["results"]
    parsed_points: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_points):
        iq_block = item.get("result")
        if not isinstance(iq_block, dict):
            raise ValueError(f"{path}: point {idx} missing 'result' IQ block")
        res = Result.from_json(
            iq_block,
            query_number=item.get("query_number"),
            cost=item.get("cost"),
            query_cost_total=item.get("query_cost_total"),
        )
        x_val = (
            axis_values[idx]
            if idx < len(axis_values)
            else float(item.get("x", idx))
        )
        parsed_points.append(
            {
                "x": float(x_val),
                "result": res,
                "operations": item.get("operations", []),
                "point_meta": item.get("point_meta", {}),
                "raw": item,
            }
        )

    if not axis_values:
        axis_values = [pt["x"] for pt in parsed_points]

    return {
        "axis_name": axis_name,
        "axis_values": axis_values,
        "points": parsed_points,
        "raw_points": raw_points,
        "metadata": data.get("metadata", {}),
        "raw": data,
    }
