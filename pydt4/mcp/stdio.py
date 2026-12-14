"""Newline-delimited MCP, with a separate reader for cancellation notifications."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from queue import SimpleQueue
from select import POLLERR, POLLHUP, poll
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydt4.models import DEVONthink


def run_stdio(*, app_factory: Callable[[], DEVONthink] | None = None,
              include_excluded: bool = False, auto_smart_rules: bool | None = None,
              terminology: str | None = None) -> int:
    proto_fd = os.dup(1)
    try:
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        # No SDK imports (even indirectly through the registry) before fd=1 is isolated.
        from .protocol import LEGACY_VERSIONS, RPCError, create_dispatcher, encode_reply, parse_message, valid_id

        dispatcher = create_dispatcher(app_factory=app_factory, auto_smart_rules=auto_smart_rules,
                                       include_excluded=include_excluded, terminology=terminology)
        queue = SimpleQueue()
        pending: dict[str | int, Event] = {}
        lock = Lock()
        output = poll()
        output.register(proto_fd, POLLERR | POLLHUP)

        def read():
            try:
                # Use a private stream so a blocked daemon reader doesn't own sys.stdin's lock at shutdown.
                with os.fdopen(os.dup(0), 'rb') as stdin:
                    for line in stdin:
                        enqueue(line)
            finally:
                queue.put((None, None))

        def enqueue(line):
            try:
                msg = parse_message(line)
            except RPCError as exc:
                queue.put((exc, None))
                return
            if 'id' not in msg:
                params = msg.get('params')
                if (msg.get('jsonrpc') == '2.0' and msg.get('method') == 'notifications/cancelled'
                        and isinstance(params, dict) and valid_id(rid := params.get('requestId'))):
                    with lock:
                        if rid in pending:
                            pending[rid].set()
                return
            event = Event()
            if valid_id(rid := msg['id']):
                with lock:
                    if rid in pending:
                        queue.put((RPCError(-32600, 'Request ID already in flight'), None))
                        return
                    pending[rid] = event
            queue.put((msg, event))

        Thread(target=read, daemon=True).start()
        legacy_version = LEGACY_VERSIONS[0]
        while True:
            msg, event = queue.get()
            if msg is None:
                break
            if isinstance(msg, RPCError):
                status, reply = msg.reply()
            else:
                def cancelled():
                    return event.is_set() or bool(output.poll(0))

                try:
                    status, reply = dispatcher.dispatch(msg, legacy_version=legacy_version, cancelled=cancelled)
                finally:
                    with lock:
                        if valid_id(msg['id']):
                            del pending[msg['id']]
                if output.poll(0):
                    break
                if event.is_set() or reply is None:
                    continue
                if msg.get('method') == 'initialize' and 'result' in reply:
                    legacy_version = reply['result']['protocolVersion']
            _, body = encode_reply(status, reply)
            frame = memoryview(body + b'\n')
            while frame:
                frame = frame[os.write(proto_fd, frame):]
    except BrokenPipeError:
        pass
    finally:
        os.close(proto_fd)
    return 0
