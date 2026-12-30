"""Aufruf im Projektordner:  python3 -m unittest discover -s tests -v   (ohne Netz)"""
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import httpx  # noqa: F401
except ImportError:   # die Parser brauchen kein Netz
    sys.modules["httpx"] = types.SimpleNamespace(Client=object)

import db
import poller
from sources import brokenlifts, bvg, mvg


def lift(quelle, nr, state="INACTIVE", station="X", lage="Y"):
    return {"id": f"{quelle}:{nr}", "source": quelle, "source_id": str(nr), "type": "ELEVATOR",
            "station_number": None, "station_name": station, "description": lage, "lat": None,
            "lon": None, "operator": quelle, "state": state, "state_explanation": None}


class Parser(unittest.TestCase):
    def test_mvg_datum_in_jeder_form(self):
        def lauf(until):
            return mvg.parse([{"efaId": 2, "name": "Marienplatz", "transportDevices": [
                {"type": "FAHRSTUHL", "identifier": "A", "status": "AUSSER_BETRIEB", "planned": {
                    "status": "AUSSER_BETRIEB", "description": "Umbau", "until": until}}]}])[0]
        self.assertEqual(lauf(1798761600000)["state_explanation"], "Umbau, vsl. bis 01.01.2027")
        self.assertEqual(lauf("1798761600000")["state_explanation"], "Umbau, vsl. bis 01.01.2027")
        self.assertEqual(lauf("2027-01-01T00:00:00Z")["state_explanation"], "Umbau, vsl. bis 01.01.2027")
        for kaputt in (None, "", "bald", {}):
            self.assertEqual(lauf(kaputt)["state_explanation"], "Umbau")

    def test_brokenlifts_nur_markierte_sind_defekt(self):
        seite = ('<p>Aktuell sind <b>1</b> von 602 Aufzügen außer Betrieb</p>'
                 '<a href="/station/de:1:9"><span>U Test</span></a>'
                 '<a href="/station/de:1:9/11" class="elevator-link">1</a>'
                 '<a href="/station/de:1:9/12" class="elevator-link elevator-broken">2</a>')
        self.assertEqual([(l["source_id"], l["state"]) for l in brokenlifts.parse_page(seite)],
                         [("de:1:9/11", "ACTIVE"), ("de:1:9/12", "INACTIVE")])
        with self.assertRaises(ValueError):
            brokenlifts.parse_page(seite.replace("elevator-broken", "kaputt"))

    def test_bvg_id_bleibt_gleich(self):
        a = bvg.stabile_id("U Mehringdamm", "Zwischenebene <> Bahnsteig U6/U7")
        self.assertEqual(a, bvg.stabile_id("U Mehringdamm", "Zwischenebene  Bahnsteig U6/U7"))
        self.assertNotEqual(a, bvg.stabile_id("U Mehringdamm", "Straße <> Zwischenebene"))


class Datenbank(unittest.TestCase):
    def setUp(self):
        self.ordner = tempfile.TemporaryDirectory()
        self.addCleanup(self.ordner.cleanup)
        p = mock.patch.object(db, "DB_PATH", Path(self.ordner.name) / "data" / "t.sqlite3")
        p.start(); self.addCleanup(p.stop)
        db.init_db()

    def zeile(self, id_):
        with db.db() as con:
            return dict(con.execute("SELECT * FROM lifts WHERE id=?", (id_,)).fetchone())

    def test_reparierter_aufzug_verstummt_nicht(self):
        poller.upsert_lifts("bvg", [lift("bvg", "a"), lift("bvg", "b")], False)
        self.assertEqual([e["event"] for e in poller.upsert_lifts("bvg", [lift("bvg", "b")], False)],
                         ["restored"])
        alt = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(timespec="seconds")
        with db.db() as con:
            con.execute("UPDATE lifts SET last_seen=?", (alt,))
        poller.upsert_lifts("bvg", [lift("bvg", "b")], False)
        self.assertEqual(poller.sweep_stale(), [])
        self.assertEqual(self.zeile("bvg:a")["state"], "ACTIVE")

    def test_leere_liste_wird_nicht_uebernommen(self):
        poller.upsert_lifts("bvg", [lift("bvg", i) for i in range(3)], False)
        with self.assertRaises(ValueError):
            poller.upsert_lifts("bvg", [], False)
        self.assertEqual(self.zeile("bvg:0")["state"], "INACTIVE")

    def test_zusammenfuehren_der_bvg_eintraege(self):
        import migrate_bvg_ids as m
        poller.upsert_lifts("bvg", [lift("bvg", 1, station="U A", lage="S <> B"),
                                    lift("bvg", 2, station="U A", lage="S  B"),
                                    lift("bvg", 3, station="U A", lage="anders")], False)
        with db.db() as con:
            con.execute("INSERT INTO subscriptions (lift_id, channel, target, created_at) "
                        "VALUES ('bvg:1','ntfy','t','x')")
            vorher = con.execute("SELECT COUNT(*) n FROM events").fetchone()["n"]
        with mock.patch.object(m, "DB_PATH", db.DB_PATH), mock.patch("builtins.print"):
            m.main(); m.main()
        with db.db() as con:
            self.assertEqual({r["id"] for r in con.execute("SELECT id FROM lifts")},
                             {"bvg:u-a:s-b", "bvg:u-a:anders"})
            self.assertEqual(con.execute("SELECT COUNT(*) n FROM events").fetchone()["n"], vorher)
            self.assertEqual(con.execute("SELECT lift_id l FROM subscriptions").fetchone()["l"], "bvg:u-a:s-b")
        self.assertEqual(len(list(db.DB_PATH.parent.glob("sicherung-*"))), 1)


if __name__ == "__main__":
    unittest.main()
