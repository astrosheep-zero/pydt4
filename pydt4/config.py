"""Read DEVONthink's AppSupport files and invoke installed AppleScripts in-process."""
from __future__ import annotations

import ctypes as C
import os
import plistlib
import re
import struct
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, TYPE_CHECKING
from xml.parsers.expat import ExpatError

from .aevent import AEDescriptor, factory, fourcc, make_apple_event_error, pack, typecode, unpack
from .objc import autorelease_pool, cls, nsstr, path_to_nsurl, pystr, send
from .sdef import UnsupportedFeatureError

if TYPE_CHECKING:
    from .models import Record

_Kind = Literal['script', 'template']
_Entrypoint = Literal['auto', 'run', 'perform_smart_rule', 'script_output', 'perform_reminder']
_SCRIPT_FORMATS = {'.scpt': 'scpt', '.scptd': 'scptd', '.applescript': 'applescript', '.js': 'jxa', '.jxa': 'jxa'}
_BUNDLES = {'.scptd', '.dttemplate', '.templatescriptd'}
_CATEGORIES = {
    'menu': 'menu', 'toolbar': 'toolbar', 'contextual menu': 'contextual_menu',
    'smart rules': 'smart_rule', 'reminders': 'reminder', 'script output': 'script_output',
}
SCRIPT_HANDLERS = MappingProxyType({
    'run': 'run', 'perform_smart_rule': 'performSmartRule', 'script_output': 'scriptOutput',
    'perform_reminder': 'performReminder',
})
_CATEGORY_ENTRYPOINT = {'smart_rule': 'perform_smart_rule', 'script_output': 'script_output', 'reminder': 'perform_reminder'}


def _suffix(path: Path) -> str:
    return path.suffix.lower()


def _category(path: Path) -> str:
    return _CATEGORIES.get(path.parts[0].lower(), 'other') if len(path.parts) > 1 else 'other'


def resolve_script_entrypoint(relative_path: str, handlers: Sequence[str], entrypoint: str = 'auto') -> str:
    """Select an installed script's entrypoint using its category and known handlers."""
    if entrypoint != 'auto':
        if entrypoint not in SCRIPT_HANDLERS:
            raise ValueError(f'Unknown AppleScript entrypoint: {entrypoint!r}')
        return entrypoint
    preferred = _CATEGORY_ENTRYPOINT.get(_category(Path(relative_path)), 'run')
    return next((key for key in (preferred, *SCRIPT_HANDLERS) if SCRIPT_HANDLERS[key] in handlers), 'run')


def _confined(root: Path, relative: Path) -> Path:
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or candidate == root:
        raise ValueError(f'Automation path escapes its root: {relative}')
    return candidate


def _validate_bundle(bundle: Path) -> None:
    # Cocoa may follow links inside a package, even if its entry point is local.
    for base, dirs, files in os.walk(bundle):
        for name in dirs + files:
            path = Path(base) / name
            if path.is_symlink():
                _confined(bundle, path.relative_to(bundle))


def _automation_item(root: Path, relative: Path, kind: _Kind) -> Path:
    for component in relative.parents:
        if _suffix(component) in _BUNDLES:
            raise ValueError(f'Automation bundles are atomic: {relative}')
    candidate = _confined(root, relative)
    if any(_suffix(part) in _BUNDLES for part in candidate.relative_to(root).parents):
        raise ValueError(f'Automation bundles are atomic: {relative}')
    suffix = _suffix(candidate)
    if not candidate.exists():
        raise FileNotFoundError(candidate)
    if kind == 'script' and suffix not in _SCRIPT_FORMATS:
        raise ValueError(f'Unsupported script format: {relative}')
    if kind == 'template' and suffix == '.scptd':
        raise ValueError(f'Unsupported template format: {relative}')
    if candidate.is_dir():
        if suffix not in _BUNDLES:
            raise ValueError(f'Expected a {kind} file or bundle: {relative}')
        _validate_bundle(candidate)
    elif not candidate.is_file() or suffix in ('.scptd', '.templatescriptd'):
        raise ValueError(f'Expected a regular {kind} file or bundle: {relative}')
    return candidate


def _inventory_paths(root: Path) -> Iterator[Path]:
    for base, dirs, files in os.walk(root):
        base = Path(base)
        for name in sorted(dirs):
            path = base / name
            if name.startswith('.') or path.is_symlink() or _suffix(path) in _BUNDLES:
                dirs.remove(name)
                if not name.startswith('.') and _suffix(path) in _BUNDLES:
                    yield path.relative_to(root)
        dirs.sort()
        for name in sorted(files):
            if not name.startswith('.'):
                yield (base / name).relative_to(root)


# Keep all caller data in descriptors. The raw command is DEVONthink's
# getRecordWithUUIDCmd (DTpa/cd86) in both DT3 and DT4.
_SCRIPT_DRIVER = '''
on runFile(scriptPath)
    run script (POSIX file scriptPath)
end runFile

on resolveRecords(appID, recordIDs)
    set foundRecords to {}
    repeat with recordID in recordIDs
        tell application id appID to set foundRecord to «event DTpacd86» (contents of recordID)
        if foundRecord is missing value then error "Record UUID not found" number -1728
        set end of foundRecords to foundRecord
    end repeat
    return foundRecords
end resolveRecords

on invokeFile(scriptPath, appID, recordIDs, handlerName, scriptInput)
    set targetScript to load script (POSIX file scriptPath)
    set foundRecords to my resolveRecords(appID, recordIDs)
    if handlerName is "performSmartRule" then
        tell targetScript to return performSmartRule(foundRecords)
    end if
    set foundRecord to missing value
    if foundRecords is not {} then set foundRecord to item 1 of foundRecords
    if handlerName is "scriptOutput" then
        tell targetScript to return scriptOutput(foundRecord, scriptInput)
    end if
    tell targetScript to return performReminder(foundRecord)
end invokeFile
'''


def _script_error(error, *, subroutine: bool = False):
    def field(key):
        return send(error.value, 'objectForKey:', nsstr(key), argtypes=(C.c_void_p,))
    number = field('NSAppleScriptErrorNumber')
    message = pystr(field('NSAppleScriptErrorMessage'))
    code = send(number, 'intValue', restype=C.c_int32) if number else -1
    event = ('ascr', 'psbr') if subroutine else (None, None)
    return make_apple_event_error(code, message or 'NSAppleScript failed', *event)


@contextmanager
def _apple_script(*, path: Path | None = None, source: str | None = None):
    error = C.c_void_p()
    obj = send(cls('NSAppleScript'), 'alloc')
    if path is not None:
        obj = send(obj, 'initWithContentsOfURL:error:', path_to_nsurl(path), C.byref(error),
                   argtypes=(C.c_void_p, C.c_void_p))
    else:
        obj = send(obj, 'initWithSource:', nsstr(source), argtypes=(C.c_void_p,))
    if not obj:
        raise _script_error(error)
    try:
        yield obj
    finally:
        send(obj, 'release', restype=None)


def _execute(script, handler: str | None = None, args=()) -> AEDescriptor:
    error = C.c_void_p()
    if handler is None:
        reply = send(script, 'executeAndReturnError:', C.byref(error), argtypes=(C.c_void_p,))
    else:
        event = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
                        fourcc('ascr'), fourcc('psbr'), None, -1, 0,
                        argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        event.put_param('snam', pack(handler))
        event.put_param('----', pack(args))
        reply = send(script, 'executeAppleEvent:error:', event.ptr, C.byref(error),
                     argtypes=(C.c_void_p, C.c_void_p))
    if not reply:
        raise _script_error(error, subroutine=handler is not None)
    return AEDescriptor(reply)


def _template_main(path: Path) -> Path:
    main = _confined(path, Path('Contents/Resources/Scripts/main.scpt'))
    if not main.is_file():
        raise FileNotFoundError(main)
    return main


def _script_source(path: Path) -> str:
    if _suffix(path) == '.applescript':
        return path.read_text(encoding='utf-8-sig')
    if _suffix(path) not in ('.scpt', '.scptd'):
        raise UnsupportedFeatureError(f'NSAppleScript cannot inspect {path.suffix} scripts')
    with autorelease_pool(), _apple_script(path=path) as script:
        source = pystr(send(script, 'source'))
        if source is None:
            raise ValueError(f'AppleScript source unavailable: {path.name}')
        return source


_APPLESCRIPT_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|--[^\r\n]*|#[^\r\n]*|\(\*|\*\)', re.S)
_UI = re.compile(r'\b(?:display\s+(?:dialog|alert)|choose\s+(?:from\s+list|file|folder)|enter\s+name|select\s+group)\b', re.I)
_HANDLER = re.compile(r'^\s*(?:on|to)\s+(\w+)(?=\s*\(|\s|$)', re.I)
_JXA_LITERALS = re.compile(r'''//[^\r\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`''', re.S)
_JXA_CALL = re.compile(r'\b(?:(function)\s+)?([\w$]+)\s*\(')
_JXA_UI = {'displayDialog', 'displayAlert', 'chooseFromList', 'chooseFile', 'chooseFolder', 'enterName', 'selectGroup'}


def _jxa_traits(source: str) -> tuple[list[str], bool]:
    calls = _JXA_CALL.findall(_JXA_LITERALS.sub(' ', source))
    names = {name.lower() for declaration, name in calls if declaration}
    return ([handler for handler in SCRIPT_HANDLERS.values() if handler.lower() in names],
            any(name in _JXA_UI for declaration, name in calls if not declaration))


def _script_traits(source: str) -> tuple[list[str], bool]:
    # Preserve newlines, so handler declarations stay anchored to their lines.
    source = source.replace('\r\n', '\n').replace('\r', '\n')
    chunks = []
    depth = end = 0
    for match in _APPLESCRIPT_TOKENS.finditer(source):
        if not depth:
            chunks.append(source[end:match.start()])
        if match[0] == '(*':
            depth += 1
        elif match[0] == '*)' and depth:
            depth -= 1
        chunks.append(' ' + '\n' * match[0].count('\n'))
        end = match.end()
    if not depth:
        chunks.append(source[end:])
    code = ''.join(chunks)
    handlers = set()
    inside_handler = None
    for line in code.splitlines():
        if inside_handler:
            if line.strip().lower() in ('end', f'end {inside_handler}'):
                inside_handler = None
        elif match := _HANDLER.match(line):
            inside_handler = match[1].lower()
            handlers.add(inside_handler)
        elif line.strip() and not re.match(r'\s*(?:use|property|script|end)\b', line, re.I):
            handlers.add('run')
    return [handler for handler in SCRIPT_HANDLERS.values() if handler.lower() in handlers], bool(_UI.search(code))


_MAX_BYTES = 16 * 1024 * 1024
_MAX_DEPTH = 16
_MAX_ITEMS = 5_000

# Classifications supported by the decoder. Unclassified actions keep risk unknown.
_ACTION_NAMES = {
    3: 'play_sound', 5: 'notification', 6: 'run_script', 9: 'flag', 10: 'lock',
    13: 'move_to_trash', 18: 'add_tags', 20: 'rename', 21: 'change_aliases',
    22: 'change_comment', 25: 'classify', 27: 'alert', 33: 'change_custom_metadata',
    41: 'scan', 48: 'chat_query', 49: 'user_input', 50: 'script_output',
    51: 'replace_text', 52: 'set_script_input', 53: 'chat_condition',
}
_ACTION_FLAGS = {
    'interactive': {27, 49},
    'script': {6, 50},
    'external_or_ai': {48, 53},
    'destructive': {13},
}


def _check_plist(value: Any) -> None:
    # Binary plists may share references. Bound traversal and reject cycles.
    checked: dict[int, int] = {}

    def walk(item, depth):
        if not isinstance(item, (list, dict)):
            return
        if depth > _MAX_DEPTH or len(item) > _MAX_ITEMS or len(checked) > _MAX_ITEMS:
            raise ValueError('AppSupport plist exceeds depth or item limit')
        if checked.get(id(item), -1) >= depth:
            return
        checked[id(item)] = depth
        for child in item.values() if isinstance(item, dict) else item:
            walk(child, depth + 1)

    walk(value, 0)


def _read_plist(root: Path, name: str, *, missing_ok: bool = True) -> Any:
    try:
        with (root / name).open('rb') as file:
            data = file.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise
    if len(data) > _MAX_BYTES:
        raise ValueError(f'{name} exceeds the 16 MiB limit')
    try:
        value = plistlib.loads(data)
    except RecursionError as error:
        raise ValueError(f'{name} exceeds the plist depth limit') from error
    _check_plist(value)
    return value


def _read_config(root: Path, name: str, *, missing_ok: bool = True) -> list[dict[str, Any]]:
    rows = _read_plist(root, name, missing_ok=missing_ok)
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise ValueError(f'{name} must contain an array of entries')
    return rows


class _RuleStream:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0

    def take(self, size: int) -> bytes:
        start = self.offset
        if start + size > len(self.data):
            raise ValueError('Truncated rule stream')
        self.offset += size
        return self.data[start:self.offset]

    def uint(self, size: int) -> int:
        return int.from_bytes(self.take(size), 'big')

    def done(self) -> bool:
        return self.offset == len(self.data)

    def expect(self, tag: bytes) -> None:
        if self.take(4) != tag:
            raise ValueError(f'Expected rule stream tag {tag!r}')

    def payload(self, *, width: int = 4, unit: int = 1) -> bytes:
        return self.take(self.uint(width) * unit)


def _action_parameter(data: bytes, native: bool) -> Any:
    if data.startswith((b'bplist00', b'<?xml', b'<plist')):
        value = plistlib.loads(data)
        _check_plist(value)
        return value
    return data.decode('utf-16-be' if native else 'utf-8')


def _decode_action(body: bytes, *, native: bool, include_details: bool) -> tuple[dict[str, Any], bool]:
    stream = _RuleStream(body)
    detail: dict[str, Any] = {}
    complete = False
    parsed = True
    parameters = set()
    try:
        while not stream.done():
            tag = stream.take(4)
            if tag == b'KSTP':
                complete = stream.done()
                break
            if tag == b'XTRA':
                if 'opcode' in detail:
                    parsed = False
                opcode, opt, mode, aux, value = struct.unpack('>4BI', stream.payload(width=1 if native else 4))
                detail.update(opcode=opcode, name=_ACTION_NAMES.get(opcode), options=[opt, mode, aux], value=value)
            elif tag in (b'TEXT', b'IDNT'):
                # Native files count UTF-16 units. The byte-length variant can carry a plist.
                payload = stream.payload(unit=2 if native else 1)
                parameter = _action_parameter(payload, native)
                key = 'text' if tag == b'TEXT' else 'identifier'
                if key in parameters:
                    parsed = False
                parameters.add(key)
                if include_details:
                    detail[key] = parameter
            else:
                parsed = False
                stream.payload()
    except (ValueError, struct.error, plistlib.InvalidFileException, ExpatError, RecursionError):
        parsed = False
    return detail, complete and parsed and 'opcode' in detail


def _decode_rule(data: bytes, *, native: bool, include_details: bool):
    stream = _RuleStream(data)
    trigger_mask = None
    database_ids = []
    actions = []
    complete = True
    try:
        stream.take(58)  # fixed SmartGroup header
        for _ in range(_MAX_ITEMS):
            tag = stream.take(4)
            if tag == b'KSTP':
                break
            if tag in (b'DBID', b'UUID', b'NAME'):
                payload = stream.payload(unit=2 if native else 1)
                if tag == b'DBID':
                    db_id = payload.decode('utf-16-be' if native else 'utf-8').rstrip('\0')
                    if db_id:
                        database_ids.append(db_id)
            elif tag == b'XTRA':
                stream.payload(width=1 if native else 4)
            elif tag == b'SGDT' and native:
                count = stream.uint(4)
                if count > _MAX_ITEMS:
                    raise ValueError('Too many SmartGroup dates')
                stream.take(18 * count)
            elif tag == b'SBSG' and native:
                stream.payload()  # nested SmartGroup conditions, not rule actions
            else:
                raise ValueError('Unknown SmartGroup chunk')
        else:
            raise ValueError('Too many SmartGroup chunks')
        stream.expect(b'KEVE')
        trigger_mask = stream.uint(8)
        stream.expect(b'KACT')
        while True:
            tag = stream.take(4)
            if tag == b'KSTP':
                break
            if len(actions) == _MAX_ITEMS:
                raise ValueError('Too many rule actions')
            if tag == b'CLAS':
                action_class = stream.payload(unit=2 if native else 1).decode('utf-16-be' if native else 'utf-8')
                if action_class not in ('', 'KAction'):
                    complete = False
                tag = stream.take(4)
            if tag != b'RLAT':
                raise ValueError('Unknown action record')
            detail, decoded = _decode_action(stream.payload(), native=native, include_details=include_details)
            actions.append(detail)
            complete = complete and decoded
        stream.expect(b'KSTP')
        complete = complete and stream.done()
    except ValueError:
        complete = False
    status = 'ok' if complete else 'partial' if trigger_mask is not None else 'opaque'
    return trigger_mask, actions, status, database_ids


def _rule_summary(blob: Any, include_details: bool) -> dict[str, Any]:
    mask, actions, status, database_ids = None, [], 'opaque', []
    if isinstance(blob, bytes) and len(blob) <= _MAX_BYTES:
        mask, actions, status, database_ids = _decode_rule(blob, native=True, include_details=include_details)
        if status != 'ok':
            alternative = _decode_rule(blob, native=False, include_details=include_details)
            if alternative[2] == 'ok' or status == 'opaque':
                mask, actions, status, database_ids = alternative
    opcodes = [action.get('opcode') for action in actions]
    summary = {
        'trigger_mask': mask,
        'database_ids': database_ids,
        'action_opcodes': opcodes,
        'decode_status': status,
        'risk_known': status == 'ok' and all(code in _ACTION_NAMES for code in opcodes),
        'flags': {flag: any(code in codes for code in opcodes) for flag, codes in _ACTION_FLAGS.items()},
    }
    if include_details:
        summary['action_details'] = actions
    return summary


def _rule_entries(rows, include_disabled: bool, include_details: bool) -> list[dict[str, Any]]:
    result = []
    count = 0

    def walk(items, path=(), parent_enabled=True):
        nonlocal count
        if len(path) > _MAX_DEPTH:
            raise ValueError('AppSupport configuration nesting exceeds the depth limit')
        for item in items:
            count += 1
            if count > _MAX_ITEMS:
                raise ValueError('AppSupport configuration exceeds the item limit')
            if not isinstance(item, dict):
                raise ValueError('AppSupport configuration entries must be dictionaries')
            name = item.get('name', item.get('Name', ''))
            enabled = bool(item.get('Enabled', True))
            effective = parent_enabled and enabled
            if 'Children' in item:
                children = item['Children']
                if not isinstance(children, list):
                    raise ValueError('AppSupport Children must be an array')
                walk(children, (*path, name), effective)
            elif include_disabled or effective:
                blob = item.get('data', item.get('SmartGroup'))
                result.append(dict(name=name, path=[*path, name], enabled=enabled, effective_enabled=effective,
                                   **_rule_summary(blob, include_details)))

    walk(rows)
    return result


@lru_cache(maxsize=8)
def _cached_smart_rules(path, stamp):
    return _rule_entries(_read_config(path.parent, path.name, missing_ok=False), False, False)


class AutomationConfig:
    """AppSupport and installed automation methods shared by DEVONthink clients."""

    def _support_root(self, support_dir: Path | None) -> Path:
        name = 'DEVONthink 3' if self.terminology.name == 'dt3' else 'DEVONthink'
        return Path(support_dir) if support_dir is not None else Path.home() / 'Library/Application Support' / name

    def custom_metadata_fields(self, *, include_disabled: bool = False,
                               support_dir: Path | None = None) -> list[dict[str, Any]]:
        """Read custom metadata definitions in the order stored by DEVONthink."""
        rows = _read_config(self._support_root(support_dir), 'CustomMetaData.plist')
        fields = []
        for item in rows:
            if not isinstance(item, dict):
                raise ValueError('Custom metadata definitions must be dictionaries')
            enabled = not bool(item.get('disabled', False))
            if include_disabled or enabled:
                fields.append(dict(item, enabled=enabled))
        return fields

    def _smart_rules_for_preflight(self):
        path = self._support_root(None) / 'SmartRules.plist'
        stat = path.stat()
        return _cached_smart_rules(path, (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size))

    def smart_rules(self, *, include_disabled: bool = False, include_details: bool = False,
                    support_dir: Path | None = None) -> list[dict[str, Any]]:
        """Read installed smart-rule summaries, optionally with action parameters."""
        rows = _read_config(self._support_root(support_dir), 'SmartRules.plist')
        return _rule_entries(rows, include_disabled, include_details)

    def batch_configurations(self, *, include_disabled: bool = False, include_details: bool = False,
                             support_dir: Path | None = None) -> list[dict[str, Any]]:
        """Read installed DEVONthink 4 batch-processing configurations."""
        if self.terminology.name == 'dt3':
            raise UnsupportedFeatureError('dt3: batch processing configurations are not supported')
        rows = _read_config(self._support_root(support_dir), 'BatchProcessing.plist')
        return _rule_entries(rows, include_disabled, include_details)

    def chat_skills(self, *, include_disabled: bool = False,
                    support_dir: Path | None = None) -> list[dict[str, Any]]:
        """Read installed DEVONthink 4 chat skills without exposing prompt instructions."""
        if self.terminology.name == 'dt3':
            raise UnsupportedFeatureError('dt3: chat skills are not supported')
        raw = _read_plist(self._support_root(support_dir), 'Chat/Skills.plist')
        if raw is None:
            return []
        if not isinstance(raw, dict) or not isinstance(rows := raw.get('skills', []), list):
            raise ValueError('Chat/Skills.plist must contain a skills array')
        skills = []
        for item in rows:
            if not isinstance(item, dict):
                raise ValueError('Chat skill definitions must be dictionaries')
            enabled = bool(item.get('enabled', True))
            if not include_disabled and not enabled:
                continue
            confirm = bool(item.get('confirm', False))
            text = lambda key, default='': default if item.get(key) is None else str(item.get(key))
            skills.append({
                'name': text('name'),
                'keyword': text('keyword'),
                'summary': text('summary'),
                'kind': text('kind', 'skill'),
                'enabled': enabled,
                'confirm': confirm,
                'scriptable': enabled and not confirm,
                'scope': text('scope'),
                'tools': text('tools', 'none'),
            })
        return skills

    def _automation_root(self, scope: str, support_dir, scripts_dir, bundled_scripts_dir) -> Path:
        legacy = self.terminology.name == 'dt3'
        if scope == 'templates':
            return self._support_root(support_dir) / 'Templates.noindex'
        if scope == 'user_scripts':
            bundle = 'com.devon-technologies.think3' if legacy else 'com.devon-technologies.think'
            return Path(scripts_dir) if scripts_dir is not None else Path.home() / 'Library/Application Scripts' / bundle
        if scope == 'bundled_scripts':
            app = 'DEVONthink 3.app' if legacy else 'DEVONthink.app'
            return (Path(bundled_scripts_dir) if bundled_scripts_dir is not None
                    else Path('/Applications') / app / 'Contents/Resources/Application Scripts')
        raise ValueError(f'Unknown automation scope: {scope!r}')

    def resolve_automation_path(self, kind: _Kind, relative_path: str, *, scope: str | None = None,
                                support_dir: Path | None = None, scripts_dir: Path | None = None,
                                bundled_scripts_dir: Path | None = None) -> Path:
        """Resolve a file or atomic package within its installed automation root."""
        if kind not in ('script', 'template'):
            raise ValueError(f'Unknown automation kind: {kind!r}')
        if kind == 'template':
            if scope not in (None, 'templates'):
                raise ValueError('Templates require the templates scope')
            scope = 'templates'
        else:
            scope = 'user_scripts' if scope is None else scope
            if scope not in ('user_scripts', 'bundled_scripts'):
                raise ValueError(f'Invalid script scope: {scope!r}')
        relative = Path(relative_path)
        if relative.is_absolute() or not relative.parts or '..' in relative.parts:
            raise ValueError(f'Expected a confined relative path: {relative_path!r}')
        root = self._automation_root(scope, support_dir, scripts_dir, bundled_scripts_dir).resolve()
        return _automation_item(root, relative, kind)

    def automation_inventory(self, *, support_dir: Path | None = None, scripts_dir: Path | None = None,
                             bundled_scripts_dir: Path | None = None,
                             include_bundled_scripts: bool = True) -> dict[str, list[dict[str, Any]]]:
        """List installed scripts and templates without opening or running them."""
        result = {'scripts': [], 'templates': []}
        scopes = ['user_scripts', 'templates']
        if include_bundled_scripts:
            scopes.append('bundled_scripts')
        for scope in scopes:
            root = self._automation_root(scope, support_dir, scripts_dir, bundled_scripts_dir).resolve()
            kind = 'template' if scope == 'templates' else 'script'
            for relative in _inventory_paths(root):
                try:
                    path = _automation_item(root, relative, kind)
                except (ValueError, FileNotFoundError, RuntimeError):
                    continue
                entry = {'relative_path': relative.as_posix()}
                if kind == 'script':
                    result['scripts'].append(dict(entry, scope=scope, category=_category(relative),
                                                  format=_SCRIPT_FORMATS[_suffix(path)]))
                else:
                    category = relative.parts[0] if len(relative.parts) > 1 else 'other'
                    template_kind = 'scripted_template' if _suffix(path) == '.templatescriptd' else 'static_template'
                    result['templates'].append(dict(entry, category=category, kind=template_kind))
        return result

    def inspect_automation_script(self, relative_path: str, *, kind: _Kind = 'script', scope: str = 'user_scripts',
                                  support_dir: Path | None = None, scripts_dir: Path | None = None,
                                  bundled_scripts_dir: Path | None = None) -> dict[str, Any]:
        """Return source and detect known handlers and interactive UI statements."""
        if kind == 'template' and scope == 'user_scripts':
            scope = 'templates'
        path = self.resolve_automation_path(kind, relative_path, scope=scope, support_dir=support_dir,
                                            scripts_dir=scripts_dir, bundled_scripts_dir=bundled_scripts_dir)
        if kind == 'template':
            if _suffix(path) != '.templatescriptd':
                raise ValueError('Only scripted templates contain AppleScript source')
            path = _template_main(path)
        if kind == 'script' and _SCRIPT_FORMATS.get(_suffix(path)) == 'jxa':
            source = path.read_text(encoding='utf-8-sig')
            handlers, interactive = _jxa_traits(source)
        else:
            source = _script_source(path)
            handlers, interactive = _script_traits(source)
        return {'source': source, 'handlers': handlers, 'interactive_ui': interactive}

    def run_automation_script(self, relative_path: str, *, scope: str = 'user_scripts',
                              entrypoint: _Entrypoint = 'auto', record_uuids: Sequence[str] = (),
                              script_input: Any = None, scripts_dir: Path | None = None,
                              bundled_scripts_dir: Path | None = None) -> Any:
        """Run an installed AppleScript. The script can mutate records and show UI."""
        if entrypoint != 'auto':
            resolve_script_entrypoint(relative_path, (), entrypoint)
        if isinstance(record_uuids, (str, bytes)) or not isinstance(record_uuids, Sequence):
            raise TypeError('record_uuids must be a sequence of nonempty strings')
        record_ids = tuple(record_uuids)
        if any(not isinstance(uuid, str) or not uuid for uuid in record_ids):
            raise TypeError('record_uuids must be a sequence of nonempty strings')
        path = self.resolve_automation_path('script', relative_path, scope=scope, scripts_dir=scripts_dir,
                                            bundled_scripts_dir=bundled_scripts_dir)
        if _SCRIPT_FORMATS[_suffix(path)] == 'jxa':
            raise UnsupportedFeatureError('NSAppleScript only executes AppleScript')
        if entrypoint == 'auto':
            handlers, _ = _script_traits(_script_source(path))
            entrypoint = resolve_script_entrypoint(relative_path, handlers)
        if entrypoint in ('script_output', 'perform_reminder') and len(record_ids) > 1:
            raise ValueError(f'{entrypoint} takes one record')
        with autorelease_pool():
            if _suffix(path) == '.applescript':
                with _apple_script(source=_script_source(path)) as script:
                    if entrypoint == 'run':
                        return unpack(_execute(script), self._bridge)
                    with _apple_script(source=_SCRIPT_DRIVER) as driver:
                        records = _execute(driver, 'resolveRecords', (self._bridge.bundle_id, record_ids))
                    if entrypoint == 'perform_smart_rule':
                        args = (records,)
                    else:
                        record = records.item(1) if record_ids else _script_value(None)
                        args = (record, _script_value(script_input)) if entrypoint == 'script_output' else (record,)
                    return unpack(_execute(script, SCRIPT_HANDLERS[entrypoint], args), self._bridge)
            with _apple_script(source=_SCRIPT_DRIVER) as driver:
                if entrypoint == 'run':
                    reply = _execute(driver, 'runFile', (str(path),))
                else:
                    value = _script_value(script_input if entrypoint == 'script_output' else None)
                    args = (str(path), self._bridge.bundle_id, record_ids, SCRIPT_HANDLERS[entrypoint], value)
                    reply = _execute(driver, 'invokeFile', args)
                return unpack(reply, self._bridge)

    def instantiate_template(self, relative_path: str, *, to: Record,
                             support_dir: Path | None = None) -> dict[str, Any]:
        """Import a static template or run a scripted template in its own app context.

        Scripted templates may use DEVONthink's current group or selected records.
        The ``to`` argument applies to static imports only.
        """
        path = self.resolve_automation_path('template', relative_path, support_dir=support_dir)
        if _suffix(path) != '.templatescriptd':
            return {'kind': 'static_template', 'record': self.import_template(path, to=to), 'script_result': None}
        with autorelease_pool(), _apple_script(source=_SCRIPT_DRIVER) as driver:
            result = unpack(_execute(driver, 'runFile', (str(_template_main(path)),)), self._bridge)
        from .models import Record
        return {'kind': 'scripted_template', 'record': result if isinstance(result, Record) else None,
                'script_result': result}


def _script_value(value):
    # AppleScript's missing value is an AE type code, including inside collections.
    if value is None:
        return typecode('msng')
    if isinstance(value, (list, tuple)):
        return [_script_value(item) for item in value]
    if isinstance(value, dict):
        return type(value)((key, _script_value(item)) for key, item in value.items())
    return value
