"""Pure DEVONthink URL command and item link builders.

Every function here only assembles strings. Importing this module never
imports ``objc``/``aevent`` and never contacts DEVONthink.

A target may be a plain UUID ``str``, which is formatted with zero Apple
Events and zero application access, or an object exposing a string ``.uuid``;
that attribute is read exactly once during formatting. ``destination``
accepts the same forms, including an ``x-devonthink-item://`` link, which is
reduced to its UUID by the shared parameter formatter in ``command_url``.
"""
from __future__ import annotations

import os
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

if TYPE_CHECKING:
    from .models import Record

ITEM_SCHEME = "x-devonthink-item://"
COMMAND_SCHEME = "x-devonthink://"
_COMMAND = re.compile(r"[A-Za-z][A-Za-z0-9-]*")


def _encode(value: Any) -> str:
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    return quote(str(value), safe="")


def _encode_param(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    return _encode(value)


def _tag_text(tags: str | Sequence[str]) -> str | None:
    if isinstance(tags, str):
        return _encode(tags) if tags else None
    if isinstance(tags, Sequence):
        text = ",".join(_encode(tag) for tag in tags if tag)
        return text or None
    raise TypeError("tags must be a string or a sequence of strings")


_NUMERIC_KEYS = frozenset({"page", "line", "row", "start", "length", "time",
                          "width", "reader"})


def _check_numeric(key: str, value: Any) -> None:
    """Reject ``bool`` for numeric keys; Python treats it as ``int``."""
    if key in _NUMERIC_KEYS and isinstance(value, bool):
        raise TypeError(f"{key} must be a number, not bool")


def _query(params: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, value in params.items():
        if value is None:
            continue
        if key == "tags":
            text = _tag_text(value)
            if text is not None:
                parts.append(f"{key}={text}")
        elif key == "destination":
            text = _destination(value)
            if text is not None:
                parts.append(f"{key}={_encode(text)}")
        else:
            _check_numeric(key, value)
            parts.append(f"{key}={_encode_param(value)}")
    return "&".join(parts)


def _uuid_text(value: Any, name: str) -> str:
    if isinstance(value, str):
        text = value
    else:
        text = getattr(value, "uuid", None)
        if not isinstance(text, str):
            raise TypeError(f"{name} must be a UUID string or expose a string .uuid")
    if text.startswith(ITEM_SCHEME):
        text = text[len(ITEM_SCHEME):]
    for separator in ("?", "#"):
        text = text.split(separator, 1)[0]
    if not text:
        raise ValueError(f"{name} must not be empty")
    return text


def _destination(destination: str | Record | None) -> str | None:
    return None if destination is None else _uuid_text(destination, "destination")


def item_link(target: str | Record, /, *, page: int | None = None, line: int | None = None,
              row: int | None = None, search: str | None = None, section: str | None = None,
              start: int | None = None, length: int | None = None,
              time: int | float | None = None,
              reveal: bool = False, opentab: bool = False, openexternally: bool = False,
              app: str | None = None) -> str:
    """Build an ``x-devonthink-item://`` link for a UUID or record-like object.

    A ``str`` target is formatted directly; an object target has its ``.uuid``
    read once. No application is launched or queried.
    """
    uuid = _uuid_text(target, "target")
    for key, value in (("page", page), ("line", line), ("row", row),
                       ("start", start), ("length", length), ("time", time)):
        if value is not None:
            _check_numeric(key, value)
    if page is not None and page < 0:
        raise ValueError("page is zero-based and cannot be negative")
    if line is not None and line < 0:
        raise ValueError("line is zero-based and cannot be negative")
    if row is not None and row < 1:
        raise ValueError("row is one-based and must be at least 1")
    if start is not None and start < 0:
        raise ValueError("start cannot be negative")
    if length is not None and length < 1:
        raise ValueError("length must be at least 1")
    if length is not None and start is None:
        raise ValueError("length requires start")
    if app is not None and not openexternally:
        raise ValueError("app requires openexternally=True")

    params = (("page", page), ("line", line), ("row", row), ("search", search),
              ("section", section), ("start", start), ("length", length), ("time", time))
    parts = [f"{key}={_encode(value)}" for key, value in params if value is not None]
    for key, enabled in (("reveal", reveal), ("opentab", opentab),
                         ("openexternally", openexternally)):
        if enabled:
            parts.append(f"{key}=1")
    if app is not None:
        parts.append(f"app={_encode(app)}")
    suffix = f"?{'&'.join(parts)}" if parts else ""
    return f"{ITEM_SCHEME}{_encode(uuid)}{suffix}"


def reading_list_url() -> str:
    """Return the built-in DEVONthink reading list item link."""
    return f"{ITEM_SCHEME}readinglist"


def command_url(command: str, /, **params: Any) -> str:
    """Build an ``x-devonthink://`` command URL from keyword parameters."""
    if command.startswith(COMMAND_SCHEME):
        command = command[len(COMMAND_SCHEME):]
    if not _COMMAND.fullmatch(command):
        raise ValueError(f"invalid command: {command!r}")
    query = _query(params)
    suffix = f"?{query}" if query else ""
    return f"{COMMAND_SCHEME}{command}{suffix}"


def search_url(query: str, *, destination: str | Record | None = None,
               tags: str | Sequence[str] | None = None, hide: bool | None = None) -> str:
    return command_url("search", query=query, destination=destination,
                       tags=tags, hide=hide)


def clip_url(*, title: str | None = None, comment: str | None = None,
             location: str | os.PathLike[str] | None = None,
             tags: str | Sequence[str] | None = None, destination: str | Record | None = None,
             referrer: str | None = None, selection: str | None = None,
             hide: bool | None = None, noselector: bool | None = None,
             reader: int | None = None) -> str:
    return command_url("clip", title=title, comment=comment, location=location, tags=tags,
                       destination=destination, referrer=referrer,
                       selection=selection, hide=hide, noselector=noselector, reader=reader)


def note_url(*, title: str | None = None, text: str | None = None, comment: str | None = None,
             tags: str | Sequence[str] | None = None, destination: str | Record | None = None,
             hide: bool | None = None, noselector: bool | None = None) -> str:
    return command_url("note", title=title, text=text, comment=comment, tags=tags,
                       destination=destination, hide=hide, noselector=noselector)


def create_markdown_url(text: str | None = None, *, location: str | None = None,
                        title: str | None = None, comment: str | None = None,
                        tags: str | Sequence[str] | None = None,
                        destination: str | Record | None = None, referrer: str | None = None,
                        hide: bool | None = None, noselector: bool | None = None,
                        reader: int | None = None) -> str:
    if text is None and location is None:
        raise ValueError("createMarkdown requires text or location")
    return command_url("createMarkdown", text=text, location=location, title=title,
                       comment=comment, tags=tags, destination=destination,
                       referrer=referrer, hide=hide, noselector=noselector, reader=reader)


def create_text_url(text: str | None = None, *, location: str | None = None,
                    title: str | None = None, comment: str | None = None,
                    tags: str | Sequence[str] | None = None,
                    destination: str | Record | None = None, referrer: str | None = None,
                    hide: bool | None = None, noselector: bool | None = None,
                    reader: int | None = None) -> str:
    if text is None and location is None:
        raise ValueError("createText requires text or location")
    return command_url("createText", text=text, location=location, title=title,
                       comment=comment, tags=tags, destination=destination,
                       referrer=referrer, hide=hide, noselector=noselector, reader=reader)


def create_html_url(*, source: str | None = None, location: str | None = None,
                    title: str | None = None, comment: str | None = None,
                    tags: str | Sequence[str] | None = None,
                    destination: str | Record | None = None, referrer: str | None = None,
                    hide: bool | None = None, noselector: bool | None = None,
                    reader: int | None = None) -> str:
    if source is None and location is None:
        raise ValueError("createHTML requires source or location")
    return command_url("createHTML", source=source, location=location, title=title,
                       comment=comment, tags=tags, destination=destination,
                       referrer=referrer, hide=hide, noselector=noselector, reader=reader)


def create_formatted_note_url(*, source: str | None = None, location: str | None = None,
                              title: str | None = None, comment: str | None = None,
                              tags: str | Sequence[str] | None = None,
                              destination: str | Record | None = None,
                              referrer: str | None = None, hide: bool | None = None,
                              noselector: bool | None = None,
                              reader: int | None = None) -> str:
    if source is None and location is None:
        raise ValueError("createFormattedNote requires source or location")
    return command_url("createFormattedNote", source=source, location=location, title=title,
                       comment=comment, tags=tags, destination=destination,
                       referrer=referrer, hide=hide, noselector=noselector, reader=reader)


def create_pdf_url(location: str, *, title: str | None = None, comment: str | None = None,
                   tags: str | Sequence[str] | None = None,
                   destination: str | Record | None = None, referrer: str | None = None,
                   width: int | None = None, paginated: bool | None = None,
                   hide: bool | None = None, noselector: bool | None = None,
                   reader: int | None = None) -> str:
    return command_url("createPDF", location=location, title=title, comment=comment,
                       tags=tags, destination=destination, referrer=referrer,
                       width=width, paginated=paginated, hide=hide, noselector=noselector,
                       reader=reader)


def create_rtf_url(location: str | None = None, *, selection: str | None = None,
                   title: str | None = None, comment: str | None = None,
                   tags: str | Sequence[str] | None = None,
                   destination: str | Record | None = None, referrer: str | None = None,
                   hide: bool | None = None, noselector: bool | None = None,
                   reader: int | None = None) -> str:
    if location is None and selection is None:
        raise ValueError("createRTF requires location or selection")
    return command_url("createRTF", location=location, selection=selection, title=title,
                       comment=comment, tags=tags, destination=destination,
                       referrer=referrer, hide=hide, noselector=noselector, reader=reader)


def create_web_archive_url(location: str, *, title: str | None = None,
                           comment: str | None = None,
                           tags: str | Sequence[str] | None = None,
                           destination: str | Record | None = None,
                           referrer: str | None = None, hide: bool | None = None,
                           noselector: bool | None = None,
                           reader: int | None = None) -> str:
    return command_url("createWebArchive", location=location, title=title, comment=comment,
                       tags=tags, destination=destination, referrer=referrer,
                       hide=hide, noselector=noselector, reader=reader)


def create_bookmark_url(location: str, *, title: str | None = None,
                        comment: str | None = None,
                        tags: str | Sequence[str] | None = None,
                        destination: str | Record | None = None, referrer: str | None = None,
                        hide: bool | None = None, noselector: bool | None = None) -> str:
    return command_url("createBookmark", location=location, title=title, comment=comment,
                       tags=tags, destination=destination, referrer=referrer,
                       hide=hide, noselector=noselector)


def create_group_url(title: str, *, destination: str | Record | None = None,
                     comment: str | None = None,
                     tags: str | Sequence[str] | None = None, hide: bool | None = None,
                     noselector: bool | None = None) -> str:
    return command_url("createGroup", title=title, destination=destination,
                       comment=comment, tags=tags, hide=hide, noselector=noselector)


def open_workspace_url(name: str) -> str:
    return command_url("open-workspace", name=name)


def preference_url(key: str, value: bool | str) -> str:
    if isinstance(value, bool):
        value = "yes" if value else "no"
    return command_url("preference", key=key, value=value)


def assistant_url() -> str:
    return f"{COMMAND_SCHEME}assistant"


def purchase_url() -> str:
    return f"{COMMAND_SCHEME}purchase"
