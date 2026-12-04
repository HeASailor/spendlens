"""Match a client's column names to SpendLens columns, so nobody has to write SQL."""
from __future__ import annotations

import re

# Best match first. Names are compared with case, spaces and punctuation removed.
ALIASES = {
    "supplier": ["supplier", "suppliername", "vendorname", "vendor", "partyname", "name1", "creditorname"],
    "amount": ["amountinr", "netamountinr", "amountinlocalcurrency", "amountinlc", "netamount",
               "invoiceamount", "lineamount", "netvalue", "amount", "spend", "totalamount", "dmbtr"],
    "category": ["category", "spendcategory", "materialgroup", "materialgrp", "matkl", "commodity"],
    "item": ["item", "itemcode", "materialcode", "material", "materialnumber", "matnr", "partnumber", "sku"],
    "description": ["description", "itemdescription", "materialdescription", "shorttext", "linedescription", "txz01"],
    "date": ["invoicedate", "postingdate", "documentdate", "date", "bldat", "budat"],
    "po_number": ["ponumber", "pono", "purchaseorder", "purchaseordernumber", "purchasingdocument", "ebeln", "po"],
    "payment_terms_days": ["paymenttermsdays", "paymentdays", "paydays", "creditdays"],
    "quantity": ["quantity", "qty", "invoicequantity", "menge"],
    "uom": ["uom", "unitofmeasure", "unit", "meins", "orderunit"],
    "invoice_no": ["invoiceno", "invoicenumber", "vendorinvoiceno", "supplierinvoiceno", "reference", "xblnr"],
    "business_unit": ["businessunit", "bu", "companycode", "company", "bukrs", "division"],
    "plant": ["plant", "plantcode", "site", "location", "werks"],
    "cost_centre": ["costcentre", "costcenter", "kostl"],
    "currency": ["currency", "currencycode", "curr", "waers", "doccurrency"],
}


LOCAL_AMOUNT = ("amountinr", "netamountinr", "amountinlocalcurrency", "amountinlc", "dmbtr")


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def detect(columns: list[str]) -> dict[str, list[str]]:
    """target -> matching client columns, best first (several when files name a column differently)."""
    by_key: dict[str, list[str]] = {}
    for c in columns:
        by_key.setdefault(_key(c), []).append(c)
    found = {}
    for target, names in ALIASES.items():
        hits = [c for n in names for c in by_key.get(n, [])]
        if hits:
            found[target] = hits
    return found


def build_sql(columns: list[str]) -> tuple[str, dict[str, list[str]]]:
    found = detect(columns)
    missing = [c for c in ("supplier", "amount") if c not in found]
    if missing:
        raise ValueError(f"could not find a column for: {', '.join(missing)}. "
                         f"Columns in the file: {', '.join(columns)}. "
                         "Rename that header to 'supplier' or 'amount' and run again.")
    parts = []
    for target, cols in found.items():
        quoted = ['nullif(trim("%s"), \'\')' % c.replace('"', '""') for c in cols]
        expr = quoted[0] if len(quoted) == 1 else f"coalesce({', '.join(quoted)})"
        parts.append(f"{expr} AS {target}")
    local = [c for c in found["amount"] if _key(c) in LOCAL_AMOUNT]
    if local:
        # these amounts are already in company currency, whatever the document currency says
        any_local = " OR ".join('nullif(trim("%s"), \'\') IS NOT NULL' % c.replace('"', '""') for c in local)
        parts.append(f"({any_local}) AS amount_is_local")
    return "SELECT " + ",\n       ".join(parts) + "\nFROM raw", found
