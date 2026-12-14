# URL commands and item links

`pydt4.urls` builds the two documented DEVONthink URL automation surfaces as
plain strings. It has no dependencies, imports no `objc` or Apple Events code,
and never launches DEVONthink.

## Encoding rules

- Every parameter value is percent-encoded with `urllib.parse.quote(value, safe="")`.
- Spaces become `%20`, never `+`.
- `:`, `/`, `&`, `=`, `#`, `%` and `+` inside a value are encoded, so a location
  of `http://www.devontechnologies.com` is written `http%3A%2F%2Fwww.devontechnologies.com`.
- `None` parameters are omitted; `0` is kept (`page=0`, `line=0`, `reader=0`).
- The first parameter follows `?`, later ones follow `&`. A command with no
  parameters has no `?`.
- `os.PathLike` values are converted with `os.fspath`.
- Command booleans become `1`/`0`; `preference_url` booleans become `yes`/`no`.
- Numeric parameters (`page`, `line`, `row`, `start`, `length`, `time`, `width`,
  `reader`) reject `bool` with `TypeError`, because Python treats `bool` as `int`.
- A `destination` is normalized in the shared formatter: an object's `.uuid` is
  read once, and an item link is reduced to its UUID, even through
  `command_url`. A plain UUID string involves no application access at all.

## Item links

`item_link(target, /, *, page=None, line=None, row=None, search=None, section=None, start=None, length=None, time=None, reveal=False, opentab=False, openexternally=False, app=None)`

- `target` is a UUID string (case preserved) or any object with a non-empty
  string `.uuid`, such as a record.
- An `x-devonthink-item://` target has its scheme, query and fragment stripped.
- `page` and `line` are zero-based; negative values raise `ValueError`.
- `row` is one-based; values below `1` raise `ValueError`.
- `start` cannot be negative; `length` must be at least `1`; `length` requires
  `start`.
- `reveal`, `opentab` and `openexternally` add `=1` when true and are omitted
  when false.
- `app` requires `openexternally=True`.
- `reading_list_url()` returns `x-devonthink-item://readinglist`.

Examples:

```python
from pydt4 import urls

urls.item_link("AB12-CD34", page=0, row=2)
# x-devonthink-item://AB12-CD34?page=0&row=2

urls.item_link(record, reveal=True)
# x-devonthink-item://AB12-CD34?reveal=1
```

## URL commands

`command_url(command, /, **params)`

- An optional `x-devonthink://` prefix is stripped from `command`.
- The command token must match `^[A-Za-z][A-Za-z0-9-]*$`; casing is preserved,
  so `createHTML` and `open-workspace` are valid.
- Keyword parameters are appended in call order after encoding.
- `tags` accepts one string or a sequence; each non-empty tag is encoded
  separately and joined with a literal comma. An empty `tags` is omitted.

```python
urls.command_url("clip", location="http://www.devontechnologies.com", tags=["a", "b"])
# x-devonthink://clip?location=http%3A%2F%2Fwww.devontechnologies.com&tags=a,b
```

## Typed builders

All typed builders return `x-devonthink://` URLs and accept keyword-only
optional parameters defaulting to `None`.

- `search_url(query, *, destination=None, tags=None, hide=None)` builds `search`.
- `clip_url(*, title=None, comment=None, location=None, tags=None, destination=None, referrer=None, selection=None, hide=None, noselector=None, reader=None)` builds `clip`.
- `note_url(*, title=None, text=None, comment=None, tags=None, destination=None, hide=None, noselector=None)` builds `note`.
- `create_markdown_url(text=None, *, location=None, ...)` builds `createMarkdown` and requires `text` or `location`.
- `create_text_url(text=None, *, location=None, ...)` builds `createText` and requires `text` or `location`.
- `create_html_url(*, source=None, location=None, ...)` builds `createHTML` and requires `source` or `location`.
- `create_formatted_note_url(*, source=None, location=None, ...)` builds `createFormattedNote` and requires `source` or `location`.
- `create_pdf_url(location, *, title=None, comment=None, tags=None, destination=None, referrer=None, width=None, paginated=None, hide=None, noselector=None, reader=None)` builds `createPDF`.
- `create_rtf_url(location=None, *, selection=None, ...)` builds `createRTF` and requires `location` or `selection`.
- `create_web_archive_url(location, *, title=None, comment=None, tags=None, destination=None, referrer=None, hide=None, noselector=None, reader=None)` builds `createWebArchive`.
- `create_bookmark_url(location, *, title=None, comment=None, tags=None, destination=None, referrer=None, hide=None, noselector=None)` builds `createBookmark`.
- `create_group_url(title, *, destination=None, comment=None, tags=None, hide=None, noselector=None)` builds `createGroup`.
- `open_workspace_url(name)` builds `open-workspace`.
- `preference_url(key, value)` builds `preference`, mapping `True` to `yes` and `False` to `no`.
- `assistant_url()` returns `x-devonthink://assistant`.
- `purchase_url()` returns `x-devonthink://purchase`.

`destination` accepts a UUID string or an object with a non-empty string
`.uuid`; an item link passed as a destination is reduced to its UUID.

## References

- DEVONthink Help: `automation-urlcommands.html`, `automation-itemlinks.html`,
  `readme-whatsnew.html`, `appendix-hiddenpreferences.html`,
  `windows-assistant.html`, `otherproducts-devonthink.html`,
  `windows-readinglist.html`.
- `DEVONthink.sdef`, lines 5084-5100.
