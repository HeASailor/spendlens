"""Number formats. A value such as 1.234 or 1,234 can mean two things, so evidence or the user decides."""
from __future__ import annotations

import re

# only possible with a decimal comma: 1.234,50  12,5  0,125  1.234.567
EU_SURE = (r"[(-]?([0-9]{1,3}(\.[0-9]{3})+,[0-9]+|[0-9]+,([0-9]{1,2}|[0-9]{4,})|0,[0-9]+|[0-9]{4,},[0-9]+|"
           r"[0-9]{1,3}(\.[0-9]{3}){2,})[)-]?")
# only possible with a decimal point: 1,234.50  12.5  1000.500  1,23,456
STD_SURE = (r"[(-]?(0\.[0-9]+|[0-9]{1,3}(,[0-9]{2,3})*,[0-9]{3}\.[0-9]*|[0-9]+\.([0-9]{1,2}|[0-9]{4,})|"
            r"[0-9]{4,}\.[0-9]+|[0-9]{1,3}(,[0-9]{2,3})*,[0-9]{3}(,[0-9]{3})+|[0-9]{1,2}(,[0-9]{2})+,[0-9]{3})[)-]?")
AMBIGUOUS_DOT = r"[(-]?[1-9][0-9]{0,2}\.[0-9]{3}[)-]?"      # 1.234
AMBIGUOUS_COMMA = r"[(-]?[1-9][0-9]{0,2},[0-9]{3}[)-]?"     # 1,234 (only a doubt beside decimal commas)


def to_float(text: str) -> float:
    """For single values: converts unambiguous decimal-comma input, else treats comma as grouping."""
    t = text.strip().replace(" ", "")
    if re.fullmatch(EU_SURE, t):
        t = t.replace(".", "").replace(",", ".")
    return float(t.replace(",", ""))
