"""Direct, dependency-free DEVONthink Apple Event interface."""
from importlib import import_module
from typing import TYPE_CHECKING

__version__ = '0.2.0'

if TYPE_CHECKING:
    from .aevent import (
        AEBridge, AEDescriptor, AERecord, insertion_loc, examined_spec, examined_prop_spec,
        cmp_spec, logic_spec, whose_spec, AppleEventError, AppleEventPermissionError,
        AppleEventTimeoutError, AppleEventObjectNotFoundError, EnumValue,
    )
    from .sdef import load_script_suite, resolve_enum, TerminologyProfile, UnsupportedFeatureError
    from .models import (
        AEObject, AEReadOnly, AEProp, AEElements, AEFilter, DEVONthink, DEVONthink3,
        Database, Record, RecordList, SmartGroup, TagGroup, Reminder, ThinkWindow, DocumentWindow,
        ViewerWindow, ThinkTab, TextStorage, AttachmentTextStorage, ElementArray,
    )
    from . import urls
    from .urls import (
        ITEM_SCHEME, COMMAND_SCHEME, item_link, reading_list_url, command_url,
        search_url, clip_url, note_url, create_markdown_url, create_text_url,
        create_html_url, create_formatted_note_url, create_pdf_url, create_rtf_url,
        create_web_archive_url, create_bookmark_url, create_group_url,
        open_workspace_url, preference_url, assistant_url, purchase_url,
    )

_exports = {
    name: module
    for module, names in {
        'aevent': '''AEBridge AEDescriptor AERecord insertion_loc examined_spec examined_prop_spec
            cmp_spec logic_spec whose_spec AppleEventError AppleEventPermissionError
            AppleEventTimeoutError AppleEventObjectNotFoundError EnumValue''',
        'sdef': 'load_script_suite resolve_enum TerminologyProfile UnsupportedFeatureError',
        'models': '''AEObject AEReadOnly AEProp AEElements AEFilter DEVONthink DEVONthink3 Database
            Record RecordList SmartGroup TagGroup Reminder ThinkWindow DocumentWindow ViewerWindow ThinkTab
            TextStorage AttachmentTextStorage ElementArray''',
        'urls': '''urls ITEM_SCHEME COMMAND_SCHEME item_link reading_list_url command_url search_url
            clip_url note_url create_markdown_url create_text_url create_html_url create_formatted_note_url create_rtf_url
            create_pdf_url create_web_archive_url create_bookmark_url create_group_url
            open_workspace_url preference_url assistant_url purchase_url''',
    }.items()
    for name in names.split()
}
__all__ = ['__version__', *_exports]


def __getattr__(name: str):
    module = _exports.get(name)
    if module is None:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    imported = import_module(f'.{module}', __name__)
    value = imported if name == 'urls' else getattr(imported, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(__all__)
