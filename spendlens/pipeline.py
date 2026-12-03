"""Raw client files -> SQL mapping -> checks -> summary -> report and action list.

Needs DuckDB:  pip install duckdb
"""
from __future__ import annotations

import csv
import os

from .analyze import analyze, load
from .automap import build_sql
from .contracts import load_contracts
from .cube import apply_corrections, load_corrections, write_outputs
from .export import export_xlsx
from . import report

REQUIRED = ["supplier", "amount"]
OPTIONAL = ["category", "item", "description", "date", "po_number", "payment_terms_days",
            "quantity", "invoice_no", "currency", "uom", "business_unit", "plant", "cost_centre"]
DATE_FORMATS = ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%Y%m%d",
                "%Y-%m-%d %H:%M:%S"]
MAX_SUPPLIERS = 20000
MAX_ROWS = 3_000_000


def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _num(col: str) -> str:
    return f"TRY_CAST(replace(replace(trim({col}::VARCHAR), ',', ''), ' ', '') AS DOUBLE)"


def build(files: list[str], sql_file: str, out: str, memory: str = "4GB") -> dict:
    """Load, map, check and summarise. Writes clean, rejected and duplicate files into `out`."""
    try:
        import duckdb
    except ImportError:
        raise ValueError("this command needs DuckDB: pip install duckdb")
    os.makedirs(out, exist_ok=True)
    db = os.path.join(out, "_work.duckdb")
    if os.path.exists(db):
        os.remove(db)
    con = duckdb.connect(db)
    try:
        con.execute(f"SET memory_limit={_q(memory)}")
        con.execute("SET preserve_insertion_order=false")
        views = []
        for n, path in enumerate(files):
            con.execute(f"CREATE VIEW raw{n} AS SELECT * FROM read_csv({_q(path)}, all_varchar=true, "
                        "header=true, store_rejects=true)")
            views.append(f"SELECT * FROM raw{n}")
        con.execute("CREATE VIEW raw AS " + " UNION ALL BY NAME ".join(views))
        if sql_file:
            with open(sql_file, encoding="utf-8-sig") as f:
                sql = f.read().strip().rstrip(";")
            mapping = {}
        else:
            sql, mapping = build_sql([r[0] for r in con.execute("DESCRIBE raw").fetchall()])
        con.execute(f"CREATE TABLE mapped AS {sql}")
        bad_lines = con.execute(
            "SELECT count(DISTINCT (file_id, line)) FROM reject_errors").fetchone()[0]
        cols = {r[0].lower() for r in con.execute("DESCRIBE mapped").fetchall()}
        missing = [c for c in REQUIRED if c not in cols]
        if missing:
            raise ValueError("mapping SQL must return column(s): " + ", ".join(missing))

        def text(c):
            return f"coalesce(trim({c}::VARCHAR), '')" if c in cols else "''"

        formats = "[" + ",".join(_q(x) for x in DATE_FORMATS) + "]"
        date = (f"coalesce(strftime(try_strptime({text('date')}, {formats}), '%Y-%m-%d'), '')")
        con.execute(f"""CREATE TABLE typed AS SELECT
            {text('supplier')} AS supplier, {_num('amount')} AS amount,
            {text('amount')} AS amount_raw,
            {text('category')} AS category, {text('item')} AS item,
            {text('description')} AS description,
            {date} AS date, {text('date')} AS date_raw,
            {text('po_number')} AS po_number, {text('payment_terms_days')} AS payment_terms_days,
            {_num('quantity') if 'quantity' in cols else 'NULL::DOUBLE'} AS quantity,
            {text('invoice_no')} AS invoice_no, upper({text('currency')}) AS currency,
            upper({text('uom')}) AS uom,
            {text('business_unit')} AS business_unit, {text('plant')} AS plant,
            {text('cost_centre')} AS cost_centre
            FROM mapped""")
        con.execute("DROP TABLE mapped")
        currencies = [r[0] for r in con.execute(
            "SELECT DISTINCT currency FROM typed WHERE currency <> ''").fetchall()]
        if len(currencies) > 1:
            raise ValueError(f"more than one currency ({', '.join(sorted(currencies)[:8])}); "
                             "convert to one in the mapping SQL")
        reason = """CASE WHEN supplier = '' THEN 'missing supplier'
            WHEN amount IS NULL OR NOT isfinite(amount) THEN 'unreadable amount'
            WHEN amount < 0 THEN 'negative (credit note / reversal)'
            WHEN amount = 0 THEN 'zero amount' END"""
        con.execute(f"CREATE VIEW checked AS SELECT *, {reason} AS reason FROM typed")
        con.execute(f"COPY (SELECT * FROM checked WHERE reason IS NOT NULL) TO "
                    f"{_q(os.path.join(out, 'rejected_rows.csv'))} (HEADER)")
        rejected = con.execute("""SELECT reason, count(*), coalesce(sum(amount) FILTER
            (WHERE isfinite(amount)), 0) FROM checked WHERE reason IS NOT NULL
            GROUP BY 1 ORDER BY 2 DESC""").fetchall()
        con.execute("CREATE VIEW good AS SELECT * FROM checked WHERE reason IS NULL")
        con.execute("""CREATE TABLE dups AS SELECT supplier, invoice_no, amount, date, item,
            quantity, count(*) AS times, amount * (count(*) - 1) AS value_at_risk
            FROM good WHERE invoice_no <> '' GROUP BY supplier, invoice_no, amount, date, item, quantity HAVING count(*) > 1""")
        con.execute(f"COPY (SELECT * FROM dups ORDER BY value_at_risk DESC) TO "
                    f"{_q(os.path.join(out, 'possible_duplicates.csv'))} (HEADER)")
        con.execute("""CREATE TABLE clean AS SELECT supplier, category,
            CASE WHEN item <> '' AND uom <> '' THEN item || ' [' || uom || ']' ELSE item END AS item,
            description, date,
            CASE WHEN po_number = '' THEN '' ELSE 'PO' END AS po_number,
            payment_terms_days, business_unit, plant, cost_centre, sum(amount) AS amount,
            CASE WHEN count(quantity) = count(*) THEN sum(quantity) END AS quantity
            FROM good GROUP BY supplier, category, 3, description, date, 6,
            payment_terms_days, business_unit, plant, cost_centre, (quantity IS NULL)""")
        one = lambda s: con.execute(s).fetchone()
        stats = {
            "raw_rows": one("SELECT count(*) FROM typed")[0],
            "bad_lines": bad_lines,
            "rejected": rejected,
            "good_rows": one("SELECT count(*) FROM good")[0],
            "good_amount": one("SELECT coalesce(sum(amount),0) FROM good")[0],
            "clean_rows": one("SELECT count(*) FROM clean")[0],
            "clean_amount": one("SELECT coalesce(sum(amount),0) FROM clean")[0],
            "suppliers": one("SELECT count(DISTINCT supplier) FROM clean")[0],
            "bad_dates": one("SELECT count(*) FROM good WHERE date = '' AND date_raw <> ''")[0],
            "dup_groups": one("SELECT count(*) FROM dups")[0],
            "dup_value": one("SELECT coalesce(sum(value_at_risk),0) FROM dups")[0],
        }
        if not stats["good_rows"]:
            raise ValueError("no valid rows after checks; see rejected_rows.csv")
        if stats["suppliers"] > MAX_SUPPLIERS:
            raise ValueError(f"{stats['suppliers']:,} supplier names; join the vendor master in the "
                             "mapping SQL, or split by business unit")
        if stats["clean_rows"] > MAX_ROWS:
            raise ValueError(f"{stats['clean_rows']:,} rows after summarising; reduce detail "
                             "(for example drop description, or set date to month start)")
        stats["mapping"] = mapping
        stats["clean_path"] = os.path.join(out, "clean_spend.csv")
        con.execute(f"COPY clean TO {_q(stats['clean_path'])} (HEADER)")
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
        memory="4GB", corrections="corrections") -> dict:
    stats = build(files, sql_file, out, memory)
    rows = load(stats["clean_path"])
    report.UNITS["mode"] = units
    corrected = apply_corrections(rows, load_corrections(corrections))
    a = analyze(rows, contracts=load_contracts(contracts) if contracts else None)
    with open(os.path.join(out, "report.html"), "w", encoding="utf-8") as f:
        f.write(report.render(a, title))
    write_outputs(rows, a, out)
    export_xlsx(os.path.join(out, "findings.xlsx"), a, title)
    acts = actions(a, stats)
    with open(os.path.join(out, "action_list.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["No", "Area", "Finding", "Action", "Value involved", "Owner", "Due", "Status"])
        w.writerows(acts)
    m = report.money
    diff = stats["good_amount"] - stats["clean_amount"]
    lines = [f"Data quality: {title}", "",
             f"Rows read: {stats['raw_rows']:,}",
             f"Malformed lines skipped by the CSV reader: {stats['bad_lines']:,}",
             *[f"Rejected, {r}: {n:,} rows, value {m(v)}" for r, n, v in stats["rejected"]],
             f"Valid rows: {stats['good_rows']:,}",
             f"Summarised rows: {stats['clean_rows']:,}",
             f"Total valid spend: {stats['good_amount']:,.2f}",
             f"Total after summarising: {stats['clean_amount']:,.2f} (difference {diff:,.2f})",
             f"Unreadable dates (spend kept, date blank): {stats['bad_dates']:,}",
             f"Possible duplicates (not removed): {stats['dup_groups']:,}, value {m(stats['dup_value'])}",
             f"Rows with a saved category correction: {corrected:,}",
             "", "Columns used:",
             *[f"  {t} <- {', '.join(c)}" for t, c in stats["mapping"].items()],
             "", "Note: invoice counts in report.html are summarised rows."]
    with open(os.path.join(out, "data_quality.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    stats["actions"] = len(acts)
    stats["summary"] = "\n".join(lines)
    return stats
