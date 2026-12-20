"""Golden tests for perf.metrics. All fixtures are synthetic (no market data)."""

from datetime import date, timedelta
from decimal import Decimal as D

from foliosimlab.perf.metrics import (
    cagr,
    daily_returns,
    index_growth,
    max_drawdown,
    sharpe,
    sortino,
    turnover,
    twr,
    twr_index,
    volatility,
    xirr,
    xirr_cashflows,
)

D0 = date(2024, 1, 1)


def ser(*vals: str) -> list[tuple[date, D]]:
    return [(D0 + timedelta(days=i), D(v)) for i, v in enumerate(vals)]


def close(a: D | None, b: str, tol: str = "1e-8") -> bool:
    assert a is not None
    return abs(a - D(b)) <= D(tol)


def test_twr_no_flows() -> None:
    # 100 -> 110 -> 99: 1.1 * 0.9 - 1 = -0.01
    assert twr(ser("100", "110", "99")) == D("-0.01")


def test_twr_neutral_to_flow() -> None:
    # Day 2: +100 deposit, value 210 => r = (210-100)/100 - 1 = 0.10; day 3: 231 => 0.10
    s = ser("100", "210", "231")
    f = [(D0 + timedelta(days=1), D("100"))]
    assert twr(s, f) == D("0.21")
    assert twr_index(s, f)[-1][1] == D("1.21")


def test_twr_edges() -> None:
    assert twr([]) is None
    assert twr(ser("100")) is None
    assert twr(ser("0", "5")) is None


def test_cagr() -> None:
    # 100 -> 121 over exactly 730 days => (1.21)^(0.5) - 1 = 0.1
    s = [(D0, D("100")), (D0 + timedelta(days=730), D("121"))]
    assert close(cagr(s), "0.1")
    assert cagr(ser("100")) is None
    assert cagr(ser("0", "10")) is None


def test_xirr_reference_example() -> None:
    # Classic reference (Excel docs): -10000 @2008-01-01, 2750 @2008-03-01,
    # 4250 @2008-10-30, 3250 @2009-02-15, 2750 @2009-04-01 => 0.373362535
    cfs = [
        (date(2008, 1, 1), D("-10000")),
        (date(2008, 3, 1), D("2750")),
        (date(2008, 10, 30), D("4250")),
        (date(2009, 2, 15), D("3250")),
        (date(2009, 4, 1), D("2750")),
    ]
    assert close(xirr_cashflows(cfs), "0.373362535", "1e-6")


def test_xirr_series() -> None:
    # 100 invested, 110 after 365 days, no flows => 10 %
    s = [(D0, D("100")), (D0 + timedelta(days=365), D("110"))]
    assert close(xirr(s), "0.1", "1e-9")
    # Deposit of 100 at day 365 (value 210 = 110 + 100): still 10 % over the year
    # 100 invested at t0, 100 at t1; ends 210 at t1 => 10 % on the first, 0 % on second.
    f = [(D0 + timedelta(days=365), D("100"))]
    s2 = [(D0, D("100")), (D0 + timedelta(days=365), D("210"))]
    assert close(xirr(s2, f), "0.1", "1e-9")


def test_xirr_none_cases() -> None:
    assert xirr([]) is None
    assert xirr(ser("100")) is None
    assert xirr(ser("0", "0")) is None  # all-zero flows
    assert xirr(ser("100", "0")) is None  # no inflow => no sign change


def test_volatility() -> None:
    # returns 0.01, -0.01: mean 0, sample var = 0.0002 => std = sqrt(0.0002)
    r = [D("0.01"), D("-0.01")]
    assert close(volatility(r), str(D("0.0002").sqrt() * D(252).sqrt()))
    assert volatility([D("0.01")]) is None
    assert volatility([]) is None


def test_max_drawdown() -> None:
    # 100,120,90,100,125 : trough 90/120-1 = -0.25; under water day1 -> day4 = 3 days
    assert max_drawdown(ser("100", "120", "90", "100", "125")) == (D("-0.25"), 3)
    # never regained: peak day1, last day3 => 2 days
    assert max_drawdown(ser("100", "120", "90", "80")) == (
        D("-0.3333333333"),
        2,
    )


def test_max_drawdown_none() -> None:
    assert max_drawdown(ser("1", "2", "3")) == (D(0), 0)
    assert max_drawdown([]) == (D(0), 0)
    assert max_drawdown(ser("5")) == (D(0), 0)


def test_sharpe_sortino() -> None:
    r = [D("0.02"), D("-0.01"), D("0.03"), D("0.00")]
    # mean 0.01; deviations .01,-.02,.02,-.01 => sq sum 0.001 => sample var 0.001/3
    sd = (D("0.001") / 3).sqrt()
    assert close(sharpe(r), str(D("0.01") / sd * D(252).sqrt()))
    # downside dev = sqrt((0.01^2)/4) = 0.005
    assert close(sortino(r), str(D("0.01") / D("0.005") * D(252).sqrt()))
    # rf 0.0252/yr => 0.0001/day
    ex_mean = D("0.0099")
    assert close(sharpe(r, D("0.0252")), str(ex_mean / sd * D(252).sqrt()))


def test_sharpe_sortino_edges() -> None:
    assert sharpe([D("0.01")]) is None
    assert sharpe([D("0.01"), D("0.01")]) is None  # zero std
    assert sortino([D("0.01"), D("0.02")]) is None  # no downside
    assert sortino([]) is None


def test_turnover() -> None:
    s = ser("100", "200")  # avg NAV 150
    assert turnover([D("30"), D("-45")], s) == D("0.5")
    assert turnover([], []) is None


def test_daily_returns_rejects_unordered() -> None:
    import pytest

    with pytest.raises(ValueError):
        daily_returns([(D0, D(1)), (D0, D(2))])


def test_inception_return_of_the_first_day() -> None:
    # 100 in on day 1, 99 at its end, then +10 %: 0.99 * 1.1 - 1 = 0.089
    s, f = ser("99", "108.9"), [(D0, D("100"))]
    assert twr(s, f) == D("0.1")
    assert twr(s, f, inception=True) == D("0.089")
    assert [v for _, v in twr_index(s, f, inception=True)] == [D("0.99"), D("1.089")]
    assert [r for _, r in daily_returns(s, f)] == [D("0.1")]  # the sample stays as it was


def test_inception_counts_flows_booked_before_the_first_value() -> None:
    # Money booked the day before the first value belongs to the first period.
    f = [(D0 - timedelta(days=1), D("100"))]
    assert twr(ser("99"), f, inception=True) == D("-0.01")


def test_inception_without_positive_inflow_has_no_first_return() -> None:
    s = ser("0", "100", "110")
    for first in ([], [(D0, D("-5"))], [(D0, D("5")), (D0, D("-5"))]):
        f = [*first, (D0 + timedelta(days=1), D("100"))]
        assert twr(s, f, inception=True) == twr(s, f) == D("0.1")
        assert twr_index(s, f, inception=True) == twr_index(s, f)
        assert xirr(s, f, inception=True) == xirr(s, f)


def test_drawdown_and_growth_measure_from_the_base_of_the_index() -> None:
    # Index 0.9 -> 0.99 after 365 days: depth -0.1 from the base 1, never regained.
    index = [(D0, D("0.9")), (D0 + timedelta(days=365), D("0.99"))]
    growth, depth, days = index_growth(index, index)
    assert (growth, depth, days) == (D("-0.01"), D("-0.1"), 365)


def test_money_put_into_an_empty_portfolio_pays_its_costs() -> None:
    days = [D0 + timedelta(days=n) for n in range(6)]
    # Funded on day 1 (cost 2 of 100), emptied on day 2 (cost 2), idle, 100 again (cost 4), flat.
    series = list(zip(days, [D(0), D(98), D(0), D(0), D(96), D(96)], strict=True))
    flows = [(days[1], D(100)), (days[2], D(-96)), (days[4], D(100))]
    index = twr_index(series, flows, inception=True)
    # r: day 1 = 98/100 - 1; day 2 = (0 + 96)/98 - 1; day 4 = 96/100 - 1; idle days flat.
    after = D("0.98") * (D(96) / 98)
    assert [d for d, _ in index] == days
    assert [x for _, x in index] == [1, D("0.98"), after, after, after * D("0.96"),
                                     after * D("0.96")]  # fmt: skip
    assert twr(series, flows, inception=True) == (after * D("0.96") - 1).quantize(D("1e-10"))
    growth, depth, under = index_growth(index, series)
    # Annualised from day 1, the first with money; the empty days after it count.
    assert growth == cagr([(days[1], D(1)), (days[5], index[-1][1])])
    assert depth == index[-1][1] - 1 and under == 4
    # The one-off returns are no day-to-day returns.
    assert [d for d, _ in daily_returns(series, flows)] == [days[2], days[5]]


def test_an_empty_opening_without_inflow_has_no_return() -> None:
    series = [(D0, D(0)), (D0 + timedelta(days=1), D(0)), (D0 + timedelta(days=2), D(0))]
    assert twr(series, inception=True) is None
    index = twr_index(series, inception=True)
    assert [x for _, x in index] == [1, 1, 1]
    assert index_growth(index, series) == (None, D(0), 0)


def test_instalment_lost_to_its_fee_entirely() -> None:
    series = [(D0, D(0)), (D0 + timedelta(days=365), D(0))]
    flows = [(D0 + timedelta(days=365), D(1))]
    assert twr(series, flows) == D(-1)
    assert index_growth(twr_index(series, flows), series)[1] == D(-1)
