"""Version-specific core proof, using real native events and isolated databases.

Run scripts/test-live.sh --core --target dt3 (or dt4), after holder coordination.
This is not the historical 93-command matrix, nor proof that its defects are fixed.
"""
import argparse
import hashlib
from pathlib import Path
import sys

from live_commands import LiveRun, ROOT, describe
from live_support import live_slot
from pydt4 import Database, Record, ViewerWindow, ThinkWindow, ThinkTab, EnumValue
from pydt4.aevent import id_spec

sys.path.insert(0, str(ROOT / 'scripts'))
from check_live_matrix import CORE_COMMANDS


class CompatibilityRun(LiveRun):
    command_subset = CORE_COMMANDS
    suite_kind = 'core'

    def __init__(self, *, target):
        super().__init__(target=target)
        files = sorted((ROOT / 'pydt4').glob('*.py')) + [Path(__file__), ROOT / 'tests/live_commands.py', ROOT / 'tests/live_support.py']
        self.meta['source_sha256'] = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        for path in files:
            destination = self.base / 'source' / path.relative_to(ROOT)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(path.read_bytes())
        self.persist()

    def run_cases(self):
        cases = [('searchCmd', self.test_scoped_search),
                 ('getRecordWithUUIDCmd', self.test_properties_and_update),
                 ('importCmd', self.test_core_import), ('indexCmd', self.test_core_index),
                 ('exportCmd', self.test_core_export), ('openWindowCmd', self.test_core_windows),
                 ('openTabCmd', self.test_core_tab)]
        for key, test in cases:
            if not self.case(key, test):
                raise RuntimeError(f'Core behavior failed: {key}; see real event/assertion evidence')

    def test_scoped_search(self):
        self.token = 'compatneedle' + self.run_id.split('-')[-1]
        self.group = self.record('Core search group', type='group')
        nested = self.app.create_record_with({'name': 'Nested', 'type': 'group'}, in_=self.group)
        self.direct_record = self.app.create_record_with({'name': 'Direct', 'type': 'txt', 'plain_text': self.token}, in_=self.group)
        self.nested_record = self.app.create_record_with({'name': 'Nested hit', 'type': 'txt', 'plain_text': self.token}, in_=nested)
        expected = {self.direct_record.uuid, self.nested_record.uuid}
        self.poll(lambda: {r.uuid for r in self.app.search(self.token, in_=self.group, comparison='no case')},
                  lambda ids: ids == expected, 'Recursive scoped search finds exactly both isolated hits')
        self.eq({r.uuid for r in self.app.search(self.token, in_=self.group, exclude_subgroups=True)},
                {self.direct_record.uuid}, 'exclude_subgroups excludes the nested hit')
        self.eq(self.app.search('absent' + self.token, in_=self.db), [], 'Negative scoped search returns no matches')
        self.eq(self.app.search(self.token, in_=self.db, comparison='no case')[0].database.uuid,
                self.db.uuid, 'Database search scope resolves to its own root')

    def test_properties_and_update(self):
        record = self.app.get_record_with_uuid(self.text.uuid, in_=self.db)
        self.eq(record.uuid, self.text.uuid, 'Lookup returns the original isolated record')
        record.name = 'Core updated name'
        record.comment = 'Core comment ' + self.run_id
        record.plain_text = 'Core updated body ' + self.run_id
        self.eq(record.name, 'Core updated name', 'Name update persisted')
        self.eq(record.comment, 'Core comment ' + self.run_id, 'Comment update persisted')
        self.eq(record.plain_text.strip(), 'Core updated body ' + self.run_id, 'Body update persisted')
        rows = self.db.contents[['uuid', 'name', 'record_type']]
        matches = [row for row in rows if row['uuid'] == record.uuid]
        self.eq(matches, [{'uuid': record.uuid, 'name': 'Core updated name', 'record_type': EnumValue('txt ')}],
                'Batched UUID/name/type columns align with updated record')
        self.eq(record.database.uuid, self.db.uuid, 'Returned object keeps the selected application bridge')
        # DT4 changed DTsg class to DTsx, but the smart-group data type is DTsg.
        smart = self.app.create_record_with({'name': 'Core smart group', 'type': 'smart group'}, in_=self.db)
        self.check(smart.uuid in self.db.smart_groups['uuid'], 'Version-specific smart-group collection finds created group', smart.uuid)

    def test_core_import(self):
        path = self.base / 'core-import.txt'
        path.write_text('Core imported bytes ' + self.run_id)
        self.imported = self.belongs(self.app.import_path(path, to=self.db.root))
        self.eq(self.imported.plain_text.strip(), path.read_text(), 'Import preserves local fixture contents')
        self.eq(self.imported.record_type, EnumValue('txt '), 'Import returns a text record without removed type argument')

    def test_core_index(self):
        path = self.base / 'core-index.txt'
        path.write_text('Core indexed bytes ' + self.run_id)
        self.indexed = self.belongs(self.app.index_path(path, to=self.db.root))
        self.eq(Path(self.indexed.path).resolve(), path.resolve(), 'Index points only at the isolated local fixture')
        self.eq(self.indexed.plain_text.strip(), path.read_text(), 'Index exposes the fixture content')
        self.check(self.indexed.indexed is True, 'Indexed record reports indexed flag')

    def test_core_export(self):
        destination = self.base / 'core-export'
        exported = Path(self.app.export(self.text, destination))
        self.check(exported.resolve().is_relative_to(destination.resolve()), 'Export path stays inside isolated destination', exported)
        self.eq(exported.read_text().strip(), self.text.plain_text.strip(), 'Exported file matches updated body exactly')

    def own_window(self, window):
        self.check(isinstance(window, ThinkWindow), 'Window command returns a typed window', window)
        ident = window._get('ID  ')
        self.check(ident not in self.meta['initial_window_ids'], 'Window is newly owned, never a user window', ident)
        self.cleanups.append(lambda: ThinkWindow(self.app._bridge, id_spec('thwi', ident)).close(saving='no'))
        return ident

    def observe_target(self, owner, *, root=False):
        record = owner.root if root else owner.content_record
        database = record.database if root and isinstance(record, Record) else owner.database
        state = {'owner': describe(owner), 'record': describe(record), 'database': describe(database),
                 'record_uuid': record.uuid if isinstance(record, Record) else None,
                 'database_uuid': database.uuid if isinstance(database, Database) else None}
        if root:
            # A group viewer with no visible document legitimately has no database.
            state.update(window_database=describe(owner.database), current_tab=describe(owner.current_tab),
                         content_record=describe(owner.content_record))
        else:
            window = owner.think_window
            window_database = window.database if isinstance(window, ThinkWindow) else None
            state.update(window=describe(window), window_database=describe(window_database),
                         window_id=window._get('ID  ') if isinstance(window, ThinkWindow) else None,
                         window_database_uuid=window_database.uuid if isinstance(window_database, Database) else None)
        self.observations.append(state)
        self.append(dict(state, type='window_target_state', command=self.active))
        return state

    def test_core_windows(self):
        self.window = self.app.open_window(record=self.group, force=True)
        first = self.own_window(self.window)
        another = self.app.open_window(record=self.group, force=True)
        second = self.own_window(another)
        self.check(first != second, 'force/enforcement opens a distinct second window', [first, second])
        expected = self.group.uuid, self.db.uuid
        for window in (self.window, another):
            self.check(isinstance(window, ViewerWindow), 'Group opens an owned main window', window)
            state = self.observe_target(window, root=True)
            self.eq((state['record_uuid'], state['database_uuid']), expected,
                    'Forced window root references exactly the isolated group/database')

    def test_core_tab(self):
        tab = self.app.open_tab(in_=self.window, record=self.text)
        self.check(isinstance(tab, ThinkTab), 'Open tab returns a typed tab', tab)
        state = self.observe_target(tab)
        self.eq(state['window_id'], self.window._get('ID  '), 'Explicit in_ routes tab to the owned window')
        self.eq(state['record_uuid'], self.text.uuid, 'Tab displays exactly the isolated updated record')
        self.eq(state['database_uuid'], self.db.uuid, 'Tab retains selected target database')
        self.eq(state['window_database_uuid'], self.db.uuid, 'Parent window now exposes the isolated document database')

    def cleanup(self):
        super().cleanup()
        if not self.unresponsive and self.db is not None and not self.meta.get('cleanup_error'):
            try:
                remaining = [w._get('ID  ') for w in self.app.think_windows]
                self.meta['remaining_window_ids'] = remaining
                self.meta['window_state_restored'] = set(remaining) == set(self.meta['initial_window_ids'])
            except Exception as exc:
                self.meta['cleanup_error'] = repr(exc)
            self.persist()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=['dt3', 'dt4'], required=True)
    args = parser.parse_args()
    with live_slot():
        raise SystemExit(CompatibilityRun(target=args.target).execute())
