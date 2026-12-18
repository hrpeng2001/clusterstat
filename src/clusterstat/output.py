"""JSON, CSV and (optional) pandas output for lists of record dicts."""
from __future__ import annotations

import csv
import datetime as _dt
import json
from typing import Any, Dict, Iterable, List, Optional, Sequence

SCHEMA_VERSION = 1


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def envelope(command: str, **payload: Any) -> Dict[str, Any]:
    """Every ``--json`` answer has ``schema``, ``command`` and ``generated_at`` first."""
    out: Dict[str, Any] = {"schema": SCHEMA_VERSION, "command": command, "generated_at": now_iso()}
    out.update(payload)
    return out


def dumps(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=False, default=str)


def _cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, (list, dict)):
        return json.dumps(v, default=str)
    return v


def order_columns(rows: Sequence[Dict[str, Any]], columns: Optional[Sequence[str]] = None) -> List[str]:
    cols = [c for c in (columns or []) if any(c in r for r in rows)]
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


def write_csv(rows: Sequence[Dict[str, Any]], path: str, columns: Optional[Sequence[str]] = None) -> str:
    cols = order_columns(rows, columns)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow([_cell(r.get(c)) for c in cols])
    return path


def to_dataframe(rows: Iterable[Dict[str, Any]], columns: Optional[Sequence[str]] = None):
    """Records -> pandas DataFrame (needs ``pip install clusterstat[pandas]``)."""
    import pandas as pd  # optional dependency
    rows = list(rows)
    return pd.DataFrame(rows, columns=order_columns(rows, columns) if rows else None)
