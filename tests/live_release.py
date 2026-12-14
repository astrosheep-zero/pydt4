"""Run the SDK and MCP handlers against two disposable DEVONthink 4 databases."""
import argparse
from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__' and '--installed' not in sys.argv:
    sys.path.insert(0, str(ROOT))

from live_support import discover, live_slot
import pydt4
from pydt4 import AppleEventError, DEVONthink, Record
from pydt4.mcp.context import MCPContext
from pydt4.mcp.protocol import StatelessDispatcher, encode_reply
from test_mcp_doc_ai import synthetic_pdf


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


@contextmanager
def fixture(app):
    root = Path(tempfile.mkdtemp(prefix='pydt4-check-')).resolve()

    def cleanup():
        require(not len(app.databases), f'Database still open; retained {root}')
        shutil.rmtree(root)

    with ExitStack() as stack:
        stack.callback(cleanup)
        dbs = []
        for suffix in ('Source', 'Destination'):
            path = root / f'{root.name}-{suffix}.dtBase2'
            db = app.create_database(path)
            require(Path(db.path).resolve() == path, 'Unexpected database path')
            stack.callback(db.close)
            dbs.append(db)
        yield root, *dbs


def run(app, root, source, destination, count):
    server = StatelessDispatcher(MCPContext(app, auto_smart_rules=False))
    scope = source.uuid
    group = source.create_record_with({'type': 'group', 'name': 'Papers'})
    target = destination.create_record_with({'type': 'group', 'name': 'Archive'})
    group_id = group.uuid

    def call(tool, **args):
        status, reply = server.dispatch(dict(jsonrpc='2.0', id=1, method='tools/call',
                                            params=dict(name='dt_' + tool, arguments=args)))
        status, wire = encode_reply(status, reply)
        result = json.loads(wire).get('result', {})
        require(status == 200 and not result.get('isError', True), f'{tool}: {wire[:500]}')
        data = result['structuredContent']
        require(not data.get('failed') and not data.get('halted_on_timeout'), f"{tool}: {data.get('failed', [])[:2]}")
        return data

    docs = {}
    for i in range(count):
        name = f'Paper {i:04}'
        rec = app.create_record_with(dict(type='markdown', name=name, plain_text=f'A🐑{name}\n',
                                          unread=True, tags=['science']), in_=group)
        docs[rec.uuid] = name
    ids = list(docs)
    fields = ['uuid', 'name', 'record_type']
    short = ids[:50]
    batch = ids[:200]
    selected = group.children.whose(Record.unread)

    def listing(rows):
        require(len(rows) == count and {r['uuid']: r['name'] for r in rows} == docs, 'Listing identity mismatch')
        require(all(r['record_type'] == 'markdown' for r in rows), 'Record type mismatch')

    def read(rows):
        require([r['uuid'] for r in rows] == short, 'UUID read order')
        require(all(r['plain_text'] == docs[r['uuid']] for r in rows), 'Unicode window mismatch')

    samples = {}

    def measure(name, operation, check):
        times = []
        for _ in range(6):
            start = perf_counter()
            out = operation()
            times.append(round((perf_counter() - start) * 1000, 2))
            check(out)
        samples[name] = times[1:]
        print(name, statistics.median(times[1:]), 'ms', flush=True)

    def names(values):
        require(sorted(values) == sorted(docs.values()), 'Name mismatch')

    measure('sdk_names', lambda: group.children['name'], names)
    measure('sdk_loop', lambda: [rec.name for rec in group.children], names)
    measure('sdk_columns', lambda: group.children[fields], listing)
    measure('sdk_whose', lambda: selected[fields], listing)
    measure('mcp_list', lambda: call('list_records', database=scope, group_uuid=group_id, limit=count,
                                     fields=fields)['items'], listing)
    measure('mcp_text', lambda: call('read_records', database=scope, uuids=short, fields=['plain_text'],
                                     text_offset=2, max_text_chars=10)['items'], read)
    ratings = iter([4, 5] * 3)
    modes = iter(['add', 'remove'] * 3)

    def patch():
        rating = next(ratings)
        return rating, call('update_records', database=scope, uuids=batch, changes={'rating': rating})

    def tags():
        mode = next(modes)
        return mode, call('set_tags', database=scope, uuids=batch, mode=mode, tags=['reviewed'])

    def verify_patch(result):
        rating, receipt = result
        require([r['uuid'] for r in receipt['succeeded']] == batch, 'Patch receipt')
        require(set(group.children.whose(Record.rating == rating)['uuid']) == set(batch), 'Patch targets')

    def verify_tags(result):
        mode, receipt = result
        require([r['uuid'] for r in receipt['succeeded']] == batch, 'Tag receipt')
        actual = set(group.children.whose(Record.tags.contains('reviewed'))['uuid'])
        require(actual == (set(batch) if mode == 'add' else set()), 'Tag targets')

    measure('mcp_patch', patch, verify_patch)
    measure('mcp_tags', tags, verify_tags)
    call('set_tags', database=scope, uuids=batch, mode='add', tags=['reviewed'])
    filtered = call('list_records', database=source.name, group_uuid=group_id, where={'tag': 'reviewed'},
                    fields=['uuid', 'tags'], limit=count)['items']
    require({r['uuid'] for r in filtered} == set(batch) and all(set(r['tags']) == {'science', 'reviewed'}
                                                               for r in filtered), 'Tag mismatch')
    first = app.get_record_with_uuid(ids[0], in_=source)
    call('update_content', database=scope, uuids=[ids[0]], mode='appending', text='extra text')
    require(first.plain_text.count('extra text') == 1, 'Append')
    require(isinstance(app.dispatch_rule_event(first, 'rating event'), bool), 'Event dispatch')
    try:
        first.exclude_from_chat = True
    except AppleEventError as exc:
        if exc.code != -4:
            raise
        exclusion = 'not tested: edition rejected setting exclude_from_chat (-4)'
        print(exclusion, flush=True)
    else:
        page = call('list_records', database=scope, group_uuid=group_id, limit=count, fields=['uuid'])
        require({r['uuid'] for r in page['items']} == set(ids[1:]), 'Excluded record disclosed')
        exclusion = 'passed'
    moved = call('move_records', database=scope, uuids=ids[1:3], destination_group_uuid=target.uuid)['succeeded']
    require([r['uuid'] for r in moved] == ids[1:3], 'Move input mismatch')
    after = [r['destination_uuid'] for r in moved]
    require(set(after) == set(target.children['uuid']), 'Destination identities')
    call('set_tags', database=destination.uuid, mode='add', tags=['archived'], uuids=after)
    for row in moved:
        rec = app.get_record_with_uuid(row['destination_uuid'], in_=destination)
        require(rec.name == docs[row['uuid']] and 'archived' in rec.tags, 'Move and tag mismatch')
    path = root / 'reading.pdf'
    path.write_bytes(synthetic_pdf(bookmarks=True))
    pdf = app.import_path(path, to=group)
    bookmarks = call('get_pdf_outline', uuid=pdf.uuid)['items']
    pages = call('read_pdf_pages', uuid=pdf.uuid, pages=[2, 1])['items']
    require([b['page'] for b in bookmarks] == [1, 2] and 'Paper text' in pages[1]['text'], 'PDF read')
    require(pages[0]['link'] == bookmarks[1]['link'], 'PDF links')
    return dict(exclusion=exclusion, records=count, text_records=len(short), patch_records=len(batch), samples_ms=samples)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', required=True, action='store_true', help='Create and remove two temporary databases')
    parser.add_argument('--installed', action='store_true', help='Use the installed package rather than the checkout')
    parser.add_argument('--records', type=int, default=1000)
    args = parser.parse_args()
    require(4 <= args.records <= 5000, 'Choose 4 to 5000 records')
    if args.installed:
        require(not Path(pydt4.__file__).resolve().is_relative_to(ROOT / 'pydt4'), 'Not running from installed package')
    with live_slot():
        info = discover('dt4')
        app = DEVONthink(terminology='dt4')
        require(not len(app.databases), 'Use a test session without open databases')
        require(not MCPContext(app)._has_potential_write_rules(), 'Use a test profile without enabled write rules')
        with fixture(app) as (root, source, destination):
            result = run(app, root, source, destination, args.records)
        print(json.dumps(dict(devonthink=info['devonthink_version'], **result)))
