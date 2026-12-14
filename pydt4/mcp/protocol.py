"""Transport-independent MCP JSON-RPC dispatcher."""
from __future__ import annotations

import base64
import json
import math
from collections.abc import Callable, Iterable
from dataclasses import asdict
from email.message import Message
from threading import RLock
from typing import Any, TYPE_CHECKING

from pydt4 import __version__

from .schema import JSON_SCHEMA_DIALECT, SchemaValidator, ToolDomainError, ToolOutput, ToolSpec, validation_error

if TYPE_CHECKING:
    from pydt4.models import DEVONthink
    from .context import MCPContext

SUPPORTED_VERSIONS = ('2026-07-28', '2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
STATELESS_VERSION = SUPPORTED_VERSIONS[0]
LEGACY_VERSIONS = SUPPORTED_VERSIONS[1:]
_VERSION = 'io.modelcontextprotocol/protocolVersion'
_CLIENT_CAPABILITIES = 'io.modelcontextprotocol/clientCapabilities'
_CAPABILITIES_ALIAS = 'io.modelcontextprotocol/capabilities'
_SERVER_INFO = 'io.modelcontextprotocol/serverInfo'
_TOOL_LANE = RLock()


def _server_info():
    return {'name': 'pydt4-mcp', 'version': __version__}


def _capabilities():
    return {'tools': {'listChanged': False}}


def default_tools() -> tuple[ToolSpec, ...]:
    from .tools_core import CORE_TOOLS
    from .tools_power import POWER_TOOLS
    from .tools_doc_ai import DOC_AI_TOOLS

    return (*CORE_TOOLS, *POWER_TOOLS, *DOC_AI_TOOLS)


class ToolRegistry:
    def __init__(self, tools: Iterable[ToolSpec] | None = None):
        tools = default_tools() if tools is None else tools
        self._tools: dict[str, ToolSpec] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f'Duplicate tool: {tool.name}')
            self._tools[tool.name] = tool

    def get(self, name: str) -> ToolSpec:
        return self._tools[name]

    def list_tools(self) -> list[dict[str, Any]]:
        return [dict(name=t.name, description=t.description, annotations=asdict(t.annotations),
                     inputSchema={'$schema': JSON_SCHEMA_DIALECT, **t.input_schema},
                     outputSchema={'$schema': JSON_SCHEMA_DIALECT, **t.output_schema})
                for t in self._tools.values()]


class RPCError(Exception):
    def __init__(self, code: int, message: str, *, data: Any = None):
        self.code, self.message, self.data = code, message, data
        super().__init__(message)

    def reply(self, request_id: str | int | None = None):
        error = dict(code=self.code, message=self.message)
        if self.data is not None:
            error['data'] = self.data
        status = 404 if self.code == -32601 else 500 if self.code == -32603 else 400
        return status, dict(jsonrpc='2.0', id=request_id, error=error)


def encode_reply(status, reply):
    if reply is None:
        return status, b''
    try:
        try:
            return status, json.dumps(reply, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        except UnicodeEncodeError:
            return status, json.dumps(reply, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('utf-8')
    except (TypeError, ValueError, RecursionError):
        status, error = RPCError(-32603, 'Invalid tool output').reply(reply.get('id'))
        return status, json.dumps(error, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('utf-8')


def _parse_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('Non-finite number')
    return value


def parse_message(raw: bytes) -> dict[str, Any]:
    try:
        msg = json.loads(raw.decode('utf-8'), parse_float=_parse_float, parse_constant=_parse_float)
    except (ValueError, RecursionError) as exc:
        raise RPCError(-32700, 'Parse error') from exc
    if not isinstance(msg, dict):
        raise RPCError(-32600, 'Invalid Request: expected a single JSON object')
    return msg


def valid_id(value: Any) -> bool:
    return type(value) in (str, int)


def _header(headers: Message, name: str) -> str | None:
    values = headers.get_all(name, [])
    if len(values) > 1:
        raise RPCError(-32020, f'Duplicate {name} header')
    return values[0].strip(' \t') if values else None


def _decode_name(value: str | None) -> str | None:
    if value is None:
        return None
    encoded = None
    if value.startswith('base64:'):
        encoded = value.removeprefix('base64:')
    elif value.startswith('=?base64?') and value.endswith('?='):
        encoded = value[9:-2]
    if encoded is not None:
        try:
            decoded = base64.b64decode(encoded, validate=True)
            if base64.b64encode(decoded).decode('ascii') == encoded:
                return decoded.decode('utf-8')
        except ValueError:
            pass
        raise RPCError(-32020, 'Malformed Mcp-Name header')
    if not all(c == '\t' or ' ' <= c <= '~' for c in value):
        raise RPCError(-32020, 'Malformed Mcp-Name header')
    return value


def _check_headers(headers: Message, version: str | None, method: str, params: dict):
    header_version = _header(headers, 'MCP-Protocol-Version')
    if header_version == STATELESS_VERSION or version == STATELESS_VERSION:
        if (header_version != STATELESS_VERSION or version not in (None, STATELESS_VERSION)
                or _header(headers, 'Mcp-Method') != method):
            raise RPCError(-32020, 'MCP-Protocol-Version or Mcp-Method header mismatch')
        if method == 'tools/call':
            name = _decode_name(_header(headers, 'Mcp-Name'))
            if not name or name != params.get('name'):
                raise RPCError(-32020, 'Mcp-Name header mismatch')
    elif header_version is not None and header_version not in LEGACY_VERSIONS:
        raise _unsupported(header_version)
    return header_version


def _unsupported(version):
    return RPCError(-32022, 'Unsupported protocol version',
                    data={'requested': version, 'supported': list(SUPPORTED_VERSIONS)})


def _complete(result: dict, *, cache: bool = False) -> dict:
    result = {**result, 'resultType': 'complete', '_meta': {_SERVER_INFO: _server_info()}}
    if cache:
        result.update(ttlMs=300000, cacheScope='private')
    return result


def _tool_result(out: ToolOutput, *, is_error: bool = False) -> dict:
    content = [{'type': 'text', 'text': json.dumps(out.data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))}]
    content.extend({'type': 'image', 'mimeType': mime, 'data': base64.b64encode(raw).decode('ascii')}
                   for raw, mime in out.images)
    result = {'content': content, 'isError': is_error}
    if not is_error:
        result['structuredContent'] = out.data
    return result


def create_dispatcher(*, app_factory: Callable[[], DEVONthink] | None,
                      auto_smart_rules: bool | None, include_excluded: bool,
                      terminology: str | None = None) -> StatelessDispatcher:
    from pydt4.models import DEVONthink
    from .context import MCPContext, resolve_terminology, smart_rules_enabled

    selected = resolve_terminology(terminology)
    app = DEVONthink(terminology=selected) if app_factory is None else app_factory()
    if auto_smart_rules is None:
        auto_smart_rules = smart_rules_enabled()
    return StatelessDispatcher(MCPContext(app, auto_smart_rules, include_excluded))


class StatelessDispatcher:
    def __init__(self, context: MCPContext, registry: ToolRegistry | None = None):
        self.context = context
        self.registry = registry if registry is not None else ToolRegistry()

    def dispatch(self, msg: dict[str, Any], *, headers: Message | None = None,
                 legacy_version: str = LEGACY_VERSIONS[0], cancelled: Callable[[], bool] = lambda: False
                 ) -> tuple[int, dict[str, Any] | None]:
        if 'id' not in msg:
            return 202, None
        request_id, method = msg['id'], msg.get('method')
        if not valid_id(request_id) or msg.get('jsonrpc') != '2.0' or not isinstance(method, str) or not method:
            return RPCError(-32600, 'Invalid Request').reply(request_id if valid_id(request_id) else None)
        try:
            params = msg.get('params', {})
            if not isinstance(params, dict) or not isinstance(meta := params.get('_meta', {}), dict):
                raise RPCError(-32602, 'params and params._meta must be objects')
            version = meta.get(_VERSION)
            if _VERSION in meta and version not in SUPPORTED_VERSIONS:
                raise _unsupported(version)
            header_version = _check_headers(headers, version, method, params) if headers is not None else None
            modern = (version or header_version or legacy_version) == STATELESS_VERSION
            if method == 'server/discover':
                result = _complete(dict(supportedVersions=list(SUPPORTED_VERSIONS),
                                        capabilities=_capabilities()), cache=True)
            elif method == 'initialize' and not modern:
                requested = params.get('protocolVersion')
                result = dict(protocolVersion=requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
                              capabilities=_capabilities(), serverInfo=_server_info())
            elif method == 'ping' and not modern:
                result = {}
            elif method in ('tools/list', 'tools/call'):
                if modern and (version != STATELESS_VERSION or not any(
                    isinstance(meta.get(key), dict) for key in (_CLIENT_CAPABILITIES, _CAPABILITIES_ALIAS)
                )):
                    raise RPCError(-32602, 'Stateless tools require protocolVersion and clientCapabilities in params._meta')
                if method == 'tools/list':
                    result = {'tools': self.registry.list_tools()}
                else:
                    result = self._call_tool(params, cancelled)
                    if result is None:
                        return 202, None
                if modern:
                    result = _complete(result, cache=method == 'tools/list')
            else:
                raise RPCError(-32601, 'Method not found')
            return 200, dict(jsonrpc='2.0', id=request_id, result=result)
        except RPCError as exc:
            return exc.reply(request_id)

    def _call_tool(self, params, cancelled):
        from .context import cancellation_scope

        name = params.get('name')
        args = {} if params.get('arguments') is None else params.get('arguments')
        if not isinstance(name, str) or not isinstance(args, dict):
            raise RPCError(-32602, 'tools/call requires a tool name and object arguments')
        try:
            tool = self.registry.get(name)
        except KeyError:
            raise RPCError(-32602, 'Unknown tool') from None
        try:
            SchemaValidator.validate(args, tool.input_schema)
        except ValueError as exc:
            return _tool_result(ToolOutput({'error': validation_error(str(exc)).to_dict()}), is_error=True)
        with _TOOL_LANE:
            if cancelled():
                return None
            with cancellation_scope(cancelled):
                try:
                    out = tool.handler(self.context, args)
                except Exception as exc:
                    out = ToolOutput({'error': self.context.map_exception(exc).to_dict()})
                    is_error = True
                else:
                    is_error = False
            if cancelled():
                return None
        try:
            if not isinstance(out.data, dict):
                raise TypeError('tool output must be an object')
            if not is_error:
                SchemaValidator.validate(out.data, tool.output_schema)
            return _tool_result(out, is_error=is_error)
        except (AttributeError, TypeError, ValueError, KeyError, RecursionError) as exc:
            raise RPCError(-32603, 'Invalid tool output') from exc
