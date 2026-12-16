"""Regression coverage for the reviewed Commander category."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import atomic_slim
import slim
import slim_json

ROOT = Path(__file__).resolve().parents[1]
SQLITE_PROFILE = json.loads((ROOT / "profiles/v2_4.json").read_text())
FIELD = "gameChangerCategory"
ATOMIC_PATH = "$.data.{name}[].gameChangerCategory"


class GameChangerCategoryTests(unittest.TestCase):
    def test_sqlite_default_preserves_category_and_null(self):
        with tempfile.TemporaryDirectory() as td:
            source, output = (Path(td) / name for name in ("source.sqlite", "slim.sqlite"))
            with sqlite3.connect(source) as db:
                for kind in ("table", "index"):
                    for typ, _, _, ddl in SQLITE_PROFILE["source_schema"]:
                        if typ == kind:
                            db.execute(ddl)
                db.execute('ALTER TABLE cards ADD COLUMN "gameChangerCategory" TEXT')
                db.execute("INSERT INTO meta(date,version) VALUES ('2026-12-16','5.3.0+20261216')")
                db.execute("INSERT INTO sets(code,name) VALUES ('SYN','Fixture')")
                db.executemany("INSERT INTO cards(uuid,setCode,name,gameChangerCategory) VALUES (?, 'SYN', ?, ?)",
                               [('a', 'Tagged', 'fastmana'), ('b', 'Ordinary', None)])
            profile = json.loads(slim.DEFAULT_PROFILE_PATH.read_text())
            self.assertEqual(slim.convert(source, output, profile)["status"], "PASS")
            with sqlite3.connect(output) as db:
                self.assertEqual(db.execute("SELECT gameChangerCategory FROM cards ORDER BY uuid").fetchall(),
                                 [('fastmana',), (None,)])
            with sqlite3.connect(source) as db:
                db.execute('ALTER TABLE cards ADD COLUMN "unreviewed" TEXT')
            self.assertFalse(slim.source_schema_compatible(slim.schema(source), profile["source_schema"]))

    def test_atomic_real_contract_accepts_category_and_projection_keeps_it(self):
        contract = atomic_slim.load_contract()
        self.assertEqual(contract["expected_paths"].get(ATOMIC_PATH), "string")
        original = {"name": "Example", FIELD: "tutor"}
        self.assertEqual(atomic_slim.project(original)[FIELD], "tutor")
        self.assertNotIn(FIELD, atomic_slim.project({"name": "Ordinary"}))

    def test_allprintings_json_retains_category_only_where_present(self):
        card = {"uuid": "id", "name": "Example", "setCode": "SYN", "number": "1",
                "identifiers": {}, "legalities": {}, FIELD: "advantage"}
        self.assertEqual(slim_json.project_card(card, "card")[FIELD], "advantage")
        card.pop(FIELD)
        self.assertNotIn(FIELD, slim_json.project_card(card, "card"))
