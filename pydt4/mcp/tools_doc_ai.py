"""Document visuals, native text operations, versions, and citation tools."""
from __future__ import annotations

from pathlib import Path

from pydt4.aevent import AppleEventObjectNotFoundError
from pydt4.urls import item_link

from . import _imaging
from .context import DEFAULT_RECORD_FIELDS, AutomationOutcome, RecordView, check_cancelled, is_missing, uncancelled_scope
from .schema import (AUTOMATION_SCHEMA, BOOL, NONEMPTY_STRING, NONNEG_INT, NULLABLE_OPEN_OBJECT_SCHEMA,
                     NULLABLE_RECORD_VIEW_SCHEMA, NULLABLE_RECORD_SUMMARY_SCHEMA, OPEN_OBJECT_SCHEMA,
                     RECORD_SUMMARY_SCHEMA, RECORD_VIEW_SCHEMA, STRING,
                     UUID_LIST, ToolAnnotations, ToolDomainError, ToolOutput, ToolSpec, array_schema,
                     choice_schema, described, enum_schema, int_schema, object_schema, resolve_enum,
                     result_schema, validation_error)


_NOT_APPLICABLE = AutomationOutcome('disabled', 'not_applicable', 0)


def _view_output(view: RecordView | None, **data):
    return ToolOutput({**data, 'record_view': view.to_dict() if view else None})


def _created(ctx, out, event=None, *, source_uuid=None):
    if is_missing(out):
        return None, _NOT_APPLICABLE
    uuid = out.uuid if source_uuid is not None or (event and ctx.auto_smart_rules) else None
    automation = (ctx.dispatch_after_write([(uuid, [event])], live={uuid: out})
                  if event and (source_uuid is None or uuid.casefold() != source_uuid.casefold())
                  else _NOT_APPLICABLE)
    return ctx.post_mutation_views([(uuid, out, False)])[0], automation


def _project_records(ctx, records):
    if is_missing(records):
        return []
    return [ctx.serialize_record(rec, _verified=True, _props=props)
            for rec, props in ctx.filter_visible_records_with_props(records, fields=DEFAULT_RECORD_FIELDS)]


def _classify_record(ctx, args):
    db = ctx.resolve_optional_database(args.get('database'))
    rec = ctx.resolve_record(args['uuid'])
    comparison = resolve_enum(ctx, 'CompareType', args['comparison']) if 'comparison' in args else None
    check_cancelled()
    return ToolOutput({'records': _project_records(ctx, ctx.app.classify(record=rec, in_=db, comparison=comparison))})


def _compare_records(ctx, args):
    if ('uuid' in args) == ('content' in args):
        raise validation_error('Supply either uuid or content')
    db = ctx.resolve_optional_database(args.get('database'))
    rec = ctx.resolve_record(args['uuid']) if 'uuid' in args else None
    comparison = resolve_enum(ctx, 'CompareType', args['comparison']) if 'comparison' in args else None
    check_cancelled()
    found = ctx.app.compare(record=rec, content=args.get('content'), to=db, comparison=comparison)
    return ToolOutput({'records': _project_records(ctx, found)})


def _get_visuals(ctx, args):
    kind = args['kind']
    if ('pages' in args) != (kind == 'pdf_pages'):
        raise validation_error('pages is required for pdf_pages and forbidden for other kinds')
    rec = ctx.resolve_record(args['uuid'])
    pages = [int(page) for page in args.get('pages', ())]
    limits = {'max_bytes': int(args.get('max_bytes', _imaging.DEFAULT_BYTES)),
              'max_dimension': int(args.get('max_dimension', _imaging.MAX_PDF_DIMENSION))}
    if pages and limits['max_dimension'] > _imaging.MAX_PDF_DIMENSION:
        raise validation_error('max_dimension exceeds the PDF page limit')
    check_cancelled()
    try:
        images = (_imaging.render_pdf(rec.path, pages, **limits) if pages
                  else _imaging.record_image(getattr(rec, kind), **limits))
    except _imaging.ImagingError as exc:
        raise ToolDomainError(exc.code, str(exc)) from exc
    items = [{'mime_type': mime, 'byte_count': len(raw), 'page': pages[i] if pages else None}
             for i, (raw, mime) in enumerate(images)]
    return ToolOutput({'items': items}, images=images)


def _read_pdf(ctx, args):
    rec = ctx.resolve_record(args['uuid'])
    pages = [int(n) for n in args['pages']] if 'pages' in args else None
    check_cancelled()
    try:
        data = _imaging.pdf_content(rec.path, pages)
    except _imaging.ImagingError as exc:
        raise ToolDomainError(exc.code, str(exc)) from exc
    # Parsing can take seconds; do not disclose results after an exclusion change.
    check_cancelled()
    ctx.invalidate_visibility()
    ctx.resolve_record(args['uuid'])
    for row in data['items']:
        row['link'] = item_link(args['uuid'], page=row['page'] - 1) if row['page'] else None
    return ToolOutput(data)


def _transcribe_record(ctx, args):
    ctx.require_dt4('Transcription')
    rec = ctx.resolve_record(args['uuid'])
    check_cancelled()
    text = ctx.app.transcribe(record=rec, language=args.get('language'), timestamps=args.get('timestamps'))
    return ToolOutput({'text': ctx.normalize_json_value(text)})


def _mark_record(ctx, args):
    ctx.require_dt4('Marking documents')
    if 'comment' in args and 'comments' in args:
        raise validation_error('comment and comments are mutually exclusive')
    if 'to_uuid' in args and 'to_url' in args:
        raise validation_error('to_uuid and to_url are mutually exclusive')
    style = args.get('style')
    link_opts = {'to_uuid', 'to_url', 'destination_page'} & args.keys()
    if style == 'link':
        if 'comment' in args or 'comments' in args:
            raise validation_error('comment and comments are not supported for style=link')
        if not link_opts:
            raise validation_error('style=link requires to_uuid, to_url, or destination_page')
    elif link_opts:
        raise validation_error('to_uuid, to_url, and destination_page require style=link')
    terms = args['terms']
    if 'comments' in args and len(args['comments']) != len(terms):
        raise validation_error('Supply one comment per term')
    uuid = args['uuid']
    rec = ctx.resolve_record(uuid)
    kind = rec.record_type
    if not isinstance(kind, str) or kind.casefold() not in {
        'pdf document', 'formatted note', 'rtf', 'rtfd', 'markdown', 'html', 'webarchive',
    }:
        raise ToolDomainError('invalid_target', 'Mark requires a PDF or formatted document')
    to_target = None
    if 'to_uuid' in args:
        to_target = ctx.resolve_record(args['to_uuid'])
    elif 'to_url' in args:
        ctx.check_url_visibility(args['to_url'])
        to_target = args['to_url']
    page = int(args['destination_page']) if 'destination_page' in args else None
    check_cancelled()
    count = ctx.app.mark(record=rec, terms=terms, as_=style, color=args.get('color'),
                         case_insensitive=args.get('case_insensitive'), anchored=args.get('anchored'),
                         first_occurrence=args.get('first_occurrence'), to=to_target, destination_page=page,
                         comment=args.get('comments', args.get('comment')))
    view, = ctx.post_mutation_views([(uuid, rec, True)])
    return _view_output(view, marked_count=count)


def _resolve_all(ctx, uuids):
    uuids = list(dict.fromkeys(uuids))
    records, failed = ctx.resolve_records(uuids)
    if failed:
        raise ToolDomainError(failed[0].code, failed[0].message, details={'failed': [item.to_dict() for item in failed]})
    return uuids, records


def _summary_inputs(ctx, args):
    _, records = _resolve_all(ctx, args['uuids'])
    destination = args.get('destination_group_uuid')
    dest = ctx.resolve_destination_group(destination, db=records[0].database if destination is None else None,
                                         default_to_incoming=True)
    return records, dest


def _summary_receipt(ctx, out):
    if is_missing(out):
        return ToolOutput(dict(created=False, result_visibility='not_created', summary_record=None, plain_text=None))
    # Native summaries already run creation rules.
    view, = ctx.post_mutation_views([(None, out, False)])
    text = None
    if view.visibility == 'visible':
        try:
            text = ctx.normalize_json_value(ctx.resolve_record(view.record['uuid']).plain_text)
        except Exception as exc:
            if ctx.map_exception(exc).code not in {'not_found', 'privacy_excluded'}:
                raise
            view = RecordView()
    return ToolOutput(dict(created=True, result_visibility=view.visibility, summary_record=view.record,
                           plain_text=text))


def _summarize_highlights(ctx, args):
    records, dest = _summary_inputs(ctx, args)
    format_type = resolve_enum(ctx, 'SummaryType', args.get('format_type', 'markdown'))
    if args['kind'] == 'mentions':
        ctx.assert_no_excluded_content_in_open_databases()
        command = ctx.app.summarize_mentions
    else:
        command = ctx.app.summarize_highlights
    check_cancelled()
    return _summary_receipt(ctx, command(records=records, to=format_type, in_=dest))


def _ai_summarize(ctx, args):
    ctx.require_dt4('AI summaries')
    format_type = args.get('format_type', 'markdown')
    if format_type not in _AI_SUMMARY_FORMATS:
        raise validation_error('AI summary format_type must be markdown, simple, or rich')
    style = resolve_enum(ctx, 'SummaryStyle', args['summary_style']) if 'summary_style' in args else None
    records, dest = _summary_inputs(ctx, args)
    check_cancelled()
    out = ctx.app.summarize_contents(records=records, to=format_type, in_=dest, as_=style)
    return _summary_receipt(ctx, out)


def _run_chat_skill(ctx, args):
    ctx.require_dt4('Chat skills')
    ctx.assert_no_excluded_content_in_open_databases()
    records, pinned = None, []
    if 'uuids' in args:
        uuids, records = _resolve_all(ctx, args['uuids'])
        pinned = [(uuid, rec, True) for uuid, rec in zip(uuids, records)]
    engine = resolve_enum(ctx, 'ChatEngine', args['engine']) if 'engine' in args else None
    check_cancelled()
    try:
        text = ctx.app.perform_chat_skill(name=args['name'], message=args.get('message'), record=records,
                                          engine=engine, model=args.get('model'))
    except AppleEventObjectNotFoundError as exc:
        raise ToolDomainError(
            'not_found',
            f"Chat skill {args['name']!r} was not found or requires interactive confirmation",
        ) from exc
    items = [{'uuid': uuid, **view.to_dict()} for (uuid, _, _), view in zip(pinned, ctx.post_mutation_views(pinned))]
    return ToolOutput(dict(text=ctx.normalize_json_value(text), records=items))


def _ocr_path(value):
    if not isinstance(value, (str, Path)) or not (path := Path(value)).is_absolute() or not path.is_file():
        raise ToolDomainError('invalid_target', 'OCR requires one existing absolute local file')
    return path


def _ocr(ctx, args):
    mode = args.get('mode', 'ocr')
    has_uuid, has_path = 'uuid' in args, 'file_path' in args
    if mode == 'ocr' and has_uuid == has_path:
        raise validation_error('OCR requires either uuid or file_path')
    if mode == 'convert_image' and (not has_uuid or has_path or 'attributes' in args):
        raise validation_error('convert_image requires uuid and does not accept file_path or attributes')
    src = ctx.resolve_record(args['uuid']) if has_uuid else None
    waiting = args.get('waiting_for_reply', True)
    rotation = int(args['rotation']) if 'rotation' in args else None
    kind = resolve_enum(ctx, 'OCRConvertType', args['ocr_type']) if 'ocr_type' in args else None
    src_uuid = src.uuid if src is not None else None
    if mode == 'ocr':
        path = _ocr_path(src.path if src is not None else args['file_path'])
        destination = args.get('destination_group_uuid')
        dest = ctx.resolve_destination_group(destination, db=src.database if src is not None and destination is None else None,
                                             default_to_incoming=True)
        check_cancelled()
        out = ctx.app.ocr(file=path, attributes=args.get('attributes'), rotation=rotation, to=dest,
                          type=kind, waiting_for_reply=waiting)
    else:
        dest = (ctx.resolve_destination_group(args['destination_group_uuid'])
                if 'destination_group_uuid' in args else None)
        dest_uuid = dest.uuid if dest is not None else None
        check_cancelled()
        out = ctx.app.convert_image(record=src, to=dest, rotation=rotation, type=kind, waiting_for_reply=waiting)
    view, automation = (_created(ctx, out, 'ocr_event', source_uuid=src_uuid)
                        if waiting else (None, _NOT_APPLICABLE))
    data = dict(queued=not waiting, automation=automation.to_dict())
    if mode == 'convert_image':
        location, honored = None, False
        if view and view.visibility == 'visible':
            location = view.record['location']
            honored = dest_uuid is None
            if dest_uuid is not None:
                # Use the actual primary group's identity rather than comparing names or paths.
                try:
                    actual = ctx.resolve_record(view.record['uuid']).location_group
                    honored = not is_missing(actual) and actual.uuid.casefold() == dest_uuid.casefold()
                except Exception as exc:
                    if ctx.map_exception(exc).code not in {'not_found', 'privacy_excluded'}:
                        raise
                    view, location = RecordView(), None
        data.update(location=location, destination_honored=honored)
    return _view_output(view, **data)


def _convert_record(ctx, args):
    src = ctx.resolve_record(args['uuid'])
    destination = args.get('destination_group_uuid')
    dest = ctx.resolve_destination_group(destination, db=src.database if destination is None else None,
                                         default_to_incoming=True)
    kind = resolve_enum(ctx, 'ConvertType', args['convert_type'])
    check_cancelled()
    view, automation = _created(ctx, ctx.app.convert(src, in_=dest, to=kind), 'convert_event')
    return _view_output(view, automation=automation.to_dict())


def _imprint_pdf(ctx, args):
    custom = _IMPRINT_FIELDS.keys() & args.keys()
    if 'configuration' in args:
        if custom:
            raise validation_error('configuration and custom imprint options are mutually exclusive')
    elif not {'text', 'font', 'size', 'position'} <= custom:
        raise validation_error('Custom imprint requires text, font, size and position')
    app = ctx.app
    uuid, waiting = args['uuid'], args.get('waiting_for_reply', True)
    src = ctx.resolve_record(uuid)
    if 'configuration' in args:
        check_cancelled()
        try:
            ok = app.imprint_configuration(args['configuration'], record=src, waiting_for_reply=waiting)
        except AppleEventObjectNotFoundError as exc:
            raise ToolDomainError('not_found', f"Imprinter configuration {args['configuration']!r} was not found") from exc
    else:
        options = {key: args[key] for key in custom}
        for key in ('size', 'rotation', 'border_width', 'x_offset', 'y_offset'):
            if key in options:
                options[key] = int(options[key])
        for key in ('background_color', 'foreground_color', 'border_color'):
            if key in options:
                options[key] = list(map(int, options[key]))
        for key, name in (('position', 'ImprintPosition'), ('border_style', 'BorderStyleType'),
                          ('occurrence', 'OccurrenceType')):
            if key in options:
                options[key] = resolve_enum(ctx, name, options[key])
        check_cancelled()
        ok = app.imprint(record=src, waiting_for_reply=waiting, **options)
    imprinted = waiting and ok is True
    automation = ctx.dispatch_after_write([(uuid, ['imprint_event'])]) if imprinted else _NOT_APPLICABLE
    view = ctx.post_mutation_views([(uuid, src, True)])[0] if imprinted else None
    return _view_output(view, queued=not waiting, imprinted=imprinted, automation=automation.to_dict())


def _list_versions(ctx, args):
    ctx.require_dt4('Versioning')
    rec = ctx.resolve_record(args['uuid'])
    check_cancelled()
    versions = _project_records(ctx, ctx.app.get_versions(record=rec))
    return ToolOutput(dict(versions=versions, versioning=rec.database.versioning))


def _manage_version(ctx, args):
    ctx.require_dt4('Versioning')
    restore = args['op'] == 'restore'
    if ('version_uuid' in args) != restore:
        raise validation_error('version_uuid is required for restore and forbidden for save')
    uuid = args['uuid']
    orig = ctx.resolve_record(uuid)
    check_cancelled()
    if not restore:
        view, _ = _created(ctx, ctx.app.save_version(record=orig))
        return _view_output(view, saved=view is not None)
    versions = ctx.app.get_versions(record=orig)
    version_uuid = args['version_uuid'].casefold()
    pairs = ctx.filter_visible_records_with_props(versions, fresh=True)
    match = next((rec for rec, props in pairs if (props['uuid'] if props is not None else rec.uuid).casefold() == version_uuid), None)
    if match is None:
        raise ToolDomainError('invalid_target', 'The version is unavailable for the authorized original')
    check_cancelled()
    ok = ctx.app.restore_record_with(version=match)
    view, = ctx.post_mutation_views([(uuid, orig, True)])
    return _view_output(view, restored=ok is True)


def _nonblank(value, key):
    if not value.strip():
        raise validation_error(f'{key} must not be blank')
    return value


def _search_crossref(ctx, args):
    ctx.require_dt4('Crossref search')
    n = int(args['maximum_results']) if 'maximum_results' in args else None
    check_cancelled()
    matches = ctx.app.search_crossref(_nonblank(args['query'], 'query'), maximum_results=n,
                                      contact_email=args.get('contact_email'))
    return ToolOutput({'matches': ctx.normalize_json_value(matches) or []})


def _citation_options(ctx, args):
    ctx.require_dt4('Citation metadata')
    doi = args['by'] == 'doi'
    term, option = ('doi', 'contact_email') if doi else ('query', 'api_key')
    if ({'query', 'api_key'} if doi else {'doi', 'contact_email'}) & args.keys():
        raise validation_error('Citation arguments must match by')
    if term not in args and 'uuid' not in args:
        raise validation_error(f'Supply {term} or uuid')
    command = ctx.app.resolve_doi_metadata if doi else ctx.app.resolve_book_metadata
    options = {term: _nonblank(args[term], term) if term in args else None, option: args.get(option)}
    db = ctx.resolve_optional_database(args.get('database'))
    rec = ctx.resolve_record(args['uuid'], db=db) if 'uuid' in args else None
    return command, options, rec, term in args


def _resolve_citation(ctx, args):
    command, options, rec, _ = _citation_options(ctx, args)
    check_cancelled()
    return ToolOutput({'metadata': ctx.normalize_json_value(command(record=rec, apply=False, rename=False, **options))})


def _apply_citation(ctx, args):
    command, options, rec, explicit_term = _citation_options(ctx, args)
    uuid = args['uuid']
    rename = args.get('rename_record', False)
    old_name = rec.name if rename else None
    check_cancelled()
    metadata = command(record=rec, apply=True, rename=rename, **options)
    automation = _NOT_APPLICABLE
    if rename:
        try:
            with uncancelled_scope():
                current = ctx.resolve_record(uuid)
        except ToolDomainError as exc:
            if exc.code not in {'not_found', 'privacy_excluded'}:
                raise
        else:
            if current.name != old_name:
                automation = ctx.dispatch_after_write([(uuid, ['rename event'])], live={uuid: current})
    view, = ctx.post_mutation_views([(uuid, rec, True)])
    if view.visibility != 'visible' and not explicit_term:
        metadata = None
    return _view_output(view, metadata=ctx.normalize_json_value(metadata), automation=automation.to_dict())


def _download_pdf_from_doi(ctx, args):
    ctx.require_dt4('DOI downloads')
    doi = _nonblank(args['doi'], 'doi')
    dest = ctx.resolve_destination_group(args['destination_group_uuid'])
    check_cancelled()
    out = ctx.app.download_pdf_from_doi(doi, to=dest, name=args.get('name'), contact_email=args.get('contact_email'))
    view, automation = _created(ctx, out, 'import_event')
    return _view_output(view, automation=automation.to_dict())


_UUID = {'uuid': NONEMPTY_STRING}
_DEST = {'destination_group_uuid': described(NONEMPTY_STRING, 'Destination group UUID; defaults to incoming group.')}
_WAIT = {'waiting_for_reply': described(BOOL, 'Wait for completion (default true); false queues asynchronously.')}
_I32 = int_schema(-(2**31), 2**31 - 1)
_RGB = described(array_schema(int_schema(0, 65535), minimum=3, maximum=3),
                 '16-bit RGB triple [R, G, B], each 0..65535 (not 0..255).')
_IMPRINT_FIELDS = dict(
    text=described(STRING, 'Custom imprint text (custom mode requires text, font, size, position).'),
    font=NONEMPTY_STRING, size=int_schema(1, 2**31 - 1),
    position=enum_schema('ImprintPosition'), border_style=enum_schema('BorderStyleType'),
    occurrence=enum_schema('OccurrenceType'), foreground_color=_RGB, background_color=_RGB,
    border_color=_RGB, border_width=NONNEG_INT, rotation=described(_I32, 'Clockwise rotation in degrees.'),
    x_offset=_I32, y_offset=_I32, outlined=BOOL, strikethrough=BOOL, underlined=BOOL)
_DB = described(NONEMPTY_STRING, 'Database name or UUID; defaults to current database.')
_SUGGEST_OPTIONS = {'database': _DB, 'comparison': enum_schema('CompareType')}
_CITATION_OPTIONS = {
    **_UUID,
    'by': described(choice_schema('doi', 'book'), 'doi (uses doi/contact_email) or book (uses query/api_key).'),
    'database': _DB,
    'doi': described(NONEMPTY_STRING, 'DOI string (for by=doi; optional when uuid is given).'),
    'query': described(NONEMPTY_STRING, 'ISBN or book query (for by=book; optional when uuid is given).'),
    'contact_email': described(STRING, 'Optional Crossref polite-pool email (for by=doi).'),
    'api_key': described(STRING, 'Optional Google Books API key (for by=book).'),
}
_AI_SUMMARY_FORMATS = ('markdown', 'simple', 'rich')
_RECORDS = result_schema(records=array_schema(RECORD_SUMMARY_SCHEMA))
_VISUAL_ITEM = result_schema(mime_type=STRING, byte_count=NONNEG_INT, page={'type': ['integer', 'null']})
_CREATED_VIEW = result_schema(record_view=NULLABLE_RECORD_VIEW_SCHEMA, automation=AUTOMATION_SCHEMA)
_READ = dict(readOnlyHint=True, idempotentHint=True)
_NULL_TEXT = {'type': ['string', 'null']}
_SUMMARY = result_schema(created=BOOL, result_visibility=choice_schema('visible', 'unavailable_or_excluded', 'not_created'),
                         summary_record=NULLABLE_RECORD_SUMMARY_SCHEMA, plain_text=_NULL_TEXT)
_PAGE = int_schema(1, 100000)

DOC_AI_TOOLS = (
    ToolSpec('dt_classify_record', 'Find visible groups relevant to a record.',
             object_schema({**_UUID, **_SUGGEST_OPTIONS}, 'uuid'), _RECORDS,
             ToolAnnotations('Classify record', **_READ), _classify_record),
    ToolSpec('dt_compare_records', 'Find visible records similar to a record or supplied text.',
             object_schema({'uuid': described(NONEMPTY_STRING, 'Source record UUID (supply uuid or content).'),
                            **_SUGGEST_OPTIONS,
                            'content': described(NONEMPTY_STRING, 'Text to compare against (supply uuid or content).')}),
             _RECORDS, ToolAnnotations('Compare records', **_READ), _compare_records),
    ToolSpec('dt_list_versions', 'List visible versions of a record.', object_schema(_UUID, 'uuid'),
             result_schema(versioning=BOOL, versions=array_schema(RECORD_SUMMARY_SCHEMA)),
             ToolAnnotations('List versions', **_READ), _list_versions),
    ToolSpec('dt_get_pdf_outline', 'Read a PDF bookmark tree in document order. Depth starts at zero; pages are '
             '1-based. A bookmark without a local destination has null page and link. No bookmarks returns [].',
             object_schema(_UUID, 'uuid'),
             result_schema(page_count=NONNEG_INT, items=array_schema(result_schema(
                 title=STRING, depth=NONNEG_INT, page={'type': ['integer', 'null'], 'minimum': 1}, link=_NULL_TEXT))),
             ToolAnnotations('Get PDF outline', **_READ), _read_pdf),
    ToolSpec('dt_read_pdf_pages', 'Read text from selected 1-based PDF pages in request order. '
             'No OCR; image-only pages return empty text. Use dt_get_visuals for images.',
             object_schema({**_UUID, 'pages': array_schema(_PAGE, minimum=1, maximum=_imaging.MAX_TEXT_PAGES)},
                           'uuid', 'pages'),
             result_schema(page_count=NONNEG_INT, items=array_schema(result_schema(page=_PAGE, text=STRING, link=STRING))),
             ToolAnnotations('Read PDF pages', **_READ), _read_pdf),
    ToolSpec('dt_get_visuals',
             f'Read a record thumbnail, image (max {_imaging.MAX_IMAGE_DIMENSION}px), or up to {_imaging.MAX_PDF_PAGES} PDF pages (max {_imaging.MAX_PDF_DIMENSION}px).',
             object_schema({**_UUID, 'kind': choice_schema('thumbnail', 'image', 'pdf_pages'),
                            'pages': described(array_schema(int_schema(1, 100000), minimum=1, maximum=_imaging.MAX_PDF_PAGES),
                                               f'1-based PDF page numbers, 1..{_imaging.MAX_PDF_PAGES} pages per call (required for kind=pdf_pages, forbidden otherwise).'),
                            'max_bytes': int_schema(1, _imaging.MAX_BYTES),
                            'max_dimension': described(int_schema(1, _imaging.MAX_IMAGE_DIMENSION),
                                                       f'Max pixel dimension (up to {_imaging.MAX_PDF_DIMENSION} for pdf_pages, {_imaging.MAX_IMAGE_DIMENSION} for thumbnail/image).')},
                           'kind', 'uuid'),
             result_schema(items=array_schema(_VISUAL_ITEM)),
             ToolAnnotations('Get visuals', **_READ), _get_visuals),
    ToolSpec('dt_transcribe_record', 'Transcribe audio, video, PDF, or image via DT4 AI. Returns text inline without modifying the record.',
             object_schema({**_UUID,
                            'language': described(STRING, 'ISO language code (e.g. en, de); omit for DEVONthink default.'),
                            'timestamps': described(BOOL, 'Include timestamps (audio/video only).')}, 'uuid'),
             result_schema(text=_NULL_TEXT), ToolAnnotations('Transcribe record', **_READ, openWorldHint=True), _transcribe_record),
    ToolSpec('dt_mark_record', 'Mark or link matching terms in a PDF (needs text layer), RTF/RTFD, Markdown, HTML, or web archive.',
             object_schema({**_UUID, 'terms': array_schema(NONEMPTY_STRING, minimum=1),
                            'style': choice_schema('highlight', 'underline', 'strikethrough', 'link'),
                            'case_insensitive': BOOL, 'anchored': BOOL,
                            'first_occurrence': described(BOOL, 'Mark or link only the first occurrence of each term (DT 4.5+).'),
                            'to_uuid': described(NONEMPTY_STRING, 'Target visible record UUID for style=link (mutually exclusive with to_url).'),
                            'to_url': described(NONEMPTY_STRING, 'Target URL for style=link (mutually exclusive with to_uuid).'),
                            'destination_page': described(NONNEG_INT, '0-based target PDF page for style=link.'),
                            'color': described(STRING, 'Hex color (e.g. #FFEB3B); ignored for Markdown and links.'),
                            'comment': described(STRING, 'Single comment for all terms (PDF only; mutually exclusive with comments; not for style=link).'),
                            'comments': described(array_schema(STRING), 'One comment per term, same length as terms (PDF only; mutually exclusive with comment; not for style=link).')},
                           'uuid', 'terms'),
             result_schema(marked_count=NONNEG_INT, record_view=NULLABLE_RECORD_VIEW_SCHEMA),
             ToolAnnotations('Mark record', destructiveHint=True), _mark_record),
    ToolSpec('dt_summarize_highlights',
             'Compile existing highlights/annotations (kind=highlights) or cross-document mentions (kind=mentions) '
             'of one or more records into a single new summary document. Non-AI extraction; for AI content summaries '
             'use dt_ai_summarize instead.',
             object_schema({**_DEST, 'kind': choice_schema('highlights', 'mentions'), 'uuids': UUID_LIST,
                            'format_type': enum_schema('SummaryType')}, 'kind', 'uuids'),
             _SUMMARY, ToolAnnotations('Summarize highlights or mentions'), _summarize_highlights),
    ToolSpec('dt_ai_summarize',
             'Generate an AI summary document of one or more records\' contents in DEVONthink 4 '
             '(pools inputs into one new record and returns summary_record plus plain_text; '
             'to extract highlights/annotations or mentions without AI, use dt_summarize_highlights).',
             object_schema({**_DEST, 'uuids': UUID_LIST,
                            'format_type': {**STRING, 'description': 'Markdown, simple, or rich. Default: markdown.'},
                            'summary_style': enum_schema('SummaryStyle')}, 'uuids'),
             _SUMMARY, ToolAnnotations('AI summarize', openWorldHint=True), _ai_summarize),
    ToolSpec('dt_run_chat_skill',
             'Run an installed DEVONthink 4 chat skill by name or /keyword '
             '(discover scriptable skills via dt_list_automation with kinds=["chat_skills"]; '
             'skills with confirm=true cannot run via scripting, and open databases must contain no excluded items).',
             object_schema(dict(name=NONEMPTY_STRING, message=STRING, uuids=UUID_LIST,
                                engine=enum_schema('ChatEngine'), model=NONEMPTY_STRING), 'name'),
             result_schema(text=_NULL_TEXT, records=array_schema(result_schema(
                 uuid=NONEMPTY_STRING, **RECORD_VIEW_SCHEMA['properties']))),
             ToolAnnotations('Run chat skill', destructiveHint=True, openWorldHint=True), _run_chat_skill),
    ToolSpec('dt_ocr', 'OCR a record or local file, or convert a record image. DEVONthink may ignore the destination for convert_image. The receipt reports the verified destination.',
             object_schema({**_UUID, **_DEST, **_WAIT,
                            'mode': described(choice_schema('ocr', 'convert_image'),
                                              'ocr (default; requires uuid or file_path) or convert_image (requires uuid; no file_path/attributes).'),
                            'file_path': described(NONEMPTY_STRING, 'Existing absolute local file path (only for mode=ocr, mutually exclusive with uuid).'),
                            'rotation': described(_I32, 'Clockwise rotation in degrees.'),
                            'ocr_type': enum_schema('OCRConvertType'),
                            'attributes': described(object_schema(dict.fromkeys(('title', 'author', 'keywords', 'subject'), STRING)),
                                                    'PDF document metadata attributes (only for mode=ocr).')}),
             object_schema({'queued': BOOL, 'record_view': NULLABLE_RECORD_VIEW_SCHEMA, 'automation': AUTOMATION_SCHEMA,
                            'location': {'type': ['string', 'null']}, 'destination_honored': BOOL},
                           'queued', 'record_view', 'automation'),
             ToolAnnotations('OCR'), _ocr),
    ToolSpec('dt_convert_record', 'Create a record in a different document format.',
             object_schema({**_UUID, **_DEST, 'convert_type': enum_schema('ConvertType')}, 'uuid', 'convert_type'),
             _CREATED_VIEW, ToolAnnotations('Convert record'), _convert_record),
    ToolSpec('dt_imprint_pdf', 'Imprint a PDF with a named configuration or custom options.',
             object_schema({**_UUID, **_WAIT, **_IMPRINT_FIELDS,
                            'configuration': described(NONEMPTY_STRING,
                                                       'Named imprinter preset from dt_list_automation imprinters (mutually exclusive with custom options).')},
                           'uuid'),
             result_schema(queued=BOOL, imprinted=BOOL, record_view=NULLABLE_RECORD_VIEW_SCHEMA,
                           automation=AUTOMATION_SCHEMA),
             ToolAnnotations('Imprint PDF', destructiveHint=True), _imprint_pdf),
    ToolSpec('dt_manage_version', 'Save or restore a version of a visible record.',
             object_schema({**_UUID,
                            'op': described(choice_schema('save', 'restore'), 'save (create version) or restore (requires version_uuid).'),
                            'version_uuid': described(NONEMPTY_STRING, 'Version UUID from dt_list_versions (required for op=restore, forbidden for save).')},
                           'op', 'uuid'),
             object_schema({'saved': BOOL, 'restored': BOOL, 'record_view': NULLABLE_RECORD_VIEW_SCHEMA}, 'record_view'),
             ToolAnnotations('Manage version', destructiveHint=True), _manage_version),
    ToolSpec('dt_search_crossref', 'Search Crossref bibliographic metadata.',
             object_schema(dict(query=NONEMPTY_STRING, maximum_results=int_schema(1, 100), contact_email=STRING), 'query'),
             result_schema(matches=array_schema(OPEN_OBJECT_SCHEMA)),
             ToolAnnotations('Search Crossref', **_READ, openWorldHint=True), _search_crossref),
    ToolSpec('dt_resolve_citation', 'Look up DOI or book metadata without changing a record.',
             object_schema(_CITATION_OPTIONS, 'by'),
             result_schema(metadata=NULLABLE_OPEN_OBJECT_SCHEMA),
             ToolAnnotations('Resolve citation', **_READ, openWorldHint=True), _resolve_citation),
    ToolSpec('dt_apply_citation', 'Apply DOI or book metadata to an authorized record.',
             object_schema({**_CITATION_OPTIONS, 'rename_record': BOOL}, 'by', 'uuid'),
             result_schema(metadata=NULLABLE_OPEN_OBJECT_SCHEMA, record_view=NULLABLE_RECORD_VIEW_SCHEMA,
                           automation=AUTOMATION_SCHEMA),
             ToolAnnotations('Apply citation', destructiveHint=True, openWorldHint=True), _apply_citation),
    ToolSpec('dt_download_pdf_from_doi', 'Download and import the PDF available for a DOI.',
             object_schema({'destination_group_uuid': described(NONEMPTY_STRING, 'Destination group UUID.'),
                            'doi': NONEMPTY_STRING, 'name': STRING, 'contact_email': STRING},
                           'doi', 'destination_group_uuid'),
             _CREATED_VIEW, ToolAnnotations('Download DOI PDF', openWorldHint=True), _download_pdf_from_doi),
)
