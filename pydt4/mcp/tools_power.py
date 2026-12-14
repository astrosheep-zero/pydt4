"""Sheets, installed automation, and scoped DEVONthink UI tools."""
from __future__ import annotations

from base64 import b64encode
from pathlib import Path
import plistlib

from pydt4.aevent import AppleEventError, AppleEventObjectNotFoundError
from pydt4.config import SCRIPT_HANDLERS, resolve_script_entrypoint
from pydt4.models import Record
from pydt4.sdef import UnsupportedFeatureError
from pydt4.urls import ITEM_SCHEME

from .context import (AutomationOutcome, BatchOutcome, ItemFailure, check_cancelled, enum_code,
                      is_group_capable, is_missing, uncancelled_scope)
from .schema import (AUTOMATION_SCHEMA, BOOL, ITEM_FAILURE_SCHEMA, NONEMPTY_STRING, NONNEG_INT,
                     NULLABLE_RECORD_VIEW_SCHEMA, OK_SCHEMA, OPEN_OBJECT_SCHEMA, RECORD_VIEW_SCHEMA,
                     STRING, UUID_LIST, ToolAnnotations, ToolDomainError, ToolOutput, ToolSpec,
                     array_schema, choice_schema, described, enum_schema, int_schema, object_schema,
                     resolve_enum, result_schema, validation_error)


_NOT_APPLICABLE = AutomationOutcome('disabled', 'not_applicable', 0)


def _sheet(ctx, uuid):
    rec = ctx.resolve_record(uuid)
    if rec.record_type != 'sheet':
        raise ToolDomainError('invalid_target', 'Target must be a sheet')
    return rec


def _column(args):
    if 'column_name' in args and 'column_index' in args:
        raise validation_error('column_name and column_index are mutually exclusive')
    if 'column_name' in args:
        return args['column_name']
    if 'column_index' in args:
        return int(args['column_index'])
    return None


def _read_sheet(ctx, args):
    column = _column(args)
    rec = _sheet(ctx, args['uuid'])
    check_cancelled()
    columns = rec.columns
    columns = [] if is_missing(columns) else columns

    def text(value):
        normalized = ctx.normalize_json_value(value)
        return '' if normalized is None else str(normalized)

    columns = [text(name) for name in columns]
    index = None
    if isinstance(column, str):
        if column not in columns:
            raise validation_error('Unknown column_name')
        index = columns.index(column)
    elif column is not None:
        if column > len(columns):
            raise validation_error('column_index is out of range')
        index = column - 1
    if index is not None:
        columns = [columns[index]]
    if 'row' in args and index is not None and ctx.app.terminology.name == 'dt4':
        row = int(args['row'])
        check_cancelled()
        value = ctx.app.get_cell(target=rec, column=column, row=row)
        if not is_missing(value):
            cell = text(value)
            return ToolOutput(dict(columns=columns, rows=[[cell]], total_rows=None, cell=cell))
    cells = rec.cells
    cells = [] if is_missing(cells) else cells
    total = len(cells)
    cell = None
    if 'row' in args:
        row = int(args['row'])
        if row > total:
            raise validation_error('row is out of range')
        selected = [cells[row - 1]]
        if index is not None:
            value = selected[0][index] if index < len(selected[0]) else None
            cell = text(value)
            return ToolOutput(dict(columns=columns, rows=[[cell]], total_rows=total, cell=cell))
    else:
        offset, limit = int(args.get('offset', 0)), int(args.get('limit', 500))
        selected = cells[offset:offset + limit]
    rows = ([[text(row[index]) if index < len(row) else ''] for row in selected] if index is not None
            else [[text(value) for value in row] for row in selected])
    return ToolOutput(dict(columns=columns, rows=rows, total_rows=total, cell=cell))


def _edit_sheet(ctx, args):
    ctx.require_dt4('Sheet mutations')
    op = args['op']
    required, optional = {'set_cell': ({'row', 'to'}, {'column_name', 'column_index'}),
                          'add_row': ({'cells'}, set()), 'delete_row': ({'position'}, set())}[op]
    supplied = args.keys() - {'op', 'uuid'}
    if not required <= supplied <= required | optional:
        raise validation_error(f'Unexpected or missing parameters for {op}')
    column = _column(args)
    if op == 'set_cell' and column is None:
        raise validation_error('set_cell requires column_name or column_index')
    rec = _sheet(ctx, args['uuid'])
    check_cancelled()
    if op == 'set_cell':
        ok = ctx.app.set_cell(target=rec, column=column, row=int(args['row']), to=args['to'])
    elif op == 'add_row':
        ok = ctx.app.add_row(target=rec, cells=args['cells'])
    else:
        ok = ctx.app.delete_row(target=rec, position=int(args['position']))
    return ToolOutput({'ok': ok is True})


def _check_interactive(args, interactive):
    if interactive is True and not args.get('allow_interactive', False):
        raise ToolDomainError('interactive_blocked', 'Automation may open a modal dialog; allow_interactive is required')


def _preflight_named(args, name, entries):
    matches = [entry for entry in entries if entry['name'] == name]
    # Name is all the Apple Event accepts: even a disabled duplicate is ambiguous.
    if len(matches) != 1 or matches[0]['effective_enabled'] is not True:
        raise ToolDomainError('invalid_target', 'Name must identify one unambiguous, enabled configuration')
    entry = matches[0]
    if entry['risk_known'] is not True and not args.get('allow_unknown_risk', False):
        raise ToolDomainError('interactive_blocked', 'Automation risk is unknown; allow_unknown_risk is required')
    _check_interactive(args, entry['flags']['interactive'])


def _project_script_result(ctx, value):
    """Authorize object specifiers before passing the payload to the shared JSON normalizer."""
    if isinstance(value, Record):
        pairs = ctx.filter_visible_records_with_props([value], fresh=True)
        if not pairs:
            return None
        rec, props = pairs[0]
        dto = ctx.serialize_record(rec, _verified=True, _props=props)
        return dto
    if isinstance(value, (list, tuple)):
        items = []
        for item in value:
            projected = _project_script_result(ctx, item)
            if projected is not None or not isinstance(item, Record):
                items.append(projected)
        return items
    if isinstance(value, dict):
        return {key: _project_script_result(ctx, item) for key, item in value.items()}
    return value


def _script_call(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except ValueError:
        raise validation_error('Invalid installed automation path, scope, or arguments') from None


def _rule_entries(ctx, entries):
    projected = []
    for entry in entries:
        if 'action_details' in entry:
            details = [dict(detail) for detail in entry['action_details']]
            for detail in details:
                for key in ('text', 'identifier'):
                    if key in detail and not isinstance(detail[key], str):
                        payload = plistlib.dumps(detail[key], fmt=plistlib.FMT_BINARY)
                        detail[key] = 'bplist-base64:' + b64encode(payload).decode('ascii')
            entry = {**entry, 'action_details': details}
        projected.append(entry)
    return ctx.normalize_json_value(projected)


def _list_automation(ctx, args):
    kinds = args.get('kinds', _AUTOMATION_KINDS)
    data = {key: [] for key in (*_AUTOMATION_KINDS, 'capability_notes')}
    options = {'include_disabled': args.get('include_disabled', False), 'include_details': args.get('include_details', False)}
    if 'rules' in kinds:
        data['rules'] = _rule_entries(ctx, ctx.app.smart_rules(**options))
    if 'batch_configurations' in kinds:
        if ctx.app.terminology.name == 'dt3':
            data['capability_notes'].append('batch_configurations is unavailable on DEVONthink 3')
        else:
            data['batch_configurations'] = _rule_entries(ctx, ctx.app.batch_configurations(**options))
    inventory_kinds = {'scripts', 'templates'} & set(kinds)
    if inventory_kinds:
        inventory = ctx.app.automation_inventory(include_bundled_scripts=args.get('include_bundled_scripts', True))
        for key in inventory_kinds:
            data[key] = inventory[key]
    if 'imprinters' in kinds:
        try:
            data['imprinters'] = ctx.normalize_json_value(ctx.app.imprinter_configuration_names()) or []
        except AppleEventError as exc:
            if exc.code != -4:
                raise
            data['capability_notes'].append('imprinters is unavailable on the active DEVONthink edition')
    if 'chat_skills' in kinds:
        if ctx.app.terminology.name == 'dt3':
            data['capability_notes'].append('chat_skills is unavailable on DEVONthink 3')
        else:
            skills_fn = getattr(ctx.app, 'chat_skills', None)
            data['chat_skills'] = (
                ctx.normalize_json_value(skills_fn(include_disabled=args.get('include_disabled', False)))
                if skills_fn is not None else []
            )
    return ToolOutput(data)


def _run_automation(ctx, args):
    app, kind, target = ctx.app, args['kind'], args['target']
    if kind == 'event':
        trigger = resolve_enum(ctx, 'RuleEvent', target)
        if trigger.code == 'rv00':
            raise validation_error('A concrete rule event is required')
        execute = lambda rec: app.dispatch_rule_event(rec, trigger)
    else:
        if not target.strip():
            raise validation_error('Automation name must not be blank')
        if kind == 'rule':
            entries = app.smart_rules(include_disabled=True)
            execute = lambda rec: app.perform_rule(name=target, record=rec)
        else:
            ctx.require_dt4('Batch configurations')
            entries = app.batch_configurations(include_disabled=True)
            execute = lambda rec: app.perform_batch_configuration(target, record=rec)
        _preflight_named(args, target, entries)

    results, failures, errors = [], [], []
    attempted, halted = 0, False
    for uuid in dict.fromkeys(args['uuids']):
        check_cancelled()
        try:
            rec = ctx.resolve_record(uuid)
            check_cancelled()
            attempted += 1
            try:
                results.append((uuid, execute(rec)))
            finally:
                ctx.invalidate_visibility()
        except Exception as exc:
            error = ctx.map_exception(exc)
            failures.append(ItemFailure(uuid, error.code, error.message).to_dict())
            errors.append(error.to_dict())
            if error.code == 'timeout':
                halted = True
                break
    # A later action can hide a specifier returned by an earlier one.
    items = [{'uuid': uuid, 'result': ctx.normalize_json_value(_project_script_result(ctx, result))}
             for uuid, result in results]
    status = 'timed_out_unknown' if halted else 'partial_error' if errors else 'submitted_or_no_match'
    outcome = AutomationOutcome('explicit', status, attempted, errors=tuple(errors))
    batch = BatchOutcome(items, failures, bool(items and failures), halted)
    return ToolOutput({**batch.to_dict(), 'automation': outcome.to_dict()})


def _inspect_script(ctx, args):
    kind = args.get('kind', 'script')
    scope = args.get('scope', 'templates' if kind == 'template' else 'user_scripts')
    if (kind == 'template') != (scope == 'templates'):
        raise validation_error('Scope must match the installed automation kind')
    info = _script_call(ctx.app.inspect_automation_script, args['relative_path'], kind=kind, scope=scope)
    return ToolOutput(ctx.normalize_json_value(info))


def _run_script(ctx, args):
    app, relative = ctx.app, args['relative_path']
    scope = args.get('scope', 'user_scripts')
    info = _script_call(app.inspect_automation_script, relative, kind='script', scope=scope)
    _check_interactive(args, info['interactive_ui'])
    entry = _script_call(resolve_script_entrypoint, relative, info['handlers'], args.get('entrypoint', 'auto'))
    uuids = list(dict.fromkeys(args.get('uuids', ())))
    pinned = []
    if entry == 'run':
        if uuids:
            raise validation_error('The run handler does not take records')
        if not ctx.include_excluded:
            ctx.assert_all_open_databases_visible()
    elif uuids:
        records, failed = ctx.resolve_records(uuids)
        if failed:
            raise ToolDomainError(failed[0].code, failed[0].message,
                                  details={'failed': [item.to_dict() for item in failed]})
        pinned = [(uuid, rec, True) for uuid, rec in zip(uuids, records)]
    if entry != 'script_output' and 'script_input' in args:
        raise validation_error('script_input is only accepted by script_output')
    check_cancelled()
    try:
        value = _script_call(app.run_automation_script, relative, scope=scope, entrypoint=entry,
                             record_uuids=uuids, script_input=args.get('script_input'))
    except UnsupportedFeatureError as exc:
        raise ToolDomainError('invalid_target', 'Only AppleScript execution is supported') from exc
    views = [{'uuid': uuid, **view.to_dict()} for (uuid, _, _), view in zip(pinned, ctx.post_mutation_views(pinned))]
    value = ctx.normalize_json_value(_project_script_result(ctx, value))
    return ToolOutput({'result': value, 'records': views})


def _import_template(ctx, args):
    app, relative = ctx.app, args['template_path']
    dest = ctx.resolve_destination_group(args['destination_group_uuid'])
    path = _script_call(app.resolve_automation_path, 'template', relative)
    scripted = path.suffix.lower() == '.templatescriptd'
    if scripted:
        info = _script_call(app.inspect_automation_script, relative, kind='template')
        _check_interactive(args, info['interactive_ui'])
        if not ctx.include_excluded:
            ctx.assert_all_open_databases_visible()
    check_cancelled()
    result = _script_call(app.instantiate_template, relative, to=dest)
    kind = 'scripted_template' if scripted else 'static_template'
    if result['kind'] != kind:
        raise ToolDomainError('upstream_defect', 'Template kind changed during instantiation')
    if scripted:
        value = ctx.normalize_json_value(_project_script_result(ctx, result['script_result']))
        return ToolOutput(dict(kind=kind, record_view=None, automation=_NOT_APPLICABLE.to_dict(), result=value))
    rec = result['record']
    if is_missing(rec):
        raise ToolDomainError('upstream_defect', 'DEVONthink returned no imported record')
    uuid = rec.uuid
    group = rec.record_type == 'smart group' or is_group_capable(rec)
    automation = ctx.dispatch_after_write([] if group else [(uuid, ('rv02',))], live={uuid: rec})
    view, = ctx.post_mutation_views([(uuid, rec, False)])
    return ToolOutput(dict(kind=kind, record_view=view.to_dict(), automation=automation.to_dict(), result=None))


def _chat_research(ctx, args):
    ctx.require_dt4('Chat research')
    sources = list(dict.fromkeys(args.get('sources', _RESEARCH_SOURCES)))
    if 'databases' in sources:
        ctx.assert_no_excluded_content_in_open_databases()
    check_cancelled()
    hits = ctx.app.perform_chat_research(args['query'], sources=[_RESEARCH_SOURCES[key] for key in sources],
                                         maximum_results=int(args.get('maximum_results', 10)))
    result = []
    limit = int(args.get('max_chars_per_hit', 2000))
    for hit in [] if is_missing(hits) else hits:
        check_cancelled()
        row = {key: hit.get(code) if isinstance(hit.get(code), str) else None for key, code in _RESEARCH_FIELDS.items()}
        if row['url'] and row['url'].lstrip().lower().startswith(ITEM_SCHEME):
            try:
                ctx.check_url_visibility(row['url'])
            except ToolDomainError as exc:
                if exc.code in {'not_found', 'privacy_excluded'}:
                    continue
                raise
        row['truncated'] = False
        for key in ('abstract', 'text'):
            if limit and row[key] is not None and len(row[key]) > limit:
                row[key] = row[key][:limit]
                row['truncated'] = True
        result.append(row)
    return ToolOutput({'hits': result})


def _list_chat_models(ctx, args):
    app = ctx.app
    ctx.require_dt4('Chat models')
    current_engine, current_model = app.current_chat_engine, app.current_chat_model
    engine = resolve_enum(ctx, 'ChatEngine', args['engine']) if 'engine' in args else current_engine
    engines = []
    if not is_missing(engine):
        models = app.get_chat_models_for_engine(engine)
        models = [] if is_missing(models) else models
        entry = {'engine': enum_code(engine), 'models': models}
        if args.get('include_capabilities'):
            entry['capabilities'] = []
            for model in models:
                check_cancelled()
                raw = app.get_chat_capabilities_for_engine(engine, model=model)
                raw = {} if is_missing(raw) else raw
                capabilities = {key: ctx.normalize_json_value(raw.get(code)) for key, code in _CHAT_FIELDS.items()}
                entry['capabilities'].append(dict(model=model, **capabilities))
        engines.append(entry)
    return ToolOutput(dict(current_engine=ctx.normalize_json_value(current_engine),
                           current_model=ctx.normalize_json_value(current_model), engines=engines))


def _list_reading_list(ctx, args):
    items = []
    reading_list = ctx.app.reading_list
    entries = [] if is_missing(reading_list) else reading_list
    dirty_dbs = ctx.databases_with_excluded_content() if entries else []
    for item in entries:
        check_cancelled()
        url = item.get('pURL', item.get('url'))
        if not isinstance(url, str) or not url:
            continue
        try:
            ctx.check_url_visibility(url, _dbs=dirty_dbs)
        except ToolDomainError as exc:
            if exc.code in {'not_found', 'privacy_excluded'}:
                continue
            raise
        items.append(item)
    return ToolOutput({'items': ctx.normalize_json_value(items)})


def _add_to_reading_list(ctx, args):
    if ('uuid' in args) == ('url' in args):
        raise validation_error('Supply either uuid or url')
    if 'uuid' in args:
        target = {'record': ctx.resolve_record(args['uuid'])}
    else:
        ctx.check_url_visibility(args['url'])
        target = {'url': args['url']}
    check_cancelled()
    ok = ctx.app.add_item_to_reading_list(**target, title=args.get('title'))
    return ToolOutput({'ok': ok is True})


def _refresh_record(ctx, args):
    rec = ctx.resolve_record(args['uuid'])
    check_cancelled()
    return ToolOutput({'ok': ctx.app.refresh_record(record=rec) is True})


def _verify_database(ctx, args):
    mode = args.get('mode', 'quick')
    db = ctx.resolve_database(args.get('database'), fresh=True)
    verify = ctx.app.verify_database if mode == 'quick' else ctx.app.verify_data_integrity
    return ToolOutput(dict(database_uuid=db.uuid, mode=mode, invalid_count=int(verify(database=db))))


def _maintain_database(ctx, args):
    app, op = ctx.app, args['op']
    if ('to' in args) != (op == 'compress'):
        raise validation_error('to is required for compress and forbidden for other operations')
    if 'to' in args and not Path(args['to']).is_absolute():
        raise validation_error('to must be an absolute local path')
    if 'uuid' in args:
        if op != 'synchronize' or 'database' in args:
            raise validation_error('uuid is only accepted for synchronize without database')
        rec = ctx.resolve_record(args['uuid'])
        check_cancelled()
        return ToolOutput({'ok': app.synchronize(record=rec) is True})
    db = ctx.resolve_database(args.get('database'), fresh=True)
    check_cancelled()
    if op == 'compress':
        ctx.assert_export_scope(db, db.root, entire_database=True)
        check_cancelled()
        ok = app.compress_database(database=db, to=args['to'])
    elif op == 'optimize':
        ok = app.optimize_database(database=db)
    else:
        ok = app.synchronize(database=db)
    return ToolOutput({'ok': ok is True})


def _manage_indexed_files(ctx, args):
    to_indexed = args['op'] == 'deconsolidate'
    if 'to' in args:
        if not to_indexed:
            raise validation_error('to is only accepted for deconsolidate')
        if not Path(args['to']).is_absolute():
            raise validation_error('to must be an absolute local path')
    uuid = args['uuid']
    rec = ctx.resolve_record(uuid)
    before = rec.indexed
    check_cancelled()
    ok = (ctx.app.deconsolidate(record=rec, to=args.get('to')) if to_indexed else ctx.app.consolidate(record=rec)) is True
    transitioned = False
    if ok and before is (not to_indexed):
        try:
            with uncancelled_scope():
                transitioned = ctx.resolve_record(uuid).indexed is to_indexed
        except ToolDomainError as exc:
            if exc.code not in {'not_found', 'privacy_excluded'}:
                raise
    event = 'rv09' if to_indexed else 'rv08'
    outcome = ctx.dispatch_after_write([(uuid, (event,))] if transitioned else [])
    return ToolOutput({'ok': ok, 'transitioned': transitioned, 'automation': outcome.to_dict()})


def _open_in_ui(ctx, args):
    app, target = ctx.app, args['target']
    required, optional = {'window': ({'uuid'}, {'force'}), 'tab': ({'uuid'}, set()),
                          'search': (set(), {'query', 'comparison', 'exclude_subgroups'}),
                          'workspace': ({'name'}, set())}[target]
    if not required <= args.keys() - {'target'} <= required | optional:
        raise validation_error(f'Unexpected or missing parameters for {target}')
    if target == 'search':
        ctx.require_dt4('Search UI')
        comparison = resolve_enum(ctx, 'SearchCompare', args['comparison']) if 'comparison' in args else None
        ctx.assert_no_excluded_content_in_open_databases()
        check_cancelled()
        ok = app.show_search(args.get('query'), comparison=comparison, exclude_subgroups=args.get('exclude_subgroups')) is True
    elif target == 'workspace':
        ctx.assert_no_excluded_content_in_open_databases()
        check_cancelled()
        try:
            ok = app.load_workspace(args['name']) is True
        except AppleEventObjectNotFoundError as exc:
            raise ToolDomainError('not_found', f"Workspace {args['name']!r} was not found") from exc
    else:
        rec = ctx.resolve_record(args['uuid'])
        check_cancelled()
        opened = app.open_window(record=rec, force=args.get('force')) if target == 'window' else app.open_tab(record=rec)
        ok = not is_missing(opened)
    return ToolOutput({'ok': ok})


def _list_workspaces(ctx, args):
    return ToolOutput({'workspaces': ctx.normalize_json_value(ctx.app.workspaces) or []})


def _manage_workspace(ctx, args):
    command = ctx.app.save_workspace if args['op'] == 'save' else ctx.app.delete_workspace
    check_cancelled()
    return ToolOutput({'ok': command(args['name']) is True})


_UUID = {'uuid': NONEMPTY_STRING}
_DB = {'database': described(NONEMPTY_STRING, 'Database name or UUID; defaults to current database.')}
_ROW = int_schema(1, 2**31 - 1)
_CELL = {'row': described(_ROW, '1-based row number.'),
         'column_name': described(NONEMPTY_STRING, 'Column header name (mutually exclusive with column_index).'),
         'column_index': described(_ROW, '1-based column index (mutually exclusive with column_name).')}
_NULLABLE_STRING = {'type': ['string', 'null']}
_SCRIPT_SCOPE = choice_schema('user_scripts', 'bundled_scripts')
_AUTOMATION_KINDS = ('rules', 'batch_configurations', 'scripts', 'templates', 'imprinters', 'chat_skills')
_RESEARCH_SOURCES = {'databases': 'databases', 'web': 'web', 'wikipedia': 'Wikipedia', 'arxiv': 'arXiv', 'pubmed': 'PubMed'}
_RESEARCH_FIELDS = dict(title='DNti', url='pURL', authors='CHat', abstract='CHas', text='DNtc')
_CHAT_FIELDS = dict(context_window='CHcw', vision='CHvi', thinking='DTtn', tool_calls='DTtl', deep_search='CHds')
_CHAT_CAPABILITIES = result_schema(model=STRING, context_window={'type': ['integer', 'null']},
                                   **dict.fromkeys(('vision', 'thinking', 'tool_calls', 'deep_search'),
                                                   {'type': ['boolean', 'null']}))
_CHAT_ENGINE_MODELS = object_schema(dict(engine=STRING, models=array_schema(STRING),
                                        capabilities=array_schema(_CHAT_CAPABILITIES)), 'engine', 'models')
_VERIFY_MODE = choice_schema('quick', 'integrity')
_READ = dict(readOnlyHint=True, idempotentHint=True)
_WRITE = dict(destructiveHint=True, openWorldHint=True)

_RULE_SUMMARY_SCHEMA = {
    'type': 'object',
    'properties': {'name': STRING, 'effective_enabled': BOOL},
    'required': ['name'],
    'additionalProperties': {},
}
_SCRIPT_SUMMARY_SCHEMA = {
    'type': 'object',
    'properties': {'relative_path': NONEMPTY_STRING, 'scope': _SCRIPT_SCOPE},
    'required': ['relative_path', 'scope'],
    'additionalProperties': {},
}
_TEMPLATE_SUMMARY_SCHEMA = {
    'type': 'object',
    'properties': {'relative_path': NONEMPTY_STRING, 'kind': choice_schema('static_template', 'scripted_template')},
    'required': ['relative_path'],
    'additionalProperties': {},
}
_CHAT_SKILL_SUMMARY_SCHEMA = object_schema({
    'name': STRING, 'keyword': STRING, 'summary': STRING, 'kind': STRING,
    'enabled': BOOL, 'confirm': BOOL, 'scriptable': BOOL, 'scope': STRING, 'tools': STRING,
}, 'name', 'enabled', 'confirm', 'scriptable')
_LIST_AUTOMATION_SCHEMA = result_schema(
    rules=array_schema(_RULE_SUMMARY_SCHEMA),
    batch_configurations=array_schema(_RULE_SUMMARY_SCHEMA),
    scripts=array_schema(_SCRIPT_SUMMARY_SCHEMA),
    templates=array_schema(_TEMPLATE_SUMMARY_SCHEMA),
    imprinters=array_schema(STRING),
    chat_skills=array_schema(_CHAT_SKILL_SUMMARY_SCHEMA),
    capability_notes=array_schema(STRING),
)

POWER_TOOLS = (
    ToolSpec('dt_list_automation',
             'List installed Smart Rules, batch configurations, scripts, templates, imprinters, and DT4 chat skills.',
             object_schema(dict(
                 kinds=described(array_schema(choice_schema(*_AUTOMATION_KINDS)), 'Categories to list; omit for all.'),
                 include_disabled=BOOL,
                 include_details=described(BOOL, 'Include decoded rule action parameters.'),
                 include_bundled_scripts=BOOL)),
             _LIST_AUTOMATION_SCHEMA, ToolAnnotations('List automation', **_READ), _list_automation),
    ToolSpec('dt_run_automation', 'Run a named rule, batch configuration or event on visible records. Named runs may bypass configured search predicates and location limits.',
             object_schema(dict(
                 kind=choice_schema('rule', 'batch', 'event'),
                 target=described(NONEMPTY_STRING, 'Installed rule name, batch configuration name, or RuleEvent trigger (for kind=event).'),
                 uuids=UUID_LIST,
                 allow_unknown_risk=described(BOOL, 'Allow rules with unknown or undecodable action opcodes.'),
                 allow_interactive=described(BOOL, 'Allow rules that show UI dialogs or alerts.')), 'kind', 'target', 'uuids'),
             result_schema(succeeded=array_schema(result_schema(uuid=NONEMPTY_STRING, result={})),
                           failed=array_schema(ITEM_FAILURE_SCHEMA), partial=BOOL, halted_on_timeout=BOOL, automation=AUTOMATION_SCHEMA),
             ToolAnnotations('Run automation', **_WRITE), _run_automation),
    ToolSpec('dt_run_script', 'Execute an installed AppleScript using a specific entrypoint.',
             object_schema(dict(
                 relative_path=described(NONEMPTY_STRING, 'Relative path from dt_list_automation scripts[].relative_path.'),
                 scope=described(_SCRIPT_SCOPE, 'user_scripts (default) or bundled_scripts.'),
                 entrypoint=described(choice_schema('auto', *SCRIPT_HANDLERS), 'AppleScript handler to invoke; default auto.'),
                 uuids=UUID_LIST,
                 script_input=described({}, 'Optional input passed to script_output handler.'),
                 allow_interactive=BOOL), 'relative_path'),
             result_schema(result={}, records=array_schema(result_schema(uuid=NONEMPTY_STRING, **RECORD_VIEW_SCHEMA['properties']))),
             ToolAnnotations('Run script', **_WRITE), _run_script),
    ToolSpec('dt_import_template', 'Import an installed static template or run a scripted template.',
             object_schema(dict(
                 template_path=described(NONEMPTY_STRING, 'Relative path from dt_list_automation templates[].relative_path.'),
                 destination_group_uuid=described(NONEMPTY_STRING, 'Destination group UUID.'),
                 allow_interactive=BOOL), 'template_path', 'destination_group_uuid'),
             result_schema(kind=choice_schema('static_template', 'scripted_template'), record_view=NULLABLE_RECORD_VIEW_SCHEMA,
                           automation=AUTOMATION_SCHEMA, result={}),
             ToolAnnotations('Import template', **_WRITE), _import_template),
    ToolSpec('dt_chat_research', 'Research a query using allowed DEVONthink and external sources.',
             object_schema(dict(
                 query=NONEMPTY_STRING,
                 sources=described(array_schema(choice_schema(*_RESEARCH_SOURCES), minimum=1),
                                   'Sources to search; databases requires no excluded items in open DBs.'),
                 maximum_results=int_schema(1, 100),
                 max_chars_per_hit=described(int_schema(0, 50000), 'Max characters per hit text/abstract (default 2000).')), 'query'),
             result_schema(hits=array_schema(result_schema(**dict.fromkeys(_RESEARCH_FIELDS, _NULLABLE_STRING), truncated=BOOL))),
             ToolAnnotations('Chat research', readOnlyHint=True, openWorldHint=True), _chat_research),
    ToolSpec('dt_list_chat_models', 'List models for a chat engine and optionally their capabilities.',
             object_schema(dict(engine=enum_schema('ChatEngine'), include_capabilities=BOOL)),
             result_schema(current_engine=_NULLABLE_STRING, current_model=_NULLABLE_STRING,
                           engines=array_schema(_CHAT_ENGINE_MODELS)),
             ToolAnnotations('List chat models', **_READ), _list_chat_models),
    ToolSpec('dt_read_sheet', 'Read a sheet page, row, column or cell using one-based addresses.',
             object_schema({**_UUID, **_CELL, 'offset': NONNEG_INT, 'limit': int_schema(1, 5000)}, 'uuid'),
             result_schema(columns=array_schema(STRING), rows=array_schema(array_schema(STRING)),
                           total_rows={'type': ['integer', 'null']}, cell=_NULLABLE_STRING),
             ToolAnnotations('Read sheet', **_READ), _read_sheet),
    ToolSpec('dt_verify_database', 'Check a visible database or verify its data integrity.',
             object_schema({**_DB, 'mode': _VERIFY_MODE}),
             result_schema(database_uuid=NONEMPTY_STRING, mode=_VERIFY_MODE, invalid_count=NONNEG_INT),
             ToolAnnotations('Verify database', **_READ), _verify_database),
    ToolSpec('dt_inspect_script', 'Read the source and entrypoints of an installed script or scripted template.',
             object_schema(dict(
                 relative_path=described(NONEMPTY_STRING, 'Relative path from dt_list_automation.'),
                 kind=choice_schema('script', 'template'),
                 scope=choice_schema('user_scripts', 'bundled_scripts', 'templates')), 'relative_path'),
             result_schema(source=STRING, handlers=array_schema(STRING), interactive_ui=BOOL),
             ToolAnnotations('Inspect script', **_READ), _inspect_script),
    ToolSpec('dt_edit_sheet', 'Set a cell, append a row, or delete a row of a visible sheet.',
             object_schema({
                 **_UUID, **_CELL,
                 'op': described(choice_schema('set_cell', 'add_row', 'delete_row'),
                                 'set_cell (needs row, to, column_name|column_index), add_row (needs cells), or delete_row (needs position).'),
                 'to': described(STRING, 'New cell value (for set_cell).'),
                 'cells': described(array_schema(STRING, minimum=1), 'Row cell values in column order (for add_row).'),
                 'position': described(_ROW, '1-based row number to delete (for delete_row).'),
             }, 'op', 'uuid'),
             OK_SCHEMA, ToolAnnotations('Edit sheet', destructiveHint=True), _edit_sheet),
    ToolSpec('dt_list_reading_list', 'List reading-list entries whose URLs are visible.',
             object_schema({}), result_schema(items=array_schema(OPEN_OBJECT_SCHEMA)),
             ToolAnnotations('List reading list', **_READ), _list_reading_list),
    ToolSpec('dt_add_to_reading_list', 'Add a visible record or URL to the reading list.',
             object_schema({'uuid': described(NONEMPTY_STRING, 'Record UUID (mutually exclusive with url).'),
                            'url': described(NONEMPTY_STRING, 'URL to add (mutually exclusive with uuid).'),
                            'title': STRING}),
             OK_SCHEMA, ToolAnnotations('Add to reading list'), _add_to_reading_list),
    ToolSpec('dt_refresh_record', 'Refresh the feed or bookmark content of a record.', object_schema(_UUID, 'uuid'),
             OK_SCHEMA, ToolAnnotations('Refresh record', **_WRITE), _refresh_record),
    ToolSpec('dt_maintain_database', 'Synchronize, optimize, or compress a database.',
             object_schema({
                 **_DB,
                 'uuid': described(NONEMPTY_STRING, 'Single record UUID (only for op=synchronize without database).'),
                 'op': described(choice_schema('synchronize', 'optimize', 'compress'),
                                 'synchronize (database or uuid), optimize (database), or compress (database + to).'),
                 'to': described(NONEMPTY_STRING, 'Destination archive file path (required for op=compress, forbidden otherwise).'),
             }, 'op'),
             OK_SCHEMA, ToolAnnotations('Maintain database', **_WRITE), _maintain_database),
    ToolSpec('dt_manage_indexed_files', 'Consolidate or deconsolidate the file behind a record.',
             object_schema({
                 **_UUID,
                 'op': described(choice_schema('consolidate', 'deconsolidate'),
                                 'consolidate (move into database) or deconsolidate (move out to filesystem).'),
                 'to': described(NONEMPTY_STRING, 'Optional destination local path (only for op=deconsolidate).'),
             }, 'op', 'uuid'),
             result_schema(ok=BOOL, transitioned=BOOL, automation=AUTOMATION_SCHEMA),
             ToolAnnotations('Manage indexed files', destructiveHint=True), _manage_indexed_files),
    ToolSpec('dt_open_in_ui', 'Open a record window or tab, a search, or an existing workspace.',
             object_schema({
                 'uuid': described(NONEMPTY_STRING, 'Record UUID (for target=window or tab).'),
                 'target': described(choice_schema('window', 'tab', 'search', 'workspace'),
                                     'window (uuid, opt force), tab (uuid), search (opt query/comparison/exclude_subgroups), or workspace (name).'),
                 'force': described(BOOL, 'Open a new window even if already open (for target=window).'),
                 'query': described(STRING, 'Search query (for target=search).'),
                 'comparison': enum_schema('SearchCompare'),
                 'exclude_subgroups': BOOL,
                 'name': described(NONEMPTY_STRING, 'Saved workspace name (for target=workspace).'),
             }, 'target'),
             OK_SCHEMA, ToolAnnotations('Open in UI'), _open_in_ui),
    ToolSpec('dt_list_workspaces', 'List saved DEVONthink workspaces.', object_schema({}),
             result_schema(workspaces=array_schema(STRING)),
             ToolAnnotations('List workspaces', **_READ), _list_workspaces),
    ToolSpec('dt_manage_workspace', 'Save or delete a named workspace.',
             object_schema(dict(op=choice_schema('save', 'delete'), name=NONEMPTY_STRING), 'op', 'name'),
             OK_SCHEMA, ToolAnnotations('Manage workspace', destructiveHint=True), _manage_workspace),
)
