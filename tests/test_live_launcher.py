"""Real shell/lock contention with stubbed external tools; no app is launched."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]

# The launcher and lock implementation are copied unchanged. Only the lock path
# and external executables are redirected to this fixture's private sandbox.
TOOLS = r'''
import contextlib
import importlib.util
import os
from pathlib import Path
import sys
import time
root = Path(os.environ['LAUNCH_FIXTURE'])
name = Path(sys.argv[0]).name
args = sys.argv[1:]
def support():
    spec = importlib.util.spec_from_file_location('fixture_support', root / 'tests/live_support.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.LOCK_PATH = root / 'live.lock'
    module.LAUNCH_LOCK_PATH = root / 'launch.lock'
    return module
if name == 'python3' and args and args[0].endswith('/live_support.py'):
    sys.argv = args
    raise SystemExit(support().main())
with (root / 'tools.log').open('a') as stream:
    stream.write(name + ' ' + repr(args) + '\n')
if name == 'python3' and args[:2] == ['-m', 'unittest']:
    raise SystemExit(0)
if name != 'open':
    raise SystemExit('Unexpected build/tool invocation: ' + name)
log = Path(next(arg.split('=', 1)[1] for arg in args if arg.startswith('--output=')))
status = Path(next(arg.split('=', 1)[1] for arg in args if arg.startswith('--status=')))
with log.open('a') as stream, contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
    try:
        with support().live_slot():
            print('owner output', flush=True)
            status.write_text('owner pending\n')
            (root / 'ready').touch()
            end = time.monotonic() + 10
            while not (root / 'release').exists():
                if time.monotonic() > end:
                    raise RuntimeError('Fixture owner release timed out')
                time.sleep(.01)
            print('owner complete', flush=True)
            status.write_text('0\n')
    except RuntimeError as exc:
        print(exc, flush=True)
        status.write_text('1\n')
'''


@contextmanager
def launcher_fixture():
    (ROOT / 'build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='launcher-contention-', dir=ROOT / 'build') as directory:
        root = Path(directory)
        for folder in ('scripts', 'tests', 'bin'):
            (root / folder).mkdir()
        shutil.copy2(ROOT / 'scripts/test-live.sh', root / 'scripts/test-live.sh')
        shutil.copy2(ROOT / 'tests/live_support.py', root / 'tests/live_support.py')
        helper = root / 'build/Pydt4LiveTests.app/Contents/MacOS/Pydt4LiveTests'
        helper.parent.mkdir(parents=True)
        helper.write_text('fixture helper, never executed\n')
        helper.chmod(0o755)
        native = root / 'scripts/live_runner.c'
        native.write_text('fixture build dependency\n')
        os.utime(native, (1, 1))
        os.utime(helper, (2, 2))
        for name in ('python3', 'python3-config', 'open', 'clang', 'codesign'):
            tool = root / 'bin' / name
            tool.write_text('#!' + sys.executable + '\n' + TOOLS)
            tool.chmod(0o755)
        env = dict(os.environ, LAUNCH_FIXTURE=str(root), PATH=str(root / 'bin') + ':' + os.environ['PATH'])
        yield root, env, helper


class LiveLauncherTests(unittest.TestCase):
    def test_internal_entry_requires_a_real_inherited_lock_descriptor(self):
        with launcher_fixture() as (root, env, helper):
            before = helper.read_bytes(), helper.stat().st_mtime_ns
            result = subprocess.run(['/bin/sh', str(root / 'scripts/test-live.sh'),
                '--locked-launcher', '-1', '--core', '--target', 'dt4'],
                env=env, capture_output=True, text=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((helper.read_bytes(), helper.stat().st_mtime_ns), before)
            self.assertFalse((root / 'tools.log').exists())
            self.assertFalse((root / 'build/live-test.log').exists())
            self.assertFalse((root / 'build/live-test-entitlements.plist').exists())

    def test_contender_cannot_mutate_owner_output_build_or_launch(self):
        with launcher_fixture() as (root, env, helper):
            command = ['/bin/sh', str(root / 'scripts/test-live.sh'), '--core', '--target', 'dt4']
            owner = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 5
                while not (root / 'ready').exists() and owner.poll() is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue((root / 'ready').exists(), 'Fixture owner must reach the owned launch')
                log, status = root / 'build/live-test.log', root / 'build/live-test.status'
                # Repeat with both targets and with a missing helper that would
                # demand a rebuild if the contender got beyond lock acquisition.
                for target, remove_helper in [('dt3', False), ('dt4', True)]:
                    if remove_helper: helper.unlink()
                    paths = [log, status, root / 'tools.log', root / 'scripts/live_runner.c']
                    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
                    contender = subprocess.run(command[:-1] + [target], env=env, capture_output=True, text=True, timeout=5)
                    self.assertNotEqual(contender.returncode, 0)
                    self.assertIn('Another DEVONthink live run', contender.stderr)
                    self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}, before)
                    self.assertEqual(helper.exists(), not remove_helper)
                    self.assertFalse((root / 'build/live-test-entitlements.plist').exists())
            finally:
                (root / 'release').touch()
                stdout, stderr = owner.communicate(timeout=5)
            self.assertEqual(owner.returncode, 0, stderr)
            self.assertEqual(stdout, 'owner output\nowner complete\n')
            self.assertEqual(stderr, '')
            self.assertEqual(log.read_text(), stdout)
            self.assertEqual(status.read_text(), '0\n')
