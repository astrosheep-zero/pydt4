"""Read-only explicit-target smoke checks; never opens a database."""
import argparse
from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pydt4 import DEVONthink, Record
from live_support import discover, live_slot


class LiveSmokeTests(unittest.TestCase):
    def test_database_collection_and_projection(self):
        databases = list(self.app.databases)
        rows = self.app.databases[['name', 'uuid']]
        self.assertEqual(len(rows), len(databases))
        self.assertTrue(all(row['name'] and row['uuid'] for row in rows))

    def first_record(self):
        if not len(self.app.databases):
            self.skipTest('No open databases; smoke checks never open user databases')
        database = self.app.databases[0]
        if not len(database.contents):
            self.skipTest('First database has no documents')
        return database, database.contents[0]

    def test_record_properties_and_whose(self):
        database, record = self.first_record()
        self.assertTrue(record.uuid)
        self.assertIsInstance(record.addition_date, datetime)
        matches = list(database.contents.whose(Record.uuid == record.uuid))
        self.assertIn(record.uuid, [match.uuid for match in matches])

    def test_search_scoped_to_database(self):
        database, record = self.first_record()
        self.assertIsInstance(self.app.search(record.name, in_=database), list)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=['dt3', 'dt4'], required=True)
    args = parser.parse_args()
    with live_slot():
        print(discover(args.target), flush=True)
        LiveSmokeTests.app = DEVONthink(terminology=args.target, timeout=15)
        unittest.main(argv=[sys.argv[0], '-v'])
