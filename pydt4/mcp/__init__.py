"""The pydt4 MCP command line; importing it does not load Cocoa."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydt4.models import DEVONthink


def main(argv: Sequence[str] | None = None, *,
         app_factory: Callable[[], DEVONthink] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='pydt4-mcp')
    parser.add_argument('--http', metavar='HOST:PORT', help='serve Streamable HTTP instead of stdio')
    parser.add_argument('--bearer-token', help='HTTP bearer token (defaults to MCP_BEARER_TOKEN)')
    rules = parser.add_mutually_exclusive_group()
    rules.add_argument('--auto-smart-rules', action='store_true', help='enable synthesized smart-rule events')
    rules.add_argument('--no-smart-rules', action='store_true', help='disable synthesized smart-rule events')
    parser.add_argument('--include-excluded', action='store_true', help='disable the DT4 exclude-from-chat policy')
    parser.add_argument('--terminology', choices=('auto', 'dt3', 'dt4'),
                        help='DEVONthink terminology (defaults to PYDT4_MCP_TERMINOLOGY or auto)')
    args = parser.parse_args(argv)
    auto_smart_rules = False if args.no_smart_rules else None
    if args.auto_smart_rules:
        from .context import smart_rules_enabled
        auto_smart_rules = smart_rules_enabled(cli_opt_in=True)
    options = dict(app_factory=app_factory, include_excluded=args.include_excluded, terminology=args.terminology,
                   auto_smart_rules=auto_smart_rules)
    if args.http is None:
        if args.bearer_token is not None:
            parser.error('--bearer-token requires --http')
        from .stdio import run_stdio
        try:
            return run_stdio(**options)
        except ValueError as exc:
            parser.error(str(exc))

    from .http import create_http_server
    host, _, port = args.http.rpartition(':')
    if host.startswith('[') and host.endswith(']'):
        host = host[1:-1]
    try:
        if not host or not 0 <= int(port) <= 65535:
            raise ValueError('expected --http HOST:PORT (port 0–65535)')
        server = create_http_server(host, int(port), bearer_token=args.bearer_token, **options)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    with server:
        display_host = f'[{host}]' if ':' in host else host
        print(f'pydt4-mcp listening on http://{display_host}:{server.server_port}/mcp',
              file=sys.stderr, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
