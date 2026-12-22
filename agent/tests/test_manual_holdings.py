"""Manual holdings: nothing is guessed, and only symbols reach the price source."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backtest.loaders import yahoo_client
from src.portfolio import manual
from src.portfolio.config import PortfolioSettingsStore
from src.portfolio.fx import FxQuote
from src.portfolio.service import PortfolioService
from src.portfolio.store import PortfolioStore

NOW = datetime.now(timezone.utc)
RATES = {"USD": Decimal(1), "CNY": Decimal(7), "HKD": Decimal(8), "PLN": Decimal(4), "GBP": Decimal("0.8")}
LIST = "IKE; PKN.PL; 2,5; 80\nIKE; HSBA.UK; 10; 900; GBX\nPlan A; PKN.PL; 1\n"


def _yahoo(price=100.0, currency="PLN", **extra):
    return {"name": "Example", "type": "EQUITY", "currency": currency, "price": price,
            "time": int(NOW.timestamp()), **extra}


def quotes(symbols):
    prices = {"PKN.WA": ("PLN", 100.0), "HSBA.L": ("GBP", 12.0)}
    return {
        symbol: {"name": symbol, "asset_type": "stock", "currency": prices[symbol][0],
                 "market_price": prices[symbol][1], "price_as_of": NOW.isoformat()}
        if symbol in prices else {"error": f"Yahoo does not know {symbol}."}
        for symbol in dict.fromkeys(symbols)
    }


@pytest.fixture
def service(tmp_path):
    settings = PortfolioSettingsStore(tmp_path / "portfolio.json")
    settings.save({"display_currency": "PLN", "sources": []})
    return PortfolioService(
        PortfolioStore(tmp_path / "snapshots.sqlite3"), settings_store=settings, holding_quotes=quotes,
        fx_fetcher=lambda: FxQuote(RATES, NOW.isoformat(), NOW.date().isoformat()),
    )


@pytest.mark.parametrize(("raw", "expected"), [
    ("PKN.PL", "PKN.WA"), ("head.uk", "HEAD.L"), ("MU.US", "MU.US"), ("SXR8.DE", "SXR8.DE"), ("PKO.WA", "PKO.WA"),
])
def test_broker_suffixes_become_market_suffixes(raw, expected):
    assert manual.market_symbol(raw) == expected


@pytest.mark.parametrize("raw", ["PKN", "PKN.XX", ".PL", "../x.PL", "A B.PL", ""])
def test_unknown_market_is_refused(raw):
    with pytest.raises(ValueError, match="supported market suffix"):
        manual.market_symbol(raw)


@pytest.mark.parametrize("text", [
    "IKE;PKN.PL;2,5", "IKE\tPKN.PL\t2,5", "IKE, PKN.PL, 2.5", 'IKE,PKN.PL,"2,5"', "\ufeffrachunek;symbol;ilość\nIKE;PKN.PL;2,5\n\n",
])
def test_accepted_layouts_read_the_same_holding(text):
    [row] = manual.parse_holdings(text)
    assert (row["account"], row["symbol"], row["quantity"], row["cost_price"], row["error"]) == (
        "IKE", "PKN.WA", 2.5, None, None)


def test_decimal_comma_in_a_comma_list_does_not_become_a_purchase_price():
    [row] = manual.parse_holdings("IKE,PKN.PL,5,1234")
    assert "semicolons" in row["error"] and row["quantity"] is None
    [row] = manual.parse_holdings("account,symbol,quantity,price\nIKE,PKN.PL,5,1234")
    assert (row["quantity"], row["cost_price"], row["error"]) == (5, 1234, None)


@pytest.mark.parametrize("quantity", ["0", "-1", "1.234,5", "abc", "", "nan", "1e5", "0.123456789"])
def test_unusable_quantity_is_reported_on_its_line(quantity):
    good, bad = manual.parse_holdings(f"IKE;PKN.PL;1\nIKE;CDR.PL;{quantity}")
    assert good["error"] is None
    assert bad["line"] == 2 and "quantity" in bad["error"]


def test_repeated_symbol_is_refused_only_within_one_account():
    rows = manual.parse_holdings("IKE;PKN.PL;1\n ike ;PKN.WA;2\nPlan;PKN.PL;3")
    assert [bool(row["error"]) for row in rows] == [False, True, False]
    assert "line 1" in rows[1]["error"]


@pytest.mark.parametrize("text", ["", "\n\n", "account;symbol;quantity"])
def test_empty_list_is_refused(text):
    with pytest.raises(ValueError, match="no holdings"):
        manual.parse_holdings(text)


def test_pence_quotes_are_converted_to_pounds(monkeypatch):
    monkeypatch.setattr(yahoo_client, "get_last_quote", lambda symbol: _yahoo(1195.2, "GBp"))
    quote = manual.quote_symbols(["HSBA.L"])["HSBA.L"]
    assert (quote["currency"], quote["market_price"]) == ("GBP", pytest.approx(11.952))


@pytest.mark.parametrize(("reply", "message"), [
    (_yahoo(None), "no current price"),
    (_yahoo(time=1_600_000_000), "2020-09-13"),
    (_yahoo(currency="ZAc"), "unsupported currency"),
    (requests.ConnectionError(), "unavailable"),
])
def test_unusable_quote_is_an_error_not_a_zero(monkeypatch, reply, message):
    def read(symbol):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(yahoo_client, "get_last_quote", read)
    quote = manual.quote_symbols(["PKN.WA"])["PKN.WA"]
    assert message in quote["error"] and "market_price" not in quote


@pytest.mark.parametrize(("status", "message"), [(404, "does not know"), (429, "unavailable")])
def test_unknown_symbol_differs_from_an_outage(monkeypatch, status, message):
    response = requests.Response()
    response.status_code = status

    def read(symbol):
        raise requests.HTTPError(response=response)

    monkeypatch.setattr(yahoo_client, "get_last_quote", read)
    assert message in manual.quote_symbols(["PKN.WA"])["PKN.WA"]["error"]


def test_yahoo_answer_for_another_instrument_is_refused(monkeypatch):
    monkeypatch.setattr(yahoo_client, "throttled_get_json",
                        lambda *args, **kwargs: {"chart": {"result": [{"meta": {"symbol": "OTHER"}}]}})
    with pytest.raises(ValueError, match="no matching instrument"):
        yahoo_client.get_last_quote("PKN.WA")


def test_preview_values_rows_and_stores_nothing(service):
    preview = service.preview_holdings(LIST)
    assert preview["ready"] and preview["currency"] == "PLN"
    # HSBA: 10 x 12 GBP / 0.8 x 4 = 600 PLN.
    assert [row["value"] for row in preview["rows"]] == [250, 600, 100]
    assert preview["total"] == 950
    assert service.sources() == [] and service.settings()["sources"] == []


def test_preview_with_an_unknown_symbol_has_no_total(service):
    preview = service.preview_holdings("IKE;PKN.PL;1\nIKE;NOPE.PL;1")
    assert not preview["ready"] and preview["total"] is None
    assert [row["value"] for row in preview["rows"]] == [100, None]


def test_purchase_price_in_another_currency_is_refused(service):
    [row] = service.preview_holdings("IKE;HSBA.UK;1;50;PLN")["rows"]
    assert "quoted in GBP" in row["error"] and row["value"] is None


def test_import_selects_accounts_and_refresh_values_them(service):
    imported = service.import_holdings(LIST)
    assert [item["label"] for item in imported] == ["IKE", "Plan A"]
    snapshot = service.refresh()
    assert snapshot["complete"] and snapshot["totals"]["display"] == pytest.approx(950)
    assert {row["label"]: row["total_display"] for row in snapshot["accounts"]} == {"IKE": 850, "Plan A": 100}
    lots = {(row["source_label"], row["symbol"]): row for row in snapshot["positions"]}
    # (100 - 80) x 2.5 PLN and (12 - 9) x 10 GBP, both in USD.
    assert lots["IKE", "PKN.WA"]["unrealized_pnl_usd"] == pytest.approx(12.5)
    assert lots["IKE", "HSBA.L"]["unrealized_pnl_usd"] == pytest.approx(37.5)
    assert lots["Plan A", "PKN.WA"]["unrealized_pnl_usd"] is None
    assert lots["Plan A", "PKN.WA"]["price_as_of"] == NOW.isoformat()
    combined = {row["canonical_id"]: row for row in snapshot["combined_holdings"]}
    assert combined["WA:PKN"]["sources"] == ["IKE", "Plan A"]
    assert service.latest()["snapshot_id"] == snapshot["snapshot_id"]
    context = service.analysis_context(snapshot["snapshot_id"])
    assert "PKN.WA" in context["risk_xray_args"]["symbols"]
    assert "Plan A" not in str(context)
    proposal = service.rebalance(snapshot["snapshot_id"], {"WA:PKN": 0.5, "L:HSBA": 0.5})
    assert proposal["mode"] == "proposal_only"
    service.refresh()
    assert service.changes()["status"] == "ok"


def test_new_list_replaces_only_its_account(service):
    service.import_holdings(LIST)
    service.refresh()
    service.import_holdings("ike;PKN.PL;1")
    assert service.latest() is None, "a view with the old quantities must not stay visible"
    assert len(service.settings()["sources"]) == 2
    snapshot = service.refresh()
    assert sorted((row["source_id"], row["quantity"]) for row in snapshot["positions"]) == sorted(
        [(manual.source_id("IKE"), 1), (manual.source_id("Plan A"), 1)])


def test_missing_price_excludes_the_account_and_says_why(service):
    service.import_holdings("IKE;PKN.PL;1\nIKE;NOPE.PL;5\nPlan A;PKN.PL;1")
    snapshot = service.refresh()
    assert not snapshot["complete"]
    failed = next(row for row in snapshot["accounts"] if row["label"] == "IKE")
    assert failed["status"] == "error" and failed["total_usd"] is None and "NOPE.WA" in failed["error"]
    assert snapshot["totals"]["display"] == pytest.approx(100)


def test_unreadable_row_stores_nothing(service):
    with pytest.raises(ValueError, match="Line 2"):
        service.import_holdings("IKE;PKN.PL;1\nIKE;CDR.PL;x")
    assert service.sources() == []


def test_only_symbols_reach_the_price_source(service):
    seen = []

    def spy(symbols):
        seen.extend(symbols)
        return quotes(symbols)

    service._holding_quotes = spy
    service.preview_holdings(LIST)
    assert set(seen) == {"PKN.WA", "HSBA.L"}


def test_routes_preview_and_import(service, monkeypatch):
    from src.api import portfolio_routes
    from src.api.security import require_auth, require_settings_write_auth

    monkeypatch.setattr(portfolio_routes, "PortfolioService", lambda **kwargs: service)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: None
    app.dependency_overrides[require_settings_write_auth] = lambda: None
    portfolio_routes.register_portfolio_routes(app)
    client = TestClient(app)
    preview = client.post("/api/portfolio/imports/manual/preview", json={"text": LIST}).json()["preview"]
    assert preview["total"] == 950
    assert client.post("/api/portfolio/imports/manual", json={"text": "IKE;PKN;1"}).status_code == 400
    assert service.sources() == []
    assert len(client.post("/api/portfolio/imports/manual", json={"text": LIST}).json()["imports"]) == 2
    assert {row["source_kind"] for row in service.sources()} == {"manual"}
