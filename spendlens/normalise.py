"""Currency codes, exchange rates and units of measure. Rates always come from the user."""
from __future__ import annotations

import csv
import glob
import os
import re

CURRENCY_ALIASES = {"₹": "INR", "RS": "INR", "RS.": "INR", "RUPEES": "INR", "$": "USD", "US$": "USD",
                    "€": "EUR", "EURO": "EUR", "EUROS": "EUR", "£": "GBP", "S$": "SGD", "A$": "AUD",
                    "DIRHAM": "AED", "DHS": "AED"}
# found inside the amount text, longest markers first
MARKERS = r"US\$|S\$|A\$|\$|€|£|₹|INR|RS\.?|USD|EUR|GBP|AED|SGD|AUD|JPY|CNY|CHF|SAR"

# unit as written -> (standard unit, multiply quantity by). TON is read as metric tonne.
UNITS = {}
for std, factor, names in (
        ("EA", 1, "EA EACH NO NOS NUM PC PCS PIECE PIECES UNIT UNITS"),
        ("KG", 1, "KG KGS KILOGRAM KILOGRAMS"), ("KG", 0.001, "G GM GMS GRAM GRAMS"),
        ("KG", 1000, "MT TON TONS TONNE TONNES"),
        ("L", 1, "L LT LTR LTRS LITRE LITRES LITER LITERS"), ("L", 0.001, "ML"),
        ("L", 1000, "KL"),
        ("M", 1, "M MTR MTRS METER METERS METRE METRES"), ("M", 1000, "KM"),
        ("M", 0.01, "CM"), ("M", 0.001, "MM"),
        ("DOZEN", 1, "DOZ DZ DOZEN")):
    for n in names.split():
        UNITS[n] = (std, factor)
UNITS.pop("DOZ"), UNITS.pop("DZ"), UNITS.pop("DOZEN")
for n in ("DOZ", "DZ", "DOZEN"):
    UNITS[n] = ("EA", 12)


def currency_code(text: str) -> str:
    t = (text or "").strip().upper()
    return CURRENCY_ALIASES.get(t, t)


def unit(text: str) -> tuple[str, float]:
    t = re.sub(r"[^A-Z0-9]", "", (text or "").upper())
    return UNITS.get(t, (t, 1.0))


def load_rates(folder: str | None) -> list[tuple[str, str, float]]:
    """(currency, valid_from or '', rate to base) from every CSV in `folder`."""
    out = {}
    for path in sorted(glob.glob(os.path.join(folder, "*.csv"))) if folder else []:
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                cur = currency_code(r.get("currency", ""))
                raw = (r.get("rate_to_base") or "").replace(",", "").strip()
                since = (r.get("valid_from") or "").strip()
                if not cur or not raw:
                    continue
                if since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
                    raise ValueError(f"{os.path.basename(path)}: valid_from must be YYYY-MM-DD, got {since}")
                rate = float(raw)
                if not 0 < rate < float("inf"):
                    raise ValueError(f"{os.path.basename(path)}: rate for {cur} must be above zero")
                out[(cur, since)] = rate
    return [(c, s, r) for (c, s), r in sorted(out.items())]
