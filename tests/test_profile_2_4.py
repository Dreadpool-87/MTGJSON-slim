"""Reviewed upstream additions and fail-closed column-order compatibility."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import slim

ROOT = Path(__file__).resolve().parents[1]
OLD = json.loads((ROOT / 'profiles/v2_3.json').read_text())
PROFILE = json.loads((ROOT / 'profiles/v2_4.json').read_text())
ADDED = {'cards': ['printRunSize'], 'tokens': ['printRunSize'],
         'sets': ['isUniversesBeyond']}


class Profile24Tests(unittest.TestCase):
    def test_exact_selection_extension_and_locked_contract(self):
        slim.check_profile(PROFILE)
        self.assertEqual(PROFILE['version'], '2.4')
        self.assertEqual(slim.DEFAULT_PROFILE_PATH, ROOT / 'profiles/v2_4.json')
        for table, columns in OLD['tables'].items():
            self.assertEqual(PROFILE['tables'][table], columns + ADDED.get(table, []))
        self.assertEqual(sum(map(len, PROFILE['tables'].values())), 227)
        for key in ('indexes', 'unique_keys', 'relationships'):
            self.assertEqual(PROFILE[key], OLD[key])

    def test_lock_rejects_dropped_new_fields_or_changed_source(self):
        for table, fields in ADDED.items():
            changed = copy.deepcopy(PROFILE)
            changed['tables'][table].remove(fields[0])
            with self.subTest(table=table), self.assertRaisesRegex(ValueError, 'locked'):
                slim.check_profile(changed)
        changed = copy.deepcopy(PROFILE)
        changed['source_schema'] = OLD['source_schema']
        with self.assertRaisesRegex(ValueError, 'locked'):
            slim.check_profile(changed)

    def test_missing_lock_fails_closed(self):
        read = Path.read_text
        def without_lock(path, *args, **kwargs):
            if path.name == 'main-profile-2.4.json':
                raise FileNotFoundError('missing lock fixture')
            return read(path, *args, **kwargs)
        with patch.object(Path, 'read_text', without_lock):
            with self.assertRaisesRegex(ValueError, 'lock unavailable'):
                slim.check_profile(PROFILE)

    def reordered(self):
        rows = copy.deepcopy(PROFILE['source_schema'])
        for row in rows:
            if row[0] == 'table':
                prefix = f'CREATE TABLE "{row[1]}" ('
                row[3] = prefix + ', '.join(reversed(row[3][len(prefix):-1].split(', '))) + ')'
        return rows

    def test_all_simple_table_column_permutations_are_safe(self):
        self.assertTrue(slim.source_schema_compatible(self.reordered(), PROFILE['source_schema']))

    def test_unknown_changes_remain_blocked(self):
        for mutation in ('addition', 'removal', 'type', 'constraint', 'duplicate', 'index', 'object'):
            rows = self.reordered()
            row = next(r for r in rows if r[:2] == ['table', 'cards'])
            if mutation == 'addition':
                row[3] = row[3][:-1] + ', "unknown" INTEGER)'
            elif mutation == 'removal':
                row[3] = row[3].replace('"printRunSize" INTEGER, ', '')
            elif mutation == 'type':
                row[3] = row[3].replace('"printRunSize" INTEGER', '"printRunSize" TEXT')
            elif mutation == 'constraint':
                row[3] = row[3][:-1] + ', CHECK(1=1))'
            elif mutation == 'duplicate':
                row[3] = row[3][:-1] + ', "uuid" TEXT)'
            elif mutation == 'index':
                rows[0][3] += ' '
            else:
                rows.pop()
            with self.subTest(mutation=mutation):
                self.assertFalse(slim.source_schema_compatible(rows, PROFILE['source_schema']))

    def test_real_projection_preserves_new_values_and_nulls_after_reorder(self):
        with tempfile.TemporaryDirectory() as td:
            source, output = (Path(td) / name for name in ('source.sqlite', 'slim.sqlite'))
            with sqlite3.connect(source) as db:
                for kind in ('table', 'index'):
                    for typ, _, _, ddl in self.reordered():
                        if typ == kind:
                            db.execute(ddl)
                db.execute("INSERT INTO meta(date,version) VALUES ('2026-12-01','5.3.0+20261201')")
                db.execute("INSERT INTO sets(code,name,tokenSetCode,isUniversesBeyond) VALUES ('SYN','Fixture','TSYN',1)")
                db.execute("INSERT INTO cards(uuid,setCode,name,printRunSize) VALUES ('a','SYN','Card',1234)")
                db.execute("INSERT INTO cards(uuid,setCode,name,printRunSize) VALUES ('b','SYN','Null Card',NULL)")
                db.execute("INSERT INTO tokens(uuid,setCode,name,printRunSize) VALUES ('t','TSYN','Token',2345)")
            self.assertEqual(slim.convert(source, output, PROFILE)['status'], 'PASS')
            with sqlite3.connect(output) as db:
                self.assertEqual(db.execute('SELECT printRunSize FROM cards ORDER BY uuid').fetchall(), [(1234,), (None,)])
                self.assertEqual(db.execute('SELECT printRunSize FROM tokens').fetchone(), (2345,))
                self.assertEqual(db.execute('SELECT isUniversesBeyond FROM sets').fetchone(), (1,))
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(), ('ok',))
            self.assertEqual(slim.validate(output, PROFILE, source=source)['status'], 'PASS')


if __name__ == '__main__':
    unittest.main()
