"""Typed, lazy DEVONthink objects and collections."""
from __future__ import annotations

import re
import keyword
import struct
import warnings
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Generic, TypeVar, overload
try:
    from typing import Self
except ImportError:
    Self = TypeVar("Self")

from .aevent import (AEBridge, AEDescriptor, AERecord, EnumValue, AppleEventError, AppleEventObjectNotFoundError,
                     _PALL_ALIASES, _QUEUE_LIMIT, cmp_spec, logic_spec, examined_prop_spec, whose_spec, prop_spec,
                     all_spec, index_spec, range_spec, id_spec, name_spec, pack, spec_want_code, typecode, uncode, unpack)
from .config import AutomationConfig
from .sdef import TerminologyProfile, UnsupportedFeatureError, enum_name, resolve_enum
from .urls import item_link as _item_link

T = TypeVar('T')
_RGB = list[int] | tuple[int, int, int] | AEDescriptor | EnumValue
_PALL_OMITTED_CODES = frozenset({'DTpl', 'DTri', 'mkds', 'conT', 'tdta', 'shts',
                                 'DNav', 'pgPD', 'DTth', 'imaA', 'ctxt',
                                 'DTce', 'DTcl', 'DTdd', 'Dadd', 'Dndd', 'Dodd',
                                 'DTdm', 'DTpn', 'Ddoi', 'isbn', 'DTuw'})
_UNREAD = object()


def _uses_pall(projections):
    return len({code for _, code in projections.values()} - _PALL_OMITTED_CODES) >= 2


def _queueable(bridge):
    # The queued transport uses finite, positive Carbon ticks. Keep Cocoa's
    # synchronous timeout behavior for values outside that range.
    return (type(bridge) is AEBridge and bridge.sender is None
            and 1 / 60 <= bridge.timeout <= (2**31 - 1) / 60)


def _get_wave(bridge, specs, *, reco_keys=None):
    jobs = [('core', 'getd', spec, {}) for spec in specs]
    return bridge.pipeline(jobs) if reco_keys is None else bridge.pipeline(jobs, reco_keys=reco_keys)


def _checked_get(value):
    if isinstance(value, AppleEventError):
        raise value
    return value


def _is_missing(value):
    return isinstance(value, EnumValue) and value.code == 'msng'


def _pack_rgb(value: _RGB | None) -> AEDescriptor | EnumValue | None:
    if value is None or isinstance(value, AEDescriptor) or _is_missing(value):
        return value
    if not isinstance(value, (list, tuple)) or any(not isinstance(x, int) or isinstance(x, bool) for x in value):
        raise TypeError('RGB color must be a list or tuple of three integers')
    if len(value) != 3 or any(not 0 <= x <= 65535 for x in value):
        raise ValueError('RGB color requires three components in 0..65535')
    return AEDescriptor.raw('cRGB', struct.pack('=HHH', *value))


def _path_text(path: str | Path) -> str:
    if isinstance(path, str): return path
    if isinstance(path, Path): return str(path)
    raise TypeError('path must be str or pathlib.Path')

def snake(name: str) -> str:
    name = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1_\2', name)
    name = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', name)
    return re.sub(r'[\s-]+', '_', name).lower()

def _profile(bridge):
    profile = getattr(bridge, 'terminology', None)
    return profile if isinstance(profile, TerminologyProfile) else None


def _property_code(profile, item_cls, code, *, writable=False):
    if profile and item_cls:
        for base in item_cls.__mro__:
            class_code = vars(base).get('_class_code')
            code = profile.check_writable(class_code, code) if writable else profile.property_code(class_code, code)
    return code


def _decode_records(value, codes, bridge):
    if isinstance(value, AEDescriptor) and uncode(value.type) in codes:
        record = value.coerce('reco')
        if record is not None:
            return _decode_records(unpack(record, bridge), codes, bridge)
    if isinstance(value, list):
        return [_decode_records(item, codes, bridge) for item in value]
    if isinstance(value, dict):
        return {key: _decode_records(item, codes, bridge) for key, item in value.items()}
    return value


def _as_filter(value) -> AEFilter:
    if isinstance(value, AEFilter):
        return value
    if isinstance(value, AEReadOnly) and getattr(getattr(value, '__orig_class__', None), '__args__', None) == (bool,):
        return value._compare('=   ', True)
    if isinstance(value, AEReadOnly):
        raise TypeError(f'Property {value.code!r} is not boolean; compare it explicitly, e.g. Record.name == "x"')
    raise TypeError(f'Expected a predicate such as Record.name == "x", got {type(value).__name__}')


class AEFilter:
    def __init__(self, desc): self._desc = desc
    def to_descriptor(self, terminology=None, item_cls=None) -> AEDescriptor:
        return self._desc(terminology, item_cls) if callable(self._desc) else self._desc
    @property
    def desc(self): return self.to_descriptor()
    def __bool__(self):
        raise TypeError('Apple Event predicates have no truth value; combine them with &, |, ~ '
                        'instead of and, or, not')
    def __and__(self, other: AEFilter | AEReadOnly[bool]) -> AEFilter:
        other = _as_filter(other)
        return AEFilter(lambda p, c: logic_spec('AND ', [self.to_descriptor(p, c), other.to_descriptor(p, c)]))
    def __or__(self, other: AEFilter | AEReadOnly[bool]) -> AEFilter:
        other = _as_filter(other)
        return AEFilter(lambda p, c: logic_spec('OR  ', [self.to_descriptor(p, c), other.to_descriptor(p, c)]))
    def __invert__(self) -> AEFilter:
        return AEFilter(lambda p, c: logic_spec('NOT ', [self.to_descriptor(p, c)]))

class AEReadOnly(Generic[T]):
    def __init__(self, code: str, *, enum: str | None = None, record_type: str | None = None,
                 allow_missing: bool = False):
        self.code, self.enum = code, enum
        self.record_type, self.allow_missing = record_type, allow_missing
    @overload
    def __get__(self, obj: None, owner: type | None = None) -> Self: ...
    @overload
    def __get__(self, obj: AEObject, owner: type | None = None) -> T: ...
    def __get__(self, obj, owner=None):
        return self if obj is None else self._decode(obj._get(self.code), obj._bridge)
    def _decode(self, value, bridge):
        if self.allow_missing and (value is None or _is_missing(value) or
                                   isinstance(value, AEDescriptor) and uncode(value.type) == 'msng'):
            return None
        if self.enum and isinstance(value, EnumValue) and not _is_missing(value):
            profile = _profile(bridge)
            lookup = profile.enum_name if profile else enum_name
            return lookup(self.enum, value.code) or value
        return _decode_records(value, {self.record_type}, bridge) if self.record_type else value
    def __set__(self, obj: AEObject, value: T) -> None:
        _property_code(_profile(obj._bridge), type(obj), self.code)
        raise AttributeError(f'Read-only Apple Event property {self.code!r}')
    def _encode(self, value, profile):
        if self.allow_missing and value is None:
            return EnumValue('msng')
        if not self.enum:
            return value
        resolver = profile.resolve_enum if profile else resolve_enum
        return resolver(self.enum, value)
    def _compare(self, op: str, other: Any) -> AEFilter:
        def build(profile, item_cls):
            code = _property_code(profile, item_cls, self.code)
            return cmp_spec(op, examined_prop_spec(code), self._encode(other, profile))
        return AEFilter(build)
    def __eq__(self, other: Any) -> AEFilter:
        if isinstance(other, AEReadOnly): return self is other
        return self._compare('=   ', other)
    def __ne__(self, other: Any) -> AEFilter:
        if isinstance(other, AEReadOnly): return self is not other
        return ~self._compare('=   ', other)
    def __lt__(self, other: Any) -> AEFilter: return self._compare('<   ', other)
    def __le__(self, other: Any) -> AEFilter: return self._compare('<=  ', other)
    def __gt__(self, other: Any) -> AEFilter: return self._compare('>   ', other)
    def __ge__(self, other: Any) -> AEFilter: return self._compare('>=  ', other)
    def contains(self, other: Any) -> AEFilter: return self._compare('cont', other)
    def begins_with(self, other: Any) -> AEFilter: return self._compare('bgwt', other)
    def ends_with(self, other: Any) -> AEFilter: return self._compare('ends', other)
    def __and__(self, other: AEFilter | AEReadOnly[bool]) -> AEFilter: return _as_filter(self) & other
    def __or__(self, other: AEFilter | AEReadOnly[bool]) -> AEFilter: return _as_filter(self) | other
    def __invert__(self) -> AEFilter: return ~_as_filter(self)

class AEProp(AEReadOnly[T]):
    def __set__(self, obj: AEObject, value: T) -> None:
        obj._set(self.code, self._encode(value, _profile(obj._bridge)))

class _RGBProp(AEProp[_RGB | None]):
    def _encode(self, value, profile):
        return _pack_rgb(EnumValue('msng') if value is None and self.allow_missing else value)

class _AttachmentFileProp(AEProp[Path | str | None]):
    def _encode(self, value, profile):
        if value is None and self.allow_missing:
            return EnumValue('msng')
        if isinstance(value, AEDescriptor) or _is_missing(value):
            return value
        return _path_text(value) if profile and profile.name == 'dt3' else Path(value)

class AEElements(Generic[T]):
    def __init__(self, want: str, item_cls: type[T] | Callable[[], type[T]] | None = None,
                 *, deprecated: str | None = None):
        self.want, self.item_cls = want, item_cls
        self.deprecated = deprecated
    def __set_name__(self, owner, name):
        if self.item_cls is None: self.item_cls = owner
    @overload
    def __get__(self, obj: None, owner: type | None = None) -> Self: ...
    @overload
    def __get__(self, obj: AEObject, owner: type | None = None) -> ElementArray[T]: ...
    def __get__(self, obj, owner=None):
        if obj is None: return self
        if self.deprecated:
            warnings.warn(self.deprecated, DeprecationWarning, stacklevel=2)
        item_cls = self.item_cls if isinstance(self.item_cls, type) else self.item_cls()
        return ElementArray(obj._bridge, obj._spec, self.want, item_cls)

class AEObject:
    _properties: dict[str, str] = {}
    _enum_properties: dict[str, str] = {}
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls._properties, cls._enum_properties = {}, {}
        for base in reversed(cls.__mro__):
            for name, descriptor in vars(base).items():
                if isinstance(descriptor, AEReadOnly):
                    cls._properties[name] = descriptor.code
                    if descriptor.enum: cls._enum_properties[name] = descriptor.enum
                    else: cls._enum_properties.pop(name, None)
    def __init__(self, bridge: AEBridge | None, spec: AEDescriptor | None): self._bridge, self._spec = bridge, spec
    def ae_prop(self, code: str) -> AEDescriptor: return prop_spec(_property_code(_profile(self._bridge), type(self), code), self._spec)
    def _resolve_enum(self, name, value):
        profile = _profile(self._bridge)
        return profile.resolve_enum(name, value) if profile else resolve_enum(name, value)
    def ae_elements(self, want: str, item_cls=None): return ElementArray(self._bridge, self._spec, want, item_cls or Record)
    def _get(self, code: str) -> Any:
        if self._bridge is None: raise RuntimeError('Detached AEObject has no AEBridge')
        return self._bridge.get(self.ae_prop(code))
    def get_properties(self, fields: Sequence[str] | None = None) -> dict[str, Any]:
        """Read metadata in bulk, fetching explicitly requested content separately."""
        if self._bridge is None:
            raise RuntimeError('Detached AEObject has no AEBridge')
        return self._decode_properties(fields=fields)

    def _property_projections(self, fields):
        cls, profile = type(self), _profile(self._bridge)
        projections = {}
        for name in cls._properties if fields is None else dict.fromkeys(fields):
            if name not in cls._properties:
                raise AttributeError(f'{cls.__name__} has no Apple Event property {name!r}')
            descriptor = getattr(cls, name)
            try:
                code = _property_code(profile, cls, descriptor.code)
            except UnsupportedFeatureError:
                if fields is not None:
                    raise
                continue
            projections[name] = (descriptor, code)
        return projections

    def _decode_properties(self, *, fields=None, raw=None):
        projections = self._property_projections(fields)
        if fields is not None and not _uses_pall(projections):
            return {name: getattr(self, name) for name in projections}
        if raw is None:
            if fields is not None and type(self._bridge) is AEBridge:
                keys = tuple(dict.fromkeys(code for _, code in projections.values() if code not in _PALL_OMITTED_CODES))
                raw = self._bridge.event('core', 'getd', prop_spec('pALL', self._spec), _reco_keys=keys)
            else:
                raw = self._bridge.get(prop_spec('pALL', self._spec))
        if fields is not None:
            return self._decode_property_record(projections, raw, bridge=self._bridge,
                                                get_missing=lambda name: getattr(self, name))
        return self._decode_property_record(projections, raw, bridge=self._bridge)

    @staticmethod
    def _decode_property_record(projections, raw, *, bridge, get_missing=None):
        if not isinstance(raw, dict):
            raise ValueError('Apple Event properties reply is not a record')
        result = {}
        for name, (descriptor, code) in projections.items():
            key = code if code in raw else _PALL_ALIASES.get(code, code)
            omitted = code in _PALL_OMITTED_CODES
            if get_missing is not None and (omitted or key not in raw):
                result[name] = get_missing(name)
            elif key in raw:
                value = raw[key]
                if not (omitted and (value is None or _is_missing(value))):
                    result[name] = descriptor._decode(value, bridge)
        return result

    @property
    def properties(self) -> dict[str, Any]:
        return self.get_properties()

    def _set(self, code: str, value: Any) -> None:
        if self._bridge is None: raise RuntimeError('Detached AEObject has no AEBridge')
        code = _property_code(_profile(self._bridge), type(self), code, writable=True)
        self._bridge.set(prop_spec(code, self._spec), value)

def _get_list(bridge, spec, container, reply=_UNREAD) -> list[Any]:
    try: value = bridge.get(spec) if reply is _UNREAD else _checked_get(reply)
    except AppleEventObjectNotFoundError as original:
        if original.code != -1728: raise
        try: bridge.get(container)
        except AppleEventObjectNotFoundError as container_error:
            if container_error.code != -1728: raise
            raise original
        return []
    return [] if value is None else value if isinstance(value, list) else [value]

class ElementArray(Sequence[T], Generic[T]):
    def __init__(self, bridge, container_spec, want_fourcc: str, item_cls: type[T], selection_spec: AEDescriptor | None = None):
        profile = _profile(bridge)
        if profile: want_fourcc = profile.class_code(want_fourcc)
        self._bridge, self._container, self._want, self._item_cls = bridge, container_spec, want_fourcc, item_cls
        self._selection = all_spec(want_fourcc, container_spec) if selection_spec is None else selection_spec
        self._item_container = container_spec if selection_spec is None else selection_spec
        self._filtered = selection_spec is not None
    def __len__(self) -> int:
        # list(collection) asks the collection for a length hint after iter().
        pending = getattr(self, '_iteration_count', None)
        if pending is not None: return pending
        return self._bridge.count(self._selection)
    def __iter__(self) -> Iterator[T]:
        count = len(self)
        self._iteration_count = count
        def items():
            self._iteration_count = None
            for i in range(count): yield self[i]
        return items()
    @overload
    def __getitem__(self, index: int) -> T: ...
    @overload
    def __getitem__(self, index: slice) -> list[T]: ...
    @overload
    def __getitem__(self, index: str) -> list[Any]: ...
    @overload
    def __getitem__(self, index: list[str]) -> list[dict[str, Any]]: ...
    def __getitem__(self, index):
        if isinstance(index, str): return self._batch_get(*self._projection(index))
        if isinstance(index, list):
            if not all(isinstance(name, str) for name in index): raise TypeError('Property names must be strings')
            if self._filtered and len(index) > 1 and issubclass(self._item_cls, Record):
                return self._filtered_rows(index)
            columns = list(self._read_columns([self._projection(name) for name in index]))
            if len({len(column) for column in columns}) > 1: raise ValueError('Property columns have different lengths')
            return [dict(zip(index, row)) for row in zip(*columns)]
        if isinstance(index, slice):
            items = [self[i] for i in range(*index.indices(len(self)))]
            return RecordList(items) if issubclass(self._item_cls, Record) else items
        if index < 0: index += len(self)
        if index < 0: raise IndexError(index)
        return self._item_cls(self._bridge, index_spec(self._want, index + 1, self._item_container))
    def by_name(self, name: str) -> T: return self._item_cls(self._bridge, name_spec(self._want, name, self._item_container))
    def by_id(self, id_: int | str) -> T: return self._item_cls(self._bridge, id_spec(self._want, id_, self._item_container))
    def range(self, start: int, stop: int) -> T:
        """Return a lazy Apple Event range (one-based, both endpoints inclusive)."""
        return self._item_cls(self._bridge, range_spec(self._want, start, stop, self._item_container))
    def _projection(self, name: str, *, writable: bool = False):
        if name not in self._item_cls._properties:
            raise AttributeError(f'{self._item_cls.__name__} has no Apple Event property {name!r}')
        descriptor = getattr(self._item_cls, name)
        if writable and not isinstance(descriptor, AEProp):
            raise AttributeError(f'Apple Event property {name!r} is read-only')
        code = _property_code(_profile(self._bridge), self._item_cls, descriptor.code, writable=writable)
        return descriptor, prop_spec(code, self._selection)
    def __setitem__(self, index: str, value: Any) -> None:
        if not isinstance(index, str):
            raise TypeError('Batch assignment requires a property name')
        descriptor, projection = self._projection(index, writable=True)
        self._bridge.set(projection, descriptor._encode(value, _profile(self._bridge)))
    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith('_'):
            super().__setattr__(name, value)
        else:
            self[name] = value
    def _batch_get(self, descriptor, projection, reply=_UNREAD) -> list[Any]:
        bridge = self._bridge
        return [descriptor._decode(value, bridge)
                for value in _get_list(bridge, projection, self._container, reply)]

    def _property_rows(self, fields, *, check=None):
        """Fetch the selection once; missing fields must be read against pinned identities."""
        sample = self.by_id(0)
        plan = sample._property_projections(fields)
        spec = prop_spec('pALL', self._selection)
        if type(self._bridge) is AEBridge:
            keys = {code for _, code in plan.values()} - _PALL_OMITTED_CODES
            raw = self._bridge.event('core', 'getd', spec, _reco_keys=keys)
        else:
            raw = self._bridge.get(spec)
        rows = []
        for item in raw if isinstance(raw, list) else [raw]:
            if check is not None:
                check()
            rows.append(sample._decode_property_record(plan, item, bridge=self._bridge))
        return rows

    def _filtered_rows(self, fields):
        # Each whose event re-evaluates membership. Even equal-length columns can disagree.
        try:
            rows = self._property_rows(['id', *fields])
        except AppleEventError as exc:
            if exc.code not in (-1708, -1700, -1728):
                raise
            rows = None
        except ValueError:
            rows = None
        if rows is None or any(type(row.get('id')) is not int for row in rows):
            rows = [{'id': rid} for rid in self['id']]
        result = []
        requested = set(fields)
        for row in rows:
            if type(row['id']) is not int:
                raise ValueError('Record selection did not return stable IDs')
            if not requested.issubset(row):
                spec = id_spec(self._want, row['id'], self._container)
                pinned = self._item_cls(self._bridge, spec)
                for name in fields:
                    if name not in row:
                        row[name] = getattr(pinned, name)
            result.append({name: row[name] for name in fields})
        return result

    def _read_columns(self, projections):
        if len(projections) > 1 and type(self) is ElementArray and _queueable(self._bridge):
            for start in range(0, len(projections), _QUEUE_LIMIT):
                wave = projections[start:start + _QUEUE_LIMIT]
                replies = _get_wave(self._bridge, (spec for _, spec in wave))
                for (descriptor, spec), reply in zip(wave, replies):
                    yield self._batch_get(descriptor, spec, reply)
        else:
            for projection in projections:
                yield self._batch_get(*projection)

    def whose(self, predicate: AEFilter | AEReadOnly[bool] | AEDescriptor) -> ElementArray[T]:
        desc = (predicate if isinstance(predicate, AEDescriptor)
                else _as_filter(predicate).to_descriptor(_profile(self._bridge), self._item_cls))
        return ElementArray(self._bridge, self._container, self._want, self._item_cls, whose_spec(self._want, desc, self._item_container))

class TextStorage(AEObject):
    _class_code = 'ctxt'
    font = AEProp[str | None]('font', allow_missing=True)
    size = AEProp[int | float]('ptsz')
    color = _RGBProp('colr', allow_missing=True)
    background = _RGBProp('DAbc', allow_missing=True)
    baseline_offset = AEProp[float]('DAbo')
    first_line_head_indent = AEProp[float]('DAfl')
    head_indent = AEProp[float]('DAhi')
    tail_indent = AEProp[float]('DAti')
    line_spacing = AEProp[float]('DAls')
    multiple_line_height = AEProp[float]('DAlh')
    maximum_line_height = AEProp[float]('DAmx')
    minimum_line_height = AEProp[float]('DAmi')
    paragraph_spacing = AEProp[float]('DAps')
    underlined = AEProp[bool]('DAun')
    superscript = AEProp[int]('DAss')
    alignment = AEProp[str]('DAta', enum='TextAlignment')
    text_content = AEProp[str | None]('DNtc', allow_missing=True)
    text = text_content
    url = AEProp[str | None]('pURL', allow_missing=True)
    attachments = AEElements['AttachmentTextStorage']('atts', lambda: AttachmentTextStorage)
    attribute_runs = AEElements['TextStorage']('catr')
    characters = AEElements['TextStorage']('cha ')
    paragraphs = AEElements['TextStorage']('cpar')
    words = AEElements['TextStorage']('cwor')
    def bold(self) -> None: return DEVONthink._from_bridge(self._bridge).bold(self)
    def italicize(self) -> None: return DEVONthink._from_bridge(self._bridge).italicize(self)
    def plain(self) -> None: return DEVONthink._from_bridge(self._bridge).plain(self)
    def reformat(self) -> None: return DEVONthink._from_bridge(self._bridge).reformat(self)
    def scroll_to_visible(self) -> None: return DEVONthink._from_bridge(self._bridge).scroll_to_visible(self)
    def strike(self) -> None: return DEVONthink._from_bridge(self._bridge).strike(self)
    def unbold(self) -> None: return DEVONthink._from_bridge(self._bridge).unbold(self)
    def underline(self) -> None: return DEVONthink._from_bridge(self._bridge).underline(self)
    def unitalicize(self) -> None: return DEVONthink._from_bridge(self._bridge).unitalicize(self)
    def unstrike(self) -> None: return DEVONthink._from_bridge(self._bridge).unstrike(self)
    def ununderline(self) -> None: return DEVONthink._from_bridge(self._bridge).ununderline(self)

class AttachmentTextStorage(TextStorage):
    _class_code = 'atts'
    file_name = _AttachmentFileProp('atfn', allow_missing=True)

class Reminder(AEObject):
    _class_code = 'DTrm'
    alarm = AEProp[str]('DRal', enum='ReminderAlarm')
    alarm_number = AEProp[str]('DRal', enum='ReminderAlarm')
    alarm_string = AEProp[str]('DRas')
    day_of_week = AEProp[str]('DRdw', enum='ReminderDay')
    day_of_week_number = AEProp[str]('DRdw', enum='ReminderDay')
    due_date = AEProp[datetime]('DRdu')
    interval = AEProp[int]('DTiv')
    masc = AEProp[int]('DRmc')
    mask = AEProp[int]('DRmc')
    schedule = AEProp[str]('DRsc', enum='ReminderSchedule')
    schedule_number = AEProp[str]('DRsc', enum='ReminderSchedule')
    week_of_month = AEProp[str]('DRnw', enum='ReminderWeek')
    week_of_month_number = AEProp[str]('DRnw', enum='ReminderWeek')

class Record(AEObject):
    _class_code = 'DTrc'
    text_storage = AEProp[TextStorage]('ctxt')
    attributes_modification_date = AEProp[datetime | None]('DTar', allow_missing=True)
    has_text_layer = AEReadOnly[bool]('DThl')
    isbn = AEReadOnly[str | None]('isbn', allow_missing=True)
    language = AEReadOnly[str | None]('lang', allow_missing=True)
    location_with_name = AEReadOnly[str | None]('DTlx', allow_missing=True)
    markdown_source = AEReadOnly[str | None]('mkds', allow_missing=True)
    front_matter = AEReadOnly[dict[str, Any] | None]('DTfm', allow_missing=True)
    original_name = AEReadOnly[str]('onam')
    sheet_source = AEProp[str | None]('shts', allow_missing=True)
    unlinked_wiki_links = AEReadOnly[list[str]]('DTuw')
    id = AEReadOnly[int]('ID  ')
    mime_type = AEReadOnly[str]('DTmt')
    uuid = AEReadOnly[str]('UUID')
    addition_date = AEReadOnly[datetime]('DTad')
    addition = AEReadOnly[datetime]('DTad')
    aliases = AEProp[str]('DTal')
    altitude = AEProp[float]('galt')
    annotation = AEProp['Record']('DTan')
    annotation_record = AEProp['Record']('DTan')
    annotation_count = AEReadOnly[int]('DTna')
    annotationcount = AEReadOnly[int]('DTna')
    web_archive = AEReadOnly[bytes]('DNav')
    archive = AEReadOnly[bytes]('DNav')
    attached_script = AEProp[str | None]('DTac', allow_missing=True)
    attachment_count = AEReadOnly[int]('DTnt')
    attachmentcount = AEReadOnly[int]('DTnt')
    bates_number = AEProp[int]('BTbn')
    cells = AEProp[list[Any]]('DTce')
    character_count = AEReadOnly[int]('DTcc')
    charactercount = AEReadOnly[int]('DTcc')
    color = _RGBProp('colr', allow_missing=True)
    columns = AEReadOnly[list[Any]]('DTcl')
    comment = AEProp[str]('DTco')
    content_hash = AEReadOnly[str]('DTdi')
    creation_date = AEProp[datetime]('DTcr')
    creation = AEProp[datetime]('DTcr')
    custom_meta_data = AEProp[dict[str, Any]]('DTcm')
    data = AEProp[bytes]('tdta')
    database = AEReadOnly['Database']('DTkb')
    date = AEProp[datetime]('DTda')
    digital_object_identifier = AEReadOnly[str | None]('Ddoi', allow_missing=True)
    dimensions = AEReadOnly[list[Any]]('pdim')
    document_amount = AEReadOnly[str | None]('DTdm', allow_missing=True)
    document_date = AEReadOnly[datetime | None]('DTdd', allow_missing=True)
    all_document_dates = AEReadOnly[list[Any]]('Dadd')
    document_dates = AEReadOnly[list[Any]]('Dadd')
    document_name = AEReadOnly[str]('DTpn')
    meta_data = AEReadOnly[dict[str, Any]]('mtdt')
    document_properties = AEReadOnly[dict[str, Any]]('mtdt')
    dpi = AEReadOnly[Any]('DTdp')
    duplicates = AEReadOnly[list[Any]]('DTdu')
    duration = AEReadOnly[float]('pdur')
    exclude_from_chat = AEProp[bool]('DTxi')
    exclude_from_classification = AEProp[bool]('DTxc')
    exclude_from_search = AEProp[bool]('DTxs')
    exclude_from_see_also = AEProp[bool]('DTxa')
    exclude_from_tagging = AEProp[bool]('DTxt')
    exclude_from_wiki_linking = AEProp[bool]('DTxw')
    filename = AEReadOnly[str]('DTfe')
    geolocation = AEProp[str | None]('gloc', allow_missing=True)
    height = AEReadOnly[Any]('phit')
    image = AEProp[Any]('imaA')
    indexed = AEReadOnly[bool]('DTix')
    interval = AEProp[float]('DTiv')
    encrypted = AEReadOnly[bool]('DTey')
    is_encrypted = AEReadOnly[bool]('DTey')
    pending = AEReadOnly[bool]('DTpd')
    is_pending = AEReadOnly[bool]('DTpd')
    kind = AEReadOnly[str]('DTki')
    label = AEProp[int]('DTla')
    latitude = AEProp[float]('glat')
    location = AEReadOnly[str]('DTlo')
    location_group = AEReadOnly['Record']('DTlg')
    locking = AEProp[bool]('DTlc')
    longitude = AEProp[float]('glon')
    modification_date = AEProp[datetime]('DTmo')
    modification = AEProp[datetime]('DTmo')
    name = AEProp[str]('pnam')
    name_without_date = AEReadOnly[str]('DTns')
    name_without_dates = AEReadOnly[str]('DTns')
    name_without_extension = AEReadOnly[str]('DTnw')
    newest_document_date = AEReadOnly[datetime | None]('Dndd', allow_missing=True)
    number_of_duplicates = AEReadOnly[int]('DTnd')
    number_of_hits = AEProp[int]('DTnh')
    number_of_replicants = AEReadOnly[int]('DTnr')
    oldest_document_date = AEReadOnly[datetime | None]('Dodd', allow_missing=True)
    opening_date = AEReadOnly[datetime | None]('DTon', allow_missing=True)
    opening = AEReadOnly[datetime | None]('DTon', allow_missing=True)
    page_count = AEReadOnly[int]('DTpc')
    pagecount = AEReadOnly[int]('DTpc')
    paginated_pdf = AEReadOnly[bytes]('pgPD')
    path = AEProp[str]('ppth')
    plain_text = AEProp[str]('DTpl')
    plaintext = AEProp[str]('DTpl')
    proposed_filename = AEReadOnly[str]('DTfn')
    rating = AEProp[int]('DTrt')
    reference_url = AEReadOnly[str]('rURL')
    reminder = AEProp[Reminder | None]('DTrm', allow_missing=True)
    rich_text = AEProp[Any]('DTri')
    richtext = AEProp[Any]('DTri')
    score = AEReadOnly[float]('DTso')
    size = AEReadOnly[int]('ptsz')
    source = AEProp[str]('conT')
    state = AEProp[bool]('DTst')
    state_visibility = AEProp[bool]('DTvi')
    state_visible = AEProp[bool]('DTvi')
    tag_type = AEReadOnly[str]('DTtt', enum='TagType')
    tags = AEProp[list[Any]]('tags')
    thumbnail = AEProp[Any]('DTth')
    type = AEReadOnly[str]('DTty', enum='DataType')
    unread = AEProp[bool]('DTur')
    url = AEProp[str]('pURL')
    width = AEReadOnly[Any]('pwid')
    word_count = AEReadOnly[int]('DTwc')
    wordcount = AEReadOnly[int]('DTwc')
    record_type = AEReadOnly[str]('DTty', enum='DataType')
    children = AEElements['Record']('DTch')
    parents = AEElements['Record']('DTpr')
    incoming_references = AEElements['Record']('DTic')
    outgoing_references = AEElements['Record']('DToc')
    incoming_wiki_references = AEElements['Record']('DTwr')
    outgoing_wiki_references = AEElements['Record']('DTow')
    def item_link(self, *, page: int | None = None, line: int | None = None,
                  row: int | None = None, search: str | None = None,
                  section: str | None = None, start: int | None = None,
                  length: int | None = None, time: int | float | None = None,
                  reveal: bool = False, opentab: bool = False,
                  openexternally: bool = False, app: str | None = None) -> str:
        """Return this record's ``x-devonthink-item://`` link.

        The ``uuid`` property is read exactly once; no other Apple Event is sent.
        """
        return _item_link(self, page=page, line=line, row=row, search=search,
                          section=section, start=start, length=length, time=time,
                          reveal=reveal, opentab=opentab,
                          openexternally=openexternally, app=app)
    def clear_reminder(self) -> None:
        """Remove this record's reminder."""
        self.reminder = None
    def delete(self, *, in_: Record | None = None) -> bool: return DEVONthink._from_bridge(self._bridge).delete(self, in_=in_)
    def move(self, to: Record, *, from_: Record | None = None) -> Record: return DEVONthink._from_bridge(self._bridge).move(self, to, from_=from_)
    def duplicate(self, to: Record) -> Record: return DEVONthink._from_bridge(self._bridge).duplicate(self, to)
    def replicate(self, to: Record) -> Record: return DEVONthink._from_bridge(self._bridge).replicate(self, to)

class RecordList(list[Record]):
    """Materialized records with property projections in result order."""
    @overload
    def __getitem__(self, index: int) -> Record: ...
    @overload
    def __getitem__(self, index: slice) -> RecordList: ...
    @overload
    def __getitem__(self, index: str) -> list[Any]: ...
    @overload
    def __getitem__(self, index: list[str]) -> list[dict[str, Any]]: ...
    def __getitem__(self, index):
        if isinstance(index, (str, list)):
            for name in [index] if isinstance(index, str) else index:
                if not isinstance(name, str):
                    raise TypeError('Property names must be strings')
                if name not in Record._properties:
                    raise AttributeError(f'Record has no Apple Event property {name!r}')
            if len(self) >= 2 and isinstance(self[0], Record):
                bridge = self[0]._bridge
                if _queueable(bridge) and all(isinstance(rec, Record) and rec._bridge is bridge for rec in self):
                    rows = self._project_native([index] if isinstance(index, str) else index, bridge)
                    return [row[index] for row in rows] if isinstance(index, str) else rows
            if isinstance(index, str):
                return [getattr(rec, index) for rec in self]
            return [rec.get_properties(index) for rec in self]
        result = super().__getitem__(index)
        return RecordList(result) if isinstance(index, slice) else result

    def _project_native(self, fields, bridge):
        by_cls = {}
        for rec in self:
            cls = type(rec)
            if cls not in by_cls:
                by_cls[cls] = rec._property_projections(fields)
        first_proj = by_cls[type(self[0])]
        if not first_proj:
            return [{} for _ in self]
        pall = any(_uses_pall(proj) for proj in by_cls.values())
        reco_keys = (tuple(dict.fromkeys(code for proj in by_cls.values()
                                         for _, code in proj.values() if code not in _PALL_OMITTED_CODES))
                     if pall else None)
        records_per_wave = _QUEUE_LIMIT if pall else max(1, _QUEUE_LIMIT // len(first_proj))
        rows = []
        # Use the exact result specifiers, not UUID lookups or a new collection query:
        # search scores are attached to these results, and repeats are separate slots.
        for start in range(0, len(self), records_per_wave):
            wave = super().__getitem__(slice(start, start + records_per_wave))
            if pall:
                replies = _get_wave(bridge, (prop_spec('pALL', rec._spec) for rec in wave), reco_keys=reco_keys)
                partial, missing_jobs = [], []
                for idx, (rec, reply) in enumerate(zip(wave, replies)):
                    proj = by_cls[type(rec)]
                    raw = _checked_get(reply)
                    if not isinstance(raw, dict):
                        raise ValueError('Apple Event properties reply is not a record')
                    decoded = {}
                    for name, (descriptor, code) in proj.items():
                        key = code if code in raw else _PALL_ALIASES.get(code, code)
                        if code in _PALL_OMITTED_CODES or key not in raw:
                            missing_jobs.append((idx, name, descriptor, rec.ae_prop(descriptor.code)))
                        else:
                            decoded[name] = descriptor._decode(raw[key], bridge)
                    partial.append((proj, decoded))
                if missing_jobs:
                    extra_replies = _get_wave(bridge, (spec for _, _, _, spec in missing_jobs))
                    for (idx, name, descriptor, _), reply in zip(missing_jobs, extra_replies):
                        partial[idx][1][name] = descriptor._decode(_checked_get(reply), bridge)
                for proj, decoded in partial:
                    rows.append({name: decoded[name] for name in proj})
            else:
                specs = [prop_spec(code, rec._spec) for rec in wave for _, code in by_cls[type(rec)].values()]
                replies = iter(_get_wave(bridge, specs))
                for rec in wave:
                    rows.append({name: descriptor._decode(_checked_get(next(replies)), bridge)
                                 for name, (descriptor, _) in by_cls[type(rec)].items()})
        return rows


def _as_record_list(value: Any) -> Any:
    if value is None or _is_missing(value):
        return RecordList()
    return RecordList(value) if isinstance(value, list) else value


class SmartGroup(Record):
    _class_code = 'DTsg'
    exclude_subgroups = AEProp[bool]('DTqx')
    highlight_occurrences = AEProp[bool]('DTqh')
    search_group = AEProp[Record | None]('DTqg', allow_missing=True)
    search_predicates = AEProp[str | None]('DTqt', allow_missing=True)
    search_term = search_predicates

class TagGroup(Record):
    _class_code = 'DTta'

class Database(AEObject):
    _class_code = 'DTkb'
    versioning = AEProp[bool]('DTvs')
    versions_group = AEReadOnly[Record | None]('DTvg', allow_missing=True)
    exclude_from_chat = AEProp[bool]('DTxi')
    spotlight_indexing = AEProp[bool]('DTsi')
    case_insensitive_tagging = AEProp[bool]('DTtc')
    filename = AEReadOnly[str | None]('DTfe', allow_missing=True)
    id = AEReadOnly[int]('ID  ')
    uuid = AEReadOnly[str]('UUID')
    annotations_group = AEReadOnly['Record']('DTas')
    comment = AEProp[str]('DTco')
    current_group = AEReadOnly['Record']('DTcg')
    incoming_group = AEReadOnly['Record']('DTig')
    encrypted = AEReadOnly[bool]('DTey')
    is_encrypted = AEReadOnly[bool]('DTey')
    read_only = AEReadOnly[bool]('DTry')
    is_read_only = AEReadOnly[bool]('DTry')
    name = AEProp[str]('pnam')
    path = AEReadOnly[str]('ppth')
    root = AEReadOnly['Record']('DTro')
    sync_group = AEReadOnly['Record']('DTyg')
    tags_group = AEReadOnly['Record']('DTts')
    trash_group = AEReadOnly['Record']('DTtg')
    records = AEElements[Record]('DTrc', Record, deprecated=(
        'Database.records maps to DEVONthink’s hidden top-level DTrc element. '
        'Use Database.contents or Database.root.children instead.'))
    contents = AEElements[Record]('DTcn', Record)
    parents = AEElements[Record]('DTpr', Record)
    smart_groups = AEElements[SmartGroup]('DTsg', SmartGroup)
    tag_groups = AEElements[TagGroup]('DTta', TagGroup)
    def close(self, *, saving: str | EnumValue | None = None) -> None: return DEVONthink._from_bridge(self._bridge).close(self, saving=saving)
    def create_record_with(self, properties: dict[str, Any]) -> Record: return DEVONthink._from_bridge(self._bridge).create_record_with(properties, in_=self.root)
    def search(self, query: str, *, comparison: str | EnumValue | None = None, exclude_subgroups: bool = False) -> RecordList: return DEVONthink._from_bridge(self._bridge).search(query, in_=self, comparison=comparison, exclude_subgroups=exclude_subgroups)

class ThinkTab(AEObject):
    _class_code = 'thtb'
    plain_text = AEReadOnly[str | None]('DTpl', allow_missing=True)
    text_storage = AEProp[TextStorage]('ctxt')
    selected_text = AEProp[TextStorage]('subs')
    id = AEReadOnly[int]('ID  ')
    pdf = AEReadOnly[bytes]('pPDF')
    web_archive = AEReadOnly[bytes]('DNav')
    archive = AEReadOnly[bytes]('DNav')
    current_line = AEReadOnly[int]('DTli')
    current_movie_frame = AEReadOnly[bytes]('DTmf')
    current_time = AEProp[float]('DTti')
    current_movie_time = AEProp[float]('DTti')
    current_page = AEProp[int]('DTpe')
    database = AEReadOnly['Database']('DTkb')
    content_record = AEReadOnly['Record']('DTdr')
    document_record = AEReadOnly['Record']('DTdr')
    loading = AEReadOnly[bool]('iLdg')
    is_loading = AEReadOnly[bool]('iLdg')
    number_of_columns = AEReadOnly[int]('DTcs')
    number_of_rows = AEReadOnly[int]('DTrw')
    paginated_pdf = AEReadOnly[bytes]('pgPD')
    reference_url = AEReadOnly[str]('rURL')
    selected_column = AEProp[int]('DTsn')
    selected_columns = AEReadOnly[list[Any]]('DTsc')
    selected_row = AEProp[int]('DTsr')
    selected_rows = AEReadOnly[list[Any]]('DTsw')
    source = AEReadOnly[str]('conT')
    think_window = AEReadOnly['ThinkWindow']('thwi')
    url = AEProp[str]('pURL')
    def close(self, *, saving: str | EnumValue | None = None) -> None: return DEVONthink._from_bridge(self._bridge).close(self, saving=saving)
    def save(self) -> None: return DEVONthink._from_bridge(self._bridge).save(self)

class ThinkWindow(AEObject):
    _class_code = 'thwi'
    id = AEReadOnly[int]('ID  ')
    name = AEReadOnly[str]('pnam')
    index = AEProp[int]('pidx')
    visible = AEProp[bool]('pvis')
    bounds = AEProp[list[int]]('pbnd')
    closeable = AEReadOnly[bool]('hclb')
    miniaturizable = AEReadOnly[bool]('ismn')
    miniaturized = AEProp[bool]('pmnd')
    resizable = AEReadOnly[bool]('prsz')
    zoomable = AEReadOnly[bool]('iszm')
    zoomed = AEProp[bool]('pzum')
    plain_text = AEReadOnly[str | None]('DTpl', allow_missing=True)
    text_storage = AEProp[TextStorage]('ctxt')
    selected_text = AEProp[TextStorage]('subs')
    pdf = AEReadOnly[bytes]('pPDF')
    web_archive = AEReadOnly[bytes]('DNav')
    archive = AEReadOnly[bytes]('DNav')
    current_line = AEReadOnly[int]('DTli')
    current_movie_frame = AEReadOnly[bytes]('DTmf')
    current_time = AEProp[float]('DTti')
    current_movie_time = AEProp[float]('DTti')
    current_page = AEProp[int]('DTpe')
    current_tab = AEProp['ThinkTab']('cutb')
    current_think_tab = AEProp['ThinkTab']('cutb')
    database = AEReadOnly['Database']('DTkb')
    content_record = AEReadOnly['Record']('DTdr')
    document_record = AEReadOnly['Record']('DTdr')
    loading = AEReadOnly[bool]('iLdg')
    is_loading = AEReadOnly[bool]('iLdg')
    number_of_columns = AEReadOnly[int]('DTcs')
    number_of_rows = AEReadOnly[int]('DTrw')
    paginated_pdf = AEReadOnly[bytes]('pgPD')
    reference_url = AEReadOnly[str]('rURL')
    selected_column = AEProp[int]('DTsn')
    selected_columns = AEReadOnly[list[Any]]('DTsc')
    selected_row = AEProp[int]('DTsr')
    selected_rows = AEReadOnly[list[Any]]('DTsw')
    source = AEReadOnly[str]('conT')
    url = AEProp[str]('pURL')
    tabs = AEElements[ThinkTab]('thtb', ThinkTab)
    def close(self, *, saving: str | EnumValue | None = None) -> None: return DEVONthink._from_bridge(self._bridge).close(self, saving=saving)
    def save(self) -> None: return DEVONthink._from_bridge(self._bridge).save(self)

class DocumentWindow(ThinkWindow):
    _class_code = 'cowi'
    content_record = AEProp[Record]('DTdr')
    record = AEProp[Record]('DTrc')

class ViewerWindow(ThinkWindow):
    _class_code = 'brws'
    root = AEProp['Record']('DTro')
    search_query = AEProp[str]('DTss')
    search_results = AEProp[list[Record]]('DTru')
    selection = AEProp[list[Record]]('DTsl')
    selected_records = AEElements[Record]('DTsd', Record)

_OBJECT_CLASSES = {
    'DTkb': Database, 'DTrc': Record, 'DTcn': Record, 'DTch': Record, 'DTpr': Record, 'DTsd': Record,
    'DTic': Record, 'DToc': Record, 'DTwr': Record, 'DTow': Record, 'DTsg': SmartGroup, 'DTsx': SmartGroup,
    'DTta': TagGroup, 'DTrm': Reminder, 'thwi': ThinkWindow, 'cowi': DocumentWindow, 'brws': ViewerWindow,
    'thtb': ThinkTab, 'atts': AttachmentTextStorage,
    **dict.fromkeys(('subs', 'ctxt', 'catr', 'cha ', 'cpar', 'cwor'), TextStorage),
}

def object_for_spec(bridge, spec):
    return _OBJECT_CLASSES.get(spec_want_code(spec), AEObject)(bridge, spec)

_Target = AEObject | ElementArray[Any] | AEDescriptor


def _check_sheet_target(target):
    if target is not None and not isinstance(target, (Record, ThinkWindow, ThinkTab, AEDescriptor)):
        raise TypeError('Sheet target requires an object specifier (Record, ThinkWindow or ThinkTab)')


class DEVONthink(AEObject, AutomationConfig):
    _class_code = 'DTpa'
    name = AEReadOnly[str]('pnam')
    frontmost = AEReadOnly[bool]('pisf')
    version = AEReadOnly[str]('vers')
    current_chat_engine = AEReadOnly[EnumValue | None]('DTci', allow_missing=True)
    current_chat_model = AEReadOnly[str | None]('DTcd', allow_missing=True)
    label_names = AEReadOnly[list[str] | None]('DTln', allow_missing=True)
    meta_data_definitions = AEReadOnly[list[dict[str, Any]] | None]('MDds', record_type='MDdf', allow_missing=True)
    metadata_definitions = AEReadOnly[list[dict[str, Any]] | None]('MDds', record_type='MDdf', allow_missing=True)
    strict_duplicate_recognition = AEProp[bool]('DTrg')
    bates_number = AEProp[int]('BTbn')
    cancelled_progress = AEReadOnly[bool]('DTca')
    current_group = AEReadOnly['Record']('DTcg')
    current_workspace = AEReadOnly[str]('DTcw')
    current_database = AEReadOnly['Database']('DTcu')
    currentdatabase = AEReadOnly['Database']('DTcu')
    content_record = AEReadOnly['Record']('DTdr')
    document_record = AEReadOnly['Record']('DTdr')
    inbox = AEReadOnly['Database']('DTib')
    incoming_group = AEReadOnly['Record']('DTig')
    preferred_import_destination = AEReadOnly['Record']('DTid')
    incoming_group_for_external_sources = AEReadOnly['Record']('DTid')
    last_downloaded_response = AEReadOnly[dict[str, Any] | None]('DTlr', record_type='HTrs', allow_missing=True)
    last_downloaded_url = AEReadOnly[str]('DTld')
    reading_list = AEReadOnly[list[dict[str, Any]]]('DTrl', record_type='RDLp', allow_missing=True)
    selection = AEReadOnly[list[Any]]('DTsl')
    workspaces = AEReadOnly[list[Any]]('DTws')
    databases = AEElements[Database]('DTkb', Database)
    selected_records = AEElements[Record]('DTsd', Record)
    think_windows = AEElements[ThinkWindow]('thwi', ThinkWindow)
    document_windows = AEElements[DocumentWindow]('cowi', DocumentWindow)
    viewer_windows = AEElements[ViewerWindow]('brws', ViewerWindow)
    def __init__(self, bundle_id: str | None = None, *, sender=None, timeout: float = 60.0, terminology: str | TerminologyProfile | None = None):
        super().__init__(AEBridge(bundle_id, sender=sender, timeout=timeout, terminology=terminology), None)
    @property
    def terminology(self) -> TerminologyProfile: return self._bridge.terminology
    @classmethod
    def _from_bridge(cls, bridge):
        obj = cls.__new__(cls); AEObject.__init__(obj, bridge, None); return obj
    def _command(self, key: str, /, direct: Any = None, **kwargs: Any) -> Any:
        command = key if key.endswith('Cmd') else key + 'Cmd'
        if command not in self.terminology.commands:
            raise UnsupportedFeatureError(f'{self.terminology.name}: command {command!r} is not supported')
        info = self.terminology.commands[command]
        if isinstance(direct, ElementArray):
            direct = direct._selection
        elif isinstance(direct, AEObject):
            direct = direct._spec
            if direct is None:
                raise TypeError(f'{command} requires an object specifier, not a detached object')
        if command in self.terminology.direct_arguments:
            shape = self.terminology.direct_arguments[command]
            if shape is None and direct is not None:
                raise UnsupportedFeatureError(f'{self.terminology.name}: {command} has no direct target argument')
            if shape is not None:
                if direct is None and not shape['optional']:
                    raise TypeError(f'{command} requires a direct argument')
                if direct is not None and shape['types'] == ['specifier']:
                    if not isinstance(direct, AEDescriptor) or uncode(direct.type) != 'obj ':
                        raise TypeError(f'{command} requires an object specifier')
        argmap = {snake(k): v['AppleEventCode'] for k, v in info.get('Arguments', {}).items()}
        params = {}
        for name, value in kwargs.items():
            keyname = name
            if name not in argmap and name.endswith('_') and keyword.iskeyword(name[:-1]): keyname = name[:-1]
            if keyname not in argmap and not any(keyname == snake(key) for key in self.terminology._extension_arguments.get(command, ())):
                raise TypeError(f'Unexpected argument: {name}')
            if value is not None:
                code = argmap.get(keyname)
                if code is None:
                    raise UnsupportedFeatureError(f'{self.terminology.name}: {command} argument {name!r} is not supported')
                params[code] = value
        for required in self.terminology.required_arguments.get(command, []):
            if info['Arguments'][required]['AppleEventCode'] not in params:
                raise TypeError(f'{command} requires argument {snake(required)!r}')
        result = self._bridge.event(info['AppleEventClassCode'], info['AppleEventCode'], direct, **params)
        types = self.terminology.result_types.get(command, [])
        record_codes = {self.terminology.record_types[t.removesuffix('[]')]
                        for t in types if t.removesuffix('[]') in self.terminology.record_types}
        if record_codes:
            result = _decode_records(result, record_codes, self._bridge)
        if 'missing value' in types and _is_missing(result):
            return None
        if 'raw data' in types and isinstance(result, AEDescriptor) and uncode(result.type) == '****':
            return result.data
        return result
    def _find(self, key: str, direct: Any, **kwargs: Any) -> Any:
        """Run a single-object lookup; any miss (missing value or object-not-found error) returns None."""
        try:
            result = self._command(key, direct, **kwargs)
        except AppleEventObjectNotFoundError:
            return None
        return None if _is_missing(result) else result
    def call_command(self, cmd_name: str, direct: Any = None, **kwargs: Any) -> Any: return self._command(cmd_name, direct, **kwargs)
    def search(self, query: str, in_: Record | Database | None = None, comparison: str | EnumValue | None = None, exclude_subgroups: bool = False) -> RecordList:
        if comparison is not None: comparison = self._resolve_enum('SearchCompare', comparison)
        if isinstance(in_, Database): in_ = in_.root
        return _as_record_list(self._command('search', query, in_=in_, comparison=comparison,
                                             exclude_subgroups=exclude_subgroups))
    def _record_properties(self, properties, item_cls=Record):
        converted = AERecord()
        for key, value in properties.items():
            if item_cls in (Record, SmartGroup) and key in ('type', 'record_type', 'DTty'):
                converted['DTty'] = self._resolve_enum('DataType', value)
                continue
            name = {'colr': 'color', 'DAbc': 'background', 'atfn': 'file_name'}.get(key, key)
            descriptor = getattr(item_cls, name, None) or getattr(item_cls, snake(name), None)
            if isinstance(descriptor, AEReadOnly):
                key, value = descriptor.code, descriptor._encode(value, self.terminology)
            elif item_cls in (Record, SmartGroup) and key == 'content':
                key = 'pcnt'
            converted[_property_code(self.terminology, item_cls, key)] = value
        return converted
    def create_record_with(self, properties: dict[str, Any], in_: Record | Database | None = None) -> Record:
        record_type = None
        fields = {}
        for key, value in properties.items():
            if key == 'DTty' or snake(key) in ('type', 'record_type'):
                resolved = self._resolve_enum('DataType', value)
                if record_type is not None and record_type != resolved:
                    raise ValueError('Conflicting type, record_type or DTty values')
                record_type = resolved
                fields['DTty'] = resolved
            else:
                fields[key] = value
        converted = self._record_properties(fields, SmartGroup if record_type == EnumValue('DTsg') else Record)
        if isinstance(in_, Database): in_ = in_.root
        return self._command('create', converted, in_=in_)
    def classify(self, record: Record, *, in_: Database | None = None, comparison: str | EnumValue | None = None) -> RecordList:
        if comparison is not None: comparison = self._resolve_enum('CompareType', comparison)
        return _as_record_list(self._command('classify', record=record, in_=in_, comparison=comparison))
    def delete(self, record: Record | list[Record], *, in_: Record | None = None) -> bool: return self._command('delete', record=record, in_=in_)
    def move(self, record: Record | list[Record], to: Record, *, from_: Record | None = None) -> Record: return self._command('move', record=record, to=to, from_=from_)
    def duplicate(self, record: Record | list[Record], to: Record) -> Record: return self._command('duplicate', record=record, to=to)
    def replicate(self, record: Record | list[Record], to: Record) -> Record: return self._command('replicate', record=record, to=to)
    def convert(self, record: Record | list[Record], *, in_: Record | None = None, to: str | EnumValue | None = None) -> Record:
        if to is not None: to = self._resolve_enum('ConvertType', to)
        return self._command('convert', record=record, in_=in_, to=to)
    def consolidate(self, record: Record) -> bool: return self._command('consolidate', record=record)
    def deconsolidate(self, record: Record, *, to: str | Path | None = None) -> bool: return self._command('deconsolidate', record=record, to=None if to is None else _path_text(to))
    def compress_database(self, database: Database, to: str | Path) -> bool: return self._command('compressDatabase', database=database, to=_path_text(to))
    def merge(self, records: list[Record], in_: Record | None = None) -> Record: return self._command('merge', records=records, in_=in_)
    def compare(self, record: Record | None = None, content: str | None = None, to: Database | None = None, comparison: str | EnumValue | None = None) -> RecordList:
        if comparison is not None: comparison = self._resolve_enum('CompareType', comparison)
        return _as_record_list(self._command('similar', record=record, content=content, to=to, comparison=comparison))
    def export(self, record: Record, to: str | Path) -> str: return self._command('export', record=record, to=_path_text(to))
    def verify_database(self, database: Database) -> int: return self._command('verifyDatabase', database=database)
    def optimize_database(self, database: Database) -> bool: return self._command('optimizeDatabase', database=database)
    def synchronize(self, record: Record | None = None, database: Database | None = None) -> bool:
        if record is not None and database is not None: raise ValueError('synchronize accepts only one target')
        return self._command('synchronize', record=record, database=database)
    def get_record_with_uuid(self, uuid: str, in_: Database | None = None) -> Record | None: return self._find('getRecordWithUUID', uuid, in_=in_)
    def _resolve_uuids(self, uuids: Sequence[str], *, in_: Database | None = None,
                       dedupe: bool = False) -> tuple[list[str], list[Record | None]]:
        items = list(uuids)
        if not items:
            return [], []
        if any(not isinstance(u, str) or not u for u in items):
            raise ValueError('uuids must be non-empty strings')
        if dedupe:
            items = list(dict.fromkeys(items))
        info = self.terminology.commands['getRecordWithUUIDCmd']
        params = {} if in_ is None else {info['Arguments']['in']['AppleEventCode']: in_}
        if len(items) == 1 or not _queueable(self._bridge):
            return items, [self.get_record_with_uuid(u, in_=in_) for u in items]
        replies = self._bridge.pipeline([
            (info['AppleEventClassCode'], info['AppleEventCode'], u, params) for u in items
        ])
        resolved: list[Record | None] = []
        for reply in replies:
            if isinstance(reply, AppleEventObjectNotFoundError):
                resolved.append(None)
                continue
            value = _checked_get(reply)
            resolved.append(None if value is None or _is_missing(value) else value)
        return items, resolved

    def get_records_with_uuids(self, uuids: Sequence[str], *, in_: Database | None = None) -> RecordList:
        """Resolve multiple UUIDs in pipelined waves; missing UUIDs are omitted."""
        _, resolved = self._resolve_uuids(uuids, in_=in_)
        return RecordList(rec for rec in resolved if rec is not None)

    def get_records_by_uuid(self, uuids: Sequence[str], *, in_: Database | None = None) -> dict[str, Record | None]:
        """Resolve multiple UUIDs in pipelined waves, mapping each requested UUID to Record or None."""
        items, resolved = self._resolve_uuids(uuids, in_=in_, dedupe=True)
        return dict(zip(items, resolved))
    def get_record_at(self, location: str, in_: Database | None = None) -> Record | None: return self._find('getRecordAtLocation', location, in_=in_)
    def get_database_with_uuid(self, uuid: str) -> Database | None: return self._find('getDatabaseWithUUID', uuid)
    def get_database_with_id(self, id_: int) -> Database | None: return self._find('getDatabaseWithID', id_)
    def create_location(self, location: str, in_: Database | None = None) -> Record: return self._command('createLocation', location, in_=in_)
    def import_path(self, path: str | Path, *, from_: str | None = None, name: str | None = None, placeholders: dict[str, Any] | None = None, to: Record | None = None, type: str | EnumValue | None = None) -> Record:
        if type is not None: type = self._resolve_enum('DataType', type)
        return self._command('import', _path_text(path), from_=from_, name=name, placeholders=placeholders, to=to, type=type)
    def index_path(self, path: str | Path, *, to: Record | None = None, type: str | EnumValue | None = None) -> Record:
        if type is not None: type = self._resolve_enum('DataType', type)
        return self._command('index', _path_text(path), to=to, type=type)
    def get_rich_text_of(self, source: str, base_url: str | None = None) -> str: return self._command('getRichText', source, base_url=base_url)
    def get_text_of(self, source: str) -> str: return self._command('getText', source)
    def open_database(self, path: str | Path) -> Database: return self._command('openDatabase', _path_text(path))
    def create_database(self, path: str | Path) -> Database: return self._command('createDatabase', _path_text(path))
    def do_javascript(self, code: str, in_: ThinkWindow | None = None) -> str: return self._command('doJavaScript', code, in_=in_)

    # Standard and Extended Text suites.
    def close(self, target: _Target, *, saving: str | EnumValue | None = None,
              saving_in: str | Path | None = None) -> None:
        if saving is not None: saving = self._resolve_enum('SaveOptions', saving)
        self._command('close', target, save_options=saving, file=None if saving_in is None else Path(saving_in))

    def save(self, target: _Target, *, in_: str | Path | None = None, as_: str | None = None) -> None:
        self._command('save', target, file=None if in_ is None else Path(in_), file_type=as_)

    def print_document(self, target: _Target | str | Path | list[str | Path], *,
                       with_properties: dict[str, Any] | AEDescriptor | None = None,
                       print_dialog: bool | None = None) -> None:
        """Print a window or tab specifier. File targets are supported only on DT3."""
        if isinstance(target, (str, Path, list)):
            if self.terminology.name == 'dt4':
                raise UnsupportedFeatureError('dt4: printCmd file targets are not supported; pass a window or tab specifier')
            target = [Path(path) for path in (target if isinstance(target, list) else [target])]
        if isinstance(with_properties, dict):
            with_properties = self._typed_record('print settings', with_properties, enums={'lweh': 'PrintingErrorHandling'})
        self._command('print', target, print_settings=with_properties, show_print_dialog=print_dialog)

    print_ = print_document

    def quit(self, *, saving: str | EnumValue | None = None) -> None:
        if saving is not None: saving = self._resolve_enum('SaveOptions', saving)
        self._command('quit', save_options=saving)

    def count(self, target: _Target, *, each: str | None = None) -> int:
        return self._command('count', target, object_class=None if each is None else typecode(self.terminology.class_code(each)))

    def exists(self, target: Any) -> bool:
        return self._command('exists', target)

    def make(self, new: str, *, at: AEObject | AEDescriptor | None = None, with_data: Any = None,
             with_properties: dict[str, Any] | AEDescriptor | None = None) -> AEObject | None:
        code = self.terminology.class_code(new)
        item_cls = {'DTrc': Record, 'ctxt': TextStorage, 'atts': AttachmentTextStorage}.get(code)
        if item_cls is not None and isinstance(with_properties, dict) and not isinstance(with_properties, AERecord):
            with_properties = self._record_properties(with_properties, item_cls)
        return self._command('make', object_class=typecode(code), location=at, object_data=with_data, key_dictionary=with_properties)

    def bold(self, target: _Target) -> None: self._command('bold', target)
    def italicize(self, target: _Target) -> None: self._command('italicize', target)
    def plain(self, target: _Target) -> None: self._command('plain', target)
    def reformat(self, target: _Target) -> None: self._command('reformat', target)
    def scroll_to_visible(self, target: _Target) -> None: self._command('scrollToVisible', target)
    def strike(self, target: _Target) -> None: self._command('strike', target)
    def unbold(self, target: _Target) -> None: self._command('unbold', target)
    def underline(self, target: _Target) -> None: self._command('underline', target)
    def unitalicize(self, target: _Target) -> None: self._command('unitalicize', target)
    def unstrike(self, target: _Target) -> None: self._command('unstrike', target)
    def ununderline(self, target: _Target) -> None: self._command('ununderline', target)

    # OCR and Imprint suites.
    def _typed_record(self, name, values, *, enums=None, typed=True):
        if not isinstance(values, AERecord):
            properties = {snake(key): code for key, code in self.terminology.record_type_properties[name].items()}
            record = AERecord()
            for key, value in values.items():
                code = properties.get(snake(key), key)
                if enums and code in enums: value = self._resolve_enum(enums[code], value)
                record[code] = value
            values = record
        if not typed:
            return values
        result = pack(values).coerce(self.terminology.record_types[name])
        if result is None:
            raise TypeError(f'Could not encode {name}')
        return result

    def convert_image(self, *, record: Record, to: Record | None = None, rotation: int | None = None,
                      type: str | EnumValue | None = None, waiting_for_reply: bool | None = None) -> Record | None:
        if type is not None: type = self._resolve_enum('OCRConvertType', type)
        return self._command('convertImage', record=record, to=to, rotation=rotation, type=type, waiting_for_reply=waiting_for_reply)

    def ocr(self, *, file: str | Path, attributes: dict[str, Any] | AEDescriptor | None = None,
            rotation: int | None = None, to: Record | None = None, type: str | EnumValue | None = None,
            waiting_for_reply: bool | None = None) -> Record | None:
        if type is not None: type = self._resolve_enum('OCRConvertType', type)
        if isinstance(attributes, dict):
            attributes = self._typed_record('PDF properties', attributes, typed=self.terminology.name == 'dt4')
        return self._command('ocr', file=_path_text(file), attributes=attributes, rotation=rotation,
                             to=to, type=type, waiting_for_reply=waiting_for_reply)

    def imprinter_configuration_names(self) -> list[str] | None:
        return self._command('imprinterConfigurationNames')

    def imprint_configuration(self, configuration: str, *, record: Record, waiting_for_reply: bool | None = None) -> bool:
        return self._command('imprintConfiguration', configuration, record=record, waiting_for_reply=waiting_for_reply)

    def imprint(self, *, record: Record, text: str, font: str, size: int, position: str | EnumValue,
                background_color: _RGB | None = None, foreground_color: _RGB | None = None,
                border_color: _RGB | None = None, border_style: str | EnumValue | None = None,
                border_width: int | None = None, occurrence: str | EnumValue | None = None,
                outlined: bool | None = None, rotation: int | None = None, strikethrough: bool | None = None,
                underlined: bool | None = None, x_offset: int | None = None, y_offset: int | None = None,
                waiting_for_reply: bool | None = None) -> bool:
        position = self._resolve_enum('ImprintPosition', position)
        if border_style is not None: border_style = self._resolve_enum('BorderStyleType', border_style)
        if occurrence is not None: occurrence = self._resolve_enum('OccurrenceType', occurrence)
        return self._command('imprint', record=record, text=text, font=font, size=size, position=position,
                             background_color=_pack_rgb(background_color), foreground_color=_pack_rgb(foreground_color),
                             border_color=_pack_rgb(border_color), border_style=border_style, border_width=border_width,
                             occurance=occurrence, outlined=outlined, rotation=rotation, strikethrough=strikethrough,
                             underlined=underlined, xoffset=x_offset, yoffset=y_offset, waiting_for_reply=waiting_for_reply)

    # Static command interfaces follow the installed scriptSuite/scriptTerminology.
    # Named dictionary arguments are keyword-only on new interfaces.
    def add_download(self, url: str, *, automatic: bool | None = None, password: str | None = None, referrer: str | None = None, user: str | None = None) -> bool:
        """Add a URL to the download manager."""
        return self._command('addDownload', url, automatic=automatic, password=password, referrer=referrer, user=user)

    def add_front_matter(self, value: Any, *, for_: str, to: Record) -> bool:
        """Add or update a single YAML/MultiMarkdown front matter key; None or '' removes it."""
        return self._command('addFrontMatter', typecode('msng') if value is None else value, for_=for_, to=to)

    def add_item_to_reading_list(self, *, record: Record | None = None, title: str | None = None, url: str | None = None) -> bool:
        """Add a record or URL to the reading list."""
        return self._command('addItemToReadingList', record=record, title=title, url=url)

    def add_metadata(self, value: Any, *, for_: str, to: Record) -> bool:
        """Set user-defined metadata; an unknown key adds a data definition."""
        return self._command('addMetadata', value, for_=for_, to=to)

    def add_tags(self, tags: list[str], *, to: Record | list[Record]) -> bool:
        """Add tags to one or more records using database tag matching and aliases."""
        return self._command('addTags', tags, to=to)

    def add_reminder(self, properties: dict[str, Any], *, to: Record) -> Reminder | None:
        """Add a reminder; schedule and due_date are required properties."""
        converted = AERecord()
        for name, value in properties.items():
            enum = Reminder._enum_properties.get(name)
            if enum is not None: value = self._resolve_enum(enum, value)
            converted[Reminder._properties.get(name, name)] = value
        if not {'DRsc', 'DRdu'} <= converted.keys():
            raise TypeError('add_reminder requires schedule and due_date properties')
        return self._command('addReminder', converted, to=to)

    def add_row(self, *, cells: list[Any] | None = None, target: Record | ThinkWindow | ThinkTab | AEDescriptor | None = None) -> bool:
        """Append a row; DT4 requires target and cells, DT3 uses the current sheet."""
        _check_sheet_target(target)
        return self._command('addRow', target, cells=cells)

    def convert_feed(self, source: str, *, base_url: str | None = None) -> str:
        """Convert RSS, RDF or Atom source to HTML."""
        return self._command('convertFeed', source, base_url=base_url)

    def create_formatted_note(self, url: str, *, agent: str | None = None, in_: Record | None = None, name: str | None = None, readability: bool | None = None, referrer: str | None = None, source: str | None = None) -> Record:
        """Create a formatted note from a web page, optionally using HTML source."""
        return self._command('createFormattedNote', url, agent=agent, in_=in_, name=name, readability=readability, referrer=referrer, source=source)

    def create_markdown(self, url: str, *, agent: str | None = None, in_: Record | None = None, name: str | None = None, readability: bool | None = None, referrer: str | None = None) -> Record:
        """Create a Markdown document from a web resource."""
        return self._command('createMarkdown', url, agent=agent, in_=in_, name=name, readability=readability, referrer=referrer)

    def create_pdf_document(self, url: str, *, agent: str | None = None, in_: Record | None = None, name: str | None = None, paginated: bool | None = None, readability: bool | None = None, referrer: str | None = None, width: int | float | None = None) -> Record:
        """Create a PDF from a web resource; width is in pixels."""
        return self._command('createPDFDocument', url, agent=agent, in_=in_, name=name, paginated=paginated, readability=readability, referrer=referrer, width=width)

    def create_thumbnail(self, *, for_: Record) -> bool:
        """Create/update a thumbnail asynchronously."""
        return self._command('createThumbnail', for_=for_)

    def create_web_document(self, url: str, *, agent: str | None = None, in_: Record | None = None, name: str | None = None, readability: bool | None = None, referrer: str | None = None) -> Record:
        """Create a picture, PDF or web archive from a web resource."""
        return self._command('createWebDocument', url, agent=agent, in_=in_, name=name, readability=readability, referrer=referrer)

    def define_custom_metadata(self, identifier: str, *, as_: str | None = None, title: str | None = None, values: list[str] | None = None, format: str | None = None, currency: str | None = None) -> dict[str, Any] | None:
        """Define or update an enabled custom metadata field in DT 4.5+ Settings > Data."""
        return self._command('defineCustomMetadata', identifier, type=as_, title=title, values=values, format=format, currency=currency)

    def delete_row(self, *, position: int, target: Record | ThinkWindow | ThinkTab | AEDescriptor | None = None) -> bool:
        """Remove a one-based row; DT4 requires target, DT3 uses the current sheet."""
        _check_sheet_target(target)
        return self._command('deleteRow', target, position=position)

    def delete_thumbnail(self, *, of: Record) -> bool:
        """Delete the record's existing thumbnail."""
        return self._command('deleteThumbnail', of=of)

    def delete_workspace(self, name: str) -> bool:
        """Delete a workspace by name."""
        return self._command('deleteWorkspace', name)

    def display_date_editor(self, title: str | None = None, *, default_date: datetime | None = None, info: str | None = None) -> datetime | None:
        """Display a date editor dialog, returning the entered date or None."""
        return self._command('displayDateEditor', title, default_date=default_date, info=info)

    def display_chat_dialog(self, target: ThinkWindow | ThinkTab, *, prompt: str | None, name: str | None = None, role: str | None = None, model: str | None = None, engine: str | EnumValue | None = None, temperature: float | None = None) -> str | None:
        """Show a DT4 chat dialog for the current document in a tab/window."""
        if engine is not None: engine = self._resolve_enum('ChatEngine', engine)
        return self._command('displayChatDialog', target, prompt=EnumValue('msng') if prompt is None else prompt, title=name, role=role, model=model, engine=engine, temperature=temperature)

    def download(self, url: str, *, agent: str | None = None, method: str | None = None, password: str | None = None, post: dict[str, Any] | None = None, referrer: str | None = None, user: str | None = None) -> bytes:
        """Download a URL as binary data (HTTP GET by default)."""
        result = self._command('download', url, agent=agent, method=method, password=password, post=post, referrer=referrer, user=user)
        if isinstance(result, AEDescriptor) and uncode(result.type) == '****':
            return result.data
        return result

    def download_html(self, url: str, *, agent: str | None = None, encoding: str | None = None, method: str | None = None, password: str | None = None, post: dict[str, Any] | None = None, referrer: str | None = None, user: str | None = None) -> str:
        """Download HTML/XML markup (UTF-8 by default)."""
        return self._command('downloadHtml', url, agent=agent, encoding=encoding, method=method, password=password, post=post, referrer=referrer, user=user)

    def download_image_for_prompt(self, prompt: str, *, image: bytes | str | None = None, engine: str | EnumValue | None = None, model: str | None = None, aspect_ratio: str | None = None, quality: str | None = None, seed: int | None = None) -> bytes | None:
        """Generate image data with a configured DT4 image provider (may incur costs)."""
        if engine is not None: engine = self._resolve_enum('ImageEngine', engine)
        return self._command('downloadImageForPrompt', prompt, image=image, engine=engine, model=model, aspect_ratio=aspect_ratio, quality=quality, seed=seed)

    def download_json(self, url: str, *, agent: str | None = None, method: str | None = None, password: str | None = None, post: dict[str, Any] | None = None, referrer: str | None = None, user: str | None = None) -> dict[str, Any]:
        """Download a JSON object."""
        return self._command('downloadJson', url, agent=agent, method=method, password=password, post=post, referrer=referrer, user=user)

    def download_pdf_from_doi(self, doi: str, *, to: Record | None = None, name: str | None = None, contact_email: str | None = None) -> Record | None:
        """Download an open-access PDF and import a new DT4 record with metadata."""
        return self._command('downloadPDFFromDOI', doi, to=to, name=name, contact_email=contact_email)

    def enter_name(self, title: str | None = None, *, default_answer: str | None = None, info: str | None = None) -> str:
        """Display a name editor; the default title is the application name."""
        return self._command('enterName', title, default_answer=default_answer, info=info)

    def enter_user_password(self, info: str | None = None) -> dict[str, Any] | None:
        """Display a dialog to enter a username and password."""
        return self._command('enterUserPassword', info)

    def exists_comment(self, comment: str, *, in_: Database | None = None) -> bool:
        """Check for a record with the specified comment."""
        return self._command('existsComment', comment, in_=in_)

    def exists_file(self, filename: str, *, in_: Database | None = None) -> bool:
        """Check for a record with this last path component."""
        return self._command('existsFile', filename, in_=in_)

    def exists_location(self, location: str, *, in_: Database | None = None) -> bool:
        """Check a virtual location; escape slashes in group names with \\/."""
        return self._command('existsLocation', location, in_=in_)

    def exists_path(self, path: str | Path, *, in_: Database | None = None) -> bool:
        """Check for a record with the specified filesystem path."""
        return self._command('existsPath', _path_text(path), in_=in_)

    def exists_record_with_content_hash(self, content_hash: str, *, in_: Database | None = None) -> bool:
        """Check for a content hash in a DT4 database (current database by default)."""
        return self._command('existsRecordWithContentHash', content_hash, in_=in_)

    def exists_url(self, url: str | Path, *, in_: Database | None = None) -> bool:
        """Check for a record with the specified URL or filesystem path."""
        return self._command('existsUrl', _path_text(url), in_=in_)

    def export_tags(self, *, record: Record) -> bool:
        """Export Finder tags of a record."""
        return self._command('exportTags', record=record)

    def export_website(self, *, record: Record, to: str | Path, encoding: str | None = None, entities: bool | None = None, index_pages: bool | None = None, template: str | Path | None = None) -> str:
        """Export a website using a built-in template name or full template path."""
        return self._command('exportWebsite', record=record, to=_path_text(to), encoding=encoding, entities=entities, index_pages=index_pages, template=None if template is None else _path_text(template))

    def find_tags(self, tags: list[str] | None = None, *, any: bool | None = None, in_: Database | None = None) -> RecordList:
        """Find records with all (default) or any of the specified tags."""
        return _as_record_list(self._command('findTags', tags, any=any, in_=in_))

    def get_cell(self, *, column: int | str, row: int, target: Record | ThinkWindow | ThinkTab | AEDescriptor | None = None) -> str:
        """Read a cell; DT4 requires target, DT3 uses the current sheet."""
        _check_sheet_target(target)
        return self._command('getCell', target, column=column, row=row)

    def get_chat_models_for_engine(self, engine: str | EnumValue) -> list[str]:
        """Retrieve the supported models of a chat engine."""
        engine = self._resolve_enum('ChatEngine', engine)
        return self._command('getChatModelsForEngine', engine)

    def get_chat_response_for_message(self, message: str | dict[str, Any] | list[dict[str, Any]], *, record: Record | list[Record] | None = None, mode: str | None = None, image: bytes | None = None, url: str | None = None, model: str | None = None, role: str | None = None, engine: str | EnumValue | None = None, temperature: float | None = None, thinking: bool | None = None, tool_calls: bool | None = None, usage: str | EnumValue | None = None, as_: str | None = None) -> str | list[Any] | dict[str, Any] | bytes | None:
        """Request a DT4 chat response; configured providers/tools may incur costs."""
        if engine is not None: engine = self._resolve_enum('ChatEngine', engine)
        if usage is not None: usage = self._resolve_enum('ChatUsage', usage)
        return self._command('getChatResponseForMessage', message, record=record, mode=mode, image=image, url=url, model=model, role=role, engine=engine, temperature=temperature, thinking=thinking, toolcalls=tool_calls, usage=usage, filetype=as_)

    def get_chat_capabilities_for_engine(self, engine: str | EnumValue, *, model: str) -> dict[str, Any] | None:
        """Return a DT4 chat model's capabilities using native field-code keys."""
        engine = self._resolve_enum('ChatEngine', engine)
        return self._command('getChatCapabilitiesForEngine', engine, model=model)

    def get_data(self, url: str, *, from_: ThinkTab | None = None) -> bytes:
        """Get cached resource data from a tab's rendered webpage."""
        return self._command('getData', url, from_=from_)

    def get_favicon(self, source: str, *, base_url: str | None = None) -> str:
        """Get the favicon URL from HTML source."""
        return self._command('getFavicon', source, base_url=base_url)

    def get_feed_items(self, source: str, *, base_url: str | None = None) -> list[dict[str, Any]] | None:
        """Parse DT4 RSS, RDF, JSON or Atom feed source into item dictionaries."""
        return self._command('getFeedItems', source, base_url=base_url)

    def get_feeds(self, source: str, *, base_url: str | None = None) -> list[dict[str, Any]]:
        """Get feed items: title, link, date, description, content and other fields."""
        return self._command('getFeeds', source, base_url=base_url)

    def get_frames(self, source: str, *, base_url: str | None = None) -> list[str]:
        """Get URLs of frames in HTML source."""
        return self._command('getFrames', source, base_url=base_url)

    def get_images(self, source: str, *, base_url: str | None = None, type: str | None = None) -> list[str]:
        """Get embedded image URLs, optionally filtered by extension."""
        return self._command('getImages', source, base_url=base_url, type=type)

    def get_keywords(self, *, record: Record, barcodes: bool | None = None, existing_tags: bool | None = None, hash_tags: bool | None = None, image_tags: bool | None = None) -> list[str]:
        """Extract keywords sorted by occurrences, optionally including suggested tags."""
        return self._command('getKeywords', record=record, barcodes=barcodes, existing_tags=existing_tags, hash_tags=hash_tags, image_tags=image_tags)

    def get_links(self, source: str, *, base_url: str | None = None, containing: str | None = None, type: str | None = None) -> list[str]:
        """Get link URLs; containing matches link descriptions case-sensitively."""
        return self._command('getLinks', source, base_url=base_url, containing=containing, type=type)

    def get_front_matter(self, *, for_: str, from_: Record, default_value: Any = None) -> Any:
        """Get a value from the front matter of a Markdown document."""
        return self._command('getFrontMatter', for_=for_, from_=from_, default_value=default_value)

    def get_metadata(self, *, for_: str, from_: Record, default_value: Any = None) -> Any:
        """Get user-defined metadata, or the default/missing value."""
        return self._command('getMetadata', for_=for_, from_=from_, default_value=default_value)

    def get_metadata_of(self, source: str | None = None, *, base_url: str | None = None, markdown: str | None = None) -> dict[str, Any] | None:
        """Extract metadata from HTML or Markdown, not custom record fields."""
        return self._command('getMetadataOf', source, base_url=base_url, markdown=markdown)

    def get_objects(self, source: str, *, base_url: str | None = None, type: str | None = None) -> list[str]:
        """Get embedded object URLs from HTML source."""
        return self._command('getObjects', source, base_url=base_url, type=type)

    def get_record_with_id(self, id_: int, *, in_: Database | None = None) -> Record | None:
        """Get a record by scripting identifier."""
        return self._find('getRecordWithID', id_, in_=in_)

    def get_sheets_and_scripts(self, source: str, *, base_url: str | None = None, type: str | None = None) -> list[str]:
        """Get embedded stylesheet and script URLs from HTML source."""
        return self._command('getSheetsAndScripts', source, base_url=base_url, type=type)

    def get_title(self, source: str) -> str:
        """Get the title of an HTML page."""
        return self._command('getTitle', source)

    def get_versions(self, *, record: Record) -> RecordList:
        """Get saved DT4 record versions, oldest first."""
        return _as_record_list(self._command('getVersions', record=record))

    def get_words(self, *, record: Record, sorting: str | EnumValue | None = None) -> list[str]:
        """Get a record's concordance, sorted by weight (default) or frequency."""
        if sorting is not None: sorting = self._resolve_enum('WordsSorting', sorting)
        return self._command('getWords', record=record, sorting=sorting)

    def hide_progress(self) -> bool:
        """Hide a visible progress indicator."""
        return self._command('hideProgress')

    def import_attachments(self, *, record: Record, to: Record | None = None) -> RecordList:
        """Import an email's attachments into DT4, retaining the email's dates."""
        return _as_record_list(self._command('importAttachments', record=record, to=to))

    def import_template(self, path: str | Path, *, to: Record | None = None) -> Record:
        """Import a template from its POSIX path; template scripts are unsupported."""
        return self._command('importTemplate', _path_text(path), to=to)

    def load_workspace(self, name: str) -> bool:
        """Load a workspace by name."""
        return self._command('loadWorkspace', name)

    def log(self, path_or_action: str | Path | None = None, *, info: str | None = None, record: Record | None = None) -> bool:
        """Log a path/action or a record (which requires info) to Window > Log."""
        return self._command('log', None if path_or_action is None else _path_text(path_or_action), info=info, record=record)

    def lookup_comment(self, comment: str, *, in_: Database | None = None) -> RecordList:
        """Find records with the specified comment."""
        return _as_record_list(self._command('lookupComment', comment, in_=in_))

    def lookup_file(self, filename: str, *, in_: Database | None = None) -> RecordList:
        """Find records whose last path component is this filename."""
        return _as_record_list(self._command('lookupFile', filename, in_=in_))

    def lookup_path(self, path: str | Path, *, in_: Database | None = None) -> RecordList:
        """Find records with the specified filesystem path."""
        return _as_record_list(self._command('lookupPath', _path_text(path), in_=in_))

    def lookup_records_with_content_hash(self, content_hash: str, *, in_: Database | None = None) -> RecordList:
        """Find records by content hash, optionally scoped to a database."""
        return _as_record_list(self._command('lookupRecordsWithContentHash', content_hash, in_=in_))

    def lookup_url(self, url: str | Path, *, in_: Database | None = None) -> RecordList:
        """Find records with the specified URL or filesystem path."""
        return _as_record_list(self._command('lookupUrl', _path_text(url), in_=in_))

    def mark(self, *, record: Record, terms: list[str], as_: str | None = None, case_insensitive: bool | None = None, anchored: bool | None = None, first_occurrence: bool | None = None, to: Record | str | None = None, destination_page: int | None = None, color: str | None = None, comment: str | list[str] | None = None) -> int:
        """Mark, link, or comment matching occurrences in a DT4 document; return their count."""
        return self._command('mark', record=record, strings=terms, style=as_, case_insensitive=case_insensitive, anchored=anchored, first_occurrence=first_occurrence, to=to, destination_page=destination_page, color=color, comments=comment)

    def open_tab(self, *, in_: ThinkWindow | None = None, record: Record | None = None, referrer: str | None = None, url: str | None = None) -> ThinkTab:
        """Open a tab for a URL/record, optionally in an existing window."""
        return self._command('openTab', in_=in_, record=record, referrer=referrer, url=url)

    def open_window(self, *, record: Record, force: bool | None = None) -> ThinkWindow:
        """Open a viewer/document window; force opens a new one."""
        return self._command('openWindow', record=record, force=force)

    def paste(self, *, to: Record | None = None) -> Record:
        """Create a record from the clipboard."""
        return self._command('paste', to=to)

    def perform_chat_research(self, query: str, *, sources: list[str], maximum_results: int) -> list[dict[str, Any]] | None:
        """Research local/online sources with AI; may contact external services."""
        return self._command('performChatResearch', query, sources=sources, max_results=maximum_results)

    def perform_chat_skill(self, *, name: str, message: str | None = None, record: Record | list[Record] | None = None, model: str | None = None, engine: str | EnumValue | None = None) -> str | None:
        """Run a DT4 chat skill with its configured scope and tools (may write data)."""
        if engine is not None: engine = self._resolve_enum('ChatEngine', engine)
        return self._command('performChatSkill', name=name, message=message, record=record, model=model, engine=engine)

    def perform_batch_configuration(self, name: str, *, record: Record | list[Record]) -> bool:
        """Run a named DT4 batch processing configuration on one or more records."""
        return self._command('performBatchConfiguration', name, record=record)

    def perform_rule(self, *, name: str | None = None, record: Record | None = None, trigger: str | EnumValue | None = None) -> bool:
        """Perform one/all smart rules, optionally for a record and trigger event."""
        if trigger is not None: trigger = self._resolve_enum('RuleEvent', trigger)
        return self._command('performRule', name=name, record=record, trigger=trigger)

    def dispatch_rule_event(self, record: Record, trigger: str | EnumValue) -> bool:
        """Dispatch a concrete smart-rule trigger for one record on this client."""
        if not isinstance(record, Record) or record._bridge is not self._bridge or record._spec is None:
            raise TypeError('dispatch_rule_event requires a record attached to this client')
        spec = record._spec.coerce('reco') if uncode(record._spec.type) == 'obj ' else None
        if spec is None:
            raise TypeError('dispatch_rule_event requires a single record specifier')
        form, selection = unpack(spec.keyword('form')), spec.keyword('seld')
        if form in (EnumValue('rang'), EnumValue('test')) or (
            selection is not None and uncode(selection.type) == 'abso' and
            selection.data == AEDescriptor.ordinal('all ').data
        ):
            raise TypeError('dispatch_rule_event requires a single record specifier')
        try:
            resolved = self._resolve_enum('RuleEvent', trigger)
        except ValueError:
            if self.terminology.name == 'dt3':
                dt4_trigger = TerminologyProfile('dt4').resolve_enum('RuleEvent', trigger)
                if dt4_trigger.code in {'rv15', 'rv16', 'rv17', 'rv18'}:
                    raise UnsupportedFeatureError(f'dt3: rule event {dt4_trigger.code!r} is not supported') from None
            raise
        if resolved.code == 'rv00':
            raise ValueError('dispatch_rule_event requires a concrete trigger')
        return bool(self.perform_rule(name=None, record=record, trigger=resolved))

    def refresh_record(self, *, record: Record) -> bool:
        """Refresh a record (currently feeds only)."""
        return self._command('refreshRecord', record=record)

    def remove_tags(self, tags: list[str], *, from_: Record | list[Record]) -> bool:
        """Remove tags from one or more records using database tag matching and aliases."""
        return self._command('removeTags', tags, from_=from_)

    def resolve_book_metadata(self, query: str | None = None, *, record: Record | None = None, apply: bool | None = None, rename: bool | None = None, api_key: str | None = None) -> dict[str, Any] | None:
        """Resolve book metadata online; apply/rename default to true in DT4."""
        return self._command('resolveBookMetadata', query, record=record, apply=apply, rename=rename, key=api_key)

    def save_version(self, *, record: Record) -> Record | None:
        """Save a DT4 record version BEFORE editing; duplicate versions are removed."""
        return self._command('saveVersion', record=record)

    def resolve_doi_metadata(self, doi: str | None = None, *, record: Record | None = None, apply: bool | None = None, rename: bool | None = None, contact_email: str | None = None) -> dict[str, Any] | None:
        """Resolve bibliographic metadata in DT4; apply/rename default to true in-app."""
        return self._command('resolveDOIMetadata', doi, record=record, apply=apply, rename=rename, contact_email=contact_email)

    def save_workspace(self, name: str) -> bool:
        """Save a workspace by name."""
        return self._command('saveWorkspace', name)

    def restore_record_with(self, *, version: Record) -> bool:
        """Restore the original record's contents from a saved version."""
        return self._command('restoreRecordWith', version=version)

    def search_crossref(self, query: str, *, maximum_results: int | None = None, contact_email: str | None = None) -> list[dict[str, Any]] | None:
        """Search CrossRef through DT4 and return native-key bibliographic metadata."""
        return self._command('searchCrossRef', query, max_results=maximum_results, contact_email=contact_email)

    def select_group(self, title: str | None = None, *, buttons: list[str] | None = None, for_: Database | None = None, name: bool | None = None, tags: bool | None = None) -> Record | dict[str, Any] | None:
        """Select a group; name/tags fields change the result to a dictionary."""
        return self._command('selectGroup', title, buttons=buttons, for_=for_, name=name, tags=tags)

    def set_cell(self, *, column: int | str, row: int, to: str, target: Record | ThinkWindow | ThinkTab | AEDescriptor | None = None) -> bool:
        """Write a cell; DT4 requires target, DT3 uses the current sheet."""
        _check_sheet_target(target)
        return self._command('setCell', target, column=column, row=row, to=to)

    def show_progress(self, title: str, *, cancel_btn: bool | None = None, steps: int | float | None = None) -> bool:
        """Show/update progress; always hide it when the calling script ends."""
        return self._command('showProgress', title, cancel_btn=cancel_btn, steps=steps)

    def show_search(self, query: str | None = None, *, comparison: str | EnumValue | None = None, exclude_subgroups: bool | None = None) -> bool:
        """Perform a DT4 search in the frontmost main window, opening one if needed."""
        if comparison is not None: comparison = self._resolve_enum('SearchCompare', comparison)
        return self._command('showSearch', query, comparison=comparison, exclude_subgroups=exclude_subgroups)

    def start_downloads(self) -> bool:
        """Start the download manager queue."""
        return self._command('startDownloads')

    def step_progress(self, info: str | None = None) -> bool:
        """Advance a progress indicator, optionally updating its step info."""
        return self._command('stepProgress', info)

    def stop_downloads(self) -> bool:
        """Stop the download manager queue."""
        return self._command('stopDownloads')

    def summarize_contents(self, *, records: list[Record], to: str | EnumValue, in_: Record | None = None, as_: str | EnumValue | None = None) -> Record | None:
        """Create an AI summary document; may contact a configured provider."""
        if 'summarizeContentsCmd' not in self.terminology.commands:
            raise UnsupportedFeatureError(f'{self.terminology.name}: summarize_contents is not supported')
        to = self._resolve_enum('SummaryType', to)
        if as_ is not None: as_ = self._resolve_enum('SummaryStyle', as_)
        return self._command('summarizeContents', records=records, to=to, in_=in_, as_=as_)

    def summarize_highlights(self, *, records: list[Record], to: str | EnumValue, in_: Record | None = None) -> Record:
        """Summarize highlights/annotations as Markdown, rich text or a sheet."""
        to = self._resolve_enum('SummaryType', to)
        return self._command('summarizeHighlights', records=records, to=to, in_=in_)

    def summarize_mentions(self, *, records: list[Record], to: str | EnumValue, in_: Record | None = None) -> Record:
        """Summarize mentions as Markdown or rich text."""
        to = self._resolve_enum('SummaryType', to)
        return self._command('summarizeMentions', records=records, to=to, in_=in_)

    def update(self, *, record: Record, text: str | TextStorage | AEDescriptor, mode: str | EnumValue, url: str | None = None) -> bool:
        """Update document text; revision-proof databases are not supported."""
        mode = self._resolve_enum('UpdateMode', mode)
        return self._command('update', record=record, text=text, mode=mode, url=url)

    def update_front_matter(self, *, record: Record, values: dict[str, Any]) -> bool:
        """Update YAML/MultiMarkdown front matter keys in place; None or '' removes keys."""
        packed = {key: typecode('msng') if val is None else val for key, val in values.items()}
        return self._command('updateFrontMatter', record=record, values=packed)

    def summarize_text(self, text: str, *, as_: str | EnumValue | None = None) -> str | None:
        """Summarize text with the configured DT4 service and summary style."""
        if as_ is not None: as_ = self._resolve_enum('SummaryStyle', as_)
        return self._command('summarizeText', text, as_=as_)

    def transcribe(self, *, record: Record, language: str | None = None, timestamps: bool | None = None) -> str | None:
        """Transcribe a DT4 audio/video, PDF or image record using application settings."""
        return self._command('transcribe', record=record, language=language, timestamps=timestamps)

    def update_thumbnail(self, *, of: Record) -> bool:
        """Update a record's existing thumbnail asynchronously."""
        return self._command('updateThumbnail', of=of)

    def verify_data_integrity(self, *, database: Database) -> int:
        """Return the number of files with invalid content hashes."""
        return self._command('verifyDataIntegrity', database=database)

DEVONthink3 = DEVONthink
