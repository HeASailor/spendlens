"""Raw client files -> SQL mapping -> checks -> summary -> report and action list.

Needs DuckDB:  pip install duckdb
"""
from __future__ import annotations

import csv
import glob
import os
import re

from .analyze import analyze, cluster_suppliers, load
from .automap import build_sql
from .contracts import load_contracts
from .cube import apply_corrections, load_corrections, write_outputs
from .export import export_xlsx
from .names import normalize_name
from .normalise import CURRENCY_ALIASES, DOLLARS, MARKERS, UNITS, load_file_settings, load_merges, load_rates
from .numbers import AMBIGUOUS_COMMA, AMBIGUOUS_DOT, EU_SURE, STD_SURE
from .prep import csv_header, to_utf8
from .scorecard import load_ratings
from .tracker import load_tracker, save_tracker
from . import report

REQUIRED = ["supplier", "amount"]
OPTIONAL = ["category", "item", "description", "date", "po_number", "payment_terms_days",
            "quantity", "invoice_no", "currency", "uom", "business_unit", "plant", "cost_centre"]
MAX_SUPPLIERS = 20000
MAX_ROWS = 3_000_000
TOTAL_ROW = r"^\s*((grand|sub|report)[\s-]*totals?\b.*|totals?(\s+(amount|spend|value))?\s*:?)\s*$"
NO_PO = ("", "NA", "N/A", "N.A.", "NIL", "NONE", "NULL", "-", "--", "TBD", "0", "#N/A", "#REF!",
         "NO PO", "NOPO", "NOT APPLICABLE", "NOT AVAILABLE")


def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _strip(col: str) -> str:
    """Amount text without currency markers, spaces or the Indian '/-'."""
    strip = _q(MARKERS + r"|/-|\s|\x{00a0}|'")
    return f"regexp_replace(upper(trim({col}::VARCHAR)), {strip}, '', 'g')"


def _num(s: str, european_group: str) -> str:
    """Parse stripped text. Unambiguous values decide for themselves, the rest follow the file's format."""
    full = lambda rx: f"regexp_full_match({s}, {_q(rx)})"
    eu = f"replace(replace({s}, '.', ''), ',', '.')"
    std = f"replace({s}, ',', '')"
    v = (f"CASE WHEN {full(EU_SURE)} THEN {eu} WHEN {full(STD_SURE)} THEN {std} "
         f"WHEN forced = 'european' THEN {eu} WHEN forced = 'standard' THEN {std} "
         f"WHEN {european_group} THEN {eu} ELSE {std} END")
    v = f"regexp_replace({v}, '^\\((.*)\\)$', '-\\1')"
    v = f"regexp_replace({v}, '^([0-9.]+)-$', '-\\1')"
    return f"TRY_CAST({v} AS DOUBLE)"


def _date(col: str, mdy: str = "false", chosen: str = "false") -> tuple[str, str]:
    """(ISO date or '', note). `mdy` is true for month-first files, `chosen` when the user said so."""
    def p(fmt):
        return f"try_strptime({col}, {_q(fmt)})"

    def m(rx):
        return f"regexp_full_match({col}, {_q(rx)})"

    sep = "replace(replace(" + col + ", '/', '-'), '.', '-')"
    dmy4, dmy2 = m(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}"), m(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2}")
    second = f"TRY_CAST(split_part({sep}, '-', 2) AS INTEGER)"
    first = f"TRY_CAST(split_part({sep}, '-', 1) AS INTEGER)"
    swap = f"({second} > 12 OR ({mdy} AND {first} <= 12))"
    value = f"""CASE
        WHEN {m(r'[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}')} THEN {p('%Y-%m-%d')}
        WHEN {m(r'[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:]{8}')} THEN {p('%Y-%m-%d %H:%M:%S')}
        WHEN {m(r'[0-9]{8}')} THEN {p('%Y%m%d')}
        WHEN {dmy4} AND {swap} THEN try_strptime({sep}, '%m-%d-%Y')
        WHEN {dmy4} THEN try_strptime({sep}, '%d-%m-%Y')
        WHEN {dmy2} AND {swap} THEN try_strptime({sep}, '%m-%d-%y')
        WHEN {dmy2} THEN try_strptime({sep}, '%d-%m-%y')
        WHEN {m(r'[0-9]{1,2}[- ][A-Za-z]{3}[- ][0-9]{4}')} THEN try_strptime(replace({col}, ' ', '-'), '%d-%b-%Y')
        WHEN {m(r'[0-9]{1,2}[- ][A-Za-z]{3}[- ][0-9]{2}')} THEN try_strptime(replace({col}, ' ', '-'), '%d-%b-%y')
        END"""
    both = f"({dmy4} OR {dmy2}) AND {second} <= 12 AND {first} <= 12 AND {first} <> {second}"
    note = f"""CASE WHEN ({dmy4} OR {dmy2}) AND {second} > 12 THEN 'read as month-first'
        WHEN {both} AND NOT ({chosen}) AND {mdy} THEN 'ambiguous, read as month-first (rest of file is)'
        WHEN {both} AND NOT ({chosen}) THEN 'ambiguous, read as day-first' ELSE '' END"""
    return f"coalesce(strftime({value}, '%Y-%m-%d'), '')", note


def load_removals(folder: str) -> set[str]:
    """Group ids the user marked remove_extra = yes in a saved copy of a duplicates file."""
    ids = set()
    for path in sorted(glob.glob(os.path.join(folder, "*.csv"))):
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if (r.get("remove_extra") or "").strip().lower() in ("yes", "y") and r.get("group_id"):
                    ids.add(r["group_id"].strip())
    return ids


def build(files: list[str], sql_file: str, out: str, memory: str = "4GB",
          corrections: str = "corrections", notes: list | None = None,
          rates: str | None = "rates", base: str = "INR") -> dict:
    """Load, map, check and summarise. Writes line-level, clean, rejected and review files into `out`."""
    try:
        import duckdb
    except ImportError:
        raise ValueError("this command needs DuckDB: pip install duckdb")
    os.makedirs(out, exist_ok=True)
    notes = list(notes or [])
    db = os.path.join(out, "_work.duckdb")
    if os.path.exists(db):
        os.remove(db)
    con = duckdb.connect(db)
    path_of = lambda n: _q(os.path.join(out, n))
    copy = lambda sql, name: con.execute(f"COPY ({sql}) TO {path_of(name)} (HEADER)")
    one = lambda sql: con.execute(sql).fetchone()
    try:
        con.execute(f"SET memory_limit={_q(memory)}")
        con.execute("SET enable_progress_bar=false")
        views = []
        for n, path in enumerate(files):
            extra = ""
            if not sql_file:
                path = to_utf8(path, os.path.join(out, "utf8"), notes)
                found = csv_header(path)
                if found is None:
                    raise ValueError(f"{os.path.basename(path)}: no header row with supplier and "
                                     "amount columns. Fix the headers or move the file out of 'raw'.")
                skip, delim = found
                extra = f", skip={skip}, delim={_q(delim)}"
                if skip:
                    notes.append(f"{os.path.basename(path)}: ignored {skip} line(s) above the header")
            con.execute(f"CREATE VIEW file{n} AS SELECT * FROM read_csv({_q(path)}, all_varchar=true, "
                        f"header=true, store_rejects=true{extra})")
            views.append(f"SELECT {_q(os.path.basename(path))} AS source_file, "
                         f"row_number() OVER () AS source_record, * FROM file{n}")
        con.execute("CREATE VIEW raw AS " + " UNION ALL BY NAME ".join(views))
        if sql_file:
            with open(sql_file, encoding="utf-8-sig") as f:
                sql = f.read().strip().rstrip(";")
            mapping = {}
        else:
            cols = [r[0] for r in con.execute("DESCRIBE raw").fetchall()
                    if r[0] not in ("source_file", "source_record")]
            sql, mapping = build_sql(cols)
            sql = sql.replace("SELECT ", "SELECT source_file, source_record,\n       ", 1)
        con.execute(f"CREATE TABLE mapped AS {sql}")
        bad_lines = one("SELECT count(DISTINCT (file_id, line)) FROM reject_errors")[0]
        cols = {r[0].lower() for r in con.execute("DESCRIBE mapped").fetchall()}
        missing = [c for c in REQUIRED if c not in cols]
        if missing:
            raise ValueError("mapping SQL must return column(s): " + ", ".join(missing))

        def text(c):
            return f"coalesce(trim({c}::VARCHAR), '')" if c in cols else "''"

        po = (f"CASE WHEN upper({text('po_number')}) IN ({','.join(_q(x) for x in NO_PO)}) "
              f"THEN '' ELSE {text('po_number')} END")
        con.execute(f"""CREATE TABLE typed AS SELECT
            row_number() OVER () AS line_id,
            {'source_file' if 'source_file' in cols else "''"} AS source_file,
            {'source_record' if 'source_record' in cols else 'NULL'} AS source_record,
            {text('supplier')} AS supplier, {_strip(text('amount'))} AS amt_s,
            {text('amount')} AS amount_raw,
            {text('category')} AS category, {text('item')} AS item,
            {text('description')} AS description,
            {text('date')} AS date_raw,
            {po} AS po_number, {text('payment_terms_days')} AS payment_terms_days,
            {_strip(text('quantity'))} AS qty_s,
            {text('invoice_no')} AS invoice_no, upper({text('currency')}) AS currency,
            upper({text('uom')}) AS uom,
            {text('business_unit')} AS business_unit, {text('plant')} AS plant,
            {text('cost_centre')} AS cost_centre,
            {'amount_is_local' if 'amount_is_local' in cols else 'false'} AS amount_is_local
            FROM mapped""")
        con.execute("DROP TABLE mapped")
        # --- one currency: column first, then the marker inside the amount, else the base currency
        base = base.upper()
        alias = "CASE {x} " + " ".join(f"WHEN {_q(k)} THEN {_q(v)}" for k, v in CURRENCY_ALIASES.items()) + " ELSE {x} END"
        marker = alias.format(x=f"regexp_extract(upper(amount_raw), {_q(MARKERS)})")
        column = alias.format(x="currency")
        local = "coalesce(amount_is_local, false)"
        # --- per-file settings the user saved, then evidence from the file itself
        settings = load_file_settings(corrections)
        con.execute("CREATE TABLE settings(f VARCHAR, forced VARCHAR, date_order VARCHAR, dollar VARCHAR)")
        for name, v in settings.items():
            con.execute("INSERT INTO settings VALUES (?, ?, ?, ?)",
                        [name, v.get("number_format", ""), v.get("date_order", ""), v.get("dollar_currency", "")])
        con.execute(f"""CREATE TABLE cur AS SELECT t.* EXCLUDE (currency, amount_is_local),
            {column} AS cur_column,
            CASE WHEN regexp_extract(upper(amount_raw), {_q(MARKERS)}) = '$' AND coalesce(s.dollar, '') <> ''
                 THEN s.dollar ELSE {marker} END AS cur_marker,
            regexp_extract(upper(amount_raw), {_q(MARKERS)}) AS raw_marker,
            {local} AS is_local, coalesce(s.forced, '') AS forced, coalesce(s.date_order, '') AS date_order,
            coalesce(s.dollar, '') AS dollar
            FROM typed t LEFT JOIN settings s ON s.f = t.source_file""")
        dollars = ",".join(_q(x) for x in DOLLARS)
        con.execute(f"""CREATE TABLE cur1 AS SELECT * EXCLUDE (cur_marker),
            CASE WHEN raw_marker = '$' AND cur_column IN ({dollars}) THEN cur_column ELSE cur_marker END AS cur_marker,
            CASE WHEN raw_marker = '¥' THEN '' ELSE 'x' END AS yen_ok FROM cur""")
        con.execute(f"""CREATE TABLE cur2a AS SELECT * EXCLUDE (cur_marker),
            CASE WHEN cur_marker = '¥' THEN '' ELSE cur_marker END AS cur_marker,
            CASE WHEN is_local THEN {_q(base)} WHEN cur_column <> '' THEN cur_column
                 WHEN cur_marker NOT IN ('', '¥') THEN cur_marker ELSE {_q(base)} END AS currency,
            NOT is_local AND cur_column = '' AND cur_marker = '' AS currency_assumed,
            NOT is_local AND raw_marker = '¥' AND cur_column NOT IN ('JPY', 'CNY') AS yen_unclear,
            NOT is_local AND cur_column <> '' AND cur_marker NOT IN ('', '¥') AND cur_column <> cur_marker
              AS currency_conflict
            FROM cur1""")
        full = lambda col, rx: f"regexp_full_match({col}, {_q(rx)})"
        con.execute(f"""CREATE TABLE formats AS SELECT source_file, currency,
            bool_or({full('amt_s', EU_SURE)}) AS eu, bool_or({full('amt_s', STD_SURE)}) AS std,
            bool_or({full('amt_s', AMBIGUOUS_DOT)} OR {full('qty_s', AMBIGUOUS_DOT)}) AS dot,
            bool_or({full('amt_s', AMBIGUOUS_COMMA)} OR {full('qty_s', AMBIGUOUS_COMMA)}) AS comma,
            any_value(forced) AS forced,
            min(amt_s) FILTER ({'WHERE ' + full('amt_s', AMBIGUOUS_DOT) + ' OR ' + full('amt_s', AMBIGUOUS_COMMA)}) AS example,
            min(qty_s) FILTER ({'WHERE ' + full('qty_s', AMBIGUOUS_DOT) + ' OR ' + full('qty_s', AMBIGUOUS_COMMA)}) AS qty_example
            FROM cur2a GROUP BY 1, 2""")
        unclear = con.execute("""SELECT source_file, string_agg(currency, ' ' ORDER BY currency),
            min(coalesce(example, qty_example)) FROM formats
            WHERE forced = '' AND ((dot AND eu = std) OR (comma AND eu)) GROUP BY 1 ORDER BY 1""").fetchall()
        if unclear:
            with open(os.path.join(out, "number_format_needed.csv"), "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["file", "number_format", "currencies", "example"])
                for name, curs, example in unclear:
                    w.writerow([name, "", curs, example])
            raise ValueError("cannot tell the number format (is 1.234 one thousand or one point two?) in: "
                             f"{', '.join(r[0] for r in unclear)}. Fill number_format (european or standard) in "
                             f"{os.path.join(out, 'number_format_needed.csv')}, save it in 'corrections' and run again.")
        # --- dates: a file with only month-first evidence is read month-first throughout
        sep = "replace(replace(date_raw, '/', '-'), '.', '-')"
        slash = "regexp_full_match(date_raw, '[0-9]{1,2}[-/.][0-9]{1,2}[-/.]([0-9]{2}|[0-9]{4})')"
        con.execute(f"""CREATE TABLE orders AS SELECT source_file,
            coalesce(bool_or({slash} AND TRY_CAST(split_part({sep}, '-', 2) AS INTEGER) > 12), false)
            AND NOT coalesce(bool_or({slash} AND TRY_CAST(split_part({sep}, '-', 1) AS INTEGER) > 12), false) AS us
            FROM cur2a GROUP BY 1""")
        date, note = _date("date_raw", "(date_order = 'mdy' OR (date_order = '' AND us))", "date_order <> ''")
        eu_group = "(eu AND NOT std)"
        con.execute(f"""CREATE TABLE cur2 AS SELECT c.* EXCLUDE (amt_s, qty_s, forced, date_order, dollar, raw_marker, yen_ok),
            {_num('amt_s', eu_group)} AS amount, {_num('qty_s', eu_group)} AS quantity,
            {date} AS date, {note} AS date_note
            FROM (SELECT a.*, f.eu, f.std, o.us FROM cur2a a
                  JOIN formats f ON f.source_file = a.source_file AND f.currency = a.currency
                  JOIN orders o ON o.source_file = a.source_file) c""")
        con.execute("ALTER TABLE cur2 DROP COLUMN eu")
        con.execute("ALTER TABLE cur2 DROP COLUMN std")
        con.execute("ALTER TABLE cur2 DROP COLUMN us")
        con.execute("CREATE TABLE fx(c VARCHAR, since VARCHAR, rate DOUBLE)")
        table = load_rates(rates)
        if table:
            con.executemany("INSERT INTO fx VALUES (?, ?, ?)", table)
        con.execute(f"""CREATE TABLE lookup AS SELECT line_id, arg_max(rate, since) AS rate
            FROM cur2 JOIN fx ON fx.c = cur2.currency
              AND (since = '' OR (date <> '' AND since <= date))
            WHERE currency <> {_q(base)} GROUP BY line_id""")
        missing_fx = con.execute(f"""SELECT currency, count(*), min(nullif(date, '')), max(date),
            count(*) FILTER (WHERE date = '') FROM cur2 LEFT JOIN lookup USING (line_id)
            WHERE currency <> {_q(base)} AND rate IS NULL AND amount IS NOT NULL AND amount <> 0
              AND NOT currency_conflict AND NOT yen_unclear GROUP BY 1 ORDER BY 1""").fetchall()
        if missing_fx:
            with open(os.path.join(out, "fx_rates_needed.csv"), "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["currency", "valid_from", "rate_to_base", "lines", "first_date", "last_date", "undated_lines"])
                for c, n, lo, hi, undated in missing_fx:
                    w.writerow([c, "", "", n, lo or "", hi or "", undated])
            raise ValueError(f"exchange rate to {base} missing for: {', '.join(r[0] for r in missing_fx)}. "
                             f"Fill rate_to_base in {os.path.join(out, 'fx_rates_needed.csv')}, "
                             "save it in the 'rates' folder and run again.")

        # --- one unit per dimension
        con.execute("CREATE TABLE units(u VARCHAR, std VARCHAR, factor DOUBLE)")
        con.executemany("INSERT INTO units VALUES (?, ?, ?)", [[k, v[0], v[1]] for k, v in UNITS.items()])
        con.execute(f"""CREATE TABLE normal AS SELECT c.* EXCLUDE (amount, quantity, uom, cur_column, cur_marker, is_local),
            c.amount AS amount_original, c.quantity AS quantity_original, c.uom AS uom_original,
            CASE WHEN c.currency = {_q(base)} THEN 1.0 ELSE l.rate END AS fx_rate,
            round(c.amount * CASE WHEN c.currency = {_q(base)} THEN 1.0 ELSE l.rate END, 2) AS amount,
            coalesce(u.std, c.uom) AS uom, c.quantity * coalesce(u.factor, 1) AS quantity
            FROM cur2 c LEFT JOIN lookup l USING (line_id)
            LEFT JOIN units u ON u.u = regexp_replace(c.uom, '[^A-Z0-9]', '', 'g')""")
        for t in ("typed", "cur", "cur1", "cur2a", "cur2", "lookup", "formats", "orders", "settings"):
            con.execute(f"DROP TABLE {t}")
        con.execute("ALTER TABLE normal RENAME TO typed")
        reason = f"""CASE WHEN regexp_matches(lower(supplier), {_q(TOTAL_ROW)})
              OR (supplier = '' AND regexp_matches(lower(concat_ws('|', item, description, invoice_no)), '(grand|sub)[ -]?total'))
              THEN 'total / subtotal row'
            WHEN supplier = '' THEN 'missing supplier'
            WHEN yen_unclear THEN '¥ could be JPY or CNY: add a currency column'
            WHEN currency_conflict THEN 'currency column and amount text disagree'
            WHEN amount_original IS NULL OR NOT isfinite(amount_original) THEN 'unreadable amount'
            WHEN amount = 0 THEN 'zero amount' END"""
        con.execute(f"CREATE TABLE checked AS SELECT *, {reason} AS reason FROM typed")
        con.execute("DROP TABLE typed")
        copy("SELECT * FROM checked WHERE reason IS NOT NULL ORDER BY line_id", "rejected_rows.csv")
        rejected = con.execute("""SELECT reason, count(*), coalesce(sum(amount) FILTER
            (WHERE isfinite(amount)), 0) FROM checked WHERE reason IS NOT NULL
            GROUP BY 1 ORDER BY 2 DESC""").fetchall()
        raw_rows = one("SELECT count(*) FROM checked")[0]

        # --- one standard name per supplier
        names = [r[0] for r in con.execute(
            "SELECT DISTINCT supplier FROM checked WHERE reason IS NULL").fetchall()]
        if not names:
            raise ValueError("no valid rows after checks; see rejected_rows.csv")
        if len(names) > MAX_SUPPLIERS:
            raise ValueError(f"{len(names):,} supplier names; join the vendor master in the "
                             "mapping SQL, or split by business unit")
        weight = dict(con.execute("SELECT supplier, sum(abs(amount)) FROM checked "
                                  "WHERE reason IS NULL GROUP BY 1").fetchall())
        std = {}
        for group in cluster_suppliers(names):
            best = max(sorted(group), key=lambda x: weight[x])
            canon = " ".join(normalize_name(best).split()).title() or best
            for x in group:
                std[x] = canon
        for a_name, b_name in load_merges(corrections):
            for x, canon_name in list(std.items()):
                if canon_name == a_name:
                    std[x] = b_name
        map_path = os.path.join(out, "supplier_mapping.csv")
        with open(map_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["supplier_original", "supplier_standard"])
            w.writerows(sorted(std.items(), key=lambda kv: (kv[1], kv[0])))
        con.execute(f"CREATE TABLE names AS SELECT * FROM read_csv({_q(map_path)}, header=true, "
                    "all_varchar=true, delim=',', quote='\"', escape='\"')")
        # suggestions only: these may be separate legal entities
        canon = sorted(set(std.values()))
        have = set(canon)
        with open(os.path.join(out, "possible_supplier_matches.csv"), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["supplier", "may_be_same_as", "merge"])
            for c in canon:
                short = re.sub(r"\s+(India|Group|Holdings|International)$", "", c)
                if short != c and short in have:
                    w.writerow([c, short, ""])
        con.execute("""CREATE TABLE good AS SELECT c.*, coalesce(n.supplier_standard, c.supplier) AS supplier_standard,
            regexp_replace(upper(invoice_no), '[^A-Z0-9]', '', 'g') AS invoice_key
            FROM checked c LEFT JOIN names n ON trim(n.supplier_original) = c.supplier
            WHERE c.reason IS NULL""")
        con.execute("DROP TABLE checked")

        # --- likely duplicates: same supplier, invoice (ignoring punctuation), PO, line detail
        key = "supplier_standard, invoice_key, po_number, amount, date, item, quantity"
        con.execute(f"""CREATE TABLE dups AS SELECT
            'D' || substr(md5(concat_ws('|', {key})), 1, 10) AS group_id, {key},
            string_agg(DISTINCT invoice_no, ' / ') AS invoice_numbers, min(line_id) AS keep_line,
            count(*) AS times, amount * (count(*) - 1) AS value_at_risk
            FROM good WHERE invoice_key <> '' AND amount > 0 GROUP BY {key} HAVING count(*) > 1""")
        removals = load_removals(corrections)
        con.execute("CREATE TABLE removals(group_id VARCHAR)")
        if removals:
            con.executemany("INSERT INTO removals VALUES (?)", [[x] for x in sorted(removals)])
        # --- header total repeated across PO lines: warn, never correct without confirmation
        rkey = "supplier_standard, invoice_key, amount, date"
        con.execute(f"""CREATE TABLE repeats AS SELECT
            'R' || substr(md5(concat_ws('|', {rkey})), 1, 10) AS group_id, {rkey},
            string_agg(po_number, ' / ') AS po_numbers, string_agg(item, ' / ') AS items,
            min(line_id) AS keep_line, count(*) AS times, amount * (count(*) - 1) AS value_at_risk
            FROM good WHERE invoice_key <> '' AND amount > 0 GROUP BY {rkey}
            HAVING count(DISTINCT po_number) > 1""")
        for table, name, kcols in (("dups", "possible_duplicates.csv", key),
                                   ("repeats", "possible_repeated_totals.csv", rkey)):
            copy(f"SELECT * EXCLUDE (keep_line), '' AS remove_extra FROM {table} "
                 "ORDER BY value_at_risk DESC, group_id", name)
        drop = []
        for table, kcols in (("dups", key), ("repeats", rkey)):
            on = " AND ".join(f"g.{c.strip()} IS NOT DISTINCT FROM d.{c.strip()}" for c in kcols.split(","))
            drop.append(f"SELECT g.line_id FROM good g JOIN {table} d ON {on} "
                        "WHERE d.group_id IN (SELECT group_id FROM removals) AND g.line_id <> d.keep_line")
        con.execute("CREATE TABLE dropped AS " + " UNION ".join(drop))
        removed = one("SELECT count(*), coalesce(sum(amount),0) FROM good WHERE line_id IN (SELECT line_id FROM dropped)")

        # --- line-level standard data set and invoice to PO links
        split = r"list_filter(list_transform(string_split_regex(po_number, '\s*[,;|&]\s*|\s+/\s+|\s+AND\s+'), lambda x: trim(x)), lambda x: x <> '')"
        copy("""SELECT line_id, source_file, source_record, supplier AS supplier_original, supplier_standard,
            invoice_no, po_number, date, date_raw, date_note, amount, amount_original, currency, fx_rate, amount_raw,
            quantity, uom, quantity_original, uom_original, item,
            description, category, business_unit, plant, cost_centre,
            CASE WHEN line_id IN (SELECT line_id FROM dropped) THEN 'removed: confirmed duplicate'
                 WHEN amount < 0 THEN 'credit' ELSE 'invoice' END AS line_status
            FROM good ORDER BY line_id""", "clean_lines.csv")
        copy(f"""SELECT line_id, supplier_standard, invoice_no, unnest(pos) AS po_number, len(pos) AS pos_on_line,
            amount AS line_amount, CASE WHEN len(pos) = 1 THEN amount END AS amount_for_this_po
            FROM (SELECT *, {split} AS pos FROM good WHERE po_number <> ''
                  AND line_id NOT IN (SELECT line_id FROM dropped)) ORDER BY line_id""", "invoice_po_link.csv")
        con.execute("CREATE VIEW live AS SELECT * FROM good WHERE line_id NOT IN (SELECT line_id FROM dropped)")

        # --- net credits against the same supplier and item first, then the same supplier
        con.execute("""CREATE TABLE by_item AS SELECT supplier_standard s, item i,
            coalesce(sum(amount) FILTER (WHERE amount > 0), 0) pos,
            coalesce(-sum(amount) FILTER (WHERE amount < 0), 0) neg,
            coalesce(sum(quantity) FILTER (WHERE amount > 0), 0) qpos,
            coalesce(sum(abs(quantity)) FILTER (WHERE amount < 0), 0) qneg
            FROM live GROUP BY 1, 2""")
        con.execute("""CREATE TABLE by_sup AS SELECT s, sum(greatest(pos - neg, 0)) pos,
            sum(greatest(neg - pos, 0)) neg FROM by_item GROUP BY 1""")
        con.execute("""CREATE TABLE factors AS SELECT b.s, b.i,
            CASE WHEN b.pos > 0 THEN greatest(b.pos - b.neg, 0) / b.pos ELSE 0 END
              * CASE WHEN t.pos > 0 THEN greatest(t.pos - t.neg, 0) / t.pos ELSE 0 END AS fa,
            CASE WHEN b.qpos > 0 THEN greatest(b.qpos - b.qneg, 0) / b.qpos ELSE 1 END AS fq
            FROM by_item b JOIN by_sup t USING (s)""")
        unapplied = one("SELECT coalesce(sum(greatest(neg - pos, 0)), 0) FROM by_sup")[0]
        con.execute("""CREATE TABLE clean AS SELECT l.supplier, category,
            CASE WHEN item <> '' AND uom <> '' THEN item || ' [' || uom || ']' ELSE item END AS item,
            description, date,
            CASE WHEN po_number = '' THEN '' ELSE 'PO' END AS po_number,
            payment_terms_days, business_unit, plant, cost_centre, sum(amount * f.fa) AS amount,
            CASE WHEN count(quantity) = count(*) THEN sum(quantity * f.fq) END AS quantity
            FROM live l JOIN factors f ON f.s = l.supplier_standard AND f.i = l.item
            WHERE amount > 0 AND f.fa > 0
            GROUP BY l.supplier, category, 3, description, date, 6,
            payment_terms_days, business_unit, plant, cost_centre, (quantity IS NULL)""")
        stats = {
            "raw_rows": raw_rows,
            "bad_lines": bad_lines,
            "rejected": rejected,
            "good_rows": one("SELECT count(*) FROM good")[0],
            "good_amount": one("SELECT coalesce(sum(amount),0) FROM live")[0],
            "credits": one("SELECT count(*), coalesce(sum(amount),0) FROM live WHERE amount < 0"),
            "unapplied_credit": unapplied,
            "removed": removed,
            "clean_rows": one("SELECT count(*) FROM clean")[0],
            "clean_amount": one("SELECT coalesce(sum(amount),0) FROM clean")[0],
            "suppliers": len(set(std.values())),
            "bad_dates": one("SELECT count(*) FROM live WHERE date = '' AND date_raw <> ''")[0],
            "month_first": one("SELECT count(*) FROM live WHERE date_note LIKE '%read as month-first%' AND date_note NOT LIKE 'ambiguous%'")[0],
            "ambiguous": one("SELECT count(*) FROM live WHERE date_note LIKE 'ambiguous%'")[0],
            "dup_groups": one("SELECT count(*) FROM dups WHERE group_id NOT IN (SELECT group_id FROM removals)")[0],
            "dup_value": one("SELECT coalesce(sum(value_at_risk),0) FROM dups WHERE group_id NOT IN (SELECT group_id FROM removals)")[0],
            "rep_groups": one("SELECT count(*) FROM repeats WHERE group_id NOT IN (SELECT group_id FROM removals)")[0],
            "rep_value": one("SELECT coalesce(sum(value_at_risk),0) FROM repeats WHERE group_id NOT IN (SELECT group_id FROM removals)")[0],
            "notes": notes,
            "settings": settings,
            "base": base,
            "currencies": con.execute("SELECT currency, count(*), sum(amount_original), sum(amount) FROM live GROUP BY 1 ORDER BY 4 DESC").fetchall(),
            "assumed_base": one("SELECT count(*) FROM live WHERE currency_assumed")[0],
            "units_changed": one("SELECT count(*) FROM live WHERE uom <> uom_original")[0],
        }
        if stats["clean_rows"] > MAX_ROWS:
            raise ValueError(f"{stats['clean_rows']:,} rows after summarising; reduce detail "
                             "(for example drop description, or set date to month start)")
        stats["mapping"] = mapping
        stats["clean_path"] = os.path.join(out, "clean_spend.csv")
        copy("SELECT * FROM clean", "clean_spend.csv")
        return stats
    finally:
        con.close()
        if os.path.exists(db):
            os.remove(db)


def actions(a, stats: dict) -> list[list]:
    """Prioritised follow-ups: [priority, area, finding, action, value, owner, due, status]."""
    m = report.money
    out = []

    def add(area, finding, action, value):
        out.append([area, finding, action, round(value)])

    if stats["dup_groups"]:
        add("Possible duplicate invoices", f"{stats['dup_groups']:,} repeated invoice lines",
            "AP to verify against source invoices and block or recover", stats["dup_value"])
    if stats["rep_groups"]:
        add("Possible repeated invoice totals", f"{stats['rep_groups']:,} invoices with the same amount on different POs",
            "Check whether the header total is repeated on each PO line", stats["rep_value"])
    for i in a.price_items[:10]:
        add("Price variance", f"{i.item}: {i.spread_pct:.0f}% spread across suppliers",
            f"Check spec and terms, then negotiate towards {i.best_supplier}", i.gap_value)
    for name, names, spend in a.duplicate_clusters[:10]:
        add("Duplicate supplier records", f"{name}: {len(names)} name variants",
            "Confirm same legal entity and merge in vendor master", spend)
    if a.maverick_spend:
        add("Spend without PO", f"{a.maverick_pct:.0f}% of spend ({m(a.maverick_spend)})",
            "Find top requesters and categories; enforce PO or catalogue", a.maverick_spend)
    if a.tail_spend:
        add("Tail spend", f"{a.tail_suppliers:,} suppliers in the bottom 20% of spend",
            "Move to preferred suppliers or a catalogue", a.tail_spend)
    if a.contracts:
        add("Contract coverage", f"{a.contracts.covered_pct:.0f}% of spend covered",
            "Prioritise contracts for top uncovered suppliers",
            a.total_spend * (1 - a.contracts.covered_pct / 100))
    return [[n, *row, "", "", "Open"] for n, row in enumerate(out, 1)]


def run(files, sql_file, out, title="Spend Analysis", units="indian", contracts=None,
        memory="4GB", corrections="corrections", notes=None, rates="rates", base="INR",
        tracker=None, ratings=None) -> dict:
    stats = build(files, sql_file, out, memory, corrections, notes, rates, base)
    rows = load(stats["clean_path"])
    report.UNITS["mode"] = units
    corrected = apply_corrections(rows, load_corrections(corrections))
    a = analyze(rows, contracts=load_contracts(contracts) if contracts else None,
                ratings=load_ratings(ratings) if ratings else None,
                saved_tracker=load_tracker(tracker) if tracker else None)
    with open(os.path.join(out, "report.html"), "w", encoding="utf-8") as f:
        f.write(report.render(a, title))
    write_outputs(rows, a, out)
    export_xlsx(os.path.join(out, "findings.xlsx"), a, title)
    if tracker:
        save_tracker(tracker, a.tracker)
    acts = actions(a, stats)
    with open(os.path.join(out, "action_list.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["No", "Area", "Finding", "Action", "Value involved", "Owner", "Due", "Status"])
        w.writerows(acts)
    m = report.money
    diff = stats["good_amount"] - stats["clean_amount"] + stats["unapplied_credit"]
    if stats["bad_lines"]:
        stats["notes"].append(f"{stats['bad_lines']:,} malformed line(s) could not be read and are NOT in the totals")
    if stats["ambiguous"]:
        stats["notes"].append(f"{stats['ambiguous']:,} dates could be day-first or month-first; set date_order per file if wrong")
    lines = [f"Data quality: {title}", "",
             *([f"WARNING: {n}" for n in stats["notes"]] + [""] if stats["notes"] else []),
             f"Rows read: {stats['raw_rows']:,}",
             f"Malformed lines skipped by the CSV reader: {stats['bad_lines']:,}",
             *[f"Rejected, {r}: {n:,} rows, readable value {m(v)}" for r, n, v in stats["rejected"]],
             f"Valid rows: {stats['good_rows']:,}",
             f"Credits netted: {stats['credits'][0]:,} rows, value {m(-stats['credits'][1])}",
             f"Credits with no spend to net against: {m(stats['unapplied_credit'])}",
             f"Confirmed duplicates removed: {stats['removed'][0]:,} rows, value {m(stats['removed'][1])}",
             f"Net spend: {stats['good_amount']:,.2f}",
             f"Total in clean_spend.csv: {stats['clean_amount']:,.2f} (unexplained difference {diff:,.2f})",
             f"Unreadable dates (spend kept, date blank): {stats['bad_dates']:,}",
             f"Dates read as month-first: {stats['month_first']:,}",
             f"Ambiguous dates read as day-first (CHECK): {stats['ambiguous']:,}",
             f"Possible duplicates (still in total): {stats['dup_groups']:,}, value {m(stats['dup_value'])}",
             f"Possible repeated invoice totals (still in total): {stats['rep_groups']:,}, value {m(stats['rep_value'])}",
             f"Rows with a saved category correction: {corrected:,}",
             "", f"Currency (converted to {stats['base']}):",
             *[f"  {c}: {n:,} lines, {o:,.2f} original = {v:,.2f} {stats['base']}" for c, n, o, v in stats["currencies"]],
             f"Lines with no currency shown, taken as {stats['base']}: {stats['assumed_base']:,}",
             f"Lines with unit of measure standardised: {stats['units_changed']:,}",
             *[f"Setting applied, {f_}: " + ", ".join(f"{k}={v}" for k, v in d.items())
               for f_, d in stats["settings"].items()],
             "", "Columns used:",
             *[f"  {t} <- {', '.join(c)}" for t, c in stats["mapping"].items()],
             "", "Note: invoice counts in report.html are summarised rows."]
    with open(os.path.join(out, "data_quality.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    stats["actions"] = len(acts)
    stats["summary"] = "\n".join(lines)
    return stats
