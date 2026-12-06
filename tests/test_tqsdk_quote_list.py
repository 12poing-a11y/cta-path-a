# -*- coding: utf-8 -*-
"""Offline: multi-contract quotes must use get_quote_list, not get_quote(*syms)."""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from tqsdk_client import fetch_option_chain_snapshot, quotes_by_symbol


def _quote(
    symbol: str,
    *,
    last: float = 100.0,
    bid: float = 99.0,
    ask: float = 101.0,
    strike: float | None = None,
    option_class: str = "",
    oi: float = 10.0,
) -> SimpleNamespace:
    return SimpleNamespace(
        last_price=last,
        pre_close=last,
        bid_price1=bid,
        ask_price1=ask,
        strike_price=strike,
        option_class=option_class,
        open_interest=oi,
        expire_datetime=None,
        last_exercise_datetime=None,
        datetime="2026-12-04 14:50:00.000000",
        _symbol=symbol,
    )


class FakeApi:
    """Mirrors TqSdk 3.10: get_quote(self, symbol) only; batch is get_quote_list."""

    def __init__(self, option_symbols: list[str] | None = None) -> None:
        self.option_symbols = option_symbols or [
            "CZCE.CF701C15000",
            "CZCE.CF701P15000",
            "CZCE.CF701C15200",
        ]
        self.get_quote_calls: list[tuple] = []
        self.get_quote_list_calls: list[list[str]] = []

    def get_quote(self, *args: object) -> SimpleNamespace:
        self.get_quote_calls.append(args)
        # Same error the live collector hit: 2 positional args = self + symbol.
        if len(args) != 1:
            raise TypeError(
                f"TqApi.get_quote() takes 2 positional arguments but {len(args) + 1} were given"
            )
        symbol = str(args[0])
        return self._make_quote(symbol)

    def get_quote_list(self, symbols: list[str]) -> list[SimpleNamespace]:
        if not isinstance(symbols, list):
            raise TypeError("get_quote_list() expected symbols: List[str]")
        self.get_quote_list_calls.append(list(symbols))
        return [self._make_quote(s) for s in symbols]

    def query_options(self, underlying_symbol: str | None = None, expired: bool = False) -> list[str]:
        return list(self.option_symbols)

    def wait_update(self, deadline: float | None = None) -> bool:
        return True

    def close(self) -> None:
        return None

    @staticmethod
    def _make_quote(symbol: str) -> SimpleNamespace:
        name = symbol.split(".", 1)[-1]
        if "C" in name[4:] and "P" not in name[4:]:
            side, strike = "CALL", None
        elif "P" in name[4:]:
            side, strike = "PUT", None
        else:
            side, strike = "", None
        digits = "".join(ch for ch in name[4:] if ch.isdigit())
        if digits:
            strike = float(digits)
        if side:
            return _quote(symbol, last=80.0, bid=78.0, ask=82.0, strike=strike, option_class=side)
        return _quote(symbol, last=15100.0, bid=15099.0, ask=15101.0)


def test_quotes_by_symbol_batch_uses_get_quote_list_not_starargs() -> None:
    api = FakeApi()
    symbols = ["CZCE.CF701C15000", "CZCE.CF701P15000", "CZCE.CF701C15200"]

    with pytest.raises(TypeError, match="takes 2 positional arguments but 4 were given"):
        api.get_quote(*symbols)

    api.get_quote_calls.clear()
    api.get_quote_list_calls.clear()
    q_by = quotes_by_symbol(api, symbols)
    assert api.get_quote_list_calls == [symbols]
    # batch path must not call get_quote at all (star-args or per-leg)
    assert api.get_quote_calls == []
    assert set(q_by) == set(symbols)
    assert q_by[symbols[0]].bid_price1 == 78.0
    assert q_by[symbols[1]].option_class == "PUT"


def test_quotes_by_symbol_single_uses_get_quote() -> None:
    api = FakeApi()
    q_by = quotes_by_symbol(api, ["CZCE.CF701"])
    assert q_by["CZCE.CF701"].last_price == 15100.0
    assert api.get_quote_calls == [("CZCE.CF701",)]
    assert api.get_quote_list_calls == []


def test_fetch_fast_path_batch_quote_no_typeerror(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi()

    @contextmanager
    def _open_api(*, root=None):
        yield api

    monkeypatch.setattr("tqsdk_client.load_credentials", lambda root=None: ("u", "p"))
    monkeypatch.setattr("tqsdk_client.open_api", _open_api)

    out = fetch_option_chain_snapshot(
        "CF2701",
        compute_iv=False,
        overall_deadline_s=30.0,
        max_options=120,
    )
    assert api.get_quote_list_calls == [list(api.option_symbols)]
    assert all(len(call) == 1 for call in api.get_quote_calls)
    assert api.get_quote_calls[0] == ("CZCE.CF701",)
    notes = out.get("notes") or []
    assert not any(str(n).startswith("batch_quote:TypeError") for n in notes)
    assert "TypeError" not in str(notes)
    assert len(out["rows"]) == 3
    assert out["n_with_bid_ask"] == 3
    assert out["rows"][0]["bid"] == 78.0
    assert out["rows"][0]["ask"] == 82.0
