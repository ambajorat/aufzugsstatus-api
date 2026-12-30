#!/usr/bin/env python3
"""Einmalig: Nürnberger Aufzüge auf "unklar" setzen, bis der Adapter wieder liest."""
from db import db

with db() as con:
    n = con.execute("UPDATE lifts SET state='UNKNOWN', state_explanation='Quelle derzeit nicht lesbar' "
                    "WHERE source='vagn'").rowcount
print(f"{n} Nürnberger Aufzüge auf unklar gesetzt.")
