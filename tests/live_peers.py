"""Compare Python and stdio reads on one disposable DEVONthink 4 fixture."""
import argparse
from contextlib import contextmanager, ExitStack
from itertools import count
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from live_release import DEVONthink, MCPContext, discover, fixture, live_slot, require

QUERY = 'name:Xenofoil'


def sdk_methods(app, group):
    def read(ids):
        if len(ids) == 1:
            return [app.get_record_with_uuid(ids[0]).plain_text]
        return app.get_records_with_uuids(ids)['plain_text']

    # Initialize each adapter only when needed. Embedded OSA can affect
    # queued Apple Event delivery in the same Python process.
    yield 'pydt4', (
        lambda: group.children['name'],
        lambda: [(r['uuid'], r['name']) for r in group.children[['uuid', 'name']]], read,
    )

    import appscript
    gid = group.uuid
    bundle = 'com.devon-technologies.think'
    ae = appscript.app(id=bundle)
    ae_group = ae.get_record_with_uuid(gid)
    yield 'appscript', (
        lambda: ae_group.children.name(),
        lambda: list(zip(ae_group.children.uuid(), ae_group.children.name(), strict=True)),
        lambda ids: [ae.get_record_with_uuid(uid).plain_text() for uid in ids],
    )

    from ScriptingBridge import SBApplication
    sb = SBApplication.applicationWithBundleIdentifier_(bundle)
    sb_group = sb.getRecordWithUuid_in_(gid, None)

    def column(key):
        return list(sb_group.children().arrayByApplyingSelector_(key))

    yield 'ScriptingBridge', (
        lambda: column(b'name'),
        lambda: list(zip(column(b'uuid'), column(b'name'), strict=True)),
        lambda ids: [sb.getRecordWithUuid_in_(uid, None).plainText().get() for uid in ids],
    )

    import applescript
    script = applescript.AppleScript('''
        property targetGroup : missing value
        on setup(gid)
            tell application "DEVONthink" to set targetGroup to get record with uuid gid
        end setup
        on titles()
            tell application "DEVONthink" to return name of children of targetGroup
        end titles
        on pairs()
            tell application "DEVONthink" to return {uuid of children of targetGroup, name of children of targetGroup}
        end pairs
        on bodies(ids)
            set texts to {}
            tell application "DEVONthink"
                repeat with uid in ids
                    set end of texts to plain text of (get record with uuid uid)
                end repeat
            end tell
            return texts
        end bodies
    ''')
    script.call('setup', gid)

    yield 'py-applescript', (
        lambda: script.call('titles'),
        lambda: list(zip(*script.call('pairs'), strict=True)),
        lambda ids: script.call('bodies', ids),
    )

    from pydt3.application import Application
    from pydt3.apps.devonthink import DEVONthink3
    from pydt3.apps.devonthink.devonthink import DevonthinkExtension
    from pydt3.helper_bridging import HelperScript

    class Previous(DEVONthink3):
        # The 0.1.0 constructor hardcodes the name of the older Mac app.
        def __init__(self):
            HelperScript.register_class_map('DEVONthink', HelperScript._class_map['DEVONthink 3'])
            Application.__init__(self, 'DEVONthink')
            self._ext = DevonthinkExtension(self)

    old = Previous()
    old_group = old.get_record_with_uuid(gid)
    yield 'pydt3', (
        lambda: [r.name for r in old_group.children],
        lambda: [(r.uuid, r.name) for r in old_group.children],
        lambda ids: [old.get_record_with_uuid(uid).plain_text for uid in ids],
    )


@contextmanager
def client(command, scratch):
    sequence = count(1)

    def rpc(method, **params):
        request = dict(jsonrpc='2.0', method=method, params=params, id=next(sequence))
        proc.stdin.write(json.dumps(request) + '\n')
        proc.stdin.flush()
        reply = json.loads(proc.stdout.readline())
        require(reply.get('id') == request['id'] and 'result' in reply, 'Unexpected MCP reply')
        return reply['result']

    def call(name, **arguments):
        result = rpc('tools/call', name=name, arguments=arguments)
        require(not result.get('isError'), f'{name} failed')
        if 'structuredContent' in result:
            return result['structuredContent']
        data = json.loads(result['content'][0]['text'])
        require(not data.get('error') and data.get('success', True), f'{name} failed')
        return data

    env = dict(HOME=str(scratch), TMPDIR=str(scratch), PATH='/usr/bin:/bin', LANG='en_US.UTF-8')
    with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, env=env) as proc:
        try:
            rpc('initialize', protocolVersion='2024-11-05', capabilities={}, clientInfo=dict(name='bench', version='1'))
            proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            yield call
        finally:
            if proc.poll() is None:
                proc.terminate()


def mcp_methods(stack, external, scratch, database):
    def node(entry):
        cmd = [shutil.which('node'), '--permission', '--allow-fs-read=' + str(external),
               '--allow-child-process', str(external / entry)]
        return stack.enter_context(client(cmd, scratch))

    ours = stack.enter_context(client([sys.executable, '-m', 'pydt4.mcp'], scratch))
    dvcrn = node('dv/node_modules/mcp-server-devonthink/dist/index.js')
    hell = node('hell/server.js')

    def batch(ids):
        if len(ids) == 1:
            docs = [hell('read_document', uuid=ids[0])]
        else:
            data = hell('batch_read_documents', uuids=ids, includeContent=True)['data']
            require(not data['failures'], 'Failed batch read')
            docs = data['documents']
        return [(d['metadata']['uuid'], d['content']) for d in docs]

    return {
        'pydt4-mcp': (lambda: ours('dt_search_records', database=database, query=QUERY, fields=['uuid', 'name'])['items'],
                      lambda ids: [(d['uuid'], d['plain_text']) for d in
                                   ours('dt_read_records', uuids=ids, fields=['plain_text'])['items']]),
        'dvcrn': (lambda: dvcrn('search', databaseName=database, query=QUERY)['results'],
                  lambda ids: [(uid, dvcrn('get_record_content', uuid=uid)['content']) for uid in ids]),
        'Hellblazer': (lambda: hell('search_devonthink', database=database, query=QUERY)['data']['results'], batch),
    }


def run(app, scratch, db, external):
    group = db.create_record_with({'type': 'group', 'name': 'Papers'})
    names, texts = {}, {}
    for i in range(100):
        title = f'Xenofoil {i}' if i < 10 else f'Paper {i}'
        body = f'Sample 文 {i}'
        rec = app.create_record_with(dict(type='markdown', name=title, plain_text=body), in_=group)
        uid = rec.uuid
        names[uid], texts[uid] = title, body
    ids = list(names)[:10]
    samples = {}

    def measure(task, peers, invoke, expected, normalize=list):
        times = samples.setdefault(task, {})
        times.update({key: [] for key in peers})
        order = list(peers)
        for turn in range(6):
            for key in order:
                start = perf_counter()
                value = invoke(*peers[key])
                ms = (perf_counter() - start) * 1000
                require(normalize(value) == expected, f'Incorrect {task} result from {key}')
                if turn:
                    times[key].append(round(ms, 3))
            order = order[1:] + order[:1]
        print(task, {k: statistics.median(v) for k, v in times.items()}, file=sys.stderr)

    def measure_sdk(sdk):
        measure('titles', sdk, lambda titles, pairs, read: titles(), sorted(names.values()), sorted)
        measure('pairs', sdk, lambda titles, pairs, read: pairs(), sorted(names.items()), sorted)
        for n in (1, 10):
            measure(f'sdk_read_{n}', sdk, lambda titles, pairs, read: read(ids[:n]), [texts[k] for k in ids[:n]])

    for key, methods in sdk_methods(app, group):
        measure_sdk({key: methods})
    with ExitStack() as stack:
        mcp = mcp_methods(stack, external, scratch, db.name)
        measure('search', mcp, lambda search, read: search(), sorted((k, names[k]) for k in ids),
                lambda rows: sorted((r['uuid'], r['name']) for r in rows))
        for n in (1, 10):
            measure(f'mcp_read_{n}', mcp, lambda search, read: read(ids[:n]), sorted((k, texts[k]) for k in ids[:n]), sorted)
    return samples


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', required=True, action='store_true')
    parser.add_argument('--peers', required=True, type=Path, help='Directory with dv/ and hell/ as in docs/benchmarks')
    args = parser.parse_args()
    with live_slot():
        info = discover('dt4')
        app = DEVONthink(terminology='dt4')
        require(not len(app.databases), 'Use a test session without open databases')
        require(not MCPContext(app)._has_potential_write_rules(), 'Use a test profile without enabled write rules')
        with fixture(app) as (scratch, db, dest):
            samples = run(app, scratch, db, args.peers.resolve())
        print(json.dumps(dict(devonthink=info['devonthink_version'], samples_ms=samples), indent=2))
