"""Convert listing prices to USD with free daily rates."""
import logging

import requests

from .constants import NOT_AVAILABLE

SOURCES = (
    "https://open.er-api.com/v6/latest/USD",
    "https://api.frankfurter.app/latest?from=USD",
)
_rates = {}


def _load_rates():
    for url in SOURCES:
        try:
            rates = dict(requests.get(url, timeout=20).json()["rates"])
            _rates.update(rates, USD=1.0)
            return
        except Exception as exc:
            logging.warning("Exchange rates failed (%s): %s", url, exc)


def convert_row_to_usd(row):
    """Every price in the CSV is USD. If no rate is available, leave it blank rather than mislead."""
    price, currency = row.get("fob_price"), str(row.get("currency") or "").upper()
    if price in (None, "", NOT_AVAILABLE):
        row["fob_price"] = row["currency"] = NOT_AVAILABLE
        return row
    if currency == "USD":
        return row
    if not _rates:
        _load_rates()
    try:
        row["fob_price"] = str(int(round(float(str(price).replace(",", "")) / _rates[currency])))
        row["currency"] = "USD"
    except (KeyError, ValueError, ZeroDivisionError):
        logging.warning("No USD rate for %s %s | %s", price, currency, row.get("source_url"))
        row["fob_price"] = row["currency"] = NOT_AVAILABLE
    return row
