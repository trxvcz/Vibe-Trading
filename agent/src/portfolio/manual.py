"""Holdings typed or pasted by the user, valued at current Yahoo prices.

For brokers without a connector. The list holds quantities only; every refresh
reads prices again, and only symbols leave this computer. Anything that cannot
be read without guessing is reported on its row instead of being skipped.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable

import requests

from src.portfolio.fx import DISPLAY_RATE_CURRENCIES
from src.portfolio.wire import wire_number

MAX_ROWS = 500
MAX_PRICE_AGE = timedelta(days=14)
_COLUMNS = 5
_HEADER_QUANTITIES = {"quantity", "qty", "ilość", "ilosc"}
# Country suffixes used in broker lists, mapped to the market-data loader ones.
_SUFFIXES = {"PL": "WA", "UK": "L", "FR": "PA", "NL": "AS", "IT": "MI", "CH": "SW"}
_MARKETS = {"US", "WA", "L", "DE", "PA", "AS", "MI", "SW"}
_TICKER_RE = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,19}")
_NUMBER_RE = re.compile(r"\d{1,15}(?:\.\d{1,8})?")
_PENCE = {"GBX"}


def source_id(account: str) -> str:
    """Return the stable source ID, so a new list replaces the account's old one.

    Args:
        account: Account name as entered.

    Returns:
        An ID that ignores case and surrounding spaces.
    """
    return "manual-" + hashlib.sha256(account.strip().casefold().encode()).hexdigest()[:24]


def market_symbol(raw: str) -> str:
    """Convert a broker symbol to the project's market suffix.

    Args:
        raw: Symbol with a market suffix, such as ``PKN.PL``.

    Returns:
        The loader symbol, such as ``PKN.WA``.

    Raises:
        ValueError: The suffix is missing or its market is not supported.
    """
    ticker, _, suffix = raw.strip().upper().rpartition(".")
    suffix = _SUFFIXES.get(suffix, suffix)
    if suffix not in _MARKETS or not _TICKER_RE.fullmatch(ticker):
        raise ValueError("Use a symbol with a supported market suffix, for example PKN.PL, SAP.DE, HSBA.UK or AAPL.US.")
    return f"{ticker}.{suffix}"


def _number(raw: str, field: str) -> Decimal:
    text = re.sub(r"\s", "", raw)
    if "," in text and "." in text:
        raise ValueError(f"Write the {field} without thousands separators.")
    text = text.replace(",", ".")
    if not _NUMBER_RE.fullmatch(text) or Decimal(text) <= 0:
        raise ValueError(f"The {field} must be a positive number with at most 8 decimal places.")
    return Decimal(text)


def parse_holdings(text: str) -> list[dict[str, Any]]:
    """Read ``account, symbol, quantity[, purchase price[, currency]]`` rows.

    Args:
        text: List separated by tabs, semicolons or commas, with an optional header.

    Returns:
        One dict per row with its line number. ``error`` is set on a row that
        cannot be read, and such a row carries no values derived from it.

    Raises:
        ValueError: The list is empty, too long or not readable as CSV.
    """
    text = text.lstrip("\ufeff")
    delimiter = next((mark for mark in "\t;" if mark in text), ",")
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        lines = [(reader.line_num, [cell.strip() for cell in cells]) for cells in reader]
    except csv.Error as exc:
        raise ValueError(f"The list cannot be read as CSV: {exc}") from exc
    lines = [(number, cells) for number, cells in lines if any(cells)]
    # "5,1234" in a comma list would silently become quantity 5 and price 1234.
    # Extra columns therefore need a header when commas also separate columns.
    width = 3 if delimiter == "," else _COLUMNS
    if lines and len(lines[0][1]) >= 3 and lines[0][1][2].casefold() in _HEADER_QUANTITIES:
        width = min(len(lines.pop(0)[1]), _COLUMNS)
    if not lines:
        raise ValueError("The list contains no holdings.")
    if len(lines) > MAX_ROWS:
        raise ValueError(f"The list can contain at most {MAX_ROWS} holdings.")

    rows: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], int] = {}
    for number, cells in lines:
        padded = [*cells, "", "", "", "", ""][:_COLUMNS]
        row: dict[str, Any] = {"line": number, "account": padded[0], "input": padded[1], "symbol": None,
                               "quantity": None, "cost_price": None, "cost_currency": None, "error": None}
        rows.append(row)
        try:
            if len(cells) > width:
                raise ValueError("Too many columns. If numbers use a decimal comma, separate columns with semicolons.")
            if not padded[0] or len(padded[0]) > 80 or not padded[0].isprintable():
                raise ValueError("The account name must contain 1 to 80 printable characters.")
            symbol = market_symbol(padded[1])
            quantity = _number(padded[2], "quantity")
            cost = _number(padded[3], "purchase price") if padded[3] else None
            currency = padded[4].upper() or None
            if currency in _PENCE:
                currency, cost = "GBP", cost / 100 if cost is not None else None
            if currency and currency not in DISPLAY_RATE_CURRENCIES:
                raise ValueError(f"Unsupported currency: {currency}.")
            first = seen.setdefault((source_id(padded[0]), symbol), number)
            if first != number:
                raise ValueError(f"{symbol} is already listed for this account on line {first}. Combine the two rows.")
            row.update(symbol=symbol, quantity=wire_number(quantity), cost_currency=currency,
                       cost_price=wire_number(cost) if cost is not None else None)
        except ValueError as exc:
            row["error"] = str(exc)
    return rows


def _quote(symbol: str, now: datetime) -> dict[str, Any]:
    from backtest.loaders import yahoo_client

    try:
        raw = yahoo_client.get_last_quote(symbol)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            raise ValueError(f"Yahoo does not know {symbol}. Check the symbol and its market suffix.") from exc
        raise ValueError(f"Yahoo is unavailable, so {symbol} has no price. Try again later.") from exc
    except (requests.RequestException, TimeoutError) as exc:
        raise ValueError(f"Yahoo is unavailable, so {symbol} has no price. Try again later.") from exc
    price, currency = Decimal(str(raw["price"] or 0)), raw["currency"]
    if currency == "GBp":
        price, currency = price / 100, "GBP"
    if not price.is_finite() or price <= 0 or not raw["time"]:
        raise ValueError(f"Yahoo has no current price for {symbol}.")
    if currency not in DISPLAY_RATE_CURRENCIES:
        raise ValueError(f"{symbol} is quoted in an unsupported currency: {currency or 'unknown'}.")
    observed = datetime.fromtimestamp(raw["time"], timezone.utc)
    if now - observed > MAX_PRICE_AGE:
        raise ValueError(f"The last Yahoo price for {symbol} is from {observed.date()}. It may no longer be listed.")
    return {"name": raw["name"] or symbol, "asset_type": "etf" if raw["type"] == "ETF" else "stock",
            "currency": currency, "market_price": wire_number(price), "price_as_of": observed.isoformat()}


def quote_symbols(symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Read the last Yahoo price for each distinct symbol.

    Args:
        symbols: Loader symbols. Nothing else is sent.

    Returns:
        A quote per symbol, or ``{"error": message}`` where none is usable.
    """
    now = datetime.now(timezone.utc)
    result: dict[str, dict[str, Any]] = {}
    for symbol in dict.fromkeys(symbols):
        try:
            result[symbol] = _quote(symbol, now)
        except ValueError as exc:
            result[symbol] = {"error": str(exc)}
    return result


Quotes = Callable[[Iterable[str]], dict[str, dict[str, Any]]]


def quoted_positions(rows: list[dict[str, Any]], quotes: Quotes = quote_symbols) -> list[dict[str, Any]]:
    """Attach current prices to parsed rows, reporting failures per row.

    Args:
        rows: Rows from :func:`parse_holdings`; rows with an error are kept as they are.
        quotes: Price reader.

    Returns:
        New rows. A priced row has a name, currency, price and price time.
    """
    prices = quotes([row["symbol"] for row in rows if not row.get("error")])
    result = []
    for row in rows:
        row = dict(row)
        result.append(row)
        if row.get("error"):
            continue
        row.update(prices[row["symbol"]])
        if row.get("error"):
            continue
        if row["cost_price"] is not None and row["cost_currency"] not in (None, row["currency"]):
            row["error"] = (f"{row['symbol']} is quoted in {row['currency']}, but its purchase price is in "
                            f"{row['cost_currency']}. Convert the purchase price or leave it out.")
    return result
