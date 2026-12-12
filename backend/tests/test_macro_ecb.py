"""ECB macro adapter: synthetic CSV fixtures, no network."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from foliosimlab.data.macro_ecb import (
    EcbMacroProvider,
    MacroSeries,
    load_series,
    update_macro,
)
from foliosimlab.data.observations import ObservationStatus, ObservationStore
from foliosimlab.data.ports import FundamentalProvider, ProviderError

FIX = Path(__file__).parent / "fixtures" / "ecb_macro"
HICP = MacroSeries("hicp", "h", "ICP", "M.U2", "percent", "monthly", 20, date(2024, 1, 1))
DAILY = MacroSeries("daily", "d", "EST", "B.X", "percent", "daily", 1, date(2024, 1, 1))
NOW = datetime(2024, 6, 1, tzinfo=UTC)


def dt(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


def provider(files: dict[str, str], series: list[MacroSeries]) -> EcbMacroProvider:
    def fetch(url: str) -> str:
        for flow, name in files.items():
            if f"/{flow}/" in url:
                if name == "FAIL":
                    raise ProviderError("data.error.network", url)
                return (FIX / name).read_text()
        raise AssertionError(url)

    return EcbMacroProvider(fetch, series, now=NOW)


def test_yaml_series_and_protocol() -> None:
    keys = {s.key for s in load_series()}
    assert keys == {"hicp_ea_annual", "deposit_facility_rate", "estr", "gov_yield_10y"}
    assert all(s.lag_days >= 1 for s in load_series())
    assert isinstance(provider({}, []), FundamentalProvider)


def test_parsing_and_lag_rule() -> None:
    p = provider({"ICP": "hicp.csv"}, [HICP])
    obs = p.observations("macro:ecb:hicp", date(2024, 1, 1), date(2024, 12, 31))
    assert [o.value for o in obs] == [Decimal("2.8"), Decimal("2.6")]  # empty value skipped
    assert obs[0].observed_at == dt(2024, 1, 31)  # period end
    assert obs[0].available_at == dt(2024, 2, 21)  # Jan 31 + 20 days, next midnight
    assert obs[1].observed_at == dt(2024, 2, 29)  # leap year
    assert all(o.available_at > o.observed_at for o in obs)
    d = provider({"EST": "daily.csv"}, [DAILY]).observations(
        "macro:ecb:daily", date(2024, 5, 1), date(2024, 5, 31)
    )
    assert d[0].observed_at == dt(2024, 5, 2) and d[0].available_at == dt(2024, 5, 4)


def test_bad_rows_and_unknown_entity() -> None:
    p = EcbMacroProvider(lambda _u: "TIME_PERIOD,OBS_VALUE\n2024,1.0\n", [HICP])
    with pytest.raises(ProviderError) as e:
        p.observations("macro:ecb:hicp", date(2024, 1, 1), date(2024, 2, 1))
    assert e.value.key == "data.error.bad_response"
    with pytest.raises(ProviderError):
        p.observations("macro:ecb:nope", date(2024, 1, 1), date(2024, 2, 1))


def test_update_is_idempotent_and_as_of_respects_available_at(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path)
    p = provider({"ICP": "hicp.csv"}, [HICP])
    assert update_macro(store, p, date(2024, 12, 31)).appended == {"macro:ecb:hicp": 2}
    assert update_macro(store, p, date(2024, 12, 31)).appended == {"macro:ecb:hicp": 0}
    assert len(list(store.root.glob("*.parquet"))) == 1
    before = store.as_of("macro:ecb:hicp", "value", dt(2024, 2, 20))
    assert before.status is ObservationStatus.MISSING  # Jan value not yet available
    after = store.as_of("macro:ecb:hicp", "value", dt(2024, 2, 21))
    assert after.observation is not None and after.observation.value == Decimal("2.8")


def test_revision_appends_and_is_not_backdated(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path)
    update_macro(store, provider({"ICP": "hicp.csv"}, [HICP]), date(2024, 12, 31))
    res = update_macro(store, provider({"ICP": "hicp_revised.csv"}, [HICP]), date(2024, 12, 31))
    assert res.appended == {"macro:ecb:hicp": 1}
    # Feb value known as 2.6 until the revision was fetched (NOW), then 2.4.
    old = store.as_of("macro:ecb:hicp", "value", dt(2024, 5, 31))
    new = store.as_of("macro:ecb:hicp", "value", NOW)
    assert old.observation is not None and old.observation.value == Decimal("2.6")
    assert new.observation is not None and new.observation.value == Decimal("2.4")


def test_network_failure_leaves_store_unchanged(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path)
    res = update_macro(store, provider({"ICP": "FAIL"}, [HICP]), date(2024, 12, 31))
    assert res.errors["macro:ecb:hicp"].key == "data.error.network"
    assert not store.root.exists()
    # one series failing does not touch or block the other
    p = provider({"ICP": "FAIL", "EST": "daily.csv"}, [HICP, DAILY])
    res = update_macro(store, p, date(2024, 12, 31))
    assert res.appended == {"macro:ecb:daily": 2} and list(res.errors) == ["macro:ecb:hicp"]
