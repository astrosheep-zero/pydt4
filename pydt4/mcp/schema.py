"""Tool definitions and the dependency-free JSON Schema subset used by MCP tools."""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydt4.sdef import TerminologyProfile

if TYPE_CHECKING:
    from .context import MCPContext

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"


@dataclass(frozen=True)
class ToolAnnotations:
    title: str
    readOnlyHint: bool = False
    destructiveHint: bool = False
    idempotentHint: bool = False
    openWorldHint: bool = False


@dataclass(frozen=True)
class ToolOutput:
    data: dict[str, Any]
    images: tuple[tuple[bytes, str], ...] = ()


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    annotations: ToolAnnotations
    handler: Callable[[MCPContext, dict[str, Any]], ToolOutput]


class ToolDomainError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False,
                 details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.message, self.retryable, self.details = code, message, retryable, details

    def to_dict(self) -> dict[str, Any]:
        result = dict(code=self.code, message=self.message, retryable=self.retryable)
        if self.details is not None:
            result['details'] = self.details
        return result


def object_schema(properties, *required):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


def result_schema(**properties):
    return object_schema(properties, *properties)


def array_schema(items, *, minimum=0, maximum=None):
    schema = {'type': 'array', 'items': items}
    if minimum > 0:
        schema['minItems'] = minimum
    if maximum is not None:
        schema['maxItems'] = maximum
    return schema


def int_schema(minimum, maximum):
    return {'type': 'integer', 'minimum': minimum, 'maximum': maximum}


def choice_schema(*choices):
    return {'type': 'string', 'enum': list(choices)}


def described(schema, description: str):
    return {**schema, 'description': description}


STRING = {'type': 'string'}
NONEMPTY_STRING = {'type': 'string', 'minLength': 1}
BOOL = {'type': 'boolean'}
NONNEG_INT = {'type': 'integer', 'minimum': 0}
UUID_LIST = array_schema(NONEMPTY_STRING, minimum=1)
_NULLABLE_STRING = {'type': ['string', 'null']}
_NULLABLE_INTEGER = {'type': ['integer', 'null']}
_NULLABLE_BOOL = {'type': ['boolean', 'null']}
_NULLABLE_STRINGS = {**array_schema(_NULLABLE_STRING), 'type': ['array', 'null']}

OPEN_OBJECT_SCHEMA = {'type': 'object', 'properties': {}, 'additionalProperties': {}}
NULLABLE_OPEN_OBJECT_SCHEMA = {'type': ['object', 'null'], 'properties': {}, 'additionalProperties': {}}
OPEN_RECORD_SCHEMA = {
    'type': 'object',
    'properties': {'uuid': NONEMPTY_STRING},
    'required': ['uuid'],
    'additionalProperties': {},
}
NULLABLE_OPEN_RECORD_SCHEMA = {**OPEN_RECORD_SCHEMA, 'type': ['object', 'null']}
NULLABLE_RECEIPT_RECORD_SCHEMA = {
    'type': ['object', 'null'],
    'properties': {
        'uuid': NONEMPTY_STRING,
        'name': _NULLABLE_STRING,
        'record_type': _NULLABLE_STRING,
        'location': _NULLABLE_STRING,
    },
    'required': ['uuid'],
    'additionalProperties': {},
}
NULLABLE_RESOURCE_LINK_SCHEMA = {
    'type': ['object', 'null'],
    'properties': {'uri': NONEMPTY_STRING, 'name': STRING},
    'required': ['uri', 'name'],
    'additionalProperties': {},
}
OK_SCHEMA = result_schema(ok=BOOL)
PAGED_RECORDS_SCHEMA = result_schema(
    items=array_schema(OPEN_RECORD_SCHEMA),
    total_visible=NONNEG_INT,
    offset=NONNEG_INT,
    limit=NONNEG_INT,
    has_more=BOOL,
)

RECORD_SUMMARY_SCHEMA = object_schema({
    'uuid': NONEMPTY_STRING,
    **dict.fromkeys(('name', 'record_type', 'location', 'creation_date'), _NULLABLE_STRING),
    **dict.fromkeys(('unread', 'flagged'), _NULLABLE_BOOL),
    **dict.fromkeys(('label', 'rating'), _NULLABLE_INTEGER),
    'tags': _NULLABLE_STRINGS,
}, 'uuid')
NULLABLE_RECORD_SUMMARY_SCHEMA = {**RECORD_SUMMARY_SCHEMA, 'type': ['object', 'null']}

RECORD_VIEW_SCHEMA = result_schema(visibility=choice_schema('visible', 'unavailable_or_excluded'),
                                   record=NULLABLE_RECEIPT_RECORD_SCHEMA, resource_link=NULLABLE_RESOURCE_LINK_SCHEMA)
NULLABLE_RECORD_VIEW_SCHEMA = {**RECORD_VIEW_SCHEMA, 'type': ['object', 'null']}

ITEM_FAILURE_SCHEMA = result_schema(uuid=_NULLABLE_STRING, code=STRING, message=STRING)
AUTOMATION_SCHEMA = {
    'type': 'object',
    'properties': {
        'mode': choice_schema('auto', 'explicit', 'disabled'),
        'status': STRING,
        'attempted_calls': NONNEG_INT,
        'errors': array_schema(OPEN_OBJECT_SCHEMA),
    },
    'required': ['mode', 'status', 'attempted_calls', 'errors'],
    'additionalProperties': {},
}


def _mutation_batch(item, failure=ITEM_FAILURE_SCHEMA):
    return result_schema(succeeded=array_schema(item), failed=array_schema(failure),
                         partial=BOOL, halted_on_timeout=BOOL, automation=AUTOMATION_SCHEMA)


CREATE_BATCH_SCHEMA = _mutation_batch(result_schema(uuid=_NULLABLE_STRING, index=NONNEG_INT),
                                      result_schema(index=NONNEG_INT, code=STRING, message=STRING))
GENERATED_BATCH_SCHEMA = _mutation_batch(result_schema(uuid=_NULLABLE_STRING))
TRANSFER_BATCH_SCHEMA = _mutation_batch(result_schema(uuid=NONEMPTY_STRING, destination_uuid=_NULLABLE_STRING))
UPDATE_BATCH_SCHEMA = _mutation_batch(
    result_schema(uuid=NONEMPTY_STRING),
    object_schema({**ITEM_FAILURE_SCHEMA['properties'], 'committed_fields': array_schema(STRING)},
                  'uuid', 'code', 'message'))
TRASH_OUTCOME_SCHEMA = result_schema(
    uuid=NONEMPTY_STRING,
    write=choice_schema('committed', 'already_in_trash', 'handled_or_moved_by_rule', 'aborted_before_trash'),
    automation=AUTOMATION_SCHEMA, error=NULLABLE_OPEN_OBJECT_SCHEMA,
)
TRASH_BATCH_SCHEMA = result_schema(outcomes=array_schema(TRASH_OUTCOME_SCHEMA), failed=array_schema(ITEM_FAILURE_SCHEMA),
                                   halted_on_timeout=BOOL)
_DT4 = TerminologyProfile('dt4')


def enum_schema(group: str, *, description: str | None = None, allowed_codes: set[str] | None = None):
    # Keep the wire schema open to other spellings and FourCCs; validate against the active profile.
    names = _DT4.enum_values(group)
    if allowed_codes is not None:
        names = [name for name in names if _DT4.resolve_enum(group, name).code in allowed_codes]
    values = ', '.join(names)
    text = f'DEVONthink {group} ({values}; or FourCC).'
    return {**STRING, 'description': f'{text} {description}' if description else text}


def validation_error(reason: str) -> ToolDomainError:
    return ToolDomainError('validation_error', reason)


def resolve_enum(ctx: MCPContext, group: str, value: Any):
    terminology = ctx.app.terminology
    try:
        return terminology.resolve_enum(group, value)
    except ValueError as exc:
        values = ', '.join(terminology.enum_values(group))
        raise validation_error(f'Invalid {group} value; expected one of: {values}') from exc


def _number(value):
    return type(value) is int or type(value) is float and math.isfinite(value)


_TYPES = {
    'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
    'string': lambda v: isinstance(v, str), 'boolean': lambda v: type(v) is bool,
    'number': _number, 'integer': lambda v: _number(v) and v == int(v),
    'null': lambda v: v is None,
}


def _json_equal(a, b):
    if _number(a) and _number(b):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return a == b


class SchemaValidator:
    """Validate an instance against a schema; raise ValueError on mismatch."""

    @staticmethod
    def _resolve_ref(ref: str, root: dict[str, Any] | bool, path: str) -> dict[str, Any] | bool:
        if not isinstance(root, dict) or not ref.startswith('#/'):
            raise ValueError(f'{path}: unsupported $ref {ref!r}')
        target: Any = root
        for part in ref[2:].split('/'):
            key = part.replace('~1', '/').replace('~0', '~')
            if not isinstance(target, dict) or key not in target:
                raise ValueError(f'{path}: unresolved $ref {ref!r}')
            target = target[key]
        if not isinstance(target, (dict, bool)):
            raise ValueError(f'{path}: invalid $ref target {ref!r}')
        return target

    @staticmethod
    def validate(instance: Any, schema: dict[str, Any] | bool, *, path: str = '$',
                 _root: dict[str, Any] | bool | None = None) -> None:
        root = schema if _root is None else _root
        check = lambda val, sub, p: SchemaValidator.validate(val, sub, path=p, _root=root)

        def fail(message):
            raise ValueError(f'{path}: {message}')

        if isinstance(schema, bool):
            if not schema:
                fail('not permitted')
            return
        if '$ref' in schema:
            check(instance, SchemaValidator._resolve_ref(schema['$ref'], root, path), path)
            if len(schema) == 1:
                return
        if 'type' in schema:
            types = schema['type']
            if not any(_TYPES[t](instance) for t in ([types] if isinstance(types, str) else types)):
                fail(f'expected {types}')
        if 'enum' in schema and not any(_json_equal(instance, choice) for choice in schema['enum']):
            fail('not an allowed value')
        if 'const' in schema and not _json_equal(instance, schema['const']):
            fail('does not match const')
        for keyword in ('anyOf', 'oneOf'):
            if keyword in schema:
                matches = 0
                for choice in schema[keyword]:
                    try:
                        check(instance, choice, path)
                    except ValueError:
                        continue
                    matches += 1
                    if keyword == 'anyOf':
                        break
                if matches != 1:
                    fail(f'does not match {keyword}')
        if isinstance(instance, dict):
            properties = schema.get('properties', {})
            for key in schema.get('required', ()):
                if key not in instance:
                    fail(f'missing required property {key!r}')
            for key, value in instance.items():
                check(value, properties.get(key, schema.get('additionalProperties', True)),
                      f'{path}[{key!r}]')
        elif isinstance(instance, list):
            for index, value in enumerate(instance):
                if 'items' in schema:
                    check(value, schema['items'], f'{path}[{index}]')
        for value, lower, upper in (
            (instance if _number(instance) else None, 'minimum', 'maximum'),
            (len(instance) if isinstance(instance, str) else None, 'minLength', 'maxLength'),
            (len(instance) if isinstance(instance, list) else None, 'minItems', 'maxItems'),
        ):
            if value is not None:
                if lower in schema and value < schema[lower]:
                    fail(f'below {lower} ({schema[lower]})')
                if upper in schema and value > schema[upper]:
                    fail(f'above {upper} ({schema[upper]})')
