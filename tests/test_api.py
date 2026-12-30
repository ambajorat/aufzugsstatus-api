"""Prüft ohne Server, dass keine Abo-Verwaltung öffentlich erreichbar ist."""
import re
import unittest
from pathlib import Path

QUELLE = (Path(__file__).resolve().parent.parent / "api.py").read_text(encoding="utf-8")


class OeffentlicheRouten(unittest.TestCase):
    def test_keine_offene_abo_verwaltung(self):
        routen = re.findall(r'@app\.\w+\("([^"]+)"', QUELLE)
        self.assertIn("/push/subscribe", routen)
        self.assertEqual([r for r in routen if r.startswith("/subscriptions")], [])


if __name__ == "__main__":
    unittest.main()
