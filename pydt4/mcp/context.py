"""Authorization, record projection and mutation lifecycle shared by MCP tools."""
from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import PurePath
from typing import Any, Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID

from pydt4 import aevent, models
from pydt4.aevent import (AEBridge, AppleEventError, AppleEventObjectNotFoundError, EnumValue,
                          logic_spec, prop_spec, range_spec, typecode, unpack)
from pydt4.models import AEFilter, Database, DEVONthink, ElementArray, Record, snake
from pydt4.objc import autorelease_pool
from pydt4.sdef import UnsupportedFeatureError
from pydt4.urls import ITEM_SCHEME, item_link

from .schema import ToolDomainError

DEFAULT_RECORD_FIELDS: tuple[str, ...] = (
    'uuid', 'name', 'record_type', 'location', 'tags', 'unread', 'flagged',
    'label', 'rating', 'CreationDate',
)
RECORD_PROPERTIES = {key: key for key in (
    'uuid', 'name', 'record_type', 'kind', 'location', 'tags', 'unread', 'label',
    'rating', 'comment', 'url', 'path', 'indexed', 'locking', 'word_count',
    'character_count', 'page_count', 'size', 'score', 'addition_date', 'creation_date',
    'modification_date', 'mime_type', 'plain_text', 'aliases', 'filename', 'encrypted', 'pending',
    'content_hash', 'bates_number', 'digital_object_identifier', 'document_amount', 'document_date',
    'all_document_dates', 'number_of_duplicates', 'number_of_replicants', 'attachment_count',
    'annotation_count', 'width', 'height', 'duration', 'dpi', 'reference_url',
)} | {'flagged': 'state', 'database_uuid': 'database', 'item_link': 'uuid'}
RECORD_ALIASES = {'CreationDate': 'creation_date'}
MAX_AUTO_RULE_DISPATCHES = 100
_DT4_EVENTS = {'ratingevent': 'rv15', 'trashingevent': 'rv16',
               'commentingevent': 'rv17', 'editexternallyevent': 'rv18'}
_HIDDEN = 'Record is unavailable or excluded'
_cancelled: ContextVar[Callable[[], bool]] = ContextVar('mcp_cancelled', default=lambda: False)
_db_cache: ContextVar[dict | None] = ContextVar('mcp_database_properties', default=None)
_MATCH_CHUNK = 50
_NON_WRITE_TRIGGERS = 0x1 | 0x100000
_DESC_SORTS = frozenset({
    'addition_date', 'creation_date', 'modification_date',
    'size', 'rating', 'label', 'word_count', 'character_count',
})


def _page_result(items, total, offset, limit):
    return dict(items=items, total_visible=total, offset=offset, limit=limit, has_more=offset + limit < total)


def _uuid_key(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def match_records(collection, prop, values):
    descriptor = getattr(Record, prop)
    terms = [descriptor == value for value in values]
    predicate = terms[0] if len(terms) == 1 else AEFilter(
        lambda profile, cls: logic_spec('OR  ', [term.to_descriptor(profile, cls) for term in terms]))
    return collection.whose(predicate)


def _read_jobs(bridge, requests, *, reco_keys=None):
    results = []
    # Bound cancellation latency between native waves as well as pending event count.
    for start in range(0, len(requests), aevent._QUEUE_LIMIT):
        check_cancelled()
        chunk = requests[start:start + aevent._QUEUE_LIMIT]
        results.extend(bridge.pipeline(chunk) if reco_keys is None
                       else bridge.pipeline(chunk, reco_keys=reco_keys))
    return results


def _get_jobs(bridge, specs, *, reco_keys=None):
    return _read_jobs(bridge, [('core', 'getd', spec, {}) for spec in specs], reco_keys=reco_keys)


def _checked_reply(value):
    if isinstance(value, AppleEventError):
        raise value
    return value


def record_container(db, props):
    kind = props.get('record_type')
    if kind == 'smart group':
        return db.smart_groups
    if props.get('tag_type') in {'group tag', 'ordinary tag'}:
        return db.tag_groups
    return db.parents if kind == 'group' else db.contents


@contextmanager
def cancellation_scope(cancelled: Callable[[], bool]):
    token = _cancelled.set(cancelled)
    cache_token = _db_cache.set({})
    try:
        with autorelease_pool():
            yield
    finally:
        _db_cache.reset(cache_token)
        _cancelled.reset(token)


class RequestCancelled(ToolDomainError):
    """Client cancellation, distinct from an Apple Event with unknown completion."""


def check_cancelled() -> None:
    if _cancelled.get()():
        raise RequestCancelled('timeout', 'Request cancelled')


@contextmanager
def uncancelled_scope():
    token = _cancelled.set(lambda: False)
    try:
        yield
    finally:
        _cancelled.reset(token)


def resolve_terminology(explicit: str | None = None) -> str | None:
    """An explicit value (including 'auto') takes precedence over the environment."""
    value = os.getenv('PYDT4_MCP_TERMINOLOGY') if explicit is None else explicit
    if value not in (None, 'auto', 'dt3', 'dt4'):
        source = 'PYDT4_MCP_TERMINOLOGY' if explicit is None else 'terminology'
        raise ValueError(f'{source} must be auto, dt3, or dt4')
    return None if value == 'auto' else value


def smart_rules_enabled(*, cli_opt_in: bool = False) -> bool:
    setting = os.getenv('PYDT4_MCP_SMART_RULES', '').strip().lower()
    if os.getenv('PYDT4_MCP_DISABLE_SMART_RULES') == '1' or setting in {'0', 'off', 'false'}:
        return False
    return cli_opt_in or os.getenv('PYDT4_MCP_AUTO_SMART_RULES') == '1' or setting in {'1', 'on', 'true', 'yes'}


@dataclass(frozen=True)
class ItemFailure:
    uuid: str | None
    code: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RecordView:
    record: dict[str, Any] | None = None

    @property
    def visibility(self):
        return 'visible' if self.record is not None else 'unavailable_or_excluded'

    def to_dict(self) -> dict[str, Any]:
        link = None
        if self.record is not None:
            uid = self.record['uuid']
            link = dict(type='resource_link', uri=item_link(uid), name=self.record.get('name') or uid)
            if self.record.get('mime_type'):
                link['mimeType'] = self.record['mime_type']
        return dict(visibility=self.visibility, record=self.record, resource_link=link)


@dataclass(frozen=True)
class AutomationOutcome:
    mode: Literal['auto', 'explicit', 'disabled']
    status: Literal['submitted_or_no_match', 'partial_error', 'timed_out_unknown', 'capped',
                    'disabled', 'not_applicable']
    attempted_calls: int
    skipped_dt3_events: tuple[str, ...] = ()
    skipped_over_cap: int = 0
    errors: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return (asdict(self) | {'skipped_dt3_events': list(self.skipped_dt3_events),
                               'errors': list(self.errors)})


@dataclass(frozen=True)
class TrashOutcome:
    uuid: str
    write: Literal['committed', 'already_in_trash', 'handled_or_moved_by_rule', 'aborted_before_trash']
    automation: AutomationOutcome
    error: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {'uuid': self.uuid, 'write': self.write, 'automation': self.automation.to_dict(),
                'error': self.error}


@dataclass(frozen=True)
class BatchOutcome:
    succeeded: list[dict[str, Any]]
    failed: list[dict[str, Any]]
    partial: bool
    halted_on_timeout: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def enum_code(value):
    return value.code if isinstance(value, EnumValue) else value


def is_missing(value) -> bool:
    return value is None or enum_code(value) == 'msng'


def is_group_capable(rec: Record, *, _props=None) -> bool:
    kind = _props['record_type'] if _props is not None and 'record_type' in _props else rec.record_type
    if kind == 'smart group':
        return False
    tag_kind = _props.get('tag_type') if _props is not None else getattr(rec, 'tag_type', None)
    return kind == 'group' or tag_kind in {'ordinary tag', 'group tag'}


def _resolve_record_fields(fields: Sequence[str]) -> tuple[str, ...]:
    keys = tuple(dict.fromkeys(('uuid', *(RECORD_ALIASES.get(f, f) for f in fields))))
    for key in keys:
        if key not in RECORD_PROPERTIES:
            raise ToolDomainError('validation_error', f'Unknown record field: {key}')
    return keys


def _under_trash(location: str) -> bool:
    if not isinstance(location, str):
        raise ToolDomainError('invalid_target', 'Cannot determine Trash membership')
    return location.rstrip('/') == '/Trash' or location.startswith('/Trash/')


def _is_live_record(obj: Any) -> bool:
    return isinstance(obj, Record) and isinstance(getattr(obj, '_bridge', None), AEBridge)


def _is_live_db(obj: Any) -> bool:
    return type(obj) is Database and isinstance(obj._bridge, AEBridge)


def _is_live_array(obj: Any) -> bool:
    return isinstance(obj, ElementArray) and isinstance(obj._bridge, AEBridge)


def _spec_id(obj: Any) -> int | None:
    spec = getattr(obj, '_spec', None)
    if spec is None or not hasattr(spec, 'param'):
        return None
    try:
        form = unpack(spec.param('form'))
        if isinstance(form, EnumValue) and form.code == 'ID  ':
            seld = unpack(spec.param('seld'))
            if type(seld) is int:
                return seld
    except Exception:
        return None
    return None


@dataclass(frozen=True)
class MCPContext:
    app: DEVONthink
    auto_smart_rules: bool = field(default_factory=smart_rules_enabled)
    include_excluded: bool = False
    privacy_mode: Literal['enforced_dt4', 'dt3_unsupported', 'disabled_by_operator'] = field(init=False)

    def __post_init__(self) -> None:
        mode = ('disabled_by_operator' if self.include_excluded else
                'dt3_unsupported' if self.app.terminology.name == 'dt3' else 'enforced_dt4')
        object.__setattr__(self, 'privacy_mode', mode)

    @staticmethod
    def invalidate_visibility():
        if (cache := _db_cache.get()) is not None:
            cache.clear()

    def _remember_db(self, db, props):
        cache = _db_cache.get()
        if cache is not None:
            for id_ in (_spec_id(db), props.get('id')):
                if type(id_) is int:
                    cache[db._bridge, id_] = props
        return props

    def database_properties(self, db):
        if _is_live_db(db):
            cache, id_ = _db_cache.get(), _spec_id(db)
            key = (db._bridge, id_)
            if id_ is not None and cache is not None and key in cache:
                return cache[key]
            return self._remember_db(db, db.properties)
        return {'uuid': getattr(db, 'uuid', None), 'name': getattr(db, 'name', None),
                'exclude_from_chat': getattr(db, 'exclude_from_chat', None)}

    def assert_db_visible(self, db: Database | None, *, props=None) -> None:
        if is_missing(db):
            raise ToolDomainError('not_found', 'Database is unavailable')
        if self.privacy_mode == 'enforced_dt4':
            try:
                if props is None:
                    try:
                        props = self.database_properties(db) if _is_live_db(db) else {}
                    except ValueError:
                        props = {}  # DT/adapter without database pALL support
                excluded = props['exclude_from_chat'] if 'exclude_from_chat' in props else db.exclude_from_chat
                if excluded is False:
                    return
            except (AppleEventError, UnsupportedFeatureError, AttributeError) as exc:
                if self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                    raise
            raise ToolDomainError('privacy_excluded', 'Database is unavailable or excluded')

    def _is_db_ancestors_clean(self, db: Any, *, _checked: dict[int, bool] | None = None) -> tuple[bool, int | None]:
        if not _is_live_db(db):
            return False, None
        db_id = _spec_id(db)
        if _checked is not None and db_id is not None and db_id in _checked:
            return _checked[db_id], db_id
        cache = _db_cache.get()
        cache_key = (db._bridge, 'ancestors_clean', db_id) if db_id is not None else None
        if cache is not None and cache_key is not None and cache_key in cache:
            clean = cache[cache_key]
            if _checked is not None:
                _checked[db_id] = clean
            return clean, db_id
        if self.privacy_mode != 'enforced_dt4':
            if _checked is not None and db_id is not None:
                _checked[db_id] = True
            return True, db_id
        try:
            self.assert_db_visible(db)
            parents, tags = db.parents.whose(Record.exclude_from_chat != False), db.tag_groups.whose(Record.exclude_from_chat != False)
            counts = _read_jobs(db._bridge, [('core', 'cnte', col._selection, {}) for col in (parents, tags)])
            clean = all(_checked_reply(count) == 0 for count in counts)
        except (AppleEventError, UnsupportedFeatureError, AttributeError, ToolDomainError) as exc:
            if self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                raise
            clean = False
        if _checked is not None and db_id is not None:
            _checked[db_id] = clean
        if cache is not None and cache_key is not None:
            cache[cache_key] = clean
        return clean, db_id

    def _assert_visible_live(self, rec: Record, *, _props: dict[str, Any] | None = None,
                             _clean_dbs: dict[int, bool] | None = None) -> dict[str, Any]:
        props = _props if _props is not None else rec.properties
        if props.get('exclude_from_chat') is not False:
            raise ToolDomainError('privacy_excluded', _HIDDEN)
        rec_uuid = props.get('uuid')
        if not isinstance(rec_uuid, str) or not rec_uuid:
            raise ToolDomainError('privacy_excluded', _HIDDEN)
        db = props['database'] if 'database' in props else rec.database
        if is_missing(db):
            raise ToolDomainError('privacy_excluded', _HIDDEN)
        db_id = _spec_id(db)
        replicants = props.get('number_of_replicants')
        if type(replicants) is int and replicants == 0 and db_id is not None:
            clean, _ = self._is_db_ancestors_clean(db, _checked=_clean_dbs)
            if clean:
                return props
        self.assert_db_visible(db)
        db_uuid = None if db_id is not None else db.uuid
        if db_id is None and (not isinstance(db_uuid, str) or not db_uuid):
            raise ToolDomainError('privacy_excluded', _HIDDEN)
        seen: set[str] = {rec_uuid}
        pending = list(rec.parents)
        while pending:
            check_cancelled()
            node = pending.pop()
            node_props = node.properties
            node_uuid = node_props.get('uuid')
            if not isinstance(node_uuid, str) or not node_uuid:
                raise ToolDomainError('privacy_excluded', _HIDDEN)
            if node_uuid in seen:
                continue
            seen.add(node_uuid)
            if node_props.get('exclude_from_chat') is not False:
                raise ToolDomainError('privacy_excluded', _HIDDEN)
            node_db = node_props['database'] if 'database' in node_props else node.database
            node_db_id = _spec_id(node_db)
            if db_id is not None and node_db_id is not None:
                if node_db_id != db_id:
                    raise ToolDomainError('privacy_excluded', _HIDDEN)
            else:
                if db_uuid is None:
                    db_uuid = db.uuid
                if node_db.uuid != db_uuid:
                    raise ToolDomainError('privacy_excluded', _HIDDEN)
            pending.extend(node.parents)
        return props

    def assert_visible(self, rec: Record) -> None:
        if is_missing(rec):
            raise ToolDomainError('not_found', _HIDDEN)
        if self.privacy_mode != 'enforced_dt4':
            return
        try:
            if _is_live_record(rec):
                self._assert_visible_live(rec)
                return
            db = rec.database
            self.assert_db_visible(db)
            db_uuid = db.uuid
            if not isinstance(db_uuid, str) or not db_uuid:
                raise ToolDomainError('privacy_excluded', _HIDDEN)
            for node in self._ancestors(rec):
                if node.exclude_from_chat is not False or (node is not rec and node.database.uuid != db_uuid):
                    raise ToolDomainError('privacy_excluded', _HIDDEN)
        except (AppleEventError, UnsupportedFeatureError, AttributeError) as exc:
            if self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                raise
            raise ToolDomainError('privacy_excluded', _HIDDEN) from exc

    @staticmethod
    def _ancestors(rec: Record):
        # Parents include each replicated placement (not just location_group).
        seen: set[str] = set()
        pending = [rec]
        while pending:
            check_cancelled()
            node = pending.pop()
            uuid = node.uuid
            if not isinstance(uuid, str) or not uuid:
                raise ToolDomainError('privacy_excluded', _HIDDEN)
            if uuid not in seen:
                seen.add(uuid)
                yield node
                pending.extend(node.parents)

    def require_dt4(self, feature: str) -> None:
        if self.app.terminology.name == 'dt3':
            raise ToolDomainError('unsupported_dt3', f'{feature} requires DEVONthink 4')

    def resolve_optional_database(self, selector: str | None) -> Database | None:
        return self.resolve_database(selector) if selector is not None else None

    def resolve_database(self, selector: str | None = None, *, fresh: bool = False) -> Database:
        arrays = self.app.databases
        if _is_live_array(arrays):
            cache = _db_cache.get()
            key = (arrays._bridge, 'selector', selector)
            if not fresh and cache is not None and key in cache:
                return cache[key]
            if selector is None:
                db = self.app.current_database
                self.assert_db_visible(db)
            else:
                by_uuid = _uuid_key(selector) is not None
                field = Database.uuid if by_uuid else Database.name
                rows = self._collection_rows(arrays.whose(field == selector), None)
                exact = [p for p in rows or () if (p['uuid'].casefold() == selector.casefold()
                                                   if by_uuid else p.get('name') == selector)]
                if len(exact) == 1:
                    db = arrays.by_id(exact[0]['id'])
                    self._remember_db(db, exact[0])
                    self.assert_db_visible(db, props=exact[0])
                elif exact:
                    raise ToolDomainError('not_found', 'Database is unavailable')
                else:
                    # Pin IDs first if the application cannot project this predicate.
                    # Separate ID, UUID and name columns can disagree as databases open/close.
                    entries = self.list_database_properties()
                    matches = [(d, p) for d, p in entries if str(p.get('uuid', '')).casefold() == selector.casefold()]
                    if not matches:
                        matches = [(d, p) for d, p in entries if p.get('name') == selector]
                    if len(matches) != 1:
                        raise ToolDomainError('not_found', 'Database is unavailable')
                    db, props = matches[0]
                    self.assert_db_visible(db, props=props)
            if cache is not None:
                cache[key] = db
            return db
        if selector is None:
            db = self.app.current_database
        else:
            dbs = list(arrays)
            db = next((db for db in dbs if db.uuid.casefold() == selector.casefold()), None)
            if db is None:
                matches = [db for db in dbs if db.name == selector]
                db = matches[0] if len(matches) == 1 else None
        self.assert_db_visible(db)
        return db

    def list_database_properties(self):
        array = self.app.databases
        if not _is_live_array(array):
            return [(db, None) for db in array]
        databases = [array.by_id(id_) for id_ in array['id'] if type(id_) is int]
        results = _get_jobs(array._bridge, [prop_spec('pALL', db._spec) for db in databases])
        rows = []
        for db, raw in zip(databases, results):
            if isinstance(raw, AppleEventError) and self.map_exception(raw).code == 'not_found':
                continue
            props = db._decode_properties(raw=_checked_reply(raw)) if raw is not None else {}
            rows.append((db, self._remember_db(db, props)))
        return rows

    def assert_all_open_databases_visible(self) -> list[Database]:
        dbs = []
        for db, props in self.list_database_properties():
            self.assert_db_visible(db, props=props)
            dbs.append(db)
        return dbs

    @staticmethod
    def _database_record_collections(db):
        for name in ('contents', 'parents', 'tag_groups', 'smart_groups'):
            yield getattr(db, name)

    def _db_has_excluded_content(self, db: Database) -> bool:
        cols = list(self._database_record_collections(db))
        if _is_live_db(db):
            counts = _read_jobs(db._bridge, [('core', 'cnte', col.whose(Record.exclude_from_chat != False)._selection, {})
                                             for col in cols])
            return any(_checked_reply(count) != 0 for count in counts)
        excluded = Record.exclude_from_chat == True
        return any(col.whose(excluded)['uuid'] for col in cols)

    def assert_export_scope(self, db, root, *, entire_database=False):
        if self.app.terminology.name == 'dt3':
            return
        # Native export and compression write an unfiltered copy to disk.
        ctx = replace(self, include_excluded=False) if self.include_excluded else self
        if _is_live_db(db):
            ctx.assert_db_visible(db)
            if entire_database:
                if ctx._db_has_excluded_content(db):
                    raise ToolDomainError('privacy_excluded', _HIDDEN)
                db_id = _spec_id(db)
                clean_dbs = {db_id: True} if db_id is not None else {}
                if _is_live_record(root):
                    props = ctx._assert_visible_live(root, _clean_dbs=clean_dbs)
                    root_db = props['database'] if 'database' in props else root.database
                    if db_id is not None and _spec_id(root_db) != db_id:
                        raise ToolDomainError('not_found', _HIDDEN)
                else:
                    ctx.assert_visible(root)
                rep_uuids = []
                for col in self._database_record_collections(db):
                    check_cancelled()
                    rep_uuids.extend(col.whose(Record.number_of_replicants != 0)['uuid'])
                if rep_uuids:
                    _, failures = ctx._resolve_records_with_props(list(dict.fromkeys(rep_uuids)), db=db,
                                                                  _raw_props=ctx._auth_props())
                    if failures:
                        raise ToolDomainError(failures[0].code, failures[0].message)
                return
            clean_dbs: dict[int, bool] = {}
            rec, props = ctx._resolve_record_impl(root.uuid, db=db, _clean_dbs=clean_dbs)
            seen = {rec.uuid if props is None else props['uuid']}
            queue = list(rec.children['uuid']) if is_group_capable(rec, _props=props) else []
            while queue:
                batch = [u for u in dict.fromkeys(queue) if u not in seen]
                queue = []
                if not batch:
                    break
                seen.update(batch)
                pairs, failures = ctx._resolve_records_with_props(batch, db=db, _raw_props=ctx._auth_props())
                if failures:
                    raise ToolDomainError(failures[0].code, failures[0].message)
                for child, child_props in pairs:
                    if is_group_capable(child, _props=child_props):
                        check_cancelled()
                        queue.extend(child.children['uuid'])
            return

        def record_ids(records):
            return records['uuid'] if isinstance(records, ElementArray) else (rec.uuid for rec in records)

        pending = [root.uuid]
        if entire_database:
            for collection in self._database_record_collections(db):
                check_cancelled()
                pending.extend(collection['uuid'])
        seen = set()
        while pending:
            check_cancelled()
            uuid = pending.pop()
            if uuid in seen:
                continue
            seen.add(uuid)
            rec = ctx.resolve_record(uuid, db=db)
            if not entire_database:
                pending.extend(record_ids(rec.children))

    def databases_with_excluded_content(self) -> list[Database]:
        if self.privacy_mode != 'enforced_dt4':
            return []
        dirty = []
        for db, props in self.list_database_properties():
            check_cancelled()
            try:
                self.assert_db_visible(db, props=props)
            except ToolDomainError as exc:
                if exc.code in {'not_found', 'privacy_excluded'}:
                    dirty.append(db)
                    continue
                raise
            try:
                has_excluded = self._db_has_excluded_content(db)
            except (AppleEventError, UnsupportedFeatureError, AttributeError) as exc:
                if self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                    raise
                has_excluded = True
            if has_excluded:
                dirty.append(db)
        return dirty

    def check_url_visibility(self, url, *, _dbs: Sequence[Database] | None = None):
        if url.lstrip().lower().startswith(ITEM_SCHEME):
            try:
                uuid = unquote(urlsplit(url).netloc)
            except ValueError:
                uuid = ''
            if not uuid:
                raise ToolDomainError('not_found', _HIDDEN)
            self.resolve_record(uuid)
        elif self.privacy_mode == 'enforced_dt4':
            # The same URL may belong to an excluded record in another database.
            for db in (self.app.databases if _dbs is None else _dbs):
                check_cancelled()
                matches = self.app.lookup_url(url, in_=db) or []
                if len(self.filter_visible_records(matches, fresh=True)) != len(matches):
                    raise ToolDomainError('privacy_excluded', _HIDDEN)

    def assert_no_excluded_content_in_open_databases(self) -> None:
        if self.privacy_mode != 'enforced_dt4':
            return
        for db in self.assert_all_open_databases_visible():
            check_cancelled()
            if self._db_has_excluded_content(db):
                props = self.database_properties(db)
                db_name, db_uuid = props.get('name'), props.get('uuid')
                label = db_name or db_uuid
                msg = (f'Open database {label!r} contains excluded records or groups; '
                       'operation requires all open databases to contain no excluded records or groups'
                       if label else
                       'Operation requires all open databases to contain no excluded records or groups')
                details = {k: v for k, v in (('database_uuid', db_uuid), ('database_name', db_name)) if v}
                raise ToolDomainError('privacy_excluded', msg, details=details or None)

    def _resolve_record_impl(self, uuid: str, *, db: Database | None = None,
                             _clean_dbs: dict[int, bool] | None = None) -> tuple[Record, dict[str, Any] | None]:
        db_id = _spec_id(db) if db is not None else None
        if db is not None and not (_clean_dbs is not None and db_id is not None and _clean_dbs.get(db_id) is True):
            self.assert_db_visible(db)
        try:
            rec = self.app.get_record_with_uuid(uuid, in_=db)
            return self._verify_record_lookup(rec, uuid, db, _clean_dbs)
        except AppleEventError as exc:
            raise self.map_exception(exc) from exc

    def _verify_record_lookup(self, rec, uuid, db, clean_dbs=None):
        if _is_live_record(rec):
            return self._authorize_row(rec, rec.properties, clean_dbs, uuid=uuid, db=db)
        actual = getattr(rec, 'uuid', None)
        if not isinstance(actual, str) or actual.casefold() != uuid.casefold():
            raise ToolDomainError('not_found', _HIDDEN)
        self.assert_visible(rec)
        if db is not None and rec.database.uuid != db.uuid:
            raise ToolDomainError('not_found', _HIDDEN)
        return rec, None

    def _verify_pinned_record(self, rec, uuid, db=None):
        # A read may find a stale specifier after a move. Refresh the identity before any write.
        try:
            return self._verify_record_lookup(rec, uuid, db)
        except (AppleEventObjectNotFoundError, ToolDomainError) as exc:
            if not _is_live_record(rec) or self.map_exception(exc).code != 'not_found':
                raise
        return self._resolve_record_impl(uuid, db=db)

    def resolve_record(self, uuid: str, *, db: Database | None = None,
                       _clean_dbs: dict[int, bool] | None = None) -> Record:
        rec, _ = self._resolve_record_impl(uuid, db=db, _clean_dbs=_clean_dbs)
        return rec

    def _auth_props(self) -> tuple[str, ...]:
        base = ('id', 'uuid', 'database', 'record_type', 'tag_type', 'number_of_replicants')
        return base if self.app.terminology.name == 'dt3' else (*base, 'exclude_from_chat')

    def _props_for_fields(self, fields: Sequence[str] | None) -> tuple[str, ...] | None:
        if fields is None:
            return None
        keys = _resolve_record_fields([f for f in fields if f in RECORD_PROPERTIES or f in RECORD_ALIASES])
        return tuple(dict.fromkeys((*self._auth_props(), *(RECORD_PROPERTIES[k] for k in keys))))

    def _pall_rows(self, records, *, fields: Sequence[str] | None = None):
        rows = {}
        by_bridge_and_class = {}
        for rec in records:
            if _is_live_record(rec) and rec not in rows:
                jobs = by_bridge_and_class.setdefault((rec._bridge, type(rec)), {})
                if rec not in jobs:
                    jobs[rec] = prop_spec('pALL', rec._spec)
        for (bridge, cls), jobs in by_bridge_and_class.items():
            sample = next(iter(jobs))
            selected = None if fields is None else [f for f in fields if f in cls._properties]
            plan = sample._property_projections(selected)
            reco_keys = None if selected is None else frozenset(c for _, c in plan.values())
            for rec, raw in zip(jobs, _get_jobs(bridge, list(jobs.values()), reco_keys=reco_keys)):
                try:
                    rows[rec] = rec._decode_property_record(plan, _checked_reply(raw), bridge=bridge) if raw is not None else {}
                except Exception as exc:
                    rows[rec] = exc
        return rows

    def _authorize_row(self, rec, props, clean_dbs, *, uuid=None, db=None):
        if isinstance(props, Exception):
            raise props
        actual = props.get('uuid')
        if not isinstance(actual, str) or not actual or (uuid is not None and actual.casefold() != uuid.casefold()):
            raise ToolDomainError('not_found', _HIDDEN)
        if self.privacy_mode == 'enforced_dt4':
            try:
                self._assert_visible_live(rec, _props=props, _clean_dbs=clean_dbs)
            except (AppleEventError, UnsupportedFeatureError, AttributeError) as exc:
                if self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                    raise
                raise ToolDomainError('privacy_excluded', _HIDDEN) from exc
        if db is not None:
            actual_db = props['database'] if 'database' in props else rec.database
            actual_id, expected_id = _spec_id(actual_db), _spec_id(db)
            if (actual_id != expected_id if actual_id is not None and expected_id is not None
                    else actual_db.uuid != db.uuid):
                raise ToolDomainError('not_found', _HIDDEN)
        return rec, props

    def _lookup_uuid_records(self, uuids, db):
        bridge = self.app._bridge
        info = self.app.terminology.commands['getRecordWithUUIDCmd']
        params = ({next(v['AppleEventCode'] for k, v in info['Arguments'].items() if snake(k) == 'in'): db}
                  if db is not None else {})
        return _read_jobs(bridge, [(info['AppleEventClassCode'], info['AppleEventCode'], uuid, params)
                                   for uuid in uuids])

    def _collection_rows(self, collection, fields):
        """One properties event per selection. Separate whose columns can silently change membership."""
        check_cancelled()
        try:
            selected = None if fields is None else [f for f in fields if f in collection._item_cls._properties]
            rows = collection._property_rows(selected, check=check_cancelled)
            for props in rows:
                uid = props.get('uuid')
                if not isinstance(uid, str) or not uid or type(props.get('id')) is not int:
                    return None
            return rows
        except AppleEventError as exc:
            if self.map_exception(exc).code in {'permission_denied', 'timeout'}:
                raise
        except (UnsupportedFeatureError, ValueError, TypeError):
            pass
        return None

    def _lookup_uuid_rows(self, uuids, db, *, fields: Sequence[str] | None = None):
        # Only an explicit scope permits a database-local query. Match by UUID,
        # never by order, and leave groups, misses and ambiguous hits to cd86.
        rows = {}
        if len(uuids) >= 4 and _is_live_db(db) and _spec_id(db) is not None and fields is not None:
            requested = tuple(dict.fromkeys((*self._auth_props(), *fields)))
            for start in range(0, len(uuids), _MATCH_CHUNK):
                chunk = uuids[start:start + _MATCH_CHUNK]
                found = self._collection_rows(match_records(db.contents, 'uuid', chunk), requested)
                if found is None:
                    break
                by_key = {}
                for props in found:
                    key = props['uuid'].casefold()
                    by_key[key] = None if key in by_key else props
                for uid in chunk:
                    props = by_key.get(uid.casefold())
                    if (props is not None and props.get('record_type') not in {'group', 'smart group'}
                            and _spec_id(props.get('database')) == _spec_id(db)):
                        rows[uid] = (db.contents.by_id(props['id']), props)
        missing = [uid for uid in uuids if uid not in rows]
        if missing:
            records = self._lookup_uuid_records(missing, db)
            props = self._pall_rows(records, fields=fields)
            rows.update((uid, (rec, props.get(rec) if _is_live_record(rec) else None))
                        for uid, rec in zip(missing, records))
        return rows

    def _resolve_records_with_props(self, uuids: Sequence[str], *, db: Database | None = None,
                                    halt_on_timeout: bool = True,
                                    _raw_props: Sequence[str] | None = None,
                                    ) -> tuple[list[tuple[Record, dict[str, Any] | None]], list[ItemFailure]]:
        resolved, failures = [], []
        clean_dbs: dict[int, bool] = {}
        if db is not None and _is_live_db(db):
            self.assert_db_visible(db)
        rows = {}
        pending = list(dict.fromkeys(uuids)) if type(self.app) is DEVONthink else []
        fetched = 0
        for uuid in uuids:
            check_cancelled()
            if uuid not in rows and fetched < len(pending):
                batch = pending[fetched:fetched + aevent._QUEUE_LIMIT]
                fetched += len(batch)
                rows.update(self._lookup_uuid_rows(batch, db, fields=_raw_props))
            try:
                if uuid not in rows:
                    pair = self._resolve_record_impl(uuid, db=db, _clean_dbs=clean_dbs)
                else:
                    rec, props = rows[uuid]
                    if isinstance(rec, Exception):
                        raise rec
                    if not _is_live_record(rec):
                        raise ToolDomainError('not_found', _HIDDEN)
                    pair = self._authorize_row(rec, props, clean_dbs, uuid=uuid, db=db)
                resolved.append(pair)
            except Exception as exc:
                error = self.map_exception(exc)
                failures.append(ItemFailure(uuid, error.code, error.message))
                if halt_on_timeout and error.code == 'timeout':
                    break
        return resolved, failures

    def resolve_records(self, uuids: Sequence[str], *, db: Database | None = None) -> tuple[list[Record], list[ItemFailure]]:
        resolved, failures = self._resolve_records_with_props(uuids, db=db, _raw_props=self._auth_props())
        return [rec for rec, _ in resolved], failures

    def resolve_destination_group(self, uuid: str | None, *, db: Database | None = None,
                                  default_to_incoming: bool = False,
                                  _clean_dbs: dict[int, bool] | None = None) -> Record:
        if uuid is None and not default_to_incoming:
            raise ToolDomainError('invalid_target', 'A destination group is required')
        target_uuid = (uuid if uuid is not None else
                       (db if db is not None else self.app).incoming_group.uuid)
        rec, props = self._resolve_record_impl(target_uuid, db=db, _clean_dbs=_clean_dbs)
        self.assert_destination(rec, _props=props)
        return rec

    def assert_destination(self, rec: Record, *, _props: dict[str, Any] | None = None) -> None:
        db = (_props['database'] if (_props is not None and 'database' in _props) else rec.database)
        if not is_group_capable(rec, _props=_props) or self._in_trash(rec, db, _props=_props):
            raise ToolDomainError('invalid_target', 'Destination must be a group or tag outside Trash')

    def _in_trash(self, rec: Record, db: Database, *, _props: dict[str, Any] | None = None) -> bool:
        location = _props['location'] if (_props is not None and 'location' in _props) else rec.location
        if _under_trash(location):
            return True
        if (_props is not None and _is_live_record(rec)
                and type(_props.get('number_of_replicants')) is int
                and _props['number_of_replicants'] == 0
                and isinstance(_props.get('uuid'), str)):
            props = self.database_properties(db) if _is_live_db(db) and db._bridge.sender is None else {}
            trash = props.get('trash_group')
            rec_id = _spec_id(rec)
            if rec_id is not None and (trash_id := _spec_id(trash)) is not None:
                return rec_id == trash_id
            return _props['uuid'] == db.trash_group.uuid
        trash_uuid = db.trash_group.uuid
        return any(node.uuid == trash_uuid for node in self._ancestors(rec))

    def _iter_visible_uuids(self, uuids: Sequence[str], *, db=None,
                            wave_fields: Callable[[int], Sequence[str] | None] | None = None):
        step = aevent._QUEUE_LIMIT
        unique = list(dict.fromkeys(uuids))
        for start in range(0, len(unique), step):
            chunk = unique[start:start + step]
            raw_props = wave_fields(len(chunk)) if wave_fields is not None else None
            pairs, failures = self._resolve_records_with_props(chunk, db=db, _raw_props=raw_props)
            for failure in failures:
                if failure.code not in {'not_found', 'privacy_excluded'}:
                    raise ToolDomainError(failure.code, failure.message)
            yield from pairs

    def _iter_visible_records(self, records: Sequence[Record], *, fresh: bool = False,
                              wave_fields: Callable[[int], Sequence[str] | None] | None = None):
        # Positional specifiers must be pinned by UUID before authorizing them.
        if isinstance(records, ElementArray):
            yield from self._iter_visible_uuids(records['uuid'], wave_fields=wave_fields)
            return
        clean_dbs: dict[int, bool] = {}
        step = aevent._QUEUE_LIMIT
        items = [rec for rec in records if not is_missing(rec)]
        for start in range(0, len(items), step):
            wave = items[start:start + step]
            raw_props = wave_fields(len(wave)) if wave_fields is not None else None
            rows = self._pall_rows([rec for rec in wave if _is_live_record(rec)], fields=raw_props)
            for record in wave:
                check_cancelled()
                try:
                    if _is_live_record(record) and record in rows:
                        props = rows[record]
                        if _spec_id(record) is None and fresh:
                            if isinstance(props, Exception):
                                raise props
                            uid = props.get('uuid')
                            if not isinstance(uid, str) or not uid:
                                raise ToolDomainError('not_found', _HIDDEN)
                            rec, props = self._resolve_record_impl(uid, _clean_dbs=clean_dbs)
                        else:
                            rec, props = self._authorize_row(record, props, clean_dbs)
                    elif fresh:
                        rec, props = self._resolve_record_impl(record.uuid, _clean_dbs=clean_dbs)
                    else:
                        rec, props = record, None
                        self.assert_visible(rec)
                    yield rec, props
                except Exception as exc:
                    if self.map_exception(exc).code not in {'not_found', 'privacy_excluded'}:
                        raise

    def filter_visible_records_with_props(self, records: Sequence[Record], *, fresh: bool = False,
                                          fields: Sequence[str] | None = None,
                                          ) -> list[tuple[Record, dict[str, Any] | None]]:
        raw_props = self._props_for_fields(fields)
        return list(self._iter_visible_records(records, fresh=fresh, wave_fields=lambda _: raw_props))

    def filter_visible_records(self, records: Sequence[Record], *, fresh: bool = False) -> list[Record]:
        return [rec for rec, _ in self.filter_visible_records_with_props(records, fresh=fresh, fields=())]

    def _paginate_stream(self, make_stream, fields: Sequence[str], *, offset: int, limit: int):
        dto_props = self._props_for_fields(fields)
        auth_props = self._auth_props()
        visible, items = 0, []
        for rec, props in make_stream(lambda n: auth_props if (visible >= offset + limit or visible + n <= offset) else dto_props):
            check_cancelled()
            if offset <= visible < offset + limit:
                dto = self.serialize_record(rec, fields=fields, _verified=True, _props=props)
                items.append(dto)
            visible += 1
        return items, visible

    def paginate_records(self, records: Sequence[Record], fields: Sequence[str] = DEFAULT_RECORD_FIELDS, *,
                         offset: int = 0, limit: int = 100, fresh: bool = True,
                         sort: str | None = None) -> dict[str, Any]:
        if is_missing(records):
            return _page_result([], 0, offset, limit)
        if sort is None or sort == 'score':
            items, visible = self._paginate_stream(
                lambda wf: self._iter_visible_records(records, fresh=fresh, wave_fields=wf),
                fields, offset=offset, limit=limit)
            return _page_result(items, visible, offset, limit)
        sort_prop = RECORD_PROPERTIES[sort]
        field_props = tuple(dict.fromkeys(RECORD_PROPERTIES[k] for k in _resolve_record_fields(fields)))
        single_wave = not isinstance(records, ElementArray) and len(records) <= aevent._QUEUE_LIMIT
        scan_props = tuple(dict.fromkeys((*self._auth_props(), sort_prop, *(field_props if single_wave else ()))))
        present, missing = [], []
        for rec, props in self._iter_visible_records(records, fresh=fresh, wave_fields=lambda _: scan_props):
            check_cancelled()
            val = props[sort_prop] if (props is not None and sort_prop in props) else getattr(rec, sort_prop, None)
            if is_missing(val) or (sort == 'tags' and not val):
                missing.append((rec, props))
            else:
                present.append((val, rec, props))
        if sort in _DESC_SORTS:
            present.sort(key=lambda row: row[0].timestamp() if isinstance(row[0], datetime) else float(row[0]),
                         reverse=True)
        elif sort == 'tags':
            present.sort(key=lambda row: [str(t).casefold() for t in ([row[0]] if isinstance(row[0], str) else row[0])])
        else:
            present.sort(key=lambda row: str(row[0]).casefold())
        ordered = [(rec, props) for _, rec, props in present] + missing
        page_pairs = ordered[offset:offset + limit]
        need_pall = [
            rec for rec, props in page_pairs
            if _is_live_record(rec) and (
                props is None or any(
                    p not in props for p in field_props
                    if p in type(rec)._properties and type(rec)._properties[p] not in models._PALL_OMITTED_CODES
                )
            )
        ]
        extra = self._pall_rows(need_pall, fields=field_props) if need_pall else {}
        items = []
        for rec, props in page_pairs:
            if _is_live_record(rec) and rec in extra:
                row_extra = extra[rec]
                if isinstance(row_extra, Exception):
                    if self.map_exception(row_extra).code in {'timeout', 'permission_denied'}:
                        raise row_extra
                else:
                    props = {**(props or {}), **row_extra}
            items.append(self.serialize_record(rec, fields=fields, _verified=True, _props=props))
        return _page_result(items, len(ordered), offset, limit)

    def _build_record_dto(self, keys: Sequence[str], raw: dict[str, Any]) -> dict[str, Any]:
        dto = {}
        for key in keys:
            value = raw[RECORD_PROPERTIES[key]]
            if key == 'item_link':
                value = item_link(value)
            elif key == 'database_uuid':
                value = None if is_missing(value) else value.uuid
            elif key == 'tags' and isinstance(value, str):
                value = [value] if value else []
            dto[key] = self.normalize_json_value(value)
        return dto

    def serialize_record(self, rec: Record, *, fields: Sequence[str] = DEFAULT_RECORD_FIELDS,
                         _verified: bool = False, _props: dict[str, Any] | None = None
                         ) -> dict[str, Any]:
        if not _verified:
            self.assert_visible(rec)
        keys = _resolve_record_fields(fields)
        unique_props = list(dict.fromkeys(RECORD_PROPERTIES[key] for key in keys))
        if _props is None and _is_live_record(rec) and len(unique_props) > 1:
            try:
                raw = rec.get_properties(unique_props)
            except AppleEventError as exc:
                if self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                    raise
            else:
                return self._build_record_dto(keys, raw)

        raw = {}
        props = _props if _props is not None else {}
        for prop in unique_props:
            try:
                raw[prop] = props[prop] if prop in props else getattr(rec, prop)
            except AppleEventError as exc:
                if prop == 'uuid' or self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                    raise
                raw[prop] = None
        return self._build_record_dto(keys, raw)

    def serialize_post_mutation_record(self, uuid: str, *, fields: Sequence[str] = DEFAULT_RECORD_FIELDS,
                                       disclose_input_uuid: bool = True,
                                       _clean_dbs: dict[int, bool] | None = None) -> RecordView:
        try:
            rec, props = self._resolve_record_impl(uuid, _clean_dbs=_clean_dbs)
            dto = self.serialize_record(rec, fields=fields, _verified=True, _props=props)
        except Exception as exc:
            # Never echo a newly created UUID, even when verification itself fails.
            error = self.map_exception(exc)
            if disclose_input_uuid and error.code not in {'not_found', 'privacy_excluded'}:
                if error is exc:
                    raise
                raise error from exc
            return RecordView()
        return RecordView(dto)

    def post_mutation_views(self, entries, *, fields=DEFAULT_RECORD_FIELDS, preserve_clean_cache: bool = False,
                            _clean_dbs: dict[int, bool] | None = None):
        """Refresh pinned results together. Re-resolve UUIDs whose stable specifier moved."""
        entries = list(entries)
        if not preserve_clean_cache:
            self.invalidate_visibility()
        summary_props = self._props_for_fields(fields)
        rows = self._pall_rows((rec for _, rec, _ in entries if _is_live_record(rec) and _spec_id(rec) is not None),
                               fields=summary_props)
        missing = [uuid for uuid, rec, _ in entries if uuid is not None and _is_live_record(rec)
                   and (isinstance(rows.get(rec), AppleEventError) and self.map_exception(rows[rec]).code == 'not_found'
                        or isinstance(rows.get(rec), dict) and str(rows[rec].get('uuid', '')).casefold() != uuid.casefold())]
        moved = (self._lookup_uuid_rows(list(dict.fromkeys(missing)), None, fields=summary_props)
                 if missing else {})
        clean_dbs = dict(_clean_dbs) if (preserve_clean_cache and _clean_dbs is not None) else {}
        views = []
        for uuid, rec, disclose in entries:
            check_cancelled()
            if uuid in moved:
                rec, props = moved[uuid]
            else:
                props = rows.get(rec) if _is_live_record(rec) else None
            if props is not None or uuid in moved:
                try:
                    if isinstance(rec, Exception):
                        raise rec
                    if not _is_live_record(rec):
                        raise ToolDomainError('not_found', _HIDDEN)
                    self._authorize_row(rec, props, clean_dbs, uuid=uuid)
                    dto = self.serialize_record(rec, fields=fields, _verified=True, _props=props)
                    views.append(RecordView(dto))
                except Exception as exc:
                    error = self.map_exception(exc)
                    if disclose and error.code not in {'not_found', 'privacy_excluded'}:
                        raise error from exc
                    views.append(RecordView())
                continue
            if uuid is None:
                try:
                    uuid = rec.uuid
                except Exception:
                    views.append(RecordView())
                    continue
            views.append(self.serialize_post_mutation_record(uuid, fields=fields, disclose_input_uuid=disclose,
                                                              _clean_dbs=clean_dbs))
        return views

    def _project_uuids(self, uuids: Sequence[str], fields: Sequence[str], *,
                       offset: int, limit: int, db=None) -> dict[str, Any]:
        items, visible = self._paginate_stream(
            lambda wf: self._iter_visible_uuids(uuids, db=db, wave_fields=wf),
            fields, offset=offset, limit=limit)
        return _page_result(items, visible, offset, limit)

    def project_collection(self, collection: ElementArray[Record], fields: Sequence[str], *,
                           offset: int = 0, limit: int = 100,
                           verified_parent: Record | None = None,
                           verified_db: Database | None = None,
                           _clean_dbs: dict[int, bool] | None = None,
                           _raw_out: dict[str, tuple[Any, Any]] | None = None) -> dict[str, Any]:
        db = verified_db if verified_db is not None else (
            verified_parent.database if verified_parent is not None else None)
        if not _is_live_array(collection) or not _is_live_db(db):
            return self._project_uuids(collection['uuid'], fields, offset=offset, limit=limit)

        clean = {} if _clean_dbs is None else _clean_dbs
        keys = self._props_for_fields(fields)
        page = collection
        total = None
        if not collection._filtered:
            try:
                count = len(collection)
                if count > 0 and (offset or count > limit) and self._is_db_ancestors_clean(db, _checked=clean)[0]:
                    if self.privacy_mode != 'enforced_dt4' or (
                            not len(collection.whose(Record.exclude_from_chat != False))
                            and not len(collection.whose(Record.number_of_replicants != 0))):
                        if offset >= count:
                            return _page_result([], count, offset, limit)
                        total = count
                        stop = min(offset + limit, count)
                        spec = (collection[offset]._spec if stop == offset + 1 else
                                range_spec(collection._want, offset + 1, stop, collection._item_container))
                        page = ElementArray(collection._bridge, collection._container, collection._want,
                                            collection._item_cls, spec)
            except AppleEventError as exc:
                if self.map_exception(exc).code in {'permission_denied', 'timeout'}:
                    raise
                total = None
        rows = self._collection_rows(page, keys)
        if rows is None:
            # Older versions may not support properties on a collection.
            # Pin one UUID vector and resolve against it, never zip live columns.
            return self._project_uuids(collection['uuid'], fields, offset=offset, limit=limit, db=db)

        items, seen = [], set()
        visible = 0
        for props in rows:
            check_cancelled()
            uid = props['uuid']
            if uid in seen:
                continue
            seen.add(uid)
            props.setdefault('database', db)
            rec = record_container(db, props).by_id(props['id'])
            try:
                self._authorize_row(rec, props, clean, db=db)
                if total is not None or offset <= visible < offset + limit:
                    dto = self.serialize_record(rec, fields=fields, _verified=True, _props=props)
                    items.append(dto)
                    if _raw_out is not None:
                        _raw_out[uid] = (props['id'], props.get('tag_type'))
                visible += 1
            except Exception as exc:
                if self.map_exception(exc).code not in {'not_found', 'privacy_excluded'}:
                    raise
        if total is not None and visible != min(limit, total - offset):
            return self._project_uuids(collection['uuid'], fields, offset=offset, limit=limit, db=db)
        return _page_result(items, visible if total is None else total, offset, limit)

    def _has_potential_write_rules(self) -> bool:
        try:
            bridge = getattr(self.app, '_bridge', None)
            if not isinstance(bridge, AEBridge) or bridge.sender is not None:
                return True  # No verified connection between a custom sender and local configuration.
            for rule in self.app._smart_rules_for_preflight():
                mask = rule['trigger_mask']
                if rule['decode_status'] != 'ok' or type(mask) is not int or mask & ~_NON_WRITE_TRIGGERS:
                    return True
            return False
        except Exception:
            return True  # Missing or unreliable configuration must not suppress automation.

    # Finish hooks for committed writes, not the rest of the batch or its response.
    @uncancelled_scope()
    def dispatch_after_write(self, targets: Sequence[tuple[str, Sequence[str]]], *, live=None,
                             previous_tags=None) -> AutomationOutcome:
        if not self.auto_smart_rules:
            return AutomationOutcome('disabled', 'disabled', 0)
        if not targets or not self._has_potential_write_rules():
            return AutomationOutcome('auto', 'not_applicable', 0)
        attempts = over_cap = 0
        seen, skipped, errors = set(), {}, []
        status = 'not_applicable'
        self.invalidate_visibility()
        for uuid, events in targets:
            for event in events:
                try:
                    if self.app.terminology.name == 'dt3':
                        normalized = ''.join(c for c in event.lower() if c.isalnum())
                        code = _DT4_EVENTS.get(normalized, normalized)
                        if code in _DT4_EVENTS.values():
                            skipped[code] = None
                            continue
                    trigger = self.app.terminology.resolve_enum('RuleEvent', event)
                    key = (uuid.casefold(), trigger.code)
                    if key in seen:
                        continue
                    seen.add(key)
                    if attempts == MAX_AUTO_RULE_DISPATCHES:
                        over_cap += 1
                        continue
                    rec = live.get(uuid) if live else None
                    if rec is None:
                        rec, props = self._resolve_record_impl(uuid)
                    else:
                        rec, props = self._verify_pinned_record(rec, uuid)
                    if previous_tags is not None:
                        # Native add/remove reports only whether *any* target changed.
                        # Compare actual tags, not names guessed from an alias or case variant.
                        current = props['tags'] if props and 'tags' in props else rec.tags
                        if current == previous_tags[uuid]:
                            continue
                    attempts += 1
                    # False on an after-write event can mean there was no matching rule.
                    try:
                        self.app.dispatch_rule_event(rec, trigger)
                    finally:
                        # Even an unsuccessful rule can change another target's ancestry.
                        self.invalidate_visibility()
                except Exception as exc:
                    error = self.map_exception(exc)
                    if error.code in {'not_found', 'privacy_excluded'}:
                        continue
                    errors.append(error.to_dict())
                    if error.code == 'timeout':
                        return AutomationOutcome('auto', 'timed_out_unknown', attempts, tuple(skipped),
                                                 over_cap, tuple(errors))
        if over_cap:
            status = 'capped'
        elif errors:
            status = 'partial_error'
        elif attempts:
            status = 'submitted_or_no_match'
        return AutomationOutcome('auto', status, attempts, tuple(skipped), over_cap, tuple(errors))

    def _assert_replicants_visible(self, rec: Record, db: Database, *, _props: dict[str, Any] | None = None) -> None:
        count = (_props['number_of_replicants']
                 if (_props is not None and 'number_of_replicants' in _props) else rec.number_of_replicants)
        if type(count) is not int or count < 0:
            raise ToolDomainError('invalid_target', 'Cannot verify replicated placements')
        if count:
            parents = list(rec.parents)
            if len({p.uuid for p in parents}) <= count:
                raise ToolDomainError('invalid_target', 'Cannot verify every replicated placement')
            db_uuid = self.database_properties(db)['uuid'] if (_is_live_db(db) and db._bridge.sender is None) else db.uuid
            for node in self._ancestors(rec):
                if node.database.uuid != db_uuid:
                    raise ToolDomainError('invalid_target', 'A replicated placement is outside the authorized database')
            self.assert_visible(rec)

    def _trash_resolved(self, uuid: str, rec: Record, props: dict[str, Any] | None, *,
                        _verified_trash: dict[Any, Record] | None = None,
                        _clean_dbs: dict[int, bool] | None = None) -> TrashOutcome:
        db = props['database'] if (props is not None and 'database' in props) else rec.database
        live_db = _is_live_db(db) and db._bridge.sender is None
        db_props = self.database_properties(db) if live_db else None
        db_uuid = db_props['uuid'] if (db_props and 'uuid' in db_props) else db.uuid
        automation = self.dispatch_after_write([])
        if self._in_trash(rec, db, _props=props):
            return TrashOutcome(uuid, 'already_in_trash', automation)
        self._assert_replicants_visible(rec, db, _props=props)
        if self.auto_smart_rules and self.app.terminology.name != 'dt3' and self._has_potential_write_rules():
            try:
                check_cancelled()
                if self.app.dispatch_rule_event(rec, 'trashing event') is not True:
                    raise ToolDomainError('apple_event_error', 'Trashing event was not accepted')
            except Exception as exc:
                error = self.map_exception(exc).to_dict()
                status = 'timed_out_unknown' if error['code'] == 'timeout' else 'partial_error'
                return TrashOutcome(uuid, 'aborted_before_trash', AutomationOutcome('auto', status, 1,
                                                                                     errors=(error,)), error)
            if _verified_trash is not None:
                _verified_trash.clear()
            if _clean_dbs is not None:
                _clean_dbs.clear()
            self.invalidate_visibility()
            automation = AutomationOutcome('auto', 'submitted_or_no_match', 1)
            try:
                rec, props = self._resolve_record_impl(uuid)
                db = props['database'] if (props is not None and 'database' in props) else rec.database
                live_db = _is_live_db(db) and db._bridge.sender is None
                db_props = self.database_properties(db) if live_db else None
                cur_db_uuid = db_props['uuid'] if (db_props and 'uuid' in db_props) else db.uuid
                if cur_db_uuid != db_uuid or self._in_trash(rec, db, _props=props):
                    return TrashOutcome(uuid, 'handled_or_moved_by_rule', automation)
                self._assert_replicants_visible(rec, db, _props=props)
            except Exception as exc:
                error = self.map_exception(exc)
                if error.code in {'not_found', 'privacy_excluded'}:
                    return TrashOutcome(uuid, 'handled_or_moved_by_rule', automation)
                return TrashOutcome(uuid, 'aborted_before_trash', automation, error.to_dict())
        try:
            db_key = _spec_id(db) if live_db else db_uuid
            if _verified_trash is not None and db_key is not None and db_key in _verified_trash:
                destination = _verified_trash[db_key]
            else:
                destination = (db_props.get('trash_group') if db_props else None) or db.trash_group
                if _is_live_record(destination):
                    self._assert_visible_live(destination, _clean_dbs=_clean_dbs)
                else:
                    self.assert_visible(destination)
                if _verified_trash is not None and db_key is not None:
                    _verified_trash[db_key] = destination
            check_cancelled()
        except Exception as exc:
            return TrashOutcome(uuid, 'aborted_before_trash', automation, self.map_exception(exc).to_dict())
        moved = self.app.move(record=rec, to=destination)
        if is_missing(moved):
            raise ToolDomainError('upstream_defect', 'Could not verify that the record moved to Trash')
        if _is_live_record(moved) and live_db:
            verify_fields = ('uuid', 'database', 'location', 'number_of_replicants')
            try:
                fresh_props = moved.get_properties(verify_fields)
                fresh = moved
            except AppleEventError as exc:
                if self.map_exception(exc).code in {'timeout', 'permission_denied'}:
                    raise
                fresh = self.app.get_record_with_uuid(uuid, in_=db)
                if fresh is None:
                    raise ToolDomainError('upstream_defect', 'Could not verify that the record moved to Trash') from exc
                fresh_props = fresh.get_properties(verify_fields)
            fresh_db = fresh_props.get('database')
            same_db = (_spec_id(fresh_db) == _spec_id(db) if (_spec_id(fresh_db) is not None and _spec_id(db) is not None)
                       else (not is_missing(fresh_db) and fresh_db.uuid == db_uuid))
            if not same_db or not self._in_trash(fresh, db, _props=fresh_props):
                raise ToolDomainError('upstream_defect', 'Could not verify that the record moved to Trash')
        elif ((fresh := self.app.get_record_with_uuid(moved.uuid, in_=db)) is None
                or fresh.database.uuid != db_uuid or not self._in_trash(fresh, db)):
            raise ToolDomainError('upstream_defect', 'Could not verify that the record moved to Trash')
        return TrashOutcome(uuid, 'committed', automation)

    def trash_record_safely(self, uuid: str) -> TrashOutcome:
        token = _db_cache.set({}) if _db_cache.get() is None else None
        try:
            clean_dbs: dict[int, bool] = {}
            rec, props = self._resolve_record_impl(uuid, _clean_dbs=clean_dbs)
            return self._trash_resolved(uuid, rec, props, _clean_dbs=clean_dbs)
        finally:
            if token is not None:
                _db_cache.reset(token)

    def trash_records_safely(self, uuids: Sequence[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        token = _db_cache.set({}) if _db_cache.get() is None else None
        try:
            unique = list(dict.fromkeys(uuids))
            outcomes, failures = [], []
            halted = False
            verified_trash: dict[Any, Record] = {}
            clean_dbs: dict[int, bool] = {}
            raw_props = (*self._auth_props(), 'location')
            for start in range(0, len(unique), aevent._QUEUE_LIMIT):
                chunk = unique[start:start + aevent._QUEUE_LIMIT]
                pairs, chunk_failures = self._resolve_records_with_props(
                    chunk, _raw_props=raw_props)
                resolved_by_key = {
                    (props['uuid'] if props is not None and 'uuid' in props else rec.uuid).casefold(): (rec, props)
                    for rec, props in pairs
                }
                failure_by_uuid = {f.uuid: f for f in chunk_failures}
                for uuid in chunk:
                    check_cancelled()
                    if uuid in failure_by_uuid:
                        f = failure_by_uuid[uuid]
                        failures.append(f.to_dict())
                        halted = f.code == 'timeout'
                    elif (pair := resolved_by_key.get(uuid.casefold())) is not None:
                        try:
                            outcome = self._trash_resolved(uuid, pair[0], pair[1],
                                                           _verified_trash=verified_trash, _clean_dbs=clean_dbs)
                            outcomes.append(outcome.to_dict())
                            halted = bool(outcome.error and outcome.error['code'] == 'timeout')
                        except Exception as exc:
                            error = self.map_exception(exc)
                            failures.append(ItemFailure(uuid, error.code, error.message).to_dict())
                            halted = error.code == 'timeout'
                    if halted:
                        return outcomes, failures, True
            return outcomes, failures, halted
        finally:
            if token is not None:
                _db_cache.reset(token)

    def normalize_json_value(self, value: Any) -> Any:
        if isinstance(value, EnumValue):
            return None if value.code == 'msng' else value.code
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, PurePath):
            return str(value)
        if isinstance(value, (tuple, list)):
            return [self.normalize_json_value(v) for v in value]
        if isinstance(value, dict) and all(isinstance(k, str) for k in value):
            return {k: self.normalize_json_value(v) for k, v in value.items()}
        if value is None or isinstance(value, (str, bool, int, float)):
            return value
        raise TypeError(f'Cannot serialize {type(value).__name__}; project records explicitly')

    def map_exception(self, exc: Exception) -> ToolDomainError:
        if isinstance(exc, ToolDomainError):
            return exc
        if getattr(exc, 'code', None) in {-1743, -1744} or isinstance(exc, PermissionError):
            return ToolDomainError('permission_denied', 'DEVONthink or filesystem permission denied')
        if getattr(exc, 'code', None) == -1712 or isinstance(exc, TimeoutError):
            return ToolDomainError('timeout', 'Apple Event timed out; completion is unknown')
        if getattr(exc, 'code', None) in {-1728, -1719} or isinstance(exc, FileNotFoundError):
            return ToolDomainError('not_found', _HIDDEN)
        if getattr(exc, 'code', None) == -4:
            return ToolDomainError('edition_not_supported',
                                   'This operation is not supported by the active DEVONthink edition or license',
                                   details={'apple_event_code': -4})
        if isinstance(exc, AppleEventError):
            return ToolDomainError('apple_event_error', 'DEVONthink rejected the Apple Event',
                                   details={'apple_event_code': exc.code})
        if isinstance(exc, UnsupportedFeatureError):
            if self.app.terminology.name == 'dt3':
                return ToolDomainError('unsupported_dt3', 'This feature is not supported by DEVONthink 3')
            return ToolDomainError('validation_error', str(exc) or 'Unsupported feature for the active DEVONthink profile')
        return ToolDomainError('upstream_defect', 'DEVONthink did not provide the expected result')
