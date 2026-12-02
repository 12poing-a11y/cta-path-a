# -*- coding: utf-8 -*-
"""Day-bar TqSdk shared session: one connect for many fetch_daily_bars calls."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

import tqsdk_client as tq


class _FakeApi:
    def __init__(self) -> None:
        self.closed = False
        self.symbols: list[str] = []

    def get_kline_serial(self, symbol, duration, data_length=2):  # noqa: ANN001
        self.symbols.append(str(symbol))
        # ns since epoch for a fixed Beijing session date
        ns = int(datetime(2026, 12, 1, 0, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1e9)
        return pd.DataFrame(
            [
                {
                    "datetime": ns,
                    "open": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                    "close": 100.5,
                    "volume": 1.0,
                    "close_oi": 10.0,
                }
            ]
        )

    def wait_update(self, deadline=None):  # noqa: ANN001
        return None

    def close(self) -> None:
        self.closed = True


def test_shared_api_opens_once_for_many_fetches(monkeypatch):
    opens: list[_FakeApi] = []

    @contextmanager
    def fake_open(*, root=None):  # noqa: ANN001
        api = _FakeApi()
        opens.append(api)
        yield api
        api.close()

    monkeypatch.setattr(tq, "open_api", fake_open)
    monkeypatch.setattr(tq, "load_credentials", lambda root=None: ("u", "p"))

    with tq.shared_api():
        assert tq.current_shared_api() is opens[0]
        b1, s1 = tq.fetch_daily_bars("CF", main=True, length=10)
        b2, s2 = tq.fetch_daily_bars("SR", main=True, length=10)
        # Nested shared_api must not reconnect.
        with tq.shared_api():
            b3, _ = tq.fetch_daily_bars("MA", main=True, length=10)
            assert tq.current_shared_api() is opens[0]

    assert len(opens) == 1
    assert opens[0].closed is True
    assert tq.current_shared_api() is None
    assert len(b1) == 1 and len(b2) == 1 and len(b3) == 1
    assert s1.startswith("tqsdk:") and s2.startswith("tqsdk:")
    assert opens[0].symbols == ["KQ.m@CZCE.CF", "KQ.m@CZCE.SR", "KQ.m@CZCE.MA"]


def test_fetch_without_shared_opens_per_call(monkeypatch):
    opens: list[_FakeApi] = []

    @contextmanager
    def fake_open(*, root=None):  # noqa: ANN001
        api = _FakeApi()
        opens.append(api)
        yield api
        api.close()

    monkeypatch.setattr(tq, "open_api", fake_open)
    monkeypatch.setattr(tq, "load_credentials", lambda root=None: ("u", "p"))

    tq.fetch_daily_bars("CF", main=True, length=5)
    tq.fetch_daily_bars("SR", main=True, length=5)
    assert len(opens) == 2


def test_shared_api_no_auth_yields_none(monkeypatch):
    monkeypatch.setattr(tq, "load_credentials", lambda root=None: None)
    with tq.shared_api() as api:
        assert api is None
        bars, src = tq.fetch_daily_bars("CF", main=True, length=5)
        assert bars == [] and src == "tqsdk:no-auth"
