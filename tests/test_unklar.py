"""Bahnhofslisten: unklare Aufzüge zählen nicht als in Ordnung."""
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError):
    TestClient = None


def vor(minuten: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minuten)).isoformat(timespec="seconds")


@unittest.skipIf(TestClient is None, "fastapi oder httpx fehlt")
class Unklar(unittest.TestCase):
    def setUp(self):
        import db
        ordner = tempfile.TemporaryDirectory()
        self.addCleanup(ordner.cleanup)
        alt = db.DB_PATH
        self.addCleanup(lambda: setattr(db, "DB_PATH", alt))
        db.DB_PATH = Path(ordner.name) / "test.sqlite3"
        db.init_db()
        import api
        import import_sbb_liftfailure as sbb
        import stations_liftstatus
        self.sbb_db = Path(ordner.name) / "sbb.db"
        for modul, name in ((api, "_SBB_POLLER_DB"), (stations_liftstatus, "DB_PATH")):
            self.addCleanup(setattr, modul, name, getattr(modul, name))
            setattr(modul, name, self.sbb_db)
        self.ddl = sbb.DDL
        self.db = db
        self.client = TestClient(api.app)

    def aufzug(self, nr, bahnhof, state, alter=1, source="fasta"):
        with self.db.db() as con:
            con.execute("INSERT INTO lifts (id, source, source_id, station_name, lat, lon, state,"
                        " last_seen, updated_at) VALUES (?,?,?,?,53,10,?,?,?)",
                        (f"{source}:{nr}", source, str(nr), bahnhof, state, vor(alter), vor(alter)))

    def feed(self, alter, node=999, bahnhof="Woanders"):
        con = sqlite3.connect(self.sbb_db)
        con.executescript(self.ddl)
        con.execute("INSERT INTO ch_lift_failures (situation_number, station_name, osm_node_id,"
                    " first_seen_at, last_seen_at) VALUES ('1',?,?,?,?)",
                    (bahnhof, node, vor(alter), vor(alter)))
        con.commit()
        con.close()

    def zahlen(self, bahnhof):
        suche = self.client.get("/stations/search", params={"q": bahnhof}).json()[0]
        nahe = next(b for b in self.client.get("/stations/near", params={"lat": 53, "lon": 10}).json()
                    if b["name"] == bahnhof)
        werte = [(b["lifts"], b["defekt"], b["unklar"]) for b in (suche, nahe)]
        self.assertEqual(werte[0], werte[1])
        return werte[0]

    def test_aktuell_ist_nicht_unklar(self):
        self.aufzug(1, "Gut", "ACTIVE")
        self.assertEqual(self.zahlen("Gut"), (1, 0, 0))

    def test_unbekannt_und_veraltet(self):
        self.aufzug(1, "Gemischt", "ACTIVE")
        self.aufzug(2, "Gemischt", "UNKNOWN")
        self.aufzug(3, "Gemischt", "ACTIVE", alter=20)
        self.aufzug(4, "Gemischt", "INACTIVE", alter=20)
        self.assertEqual(self.zahlen("Gemischt"), (4, 1, 2))

    def test_schweiz_mit_aktuellem_feed(self):
        self.feed(5)
        self.aufzug(1, "Bern", "UNKNOWN", alter=9999, source="osm-ch")
        self.assertEqual(self.zahlen("Bern"), (1, 0, 0))
        self.assertEqual(self.client.get("/stations/liftstatus?name=Bern").json(), [])

    def test_schweiz_mit_altem_feed(self):
        self.feed(90, node=1, bahnhof="Bern")
        self.aufzug(1, "Bern", "UNKNOWN", source="osm-ch")
        self.aufzug(2, "Bern", "UNKNOWN", source="osm-ch")
        self.aufzug(3, "Basel", "UNKNOWN", source="osm-ch")
        self.assertEqual(self.zahlen("Bern"), (2, 1, 1))
        self.assertEqual(self.zahlen("Basel"), (1, 0, 1))
        self.assertEqual(len(self.client.get("/stations/liftstatus?name=Bern").json()), 1)
        self.assertEqual(self.client.get("/stations/liftstatus?name=Basel").status_code, 503)

    def test_schweiz_ohne_feed(self):
        self.aufzug(1, "Bern", "UNKNOWN", source="osm-ch")
        self.assertEqual(self.zahlen("Bern"), (1, 0, 1))


if __name__ == "__main__":
    unittest.main()
