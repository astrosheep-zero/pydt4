"""Stateless, JSON-only Streamable HTTP binding."""
from __future__ import annotations

import hmac
import ipaddress
import os
import select
import socket
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .protocol import RPCError, create_dispatcher, encode_reply, parse_message

if TYPE_CHECKING:
    from pydt4.models import DEVONthink


def _loopback(host: str) -> bool:
    if host.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _valid_origin(origin: str) -> bool:
    if not origin.isascii() or any(c.isspace() or ord(c) < 32 for c in origin):
        return False
    try:
        url = urlsplit(origin)
        host, port = url.hostname, url.port
        if url.scheme not in {'http', 'https'} or host is None or not _loopback(host):
            return False
        address = f'[{host}]' if ':' in host else host
        if port is not None:
            address += ':' + url.netloc.rsplit(':', 1)[1]
        return url.netloc.lower() == address.lower() and not url.path and '?' not in origin and '#' not in origin
    except ValueError:
        return False


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Do not log potentially private request data.
        pass

    def _respond(self, status, reply=None, **headers):
        status, body = encode_reply(status, reply)
        try:
            self.send_response(status)
            self.send_header('Content-Length', str(len(body)))
            if body:
                self.send_header('Content-Type', 'application/json')
            for name, value in headers.items():
                self.send_header(name.replace('_', '-'), value)
            self.end_headers()
            if body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorized(self):
        if self.path != '/mcp':
            self._respond(404)
            return False
        origins = self.headers.get_all('Origin', [])
        if origins and (len(origins) != 1 or not _valid_origin(origins[0])):
            self._respond(403)
            return False
        expected = self.server.authorization
        if expected is not None:
            values = self.headers.get_all('Authorization', [])
            scheme, _, token = values[0].partition(' ') if len(values) == 1 else ('', '', '')
            match = hmac.compare_digest(token.encode('utf-8'), expected)
            if scheme.lower() != 'bearer' or not match:
                self._respond(401, WWW_Authenticate='Bearer')
                return False
        return True

    def do_GET(self):
        if self._authorized():
            self._respond(405, Allow='POST')

    def do_POST(self):
        if not self._authorized():
            return
        lengths = self.headers.get_all('Content-Length', [])
        if (self.headers.get('Transfer-Encoding') is not None or len(lengths) != 1
                or not lengths[0].isascii() or not lengths[0].isdigit()):
            self._respond(400)
            return
        if len(lengths[0]) > 8 or (size := int(lengths[0])) > 8 * 1024 * 1024:
            self._respond(413)
            return
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                self._respond(400)
                return
            msg = parse_message(body)
        except RPCError as exc:
            self._respond(*exc.reply())
            return
        status, reply = self.server.dispatcher.dispatch(msg, headers=self.headers, cancelled=self._disconnected)
        if status != 202 or 'id' not in msg:
            self._respond(status, reply)

    def _disconnected(self) -> bool:
        # Never consume bytes or block while holding the process-wide tool lane.
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and not self.connection.recv(1, socket.MSG_PEEK)
        except OSError:
            return True


def create_http_server(host: str, port: int, *, bearer_token: str | None = None,
                       include_excluded: bool = False, auto_smart_rules: bool | None = None,
                       app_factory: Callable[[], DEVONthink] | None = None,
                       terminology: str | None = None) -> ThreadingHTTPServer:
    token = os.getenv('MCP_BEARER_TOKEN') if bearer_token is None else bearer_token
    if not token and not _loopback(host):
        raise ValueError('Non-loopback HTTP bindings require --bearer-token or MCP_BEARER_TOKEN')

    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ':' in host else socket.AF_INET

    dispatcher = create_dispatcher(app_factory=app_factory, auto_smart_rules=auto_smart_rules,
                                   include_excluded=include_excluded, terminology=terminology)
    bind_host = '127.0.0.1' if host.lower() == 'localhost' else host
    server = Server((bind_host, port), _Handler)
    server.authorization = token.encode('utf-8') if token else None
    server.dispatcher = dispatcher
    return server
