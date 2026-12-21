"""Smoke tests for the Streamlit dashboard."""

from pathlib import Path

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest

APP = Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py"


@pytest.fixture
def app():
    at = AppTest.from_file(str(APP), default_timeout=30)
    at.run()
    return at


def test_app_runs_without_errors(app):
    assert not app.exception
    assert app.title[0].value == "Corporate Treasury Cockpit"


def test_kpis_match_reference_portfolio(app):
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Gross debt"] == "EUR 1,378m"
    assert metrics["Weighted average maturity"] == "2.5 years"
    assert metrics["Maturity wall 2028"] == "EUR 512m"
    assert metrics["Liquidity coverage 12M"] == "8.6x"


def test_has_one_tab_per_module(app):
    labels = [tab.label for tab in app.tabs]
    assert labels[0] == "1 · Financing portfolio"
    assert labels[1] == "2 · Interest rates"
    assert labels[2] == "3 · Covenants"
    assert labels[3] == "4 · Liquidity"
    assert labels[4] == "5 · Guarantees"
    assert labels[5] == "6 · Investments"
    assert len(labels) == 6


def test_cash_input_changes_liquidity_coverage(app):
    app.number_input(key="cash").set_value(0.0).run()
    metrics = {m.label: m.value for m in app.metric}
    # Without cash only the EUR 450m undrawn RCF covers the EUR 87m maturing in 12M.
    assert metrics["Liquidity coverage 12M"] == "5.2x"


def test_schedule_switches_instrument(app):
    app.selectbox(key="instrument").set_value("ECA-2033").run()
    assert not app.exception
    schedule = app.dataframe[1].value
    assert (schedule["principal"] == 6.0).all()


def test_interest_tab_shows_kpis(app):
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Floating share of debt"] == "25%"
    assert metrics["Swap market value"].startswith("EUR")


def test_without_swap_floating_share_is_unhedged(app):
    app.slider(key="swap_notional").set_value(0).run()
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Floating share of debt"] == "40%"
    assert metrics["Swap fixed rate"] == "no swap"


def test_covenant_tab_shows_breach_probability(app):
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Leverage 2026Q4"] == "2.37x"
    assert metrics["Breach probability (any test)"].endswith("%")


def test_liquidity_tab_runs_stress_tests(app):
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Liquidity reserve today"] == "EUR 750m"
    assert "Worst stress: lowest headroom" in metrics


def test_guarantee_tab(app):
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Guarantee lines"] == "EUR 1,500m"
    assert metrics["Used"] == "EUR 779m"


def test_investment_tab_flags_breach(app):
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Cash investments"] == "EUR 300m"
    assert metrics["Policy breaches"] == "1"


def test_downgrade_adds_breaches(app):
    app.slider(key="notches").set_value(1).run()
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Policy breaches"] == "2"
