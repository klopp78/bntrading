from __future__ import annotations

import json
from pathlib import Path


def analyze() -> None:
    events = []
    base_dir = Path(__file__).resolve().parent
    paths = [
        base_dir / "downloads" / "vps-20260428" / "execution_state.json",
        base_dir / "logs" / "execution_state.json",
    ]

    for path in paths:
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        events.extend(data.get("events", []))

    stats = {
        "total": len(events),
        "reasons": {},
        "pnl_sum": 0,
        "win_count": 0,
        "loss_count": 0,
        "be_count": 0,
        "repeats": {},
    }

    for event in events:
        reason = event.get("status") or event.get("reason")
        stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1

        pnl = event.get("pnl_pct", 0)
        stats["pnl_sum"] += pnl
        if pnl > 0.5:
            stats["win_count"] += 1
        elif pnl < -0.5:
            stats["loss_count"] += 1
        else:
            stats["be_count"] += 1

        symbol = event.get("symbol")
        stats["repeats"][symbol] = stats["repeats"].get(symbol, 0) + 1

    stats["high_freq"] = {symbol: count for symbol, count in stats["repeats"].items() if count > 2}
    print(json.dumps(stats, indent=2, ensure_ascii=False))


analyze()
