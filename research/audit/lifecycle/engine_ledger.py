# -*- coding: utf-8 -*-
"""Read-only engine ledger hook for the LC-4 reconciliation (spec §11.4).

``PositionEngine.manage`` and ``PositionEngine.fill_selected`` are wrapped for the duration of a
simulation. Each call's increments to ``acc['price_pnl']`` and ``acc['day_cost']`` are recorded
and attributed to the position object that the call touched. No engine source is edited, and
the wrappers return exactly what the originals return.

Attribution rules:
* a fill call must create exactly one position (the signal layer fills one candidate per call);
  a fill that creates none but still moves the ledger is recorded as unattributed;
* every ``manage`` call must reference a position created by a fill; an unknown position is an
  unattributed increment;
* the closed-trade row returned by ``manage`` is the same dict object the engine appends to
  ``closed_pnls``, so closed trades map back to their ledger records by identity.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator


@dataclass
class PositionRecord:
    pos: dict[str, Any]
    code: str
    calls: list[tuple[str, float, float, str]] = field(default_factory=list)
    closed_row: dict[str, Any] | None = None
    closed_day: str | None = None
    exit_px: float | None = None  # full-precision exit fill price (captured, see install())

    @property
    def realized_or_open_total(self) -> float:
        """Sum over all engine increments of this position: price minus cost."""
        return float(sum(dp - dc for _d, dp, dc, _k in self.calls))

    def add(self, day: str, dp: float, dc: float, kind: str) -> None:
        self.calls.append((day, float(dp), float(dc), kind))


class EngineLedger:
    def __init__(self) -> None:
        self.recs: dict[int, PositionRecord] = {}
        self.day_hooked: dict[str, float] = defaultdict(float)
        self.unattributed: list[dict[str, Any]] = []
        self.engine: Any = None
        self.n_manage = 0
        self.n_fill = 0
        self._fc_log: list[float] | None = None  # fill_cost price arguments seen inside one manage()

    # ----------------------------------------------------------------- info captured from the engine
    @property
    def slippage_ticks(self) -> float:
        return float(self.engine.slippage_ticks)

    @property
    def fee_mult(self) -> float:
        return float(self.engine.fee_mult)

    @property
    def main_map(self) -> Any:
        return self.engine.main_map

    @property
    def adj(self) -> dict:
        return self.engine.adj

    def _rec(self, pos: dict[str, Any], code: str) -> PositionRecord:
        rec = self.recs.get(id(pos))
        if rec is None:
            rec = PositionRecord(pos=pos, code=str(code))
            self.recs[id(pos)] = rec
        return rec

    def _record_unattributed(self, day: str, dp: float, dc: float, where: str) -> None:
        self.unattributed.append({"date": day, "price": float(dp), "cost": float(dc), "where": where})

    # ----------------------------------------------------------------- install / uninstall
    @contextmanager
    def install(self) -> Iterator["EngineLedger"]:
        import historical_backtest as hb
        from book_core import PositionEngine

        orig_manage = PositionEngine.manage
        orig_fill = PositionEngine.fill_selected
        orig_fill_cost = hb.fill_cost
        ledger = self

        def fill_cost(*args, **kwargs):
            # Read-only observation of the price argument the engine itself passes to its fill cost.
            # Inside manage() the last such call before a closed row is the exit fill at the exact
            # (unrounded) exit price; the closed row only carries round(exit, 4).
            if ledger._fc_log is not None:
                price = args[1] if len(args) > 1 else kwargs.get("price")
                ledger._fc_log.append(float(price) if price is not None else float("nan"))
            return orig_fill_cost(*args, **kwargs)

        def manage(eng, code, p, d, *, prev_d, nxt, acc):
            if ledger.engine is None:
                ledger.engine = eng
            pb, cb = float(acc["price_pnl"]), float(acc["day_cost"])
            ledger._fc_log = []
            try:
                row = orig_manage(eng, code, p, d, prev_d=prev_d, nxt=nxt, acc=acc)
            finally:
                captured, ledger._fc_log = ledger._fc_log, None
            dp = float(acc["price_pnl"]) - pb
            dc = float(acc["day_cost"]) - cb
            ledger.n_manage += 1
            day = str(d)[:10]
            if id(p) not in ledger.recs:
                ledger._record_unattributed(day, dp, dc, "manage_unknown_position")
            else:
                ledger.recs[id(p)].add(day, dp, dc, "manage")
            if dp or dc:
                ledger.day_hooked[day] += dp - dc
            if row is not None and id(p) in ledger.recs:
                rec = ledger.recs[id(p)]
                rec.closed_row = row
                rec.closed_day = day
                rec.exit_px = float(captured[-1]) if captured else None
            return row

        def fill_selected(eng, selected, pos, d, *, acc):
            if ledger.engine is None:
                ledger.engine = eng
            before = set(pos.keys())
            pb, cb = float(acc["price_pnl"]), float(acc["day_cost"])
            out = orig_fill(eng, selected, pos, d, acc=acc)
            dp = float(acc["price_pnl"]) - pb
            dc = float(acc["day_cost"]) - cb
            ledger.n_fill += 1
            day = str(d)[:10]
            created = [pos[k] for k in pos.keys() - before]
            if len(created) > 1:
                raise RuntimeError(f"fill_selected created {len(created)} positions in one call")
            if not created:
                if dp or dc:
                    ledger._record_unattributed(day, dp, dc, "fill_without_position")
            else:
                p = created[0]
                code = str(p.get("code") or (selected[0].get("code") if selected else ""))
                ledger._rec(p, code).add(day, dp, dc, "fill")
            if dp or dc:
                ledger.day_hooked[day] += dp - dc
            return out

        PositionEngine.manage = manage
        PositionEngine.fill_selected = fill_selected
        hb.fill_cost = fill_cost
        try:
            yield self
        finally:
            PositionEngine.manage = orig_manage
            PositionEngine.fill_selected = orig_fill
            hb.fill_cost = orig_fill_cost

    # ----------------------------------------------------------------- exact trade view
    @staticmethod
    def exact_row(row: dict[str, Any], rec: "PositionRecord") -> tuple[dict[str, Any], list[str]]:
        """Trade row with full-precision prices taken from the engine's own state.

        The closed row stores ``round(x, 4)`` for entry, exit, stop and entry_orig. The three-ledger
        identity must use the unrounded values the engine booked. Each substitute is checked against
        the rounded value the engine wrote; a mismatch is returned as a problem (the run then fails).
        """
        problems: list[str] = []
        p = rec.pos
        if rec.exit_px is None:
            problems.append("exit_px_not_captured")
            return dict(row), problems
        entry = float(p["entry"])
        exit_px = float(rec.exit_px)
        stop = float(p["stop"]) if p.get("stop") is not None else None
        entry_orig = float(p.get("entry_orig", p["entry"])) if row.get("roll_events") else None
        checks = [
            ("entry", round(entry, 4), row.get("entry")),
            ("exit", round(exit_px, 4), row.get("exit")),
            ("stop", round(stop, 4) if stop is not None else None, row.get("stop")),
        ]
        if entry_orig is not None:
            checks.append(("entry_orig", round(entry_orig, 4), row.get("entry_orig")))
        for name, got, written in checks:
            if got != written:
                problems.append(f"{name}_rounding_check:{got}!={written}")
        ex = dict(row)
        ex["entry"] = entry
        ex["exit"] = exit_px
        ex["stop"] = stop
        if entry_orig is not None:
            ex["entry_orig"] = entry_orig
        return ex, problems

    # ----------------------------------------------------------------- summaries
    def closed_records(self) -> list[PositionRecord]:
        return [r for r in self.recs.values() if r.closed_row is not None]

    def open_records(self) -> list[PositionRecord]:
        return [r for r in self.recs.values() if r.closed_row is None]
