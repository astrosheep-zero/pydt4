"""Flat DEVONthink tools for record discovery, reads, and writes."""
from __future__ import annotations

import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from pydt4 import aevent
from pydt4.aevent import AppleEventError
from pydt4.models import AEObject, DEVONthink, Record, SmartGroup

from . import context as lifecycle
from .context import (DEFAULT_RECORD_FIELDS, RECORD_ALIASES, RECORD_PROPERTIES, AutomationOutcome,
                      BatchOutcome, ItemFailure, MCPContext, RequestCancelled, check_cancelled,
                      is_group_capable, is_missing, match_records)
from .schema import (AUTOMATION_SCHEMA, BOOL, CREATE_BATCH_SCHEMA, GENERATED_BATCH_SCHEMA, TRANSFER_BATCH_SCHEMA,
                     ITEM_FAILURE_SCHEMA, NONEMPTY_STRING, NONNEG_INT, OPEN_OBJECT_SCHEMA,
                     OPEN_RECORD_SCHEMA, PAGED_RECORDS_SCHEMA, RECORD_VIEW_SCHEMA, STRING,
                     TRASH_BATCH_SCHEMA, UPDATE_BATCH_SCHEMA, UUID_LIST, ToolAnnotations, ToolDomainError,
                     ToolOutput, ToolSpec, array_schema, choice_schema, described, enum_schema, int_schema,
                     object_schema, resolve_enum, result_schema, validation_error)


_TAGS = array_schema(NONEMPTY_STRING)
_FIELD_NAMES = tuple(RECORD_PROPERTIES)
_FIELDS = described(array_schema(choice_schema(*_FIELD_NAMES)),
                    'Fields to return; defaults to 10 summary fields (uuid, name, record_type, location, tags, unread, flagged, label, rating, creation_date).')
_SMART_FIELDS = {'search_predicates': described(STRING, 'Smart group search query (smart group only).'),
                 'search_group_uuid': described(NONEMPTY_STRING, 'Smart group search scope UUID in same database (smart group only).'),
                 'exclude_subgroups': described(BOOL, 'Smart group only.'),
                 'highlight_occurrences': described(BOOL, 'Smart group only.')}
_DT4_SCALAR_READ_FIELDS = ('markdown_source', 'has_text_layer', 'isbn')
_DT4_READ_FIELDS = (*_DT4_SCALAR_READ_FIELDS, 'front_matter')
_READ_PROPERTIES = {'plain_text': 'plain_text', 'source': 'source', **{key: key for key in _DT4_READ_FIELDS},
                    'reminder': 'reminder', 'attached_script': 'attached_script',
                    'custom_metadata': 'custom_meta_data', 'meta_data': 'meta_data', 'annotation': 'annotation'}
_READ_FIELDS = described(array_schema(choice_schema(*dict.fromkeys((*_FIELD_NAMES, *_READ_PROPERTIES,
                                                                    'has_attached_script', *_SMART_FIELDS)))),
                         'Fields to read (including plain_text, source, front_matter, custom_metadata, annotation); defaults to summary plus plain_text.')


def _tree(ctx, records, depth, seen):
    tree = []
    if depth:
        for rec in ctx.filter_visible_records(records):
            if rec.uuid not in seen and is_group_capable(rec):
                dto = ctx.serialize_record(rec, fields=('name', 'record_type'), _verified=True)
                dto['children'] = _tree(ctx, rec.children, depth - 1, seen | {rec.uuid})
                tree.append(dto)
    return tree


def _database_details(ctx, entries, args):
    clean_dbs = {}
    depth = int(args.get('max_depth', 0))
    group_pred = None
    if depth:
        g_enum = ctx.app.terminology.resolve_enum('DataType', 'group')
        no_tag = ctx.app.terminology.resolve_enum('TagType', 'no tag')
        group_pred = (Record.record_type == g_enum) | (Record.tag_type != no_tag)
        roots = [props['root'] if 'root' in props else db.root for db, props, _ in entries]
        visible_roots = {rec: props for rec, props in ctx.filter_visible_records_with_props(roots, fields=('uuid',))}

    level = []
    for i, (db, _, dto) in enumerate(entries):
        if args.get('include_tags'):
            rows = ctx.project_collection(db.tag_groups, ('name',), limit=sys.maxsize,
                                          verified_db=db, _clean_dbs=clean_dbs)['items']
            dto['tags'] = sorted({r['name'] for r in rows if isinstance(r.get('name'), str)})
        if args.get('include_smart_groups'):
            dto['smart_groups'] = ctx.project_collection(
                db.smart_groups, DEFAULT_RECORD_FIELDS, limit=sys.maxsize,
                verified_db=db, _clean_dbs=clean_dbs)['items']
        if depth:
            dto['groups'] = []
            root = roots[i]
            if lifecycle._is_live_record(root) and root in visible_roots:
                level.append((db, root, dto['groups'], {visible_roots[root]['uuid']}))

    for step in range(depth, 0, -1):
        cols = [parent.children.whose(group_pred) for _, parent, _, _ in level]
        if len(cols) > 1:
            counts = lifecycle._read_jobs(ctx.app._bridge, [('core', 'cnte', col._selection, {}) for col in cols])
        else:
            counts = [None] * len(cols)
        by_db, next_level = {}, []
        for (db, parent, out_list, seen), col, count in zip(level, cols, counts):
            check_cancelled()
            if isinstance(count, AppleEventError):
                code = ctx.map_exception(count).code
                if code in {'timeout', 'permission_denied'}:
                    raise count
                if code == 'not_found':
                    continue
            elif count == 0:
                continue
            id_map = {} if step > 1 else None
            rows = ctx.project_collection(col, ('name', 'record_type'), limit=sys.maxsize,
                                          verified_parent=parent, verified_db=db, _clean_dbs=clean_dbs,
                                          _raw_out=id_map)['items']
            for row in rows:
                uid = row['uuid']
                if uid not in seen:
                    child = {'uuid': uid, 'name': row.get('name'), 'record_type': row.get('record_type'), 'children': []}
                    out_list.append(child)
                    if step > 1:
                        rid, ttype = id_map.get(uid, (None, None))
                        if type(rid) is int:
                            rec = lifecycle.record_container(db, {'record_type': row.get('record_type'), 'tag_type': ttype}).by_id(rid)
                            next_level.append((db, rec, child['children'], seen | {uid}))
                        else:
                            by_db.setdefault(db, []).append((uid, child['children'], seen | {uid}))
        for db, items in by_db.items():
            for rec, (_, children_list, next_seen) in zip(ctx._lookup_uuid_records([u for u, _, _ in items], db), items):
                if lifecycle._is_live_record(rec):
                    next_level.append((db, rec, children_list, next_seen))
        if not next_level:
            break
        level = next_level


def _list_databases(ctx: MCPContext, args):
    databases, live = [], []
    for db, props in ctx.list_database_properties():
        check_cancelled()
        try:
            ctx.assert_db_visible(db, props=props)
        except ToolDomainError as exc:
            if exc.code in {'not_found', 'privacy_excluded'}:
                continue
            raise
        dto = {key: props[key] if props and key in props else getattr(db, key) for key in ('uuid', 'name')}
        if props is not None:
            live.append((db, props, dto))
        else:
            if args.get('max_depth', 0):
                root = db.root
                dto['groups'] = (_tree(ctx, root.children, int(args['max_depth']), {root.uuid})
                                 if ctx.filter_visible_records([root]) else [])
            if args.get('include_tags'):
                dto['tags'] = sorted({rec.name for rec in ctx.filter_visible_records(db.tag_groups)})
            if args.get('include_smart_groups'):
                dto['smart_groups'] = [ctx.serialize_record(rec, _verified=True)
                                       for rec in ctx.filter_visible_records(db.smart_groups)]
        databases.append(dto)
    if live:
        _database_details(ctx, live, args)
    labels = ctx.app.label_names if ctx.app.terminology.name == 'dt4' else None
    data = {'databases': databases, 'privacy_mode': ctx.privacy_mode, 'label_names': ctx.normalize_json_value(labels)}
    if args.get('include_custom_metadata_fields'):
        data['custom_metadata_fields'] = ctx.normalize_json_value(ctx.app.custom_metadata_fields())
    return ToolOutput(data)


_DATA_TYPE = enum_schema('DataType')
_FILTERS = {'name': STRING, 'record_type': _DATA_TYPE, 'location': STRING, 'unread': BOOL, 'flagged': BOOL,
            'label': int_schema(0, 7), 'rating': int_schema(0, 5), 'indexed': BOOL, 'locking': BOOL,
            'aliases': STRING, 'tag': NONEMPTY_STRING}
_WHERE = object_schema(_FILTERS)  # Equality/tag predicates, combined with AND.


def _collection(ctx, args, db):
    parent = ctx.resolve_destination_group(args['group_uuid'], db=db) if 'group_uuid' in args else None
    target_db = parent.database if parent is not None else (db if db is not None else ctx.resolve_database())
    collection = parent.children if parent is not None else target_db.contents
    predicate = None
    for key, value in args.get('where', {}).items():
        if key == 'tag':
            test = Record.tags.contains(value)
        else:
            if key in {'label', 'rating'}:
                value = int(value)
            elif key == 'record_type':
                value = resolve_enum(ctx, 'DataType', value)
            test = getattr(Record, RECORD_PROPERTIES[key]) == value
        predicate = test if predicate is None else predicate & test
    try:
        return (collection if predicate is None else collection.whose(predicate)), parent, target_db
    except ValueError as exc:
        raise validation_error('Invalid collection filter value') from exc


_SEARCH_SORTS = (
    'score', 'addition_date', 'modification_date', 'creation_date',
    'name', 'kind', 'size', 'rating', 'label', 'word_count', 'character_count',
    'location', 'path', 'comment', 'tags',
)
_SEARCH_DESCRIPTION = (
    'Search visible records using DEVONthink native query syntax (prefer this over dt_list_records for dates, '
    'numeric ranges, OR/NOT logic, full-text proximity, custom metadata, or sorted results). '
    'Syntax quick-reference: '
    'bare terms match all string/text fields (implicit AND); "exact phrase"; ~substring; wildcards * ? [a-z]; '
    'boolean AND, OR, XOR, NOT, OPT; proximity NEAR, NEAR/n, BEFORE/n, AFTER/n; '
    'sub-criteria { ... } with any: (OR) or all: (AND). '
    'String prefixes (ops :, :!, ==, !=, :<, :>, :~): name:, filename:, extension:, tags:, text:, comment:, '
    'url:, aliases:, metadata:, docAuthors:, docTitle:, docKeywords:. '
    'Kind (kind:): document, group, pdf, pdf+text, markdown, text, rtf, html, sheet, image, bookmark, email, '
    'webarchive, video, audio, formattednote, smartgroup, tag. '
    'Item state (item: or negate with item:!): unread, flagged, locked, tagged, indexed, duplicated, '
    'replicated, annotation, reminder. '
    'Numeric (==, !=, <, <=, >, >=, :low-high): rating (0-5), label (0-7), wordcount, size (supports KB/MB/GB). '
    'Dates (<, <=, >, >= with YYYY-MM-DD; named periods :Today, :This Week, :Last Week, :Last Month, :This Year; '
    'recency :#7days, :!#2weeks using plural days/weeks/months/years): added/additionDate, created/creationDate, '
    'modified/modificationDate, attributesModified, opened/openingDate, due/dueDate. '
    'Custom metadata: md + lowercase identifier without spaces (e.g. mdtotalcost:). '
    'Examples: kind:pdf item:unread rating>=4 added:Last Week | (transformer OR attention) kind:pdf NOT tags:archived. '
    'Pagination re-runs the query on each page: when modifying matches, collect all UUIDs across pages first, '
    'then use the relevant UUID batch tool.'
)


def _page_args(args):
    return {'fields': args.get('fields', DEFAULT_RECORD_FIELDS),
            'offset': int(args.get('offset', 0)), 'limit': int(args.get('limit', 100))}


def _project_list(ctx, records, fields, *, offset, limit, sort=None):
    return ToolOutput(ctx.paginate_records(records, fields, offset=offset, limit=limit, sort=sort))


def _search_records(ctx, args):
    db = ctx.resolve_optional_database(args.get('database'))
    scope = ctx.resolve_destination_group(args['group_uuid'], db=db) if 'group_uuid' in args else db
    comparison = resolve_enum(ctx, 'SearchCompare', args['comparison']) if 'comparison' in args else None
    records = ctx.app.search(args['query'], in_=scope, comparison=comparison,
                             exclude_subgroups=args.get('exclude_subgroups', False))
    return _project_list(ctx, records, sort=args.get('sort'), **_page_args(args))


def _visible_databases(ctx, db):
    if db is not None:
        return [db]
    visible = []
    for candidate, props in ctx.list_database_properties():
        check_cancelled()
        try:
            ctx.assert_db_visible(candidate, props=props)
        except ToolDomainError as exc:
            if exc.code in {'not_found', 'privacy_excluded'}:
                continue
            raise
        visible.append(candidate)
    return visible


def _pipelined_array_uuids(ctx, arrays):
    jobs = [('core', 'getd', arr._projection('uuid')[1], {}) for arr in arrays]
    columns = []
    for raw in lifecycle._read_jobs(arrays[0]._bridge, jobs):
        if isinstance(raw, AppleEventError):
            code = ctx.map_exception(raw).code
            if code in {'timeout', 'permission_denied'}:
                raise raw
            if code == 'not_found':
                columns.append(None)
                continue
        val = lifecycle._checked_reply(raw)
        items = val if isinstance(val, list) else [] if val is None else [val]
        columns.append([u for u in items if isinstance(u, str) and u])
    return columns


def _dedupe_records(records):
    seen, unique = set(), []
    for rec in records:
        uid = getattr(rec, 'uuid', None)
        key = uid.casefold() if isinstance(uid, str) else id(rec)
        if key not in seen:
            seen.add(key)
            unique.append(rec)
    return unique


def _lookup_by_name(ctx, value, dbs, page):
    arrays = [col for target_db in dbs for col in ctx._database_record_collections(target_db)]
    if arrays and all(lifecycle._is_live_array(col) for col in arrays):
        cols = _pipelined_array_uuids(ctx, [col.whose(Record.name == value) for col in arrays])
        uuids = [u for col_uuids in cols if col_uuids for u in col_uuids]
        return ToolOutput(ctx._project_uuids(list(dict.fromkeys(uuids)), **page))
    found = []
    for target_db in dbs:
        for col_name in ('contents', 'parents', 'tag_groups', 'smart_groups'):
            col = getattr(target_db, col_name, ())
            found.extend(col.whose(Record.name == value) if lifecycle._is_live_array(col)
                         else [r for r in col if getattr(r, 'name', None) == value])
    return _project_list(ctx, _dedupe_records(found), **page)


def _list_records(ctx, args):
    collection, parent, db = _collection(ctx, args, ctx.resolve_optional_database(args.get('database')))
    page = _page_args(args)
    fields = page.pop('fields')
    defer_body = bool(args.get('where')) and 'plain_text' in fields
    data = ctx.project_collection(collection, ('uuid',) if defer_body else fields, **page,
                                  verified_parent=parent, verified_db=db)
    if defer_body and data['items']:
        result = _read_record_items(ctx, [row['uuid'] for row in data['items']], fields, db)
        for failure in result.data['failed']:
            if failure['code'] not in {'not_found', 'privacy_excluded'}:
                raise ToolDomainError(failure['code'], failure['message'])
        data['items'] = result.data['items']
    return ToolOutput(data)


def _lookup_records(ctx, args):
    by, value = args['by'], args['value']
    db = ctx.resolve_optional_database(args.get('database'))
    page = _page_args(args)
    if by == 'location':
        records = []
        for target_db in _visible_databases(ctx, db):
            check_cancelled()
            try:
                rec = ctx.app.get_record_at(value, in_=target_db)
            except KeyError:
                rec = None
            if not is_missing(rec) and (lifecycle._is_live_record(rec) or getattr(rec, 'database', target_db) is target_db):
                records.append(rec)
        return _project_list(ctx, _dedupe_records(records), **page)
    if by == 'name':
        return _lookup_by_name(ctx, value, _visible_databases(ctx, db), page)
    if by == 'content_hash':
        ctx.require_dt4('Content hash lookup')
        lookup = ctx.app.lookup_records_with_content_hash
    else:
        lookup = getattr(ctx.app, 'lookup_' + by)
    return _project_list(ctx, lookup(value, in_=db), **page)


def _get_selection(ctx, args):
    scope = args.get('scope', 'selected')
    if scope == 'selected':
        records = ctx.app.selected_records
    else:
        records = [ctx.app.content_record if scope == 'active' else ctx.app.current_group]
    return _project_list(ctx, records, **_page_args(args))


_RECORD_RELATIONS = ('incoming_references', 'outgoing_references', 'incoming_wiki_references',
                     'outgoing_wiki_references', 'parents', 'duplicates')
_RELATION_KINDS = (*_RECORD_RELATIONS, 'unlinked_wiki_links')


def _get_record_relations(ctx, args):
    rec = ctx.resolve_record(args['uuid'], db=ctx.resolve_optional_database(args.get('database')))
    kinds = args.get('kinds', _RELATION_KINDS)
    fields = args.get('fields', DEFAULT_RECORD_FIELDS)
    data = {'uuid': args['uuid'], **{kind: [] for kind in _RELATION_KINDS}, 'capability_notes': []}
    active_kinds = [kind for kind in _RECORD_RELATIONS if kind in kinds]
    array_kinds, direct_by_kind = [], {}
    for kind in active_kinds:
        related = getattr(rec, kind)
        if is_missing(related):
            continue
        if lifecycle._is_live_array(related):
            array_kinds.append((kind, related))
        else:
            direct_by_kind[kind] = list(related)
    uuids_by_kind = {}
    if array_kinds:
        cols = _pipelined_array_uuids(ctx, [arr for _, arr in array_kinds])
        uuids_by_kind = {kind: col_uuids for (kind, _), col_uuids in zip(array_kinds, cols) if col_uuids is not None}
    if uuids_by_kind:
        unique_uuids = [u for cols in uuids_by_kind.values() for u in cols]
        raw_props = ctx._props_for_fields(fields)
        dto_by_key = {}
        for target, props in ctx._iter_visible_uuids(unique_uuids, wave_fields=lambda _: raw_props):
            uid = props['uuid'] if props is not None and 'uuid' in props else target.uuid
            dto_by_key[uid.casefold()] = ctx.serialize_record(target, fields=fields, _verified=True, _props=props)
        for kind, col_uuids in uuids_by_kind.items():
            data[kind] = [dto_by_key[u.casefold()] for u in col_uuids if u.casefold() in dto_by_key]
    if direct_by_kind:
        unique_direct, seen_direct = [], set()
        for items in direct_by_kind.values():
            for item in items:
                if not is_missing(item) and id(item) not in seen_direct:
                    seen_direct.add(id(item))
                    unique_direct.append(item)
        dto_by_obj = {
            id(target): ctx.serialize_record(target, fields=fields, _verified=True, _props=props)
            for target, props in ctx.filter_visible_records_with_props(unique_direct, fresh=True, fields=fields)
        }
        for kind, items in direct_by_kind.items():
            data[kind] = [dto_by_obj[id(item)] for item in items if id(item) in dto_by_obj]
    if 'unlinked_wiki_links' in kinds:
        if ctx.app.terminology.name == 'dt3':
            data['capability_notes'].append('unlinked_wiki_links is unavailable on DEVONthink 3')
        else:
            data['unlinked_wiki_links'] = ctx.normalize_json_value(rec.unlinked_wiki_links) or []
    return ToolOutput(data)


def _read_records(ctx, args):
    db = ctx.resolve_optional_database(args.get('database'))
    fields = args.get('fields', [*DEFAULT_RECORD_FIELDS, 'plain_text'])
    max_chars = int(args.get('max_text_chars', 0))
    return _read_record_items(ctx, args['uuids'], fields, db, max_text_chars=max_chars,
                              text_offset=int(args.get('text_offset', 0)))


def _normalize_metadata_dict(ctx, value):
    if isinstance(value, dict):
        return {key: _normalize_metadata_dict(ctx, val) for key, val in value.items() if isinstance(key, str)}
    if isinstance(value, (tuple, list)):
        return [_normalize_metadata_dict(ctx, val) for val in value]
    if isinstance(value, AEObject):
        return None
    if isinstance(value, bytes):
        try:
            return value.decode('utf-8')
        except UnicodeDecodeError:
            return f'<{len(value)} bytes>'
    return ctx.normalize_json_value(value)


def _smart_record(rec, props):
    kind = props['record_type'] if props is not None and 'record_type' in props else rec.record_type
    if kind != 'smart group':
        return None
    if lifecycle._is_live_record(rec) and not isinstance(rec, SmartGroup):
        return SmartGroup(rec._bridge, rec._spec)
    return rec


def _read_record_items(ctx, uuids, fields, db, *, max_text_chars=0, text_offset=0):
    basic = [f for f in fields if f != 'plain_text' and (f in RECORD_PROPERTIES or f in RECORD_ALIASES)]
    raw_props = list(ctx._props_for_fields(basic) or ())
    if 'reminder' in fields:
        raw_props.append('reminder')
    for key in ('search_predicates', 'exclude_subgroups', 'highlight_occurrences'):
        if key in fields:
            raw_props.append(key)
    resolved, failures = ctx._resolve_records_with_props(uuids, db=db, halt_on_timeout=False,
                                                         _raw_props=tuple(dict.fromkeys(raw_props)))
    items = []
    unavailable = [key for key in _DT4_READ_FIELDS if key in fields and ctx.app.terminology.name == 'dt3']
    notes = [f'{key} is unavailable on DEVONthink 3' for key in unavailable]
    smart_fields = [key for key in _SMART_FIELDS if key in fields]
    jobs = {}
    raw_heavy = {}
    heavy = {key: prop for key, prop in _READ_PROPERTIES.items() if key in fields and key not in unavailable}
    if 'has_attached_script' in fields:
        heavy['attached_script'] = 'attached_script'
    for i, (rec, props) in enumerate(resolved):
        if not lifecycle._is_live_record(rec):
            continue
        for key, prop in heavy.items():
            if key == 'reminder' and props is not None and key in props:
                raw_heavy[i, key] = props[key]
            else:
                jobs[i, key] = (rec, prop)
        reminder = raw_heavy.get((i, 'reminder'))
        if not is_missing(reminder):
            for key in ('schedule', 'due_date', 'alarm'):
                jobs[i, 'reminder.' + key] = (reminder, key)

    def fetch(jobs):
        if jobs:
            bridge = ctx.app._bridge
            specs = [obj.ae_prop(getattr(type(obj), key).code) for obj, key in jobs.values()]
            for slot, (obj, key), value in zip(jobs, jobs.values(), lifecycle._get_jobs(bridge, specs)):
                try:
                    raw_heavy[slot] = getattr(type(obj), key)._decode(lifecycle._checked_reply(value), bridge)
                except Exception as exc:
                    raw_heavy[slot] = exc

    fetch(jobs)
    followups = {}
    if 'reminder' in fields:
        for i in range(len(resolved)):
            reminder = raw_heavy.get((i, 'reminder'))
            if not is_missing(reminder) and not isinstance(reminder, Exception):
                for key in ('schedule', 'due_date', 'alarm'):
                    slot = (i, 'reminder.' + key)
                    if slot not in raw_heavy:
                        followups[slot] = (reminder, key)
    fetch(followups)

    def value(i, key, obj, prop=None):
        if (i, key) in raw_heavy:
            return lifecycle._checked_reply(raw_heavy[i, key])
        return getattr(obj, prop or key)

    def reference(i, key, obj, prop=None):
        try:
            target = value(i, key, obj, prop)
            if is_missing(target):
                return None
            pairs = ctx.filter_visible_records_with_props([target], fresh=True)
            return pairs[0] if pairs else None
        except (ToolDomainError, AppleEventError) as exc:
            if ctx.map_exception(exc).code in {'not_found', 'privacy_excluded'}:
                return None
            raise

    for i, (rec, props) in enumerate(resolved):
        check_cancelled()
        uuid = None
        try:
            uuid = props['uuid'] if (props is not None and 'uuid' in props) else rec.uuid
            dto = ctx.serialize_record(rec, fields=basic, _verified=True, _props=props)
            truncated = False
            for key in ('plain_text', 'source', *_DT4_SCALAR_READ_FIELDS):
                if key in fields:
                    text_val = None if key in unavailable else ctx.normalize_json_value(value(i, key, rec))
                    if key in {'plain_text', 'source', 'markdown_source'} and isinstance(text_val, str):
                        end = text_offset + max_text_chars if max_text_chars else None
                        truncated |= end is not None and end < len(text_val)
                        text_val = text_val[text_offset:end]
                    dto[key] = text_val
            if max_text_chars or text_offset:
                dto['text_truncated'] = truncated
                dto['next_text_offset'] = text_offset + max_text_chars if truncated else None
            for key in ('custom_metadata', 'meta_data', 'front_matter'):
                if key in fields:
                    dto[key] = None if key in unavailable else _normalize_metadata_dict(ctx, value(i, key, rec, _READ_PROPERTIES[key]))
            if 'annotation' in fields:
                pair = reference(i, 'annotation', rec)
                dto['annotation'] = None
                if pair is not None:
                    ann, ann_props = pair
                    summary = ctx.serialize_record(ann, fields=('name', 'record_type', 'item_link'),
                                                      _verified=True, _props=ann_props)
                    dto['annotation'] = {**summary, 'plain_text': ctx.normalize_json_value(ann.plain_text)}
            if smart_fields:
                smart = _smart_record(rec, props)
                for key in smart_fields:
                    dto[key] = None
                    if smart is not None:
                        if key == 'search_group_uuid':
                            pair = reference(i, key, smart, 'search_group')
                            if pair is not None:
                                group, group_props = pair
                                dto[key] = group_props['uuid'] if group_props is not None else group.uuid
                        else:
                            val = props[key] if (props is not None and key in props) else getattr(smart, key)
                            dto[key] = ctx.normalize_json_value(val)
            if 'reminder' in fields:
                reminder = value(i, 'reminder', rec)
                dto['reminder'] = None if is_missing(reminder) else ctx.normalize_json_value(
                    {key: value(i, 'reminder.' + key, reminder, key) for key in ('schedule', 'due_date', 'alarm')})
            if 'attached_script' in fields or 'has_attached_script' in fields:
                script = value(i, 'attached_script', rec)
                path = Path(script) if isinstance(script, str) and not any(c in script for c in '\r\n\0') else None
                name = (path.name if path and path.suffix.lower() in {'.scpt', '.scptd', '.applescript', '.js', '.jxa'}
                        else None)
                dto.update(has_attached_script=not is_missing(script) and bool(script), attached_script=name)
            items.append(dto)
        except Exception as exc:
            error = ctx.map_exception(exc)
            # Only echo identifiers that the caller supplied.
            requested = next((u for u in uuids if uuid is not None and u.casefold() == uuid.casefold()), None)
            failures.append(ItemFailure(requested, error.code, error.message))
    return ToolOutput({'items': items, 'failed': [f.to_dict() for f in failures], 'capability_notes': notes})


_ISO_DATE = described(NONEMPTY_STRING, 'ISO-8601 date-time string (e.g. 2026-01-15T09:30:00Z).')
_SCALARS = {'name': NONEMPTY_STRING, 'url': STRING, 'comment': STRING,
            'aliases': described(STRING, 'Comma-separated wiki-link aliases (empty string clears).'),
            'unread': BOOL, 'flagged': BOOL, 'label': int_schema(0, 7), 'rating': int_schema(0, 5)}
_DATE_FIELDS = {'creation_date': _ISO_DATE, 'modification_date': _ISO_DATE}
_CREATE_PROPERTIES = {
    **_SCALARS, **_DATE_FIELDS, **_SMART_FIELDS, 'type': _DATA_TYPE,
    'plain_text': described(STRING, 'Plain text or Markdown body.'),
    'source': described(STRING, 'Raw HTML, XML, or script source content.'),
    'tags': _TAGS,
    'columns': described(array_schema(NONEMPTY_STRING), 'Sheet column headers (SHEET type only).'),
    'cells': described(array_schema(array_schema(STRING)), 'Sheet rows of cell strings (SHEET type only).'),
}
_CAPTURE_METHODS = {'markdown': 'create_markdown', 'pdf': 'create_pdf_document',
                    'formatted_note': 'create_formatted_note', 'webarchive': 'create_web_document'}


def _parse_date(value, field):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise validation_error(f'{field} must be ISO-8601') from exc


def _set_value(key, value):
    return int(value) if key in {'label', 'rating'} else value


def _create_group_path(ctx, args):
    db = ctx.resolve_database(args.get('database'))
    location = args['location']
    parts = re.split(r'(?<!\\)/', location.removeprefix('/'))
    if not location.startswith('/') or any(p in ('', '.', '..') or '\\' in p.replace('\\/', '') for p in parts):
        raise validation_error('location must be an absolute DEVONthink group path')
    ctx.assert_visible(db.root)
    app, existing = ctx.app, None
    for i in range(1, len(parts) + 1):
        check_cancelled()
        prefix = '/' + '/'.join(parts[:i])
        exists = app.exists_location(prefix, in_=db)
        if exists is True:
            found = app.get_record_at(prefix, in_=db)
            ctx.assert_visible(found)
            ctx.assert_destination(found)
            existing = found
        elif exists is False:
            existing = None
            break
        else:
            raise ToolDomainError('upstream_defect', 'Could not verify group path')
    if existing is not None:
        return _created_receipt(ctx, existing, (), created=False)
    check_cancelled()
    return _created_receipt(ctx, app.create_location(location, in_=db), ('creation event',), created=True)


def _import_file(ctx, args):
    path = Path(args['path'])
    if not path.is_absolute() or not path.is_file():
        raise validation_error('path must name one existing absolute local file')
    mode = args.get('mode', 'import')
    if mode == 'index' and 'name' in args:
        raise validation_error('name is only allowed when importing a file')
    opts = {key: args[key] for key in ('name',) if key in args}
    if 'type' in args:
        opts['type'] = resolve_enum(ctx, 'DataType', args['type'])
    db = ctx.resolve_optional_database(args.get('database'))
    dest = ctx.resolve_destination_group(args.get('destination_group_uuid'), db=db, default_to_incoming=True)
    check_cancelled()
    command = ctx.app.import_path if mode == 'import' else ctx.app.index_path
    return _created_receipt(ctx, command(path, to=dest, **opts), ('import event',), mode=mode)


def _import_attachments(ctx, args):
    ctx.require_dt4('Importing attachments')
    db = ctx.resolve_optional_database(args.get('database'))
    source = ctx.resolve_record(args['uuid'], db=db)
    destination = args.get('destination_group_uuid')
    dest = ctx.resolve_destination_group(destination, db=source.database if destination is None else None,
                                         default_to_incoming=True)
    check_cancelled()
    imported = ctx.app.import_attachments(record=source, to=dest)
    writes = [_created_entry(ctx, rec, ('import event',)) for rec in imported]
    return _finish_created(ctx, writes, [], False)


def _capture_url(ctx, args):
    url = args['url']
    try:
        parsed = urlsplit(url)
        is_web = parsed.scheme in {'http', 'https'} and bool(parsed.hostname)
    except ValueError:
        is_web = False
    if not is_web:
        raise validation_error('web capture requires an HTTP(S) URL')
    format_ = args.get('format', 'markdown')
    pdf_opts = {key: args[key] for key in ('paginated', 'width') if key in args}
    if pdf_opts and format_ != 'pdf':
        raise validation_error('paginated and width are only allowed for PDF capture')
    if 'width' in pdf_opts:
        pdf_opts['width'] = int(pdf_opts['width'])
    db = ctx.resolve_optional_database(args.get('database'))
    dest = ctx.resolve_destination_group(args.get('destination_group_uuid'), db=db, default_to_incoming=True)
    check_cancelled()
    rec = getattr(ctx.app, _CAPTURE_METHODS[format_])(url, in_=dest, name=args.get('name'),
                                                    readability=args.get('readability'), **pdf_opts)
    return _created_receipt(ctx, rec, ('clipping event',), format=format_)


def _created_entry(ctx, rec, events):
    if is_missing(rec):
        raise ToolDomainError('upstream_defect', 'DEVONthink returned no created record')
    wants_rules = bool(events and ctx.auto_smart_rules and ctx._has_potential_write_rules())
    uuid = rec.uuid if wants_rules or not lifecycle._is_live_record(rec) or lifecycle._spec_id(rec) is None else None
    return uuid, events if wants_rules else (), rec


def _finish_created(ctx, writes, failures, halted, *, clean_dbs=None, indices=None, sources=None):
    targets = [(uuid, events) for uuid, events, _ in writes if events]
    live = {uuid: rec for uuid, _, rec in writes}
    automation = (AutomationOutcome('auto', 'timed_out_unknown', 0) if halted and ctx.auto_smart_rules
                  else ctx.dispatch_after_write(targets, live=live))
    views = ctx.post_mutation_views(((uuid, rec, False) for uuid, _, rec in writes), fields=('uuid',),
                                    preserve_clean_cache=not automation.attempted_calls and not halted,
                                    _clean_dbs=clean_dbs)
    succeeded = []
    for i, view in enumerate(views):
        uid = view.record['uuid'] if view.record else None
        if sources is not None:
            succeeded.append({'uuid': sources[i], 'destination_uuid': uid})
        elif indices is not None:
            succeeded.append({'index': indices[i], 'uuid': uid})
        else:
            succeeded.append({'uuid': uid})
    batch = BatchOutcome(succeeded, failures, bool(succeeded and failures),
                         halted or automation.status == 'timed_out_unknown')
    return ToolOutput({**batch.to_dict(), 'automation': automation.to_dict()})


def _created_receipt(ctx, rec, events, **data):
    uuid, events, rec = _created_entry(ctx, rec, events)
    automation = ctx.dispatch_after_write([(uuid, events)] if events else [], live={uuid: rec})
    view, = ctx.post_mutation_views([(uuid, rec, False)])
    return ToolOutput(dict(data, record_view=view.to_dict(), automation=automation.to_dict()))


def _create_record(ctx, args):
    writes, failures = [], []
    halted = False
    clean_dbs = {}
    databases, destinations = {}, {}
    indices = []
    for index, item in enumerate(args['items']):
        try:
            check_cancelled()
            props = dict(item)
            db_sel = props.pop('database', args.get('database'))
            dest_uuid = props.pop('destination_group_uuid', args.get('destination_group_uuid'))
            kind = resolve_enum(ctx, 'DataType', props['type'])
            if _SMART_FIELDS.keys() & props.keys() and kind.code != 'DTsg':
                raise validation_error('Search properties require a smart group record type')
            if {'columns', 'cells'} & props.keys() and kind.code != 'tabl':
                raise validation_error('columns and cells require a sheet record type')
            props['type'] = kind
            if 'flagged' in props:
                props['state'] = props.pop('flagged')
            for key in ('label', 'rating'):
                if key in props:
                    props[key] = int(props[key])
            for key in _DATE_FIELDS.keys() & props.keys():
                props[key] = _parse_date(props[key], key)
            if db_sel is not None and db_sel not in databases:
                databases[db_sel] = ctx.resolve_database(db_sel)
            dest_key = (db_sel, dest_uuid)
            if dest_key not in destinations:
                destinations[dest_key] = ctx.resolve_destination_group(
                    dest_uuid, db=databases.get(db_sel), default_to_incoming=True, _clean_dbs=clean_dbs)
            dest = destinations[dest_key]
            if 'search_group_uuid' in props:
                props['search_group'] = ctx.resolve_destination_group(
                    props.pop('search_group_uuid'), db=dest.database, _clean_dbs=clean_dbs)
            check_cancelled()
            rec = ctx.app.create_record_with(props, in_=dest)
            writes.append(_created_entry(ctx, rec, ('creation event',)))
            indices.append(index)
        except RequestCancelled:
            break
        except Exception as exc:
            error = ctx.map_exception(exc)
            failures.append(dict(index=index, code=error.code, message=error.message))
            if error.code == 'timeout':
                halted = True
                break
    return _finish_created(ctx, writes, failures, halted, clean_dbs=clean_dbs, indices=indices)


_ALARMS = {'ra00', 'ra02', 'ra27', 'ra05', 'ra03', 'ra04', 'ra26', 'ra30'}
UPDATE_CHANGES_SCHEMA = object_schema({
    **_SCALARS, **_DATE_FIELDS, **_SMART_FIELDS, 'locking': BOOL,
    'annotation': described(NONEMPTY_STRING, 'UUID of an existing visible record to attach as annotation.'),
})
_REMINDER = {**object_schema({
    'schedule': enum_schema('ReminderSchedule'), 'due_date': _ISO_DATE,
    'alarm': enum_schema('ReminderAlarm', allowed_codes=_ALARMS),
    'alarm_string': described(STRING, 'Optional alarm parameter (e.g. sound name).'),
}, 'schedule', 'due_date'), 'type': ['object', 'null']}
_UPDATE_EVENTS = {'name': 'rename event', 'label': 'labelling event', 'flagged': 'flagging event',
                  'rating': 'rating event', 'comment': 'commenting event', 'tags': 'tagging event'}


def _unique_ids(uuids):
    by_key = {}
    for uid in uuids:
        by_key.setdefault(uid.casefold(), uid)
    return list(by_key.values())


class _Writes:
    """Track committed fields independently of successful items, including on cancellation."""

    def __init__(self, ctx, args, fields):
        self.ctx = ctx
        self.ids = _unique_ids(args['uuids'])
        db = ctx.resolve_optional_database(args.get('database'))
        pairs, failures = ctx._resolve_records_with_props(
            self.ids, db=db, _raw_props=(*ctx._auth_props(), *fields))
        requested = {uid.casefold(): uid for uid in self.ids}
        self.rows = {requested[(props['uuid'] if props else rec.uuid).casefold()]: (rec, props)
                     for rec, props in pairs}
        self.failed = {f.uuid: f.to_dict() for f in failures}
        self.halted = any(f.code == 'timeout' for f in failures)
        self.previous_tags = None
        self.committed = defaultdict(list)
        self.hooks = defaultdict(list)
        self.done = set()

    def active(self):
        for uid, (rec, props) in self.rows.items():
            if self.halted:
                break
            if uid not in self.failed:
                check_cancelled()
                yield uid, rec, props

    def fail(self, uids, exc):
        if isinstance(exc, RequestCancelled):
            raise exc
        error = self.ctx.map_exception(exc)
        self.halted |= error.code == 'timeout'
        for uid in uids:
            self.failed[uid] = ItemFailure(uid, error.code, error.message).to_dict()

    def commit(self, uid, field, event=None):
        self.committed[uid].append(field)
        if event:
            self.hooks[uid].append(event)

    def run(self, apply):
        try:
            if not self.halted:
                apply(self)
        finally:
            # A client cancellation is not an AE timeout: finish hooks for known writes.
            automation = (AutomationOutcome('auto', 'timed_out_unknown', 0)
                          if self.halted and self.ctx.auto_smart_rules else
                          self.ctx.dispatch_after_write(list(self.hooks.items()),
                                                        live={u: self.rows[u][0] for u in self.hooks},
                                                        previous_tags=self.previous_tags))
        for uid, fields in self.committed.items():
            if uid not in self.done:
                failure = self.failed.setdefault(uid, ItemFailure(
                    uid, 'timeout', 'Batch stopped before all fields were written').to_dict())
                failure['committed_fields'] = fields
        succeeded = [{'uuid': uid} for uid in self.ids if uid in self.done]
        failed = [self.failed[uid] for uid in self.ids if uid in self.failed]
        partial = bool((succeeded and failed) or any('committed_fields' in f for f in failed))
        return ToolOutput(dict(succeeded=succeeded, failed=failed, partial=partial,
                               halted_on_timeout=self.halted or automation.status == 'timed_out_unknown',
                               automation=automation.to_dict()))

    def each(self, operation):
        def apply(batch):
            for uid, rec, props in batch.active():
                try:
                    operation(uid, rec, props)
                    batch.done.add(uid)
                except Exception as exc:
                    batch.fail([uid], exc)
        return self.run(apply)

    def set_field(self, field, value, *, last):
        prop = 'state' if field == 'flagged' else field
        event = _UPDATE_EVENTS.get(field)
        buckets = defaultdict(list)
        for uid, rec, props in self.active():
            try:
                old = props[prop] if props and prop in props else getattr(rec, prop)
                if old == value:
                    if last:
                        self.done.add(uid)
                    continue
                db_id = lifecycle._spec_id(props.get('database')) if props else None
                if db_id is not None and type(props.get('id')) is int:
                    key = (db_id, props.get('record_type'), props.get('tag_type'))
                else:
                    key = uid
                buckets[key].append(uid)
            except Exception as exc:
                self.fail([uid], exc)
        for members in buckets.values():
            for start in range(0, len(members), lifecycle._MATCH_CHUNK):
                if self.halted:
                    return
                chunk = members[start:start + lifecycle._MATCH_CHUNK]
                if len(chunk) > 1:
                    props = self.rows[chunk[0]][1]
                    collection = lifecycle.record_container(props['database'], props)
                    check_cancelled()
                    try:
                        match_records(collection, 'id', [self.rows[u][1]['id'] for u in chunk])[prop] = value
                    except Exception as exc:
                        # Only an unhandled event is known not to have run.
                        if not isinstance(exc, AppleEventError) or exc.code != -1708:
                            self.fail(chunk, exc)
                            continue
                    else:
                        for uid in chunk:
                            self.commit(uid, field, event)
                        if last:
                            self.done.update(chunk)
                        continue
                for uid in chunk:
                    if self.halted:
                        return
                    check_cancelled()
                    try:
                        setattr(self.rows[uid][0], prop, value)
                    except Exception as exc:
                        self.fail([uid], exc)
                    else:
                        self.commit(uid, field, event)
                        if last:
                            self.done.add(uid)


def _update_records(ctx, args):
    changes = dict(args['changes'])
    if not changes:
        raise validation_error('changes must not be empty')
    for key in _DATE_FIELDS.keys() & changes.keys():
        changes[key] = _parse_date(changes[key], key)
    scalars = {key: _set_value(key, changes[key]) for key in (*_SCALARS, 'locking') if key in changes}
    other = {key: value for key, value in changes.items() if key not in scalars}
    smart = _SMART_FIELDS.keys() & other.keys()

    def apply(batch):
        try:
            if 'annotation' in other:
                other['annotation'] = ctx.resolve_record(other['annotation'])
            if 'search_group_uuid' in other:
                other['search_group_uuid'] = ctx.resolve_destination_group(other['search_group_uuid'])
        except RequestCancelled:
            raise
        except Exception as exc:
            batch.fail(batch.rows, exc)
            return
        # Validate references and smart-group applicability before the first scalar setter.
        targets = {}
        if smart:
            for uid, rec, props in batch.active():
                try:
                    targets[uid] = _smart_record(rec, props)
                    if targets[uid] is None:
                        raise ToolDomainError('invalid_target', 'Search properties require a smart group record')
                    if 'search_group_uuid' in other:
                        db = props['database'] if props and 'database' in props else rec.database
                        if other['search_group_uuid'].database.uuid != db.uuid:
                            raise ToolDomainError('invalid_target', 'Search group must be in the target database')
                except Exception as exc:
                    batch.fail([uid], exc)
        for key, value in scalars.items():
            batch.set_field(key, value, last=not other and key == next(reversed(scalars)))
        if other:
            for uid, rec, _ in batch.active():
                for key, value in other.items():
                    check_cancelled()
                    try:
                        target = targets[uid] if key in smart else rec
                        setattr(target, 'search_group' if key == 'search_group_uuid' else key, value)
                    except Exception as exc:
                        batch.fail([uid], exc)
                        break
                    batch.commit(uid, key)
                else:
                    batch.done.add(uid)

    return _Writes(ctx, args, ['state' if k == 'flagged' else k for k in scalars]).run(apply)


def _set_tags(ctx, args):
    mode, tags = args['mode'], list(dict.fromkeys(args['tags']))
    if mode != 'replace' and not tags:
        raise validation_error('Only replace accepts an empty tag list')

    def apply(batch):
        if mode == 'replace':
            batch.set_field('tags', tags, last=True)
            return
        before = {}
        for uid, rec, props in batch.active():
            try:
                before[uid] = props['tags'] if props and 'tags' in props else rec.tags
            except Exception as exc:
                batch.fail([uid], exc)
        if batch.halted:
            return
        if before and type(ctx.app) is DEVONthink and mode + 'TagsCmd' in ctx.app.terminology.commands:
            targets = [batch.rows[u][0] for u in before]
            check_cancelled()
            try:
                changed = (ctx.app.add_tags(tags, to=targets) if mode == 'add' else
                           ctx.app.remove_tags(tags, from_=targets))
                if type(changed) is not bool:
                    raise ToolDomainError('upstream_defect', 'DEVONthink returned no tag update status')
            except Exception as exc:
                if not isinstance(exc, AppleEventError) or exc.code != -1708:
                    batch.fail(before, exc)
                    return
            else:
                batch.done.update(before)
                if changed and ctx.auto_smart_rules:
                    batch.previous_tags = before
                    for uid in before:
                        batch.hooks[uid].append('tagging event')
                return
        for uid, rec, _ in batch.active():
            old = before[uid]
            old = [old] if isinstance(old, str) else list(old or [])
            updated = (list(dict.fromkeys([*old, *tags])) if mode == 'add'
                       else [tag for tag in old if tag not in tags])
            if old != updated:
                try:
                    rec.tags = updated
                except Exception as exc:
                    batch.fail([uid], exc)
                    continue
                batch.commit(uid, 'tags', 'tagging event')
            batch.done.add(uid)

    return _Writes(ctx, args, ['tags']).run(apply)


def _update_content(ctx, args):
    ctx.require_dt4('Content updates')
    mode = resolve_enum(ctx, 'UpdateMode', args['mode'])

    def update(uid, rec, props):
        if not ctx.app.update(record=rec, text=args['text'], mode=mode, url=args.get('url')):
            raise ToolDomainError('upstream_defect', 'DEVONthink did not accept the content update')
    return _Writes(ctx, args, []).each(update)


def _set_custom_metadata(ctx, args):
    if not args['values']:
        raise validation_error('values must not be empty')
    batch = _Writes(ctx, args, [])

    def update(uid, rec, props):
        for key, value in args['values'].items():
            check_cancelled()
            if not ctx.app.add_metadata(value, for_=key, to=rec):
                raise ToolDomainError('upstream_defect', 'DEVONthink did not accept the metadata update')
            batch.commit(uid, key)
    return batch.each(update)


def _set_front_matter(ctx, args):
    ctx.require_dt4('Front matter updates')
    if not args['values']:
        raise validation_error('values must not be empty')

    def update(uid, rec, props):
        kind = props['record_type'] if props and 'record_type' in props else rec.record_type
        if kind != 'markdown':
            raise ToolDomainError('invalid_target', 'Front matter updates require a Markdown record')
        check_cancelled()
        if not ctx.app.update_front_matter(record=rec, values=args['values']):
            raise ToolDomainError('upstream_defect', 'DEVONthink did not accept the front matter update')
    return _Writes(ctx, args, []).each(update)


def _set_reminder(ctx, args):
    reminder = args['reminder']
    if reminder is not None:
        ctx.require_dt4('Adding reminders')
        alarm = resolve_enum(ctx, 'ReminderAlarm', reminder.get('alarm', 'ra00'))
        if alarm.code not in _ALARMS:
            raise validation_error('This reminder alarm is not allowed')
        reminder = {**reminder, 'due_date': _parse_date(reminder['due_date'], 'reminder.due_date'),
                    'alarm': alarm, 'schedule': resolve_enum(ctx, 'ReminderSchedule', reminder['schedule'])}

    def update(uid, rec, props):
        if reminder is None:
            rec.clear_reminder()
        elif is_missing(ctx.app.add_reminder(reminder, to=rec)):
            raise ToolDomainError('upstream_defect', 'DEVONthink did not return a reminder')
    return _Writes(ctx, args, []).each(update)


def _copy_records(ctx, args):
    return _transfer_records(ctx, args, args['mode'])


def _move_records(ctx, args):
    return _transfer_records(ctx, args, 'move')


def _transfer_records(ctx, args, mode):
    db = ctx.resolve_optional_database(args.get('database'))
    uuids = _unique_ids(args['uuids'])
    writes, failures, inputs = [], [], []
    halted = False
    event = mode + ' event'
    target_uuid = args['destination_group_uuid']
    dest = None
    native = type(ctx.app) is DEVONthink
    sources = iter(())
    for i, uuid in enumerate(uuids):
        if native and i % aevent._QUEUE_LIMIT == 0:
            # Batch identity lookups, not authorization: a preceding write can
            # change the source's placements or the destination's visibility.
            try:
                sources = iter(ctx._lookup_uuid_records(uuids[i:i + aevent._QUEUE_LIMIT], db))
            except RequestCancelled:
                break
        try:
            check_cancelled()
            if native:
                rec, _ = ctx._verify_pinned_record(lifecycle._checked_reply(next(sources)), uuid, db)
            else:
                rec = ctx.resolve_record(uuid, db=db)
            if dest is None:
                target = ctx.resolve_destination_group(target_uuid)
            else:
                target, dest = dest, None
                target, props = ctx._verify_pinned_record(target, target_uuid)
                ctx.assert_destination(target, _props=props)
            if lifecycle._is_live_record(target) and lifecycle._spec_id(target) is not None:
                dest = target
            opts = {}
            if 'from_group_uuid' in args:
                source = ctx.resolve_destination_group(args['from_group_uuid'], db=db)
                parents = ctx.filter_visible_records_with_props(rec.parents, fresh=True, fields=('uuid',))
                if not any((p['uuid'] if p else parent.uuid).casefold() == source.uuid.casefold()
                           for parent, p in parents):
                    raise ToolDomainError('invalid_target', 'from_group_uuid must be a visible parent')
                opts['from_'] = source
            check_cancelled()
            # A cross-database move can change identity. A bulk return has no source keys.
            result = getattr(ctx.app, mode)(record=rec, to=target, **opts)
            writes.append(_created_entry(ctx, result, (event,)))
            inputs.append(uuid)
        except RequestCancelled:
            break
        except Exception as exc:
            error = ctx.map_exception(exc)
            failures.append(ItemFailure(uuid, error.code, error.message).to_dict())
            if error.code == 'timeout':
                halted = True
                break
    return _finish_created(ctx, writes, failures, halted, sources=inputs)


def _merge_records(ctx, args):
    uuids = list(dict.fromkeys(args['uuids']))
    if len(uuids) < 2:
        raise validation_error('merge requires at least two distinct UUIDs')
    db = ctx.resolve_optional_database(args.get('database'))
    records, failures = ctx.resolve_records(uuids, db=db)
    if failures:
        return _finish_created(ctx, [], [f.to_dict() for f in failures], any(f.code == 'timeout' for f in failures))
    dest = ctx.resolve_destination_group(args.get('destination_group_uuid'), db=db, default_to_incoming=True)
    check_cancelled()
    rec = ctx.app.merge(records, in_=dest)
    return _finish_created(ctx, [_created_entry(ctx, rec, ('creation event',))], [], False)


def _trash_records(ctx, args):
    outcomes, failures, halted = ctx.trash_records_safely(args['uuids'])
    return ToolOutput(dict(outcomes=outcomes, failed=failures, halted_on_timeout=halted))


def _export_records(ctx, args):
    directory = Path(args['destination_dir'])
    if not directory.is_absolute() or not directory.is_dir():
        raise validation_error('destination_dir must name one existing absolute local directory')
    db = ctx.resolve_optional_database(args.get('database'))
    unique = _unique_ids(args['uuids'])
    succeeded, failed = [], []
    halted = False
    for start in range(0, len(unique), aevent._QUEUE_LIMIT):
        chunk = unique[start:start + aevent._QUEUE_LIMIT]
        pairs, chunk_failures = ctx._resolve_records_with_props(chunk, db=db, _raw_props=ctx._auth_props())
        resolved_by_key = {
            (props['uuid'] if props is not None and 'uuid' in props else rec.uuid).casefold(): (rec, props)
            for rec, props in pairs
        }
        failure_by_uuid = {f.uuid: f for f in chunk_failures}
        for uuid in chunk:
            check_cancelled()
            if uuid in failure_by_uuid:
                f = failure_by_uuid[uuid]
                failed.append(f.to_dict())
                halted = f.code == 'timeout'
            elif (pair := resolved_by_key.get(uuid.casefold())) is not None:
                try:
                    rec, props = pair
                    rec_db = props['database'] if (props is not None and 'database' in props) else rec.database
                    ctx.assert_export_scope(rec_db, rec)
                    check_cancelled()
                    path = ctx.app.export(record=rec, to=args['destination_dir'])
                    if not isinstance(path, str) or not path:
                        raise ToolDomainError('upstream_defect', 'DEVONthink returned no exported path')
                    succeeded.append({'uuid': uuid, 'exported_path': path})
                except Exception as exc:
                    error = ctx.map_exception(exc)
                    failed.append(ItemFailure(uuid, error.code, error.message).to_dict())
                    halted = error.code == 'timeout'
            if halted:
                return ToolOutput(BatchOutcome(succeeded, failed, bool(succeeded and failed), True).to_dict())
    return ToolOutput(BatchOutcome(succeeded, failed, bool(succeeded and failed), halted).to_dict())


_METADATA_VALUE_TYPES = ('text', 'richtext', 'string', 'uuid', 'url', 'crosslink',
                         'date', 'real', 'int', 'bool', 'set', 'countries', 'languages')
_METADATA_FORMATS = ('number', 'percent', 'currency', 'date and time', 'date')
_METADATA_DEF_FIELDS = dict(identifier='MDid', title='DNti', value_type='MDty',
                            format='MDfm', currency='MDcu', values='MDvl')


def _define_custom_metadata(ctx, args):
    ctx.require_dt4('Defining custom metadata')
    identifier = args['identifier'].strip()
    if not identifier:
        raise validation_error('identifier must not be blank')
    check_cancelled()
    raw = ctx.app.define_custom_metadata(
        identifier, as_=args.get('value_type'), title=args.get('title'),
        values=args.get('values'), format=args.get('format'), currency=args.get('currency'))
    definition = None
    if isinstance(raw, dict):
        definition = {key: ctx.normalize_json_value(raw.get(code, raw.get(key)))
                      for key, code in _METADATA_DEF_FIELDS.items()}
    return ToolOutput({'definition': definition})


def _tool(name, title, description, inputs, outputs, handler, *, read_only=False, destructive=False,
          idempotent=False, open_world=False):
    return ToolSpec(name, description, inputs, outputs,
                    ToolAnnotations(title, readOnlyHint=read_only, destructiveHint=destructive,
                                    idempotentHint=read_only or idempotent, openWorldHint=open_world), handler)


_DB = {'database': described(NONEMPTY_STRING, 'Database name or UUID. Supply the database to scope and accelerate batch UUID lookups.')}
_DEST = {'destination_group_uuid': described(NONEMPTY_STRING, 'Destination group UUID; defaults to incoming group.')}
_SCOPE = {**_DB, 'group_uuid': described(NONEMPTY_STRING, 'Scope to this group UUID.')}
_TARGETS = {**_DB, 'uuids': UUID_LIST}
_PAGE = {'fields': _FIELDS, 'offset': NONNEG_INT, 'limit': int_schema(1, 5000)}
_CREATE_ITEM = object_schema({
    'database': described(NONEMPTY_STRING, 'Overrides top-level database.'),
    'destination_group_uuid': described(NONEMPTY_STRING, 'Overrides top-level destination_group_uuid.'),
    **_CREATE_PROPERTIES,
}, 'type')
_CREATE_RECEIPT = {'record_view': RECORD_VIEW_SCHEMA, 'automation': AUTOMATION_SCHEMA}
_IMPORT_MODES = choice_schema('import', 'index')
_CAPTURE_FORMATS = choice_schema(*_CAPTURE_METHODS)
_NULLABLE_STRING = {'type': ['string', 'null']}
_GROUP_NODE_REF = {'$ref': '#/$defs/GroupNode'}
_GROUP_NODE_SCHEMA = object_schema({
    'uuid': NONEMPTY_STRING, 'name': _NULLABLE_STRING, 'record_type': _NULLABLE_STRING,
    'children': array_schema(_GROUP_NODE_REF),
}, 'uuid', 'children')
_LIST_DATABASES_SCHEMA = {
    '$defs': {'GroupNode': _GROUP_NODE_SCHEMA},
    **object_schema({
        'databases': array_schema(object_schema({
            'uuid': NONEMPTY_STRING, 'name': _NULLABLE_STRING,
            'groups': array_schema(_GROUP_NODE_REF),
            'tags': array_schema(STRING),
            'smart_groups': array_schema(OPEN_RECORD_SCHEMA),
        }, 'uuid', 'name')),
        'privacy_mode': STRING,
        'label_names': {**array_schema(_NULLABLE_STRING), 'type': ['array', 'null']},
        'custom_metadata_fields': array_schema(OPEN_OBJECT_SCHEMA),
    }, 'databases', 'privacy_mode', 'label_names'),
}
_RECORD_REF = {'$ref': '#/$defs/Record'}
_RELATIONS_SCHEMA = {
    '$defs': {'Record': OPEN_RECORD_SCHEMA},
    **result_schema(
        uuid=NONEMPTY_STRING,
        **{kind: array_schema(_RECORD_REF) for kind in _RECORD_RELATIONS},
        unlinked_wiki_links=array_schema(STRING),
        capability_notes=array_schema(STRING),
    ),
}

CORE_TOOLS: tuple[ToolSpec, ...] = (
    _tool('dt_list_databases', 'List databases', 'List visible open databases, labels, and optionally groups, tags, smart groups, or metadata definitions.',
          object_schema({'max_depth': described(int_schema(0, 10), 'Group tree depth; 0 omits groups (default 0).'),
                         'include_tags': BOOL, 'include_smart_groups': BOOL, 'include_custom_metadata_fields': BOOL}),
          _LIST_DATABASES_SCHEMA, _list_databases, read_only=True),
    _tool('dt_search_records', 'Search records', _SEARCH_DESCRIPTION,
          object_schema({**_SCOPE, **_PAGE,
                         'query': described(STRING, 'DEVONthink native query string (see tool description for full syntax).'),
                         'sort': described(choice_schema(*_SEARCH_SORTS),
                                           'Result sort order; defaults to score (relevance). Dates and numbers sort descending; text and tags sort ascending.'),
                         'comparison': enum_schema('SearchCompare'), 'exclude_subgroups': BOOL}, 'query'),
          PAGED_RECORDS_SCHEMA, _search_records, read_only=True),
    _tool('dt_list_records', 'List records',
          'Browse visible records in a database or group with optional Apple Event equality/tag filters. '
          'For date ranges, numeric comparisons, OR/NOT, full-text, or sorting, use dt_search_records instead. '
          'Each page re-evaluates the live filter: collect all matching UUIDs across pages before mutating records.',
          object_schema({**_SCOPE, **_PAGE, 'where': _WHERE}), PAGED_RECORDS_SCHEMA, _list_records, read_only=True),
    _tool('dt_lookup_records', 'Look up records',
          'Exact lookup by one attribute: name (display name), location (in-database path such as /Research/Papers), '
          'path (POSIX filesystem path), file (filename component such as report.pdf), url, comment, or content_hash (DT4).',
          object_schema({**_DB, **_PAGE,
                         'by': choice_schema('name', 'url', 'path', 'location', 'file', 'comment', 'content_hash'),
                         'value': NONEMPTY_STRING}, 'by', 'value'), PAGED_RECORDS_SCHEMA, _lookup_records, read_only=True),
    _tool('dt_get_selection', 'Get selection', 'Read selected records, the active record, or the current group.',
          object_schema({**_PAGE, 'scope': described(choice_schema('selected', 'active', 'current_group'),
                                                     'selected (default), active (front record), or current_group.')}),
          PAGED_RECORDS_SCHEMA, _get_selection, read_only=True),
    _tool('dt_get_record_relations', 'Get record relations', 'Read visible references, parents (including tag groups), duplicates, and unlinked wiki links.',
          object_schema({**_DB, 'uuid': NONEMPTY_STRING, 'fields': _FIELDS,
                         'kinds': described(array_schema(choice_schema(*_RELATION_KINDS)), 'Relation kinds to fetch; omit for all.')}, 'uuid'),
          _RELATIONS_SCHEMA, _get_record_relations, read_only=True),
    _tool('dt_create_record', 'Create records', 'Create records (use dt_capture_url or dt_convert_record for webarchive). Match by input index (zero-based); uuid is null when unavailable after rules.',
          object_schema({'database': described(NONEMPTY_STRING, 'Default database name or UUID for items.'),
                         'destination_group_uuid': described(NONEMPTY_STRING, 'Default destination group UUID; defaults to incoming group.'),
                         'items': described(array_schema(_CREATE_ITEM, minimum=1),
                                            'Records to create; per-item database/destination_group_uuid override top-level defaults.')},
                        'items'),
          CREATE_BATCH_SCHEMA, _create_record),
    _tool('dt_create_group_path', 'Create group path', 'Ensure an absolute DEVONthink group path exists.',
          object_schema({**_DB, 'location': described(NONEMPTY_STRING, 'Absolute group path starting with / (e.g. /Research/Papers).')}, 'location'),
          result_schema(created=BOOL, **_CREATE_RECEIPT), _create_group_path, idempotent=True),
    _tool('dt_import_file', 'Import or index a file', 'Import or index one existing absolute local file.',
          object_schema({**_DB, **_DEST, 'path': described(NONEMPTY_STRING, 'Existing absolute local file path.'),
                         'mode': described(_IMPORT_MODES, 'import (copy into database, default) or index (link in place).'),
                         'name': described(NONEMPTY_STRING, 'Override record name (only allowed for mode=import).'),
                         'type': enum_schema('DataType', description='DEVONthink 3 only; rejected on DEVONthink 4.')}, 'path'),
          result_schema(mode=_IMPORT_MODES, **_CREATE_RECEIPT), _import_file),
    _tool('dt_import_attachments', 'Import attachments', 'Import attachments of a visible record in DEVONthink 4.',
          object_schema({**_DB, **_DEST, 'uuid': NONEMPTY_STRING}, 'uuid'), GENERATED_BATCH_SCHEMA, _import_attachments),
    _tool('dt_capture_url', 'Capture URL', 'Capture an HTTP(S) URL as Markdown, PDF, formatted note, or web archive.',
          object_schema({**_DB, **_DEST, 'url': described(NONEMPTY_STRING, 'HTTP(S) URL to capture.'),
                         'format': described(_CAPTURE_FORMATS, 'Output format; default markdown.'),
                         'name': NONEMPTY_STRING, 'readability': BOOL,
                         'paginated': described(BOOL, 'Paginate PDF capture (only for format=pdf).'),
                         'width': described({'type': 'integer', 'minimum': 1}, 'Page width in points (only for format=pdf).')}, 'url'),
          result_schema(format=_CAPTURE_FORMATS, **_CREATE_RECEIPT), _capture_url, open_world=True),
    _tool('dt_update_records', 'Update record properties',
          'Patch properties of explicit UUIDs, not a transaction. A failed item may list committed_fields. '
          'Use dt_set_tags for tags, dt_move_records for placement, dt_update_content for text, '
          'dt_set_custom_metadata, dt_set_front_matter and dt_set_reminder for their respective values.',
          object_schema({**_TARGETS, 'changes': UPDATE_CHANGES_SCHEMA}, 'uuids', 'changes'),
          UPDATE_BATCH_SCHEMA, _update_records, destructive=True),
    _tool('dt_set_tags', 'Set record tags',
          'Add or remove selected tags without replacing the rest, or replace the entire list (empty clears).',
          object_schema({**_TARGETS, 'mode': choice_schema('add', 'remove', 'replace'), 'tags': _TAGS},
                        'uuids', 'mode', 'tags'), UPDATE_BATCH_SCHEMA, _set_tags, destructive=True),
    _tool('dt_move_records', 'Move records',
          'Move to a visible group. Resolve paths with dt_lookup_records by=location. Specify from_group_uuid '
          'to move a particular replicant. Continue with visible destination_uuid, not the original UUID.',
          object_schema({**_TARGETS, 'destination_group_uuid': NONEMPTY_STRING, 'from_group_uuid': NONEMPTY_STRING},
                        'uuids', 'destination_group_uuid'), TRANSFER_BATCH_SCHEMA, _move_records, destructive=True),
    _tool('dt_update_content', 'Edit record text',
          'DT4 text update. Append and insert add text verbatim; retries may duplicate edits.',
          object_schema({**_TARGETS, 'mode': enum_schema('UpdateMode'), 'text': STRING, 'url': STRING},
                        'uuids', 'mode', 'text'), UPDATE_BATCH_SCHEMA, _update_content, destructive=True),
    _tool('dt_set_custom_metadata', 'Merge custom metadata',
          'Write values by metadata identifier, preserving unlisted keys. Check committed_fields on failure.',
          object_schema({**_TARGETS, 'values': OPEN_OBJECT_SCHEMA}, 'uuids', 'values'),
          UPDATE_BATCH_SCHEMA, _set_custom_metadata, destructive=True),
    _tool('dt_set_front_matter', 'Set Markdown front matter',
          'DT4.5+ YAML or MultiMarkdown front matter patch. Null or an empty string removes a key.',
          object_schema({**_TARGETS, 'values': OPEN_OBJECT_SCHEMA}, 'uuids', 'values'),
          UPDATE_BATCH_SCHEMA, _set_front_matter, destructive=True),
    _tool('dt_set_reminder', 'Set or clear a reminder',
          'Set a reminder (DT4) or pass null to clear it.',
          object_schema({**_TARGETS, 'reminder': _REMINDER}, 'uuids', 'reminder'),
          UPDATE_BATCH_SCHEMA, _set_reminder, destructive=True),
    _tool('dt_copy_records', 'Copy records', 'Duplicate or replicate visible records into a destination group.',
          object_schema({**_DB, 'destination_group_uuid': described(NONEMPTY_STRING, 'Destination group UUID.'),
                         'mode': described(choice_schema('duplicate', 'replicate'),
                                           'duplicate (independent copy, cross-DB allowed) or replicate (shared UUID, same DB only).'),
                         'uuids': UUID_LIST},
                        'mode', 'uuids', 'destination_group_uuid'), TRANSFER_BATCH_SCHEMA, _copy_records),
    _tool('dt_merge_records', 'Merge records', 'Merge two or more distinct visible records.',
          object_schema({**_DB, **_DEST, 'uuids': array_schema(NONEMPTY_STRING, minimum=2)}, 'uuids'),
          GENERATED_BATCH_SCHEMA, _merge_records),
    _tool('dt_trash_records', 'Trash records', 'Move visible records to Trash and verify the outcomes.',
          object_schema({'uuids': UUID_LIST}, 'uuids'), TRASH_BATCH_SCHEMA, _trash_records, destructive=True),
    _tool('dt_export_records', 'Export records', 'Export visible records to an existing absolute local directory.',
          object_schema({**_DB, 'uuids': UUID_LIST,
                         'destination_dir': described(NONEMPTY_STRING, 'Existing absolute local directory path.')},
                        'uuids', 'destination_dir'),
          result_schema(succeeded=array_schema(result_schema(uuid=NONEMPTY_STRING, exported_path=NONEMPTY_STRING)),
                        failed=array_schema(ITEM_FAILURE_SCHEMA), partial=BOOL, halted_on_timeout=BOOL),
          _export_records, destructive=True),
    _tool('dt_read_records', 'Read records',
          'Read selected fields from records by UUID. Defaults to 10 summary fields plus plain_text; '
          'pass explicit fields without plain_text for metadata-only batch reads, or set max_text_chars to cap large bodies.',
          object_schema({**_DB, 'uuids': UUID_LIST, 'fields': _READ_FIELDS,
                         'text_offset': described(NONNEG_INT, 'Zero-based Unicode code-point offset per text field. '
                                                  'Continue at next_text_offset until null.'),
                         'max_text_chars': described(int_schema(0, 1_000_000),
                                                     'Max characters per text field (plain_text, source, markdown_source); 0 disables truncation.')},
                        'uuids'),
          result_schema(items=array_schema(OPEN_RECORD_SCHEMA), failed=array_schema(ITEM_FAILURE_SCHEMA),
                        capability_notes=array_schema(STRING)), _read_records, read_only=True),
    _tool('dt_define_custom_metadata', 'Define custom metadata',
          'Define or update an enabled custom metadata field in DEVONthink 4.5+ Settings > Data.',
          object_schema({
              'identifier': described(NONEMPTY_STRING, 'Field identifier (lowercase alphanumeric; required).'),
              'value_type': described(choice_schema(*_METADATA_VALUE_TYPES),
                                      'Value type (required for a new field; existing field type cannot change).'),
              'title': described(NONEMPTY_STRING, 'Displayed field name; defaults to capitalized identifier.'),
              'values': described(array_schema(STRING),
                                  'Allowed choices for set fields or suggestions for string fields ([] clears).'),
              'format': described(choice_schema(*_METADATA_FORMATS),
                                  'Format for int/real (number|percent|currency) or date (date and time|date).'),
              'currency': described(STRING, 'Currency symbol for format=currency (empty string uses system currency).'),
          }, 'identifier'),
          result_schema(definition={
              **object_schema({
                  'identifier': _NULLABLE_STRING, 'title': _NULLABLE_STRING, 'value_type': _NULLABLE_STRING,
                  'format': _NULLABLE_STRING, 'currency': _NULLABLE_STRING,
                  'values': {**array_schema(_NULLABLE_STRING), 'type': ['array', 'null']},
              }, *_METADATA_DEF_FIELDS),
              'type': ['object', 'null'],
          }),
          _define_custom_metadata, destructive=True),
)
