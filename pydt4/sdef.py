"""Shared terminology templates and isolated DT3/DT4 client snapshots."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import json
import plistlib
import subprocess
from typing import TYPE_CHECKING, Any
from ._terminology_data import DEFINITIONS as _DEFINITIONS, ENUM_NAMES as _ENUM_NAMES

if TYPE_CHECKING:
    from .aevent import EnumValue


def load_script_suite(path):
    """Overlay templates used by FUTURE clients; existing clients keep snapshots.

    XML and binary property lists are read directly; legacy OpenStep plists
    are converted by macOS's plutil. For a client-only extension, use
    ``app.terminology.with_script_suite(path)`` and pass the returned profile
    as ``terminology=`` to a new client instead.
    """
    suite = _read_script_suite(path)
    for name, table in [('Commands', COMMANDS), ('Classes', CLASSES),
                        ('Enumerations', ENUMERATIONS)]:
        _merge(table, suite.get(name, {}))
    return suite


def _read_script_suite(path):
    with open(path, 'rb') as stream:
        data = stream.read()
    try:
        suite = plistlib.loads(data)
    except plistlib.InvalidFileException:
        output = subprocess.run(
            ['plutil', '-convert', 'json', '-o', '-', str(path)],
            check=True, capture_output=True,
        ).stdout
        suite = json.loads(output)
    if not isinstance(suite, dict):
        raise ValueError('scriptSuite must contain a dictionary')
    for name in ('Commands', 'Classes', 'Enumerations'):
        if name in suite and not isinstance(suite[name], dict):
            raise ValueError(f'{name} must be a dictionary')

    if suite.get('AppleEventCode'):
        for command in suite.get('Commands', {}).values():
            if not command.get('AppleEventClassCode'):
                command['AppleEventClassCode'] = suite['AppleEventCode']
    return suite


def _merge(target, overlay):
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = deepcopy(value)


CLASSES = {'DTIncomingWikiReference': {'AppleEventCode': 'DTwr'}, 'DTSelectedRecord': {'AppleEventCode': 'DTsd'}, 'ThinkWindow': {'AppleEventCode': 'thwi'}, 'NSSubTextStorage': {'AppleEventCode': 'subs'}, 'ContentsBrowser': {'AppleEventCode': 'brws'}, 'DTReminder': {'AppleEventCode': 'DTrm'}, 'DTRecord': {'AppleEventCode': 'DTrc'}, 'DTContent': {'AppleEventCode': 'DTcn'}, 'DTChild': {'AppleEventCode': 'DTch'}, 'DTSmartGroup': {'AppleEventCode': 'DTsg'}, 'DTApplication': {'AppleEventCode': 'DTpa'}, 'DTDatabase': {'AppleEventCode': 'DTkb'}, 'DTTag': {'AppleEventCode': 'DTta'}, 'DTIncomingReference': {'AppleEventCode': 'DTic'}, 'DTOutgoingWikiReference': {'AppleEventCode': 'DTow'}, 'DTOutgoingReference': {'AppleEventCode': 'DToc'}, 'ContentWindow': {'AppleEventCode': 'cowi'}, 'DTParent': {'AppleEventCode': 'DTpr'}, 'ThinkTab': {'AppleEventCode': 'thtb'}}

COMMANDS = {
    'addDownloadCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd28', 'Arguments': {'automatic': {'AppleEventCode': 'DTat'}, 'password': {'AppleEventCode': 'DTpw'}, 'referrer': {'AppleEventCode': 'DTrf'}, 'user': {'AppleEventCode': 'DTus'}}},
    'addItemToReadingListCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd46', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}, 'title': {'AppleEventCode': 'DTec'}, 'url': {'AppleEventCode': 'pURL'}}},
    'addMetadataCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd9a', 'Arguments': {'for': {'AppleEventCode': 'DTfo'}, 'to': {'AppleEventCode': 'DTto'}}},
    'addRowCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd63', 'Arguments': {'cells': {'AppleEventCode': 'DTce'}}},
    'classifyCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd13', 'Arguments': {'comparison': {'AppleEventCode': 'DTcp'}, 'in': {'AppleEventCode': 'DTin'}, 'record': {'AppleEventCode': 'DTrc'}}},
    'compressDatabaseCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd88', 'Arguments': {'database': {'AppleEventCode': 'DTkb'}, 'to': {'AppleEventCode': 'DTto'}}},
    'consolidateCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd97', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}}},
    'convertCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd16', 'Arguments': {'in': {'AppleEventCode': 'DTin'}, 'record': {'AppleEventCode': 'DTrc'}, 'to': {'AppleEventCode': 'DTto'}}},
    'convertFeedCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd37', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}}},
    'createCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd08', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'createDatabaseCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd20'},
    'createFormattedNoteCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd74', 'Arguments': {'agent': {'AppleEventCode': 'DTag'}, 'in': {'AppleEventCode': 'DTin'}, 'name': {'AppleEventCode': 'pnam'}, 'readability': {'AppleEventCode': 'DTis'}, 'referrer': {'AppleEventCode': 'DTrf'}, 'source': {'AppleEventCode': 'conT'}}},
    'createLocationCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd52', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'createMarkdownCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd7a', 'Arguments': {'agent': {'AppleEventCode': 'DTag'}, 'in': {'AppleEventCode': 'DTin'}, 'name': {'AppleEventCode': 'pnam'}, 'readability': {'AppleEventCode': 'DTrd'}, 'referrer': {'AppleEventCode': 'DTrf'}}},
    'createPDFDocumentCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd78', 'Arguments': {'agent': {'AppleEventCode': 'DTag'}, 'in': {'AppleEventCode': 'DTin'}, 'name': {'AppleEventCode': 'pnam'}, 'paginated': {'AppleEventCode': 'DTpg'}, 'readability': {'AppleEventCode': 'DTis'}, 'referrer': {'AppleEventCode': 'DTrf'}, 'width': {'AppleEventCode': 'pwid'}}},
    'createThumbnailCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd17', 'Arguments': {'for': {'AppleEventCode': 'DTfo'}}},
    'createWebDocumentCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd77', 'Arguments': {'agent': {'AppleEventCode': 'DTag'}, 'in': {'AppleEventCode': 'DTin'}, 'name': {'AppleEventCode': 'pnam'}, 'readability': {'AppleEventCode': 'DTis'}, 'referrer': {'AppleEventCode': 'DTrf'}}},
    'deconsolidateCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd98', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}, 'to': {'AppleEventCode': 'DTto'}}},
    'deleteCmd': {'AppleEventClassCode': 'core', 'AppleEventCode': 'delo', 'Arguments': {'in': {'AppleEventCode': 'DTin'}, 'record': {'AppleEventCode': 'DTrc'}}},
    'deleteRowCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd64', 'Arguments': {'position': {'AppleEventCode': 'kpos'}}},
    'deleteThumbnailCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd19', 'Arguments': {'of': {'AppleEventCode': 'DTof'}}},
    'deleteWorkspaceCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd85'},
    'doJavaScriptCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'dojs', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'downloadCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd26', 'Arguments': {'agent': {'AppleEventCode': 'DTag'}, 'method': {'AppleEventCode': 'DTme'}, 'password': {'AppleEventCode': 'DTpw'}, 'post': {'AppleEventCode': 'DTps'}, 'referrer': {'AppleEventCode': 'DTrf'}, 'user': {'AppleEventCode': 'DTus'}}},
    'downloadHtmlCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd36', 'Arguments': {'agent': {'AppleEventCode': 'DTag'}, 'encoding': {'AppleEventCode': 'DTec'}, 'method': {'AppleEventCode': 'DTme'}, 'password': {'AppleEventCode': 'DTpw'}, 'post': {'AppleEventCode': 'DTps'}, 'referrer': {'AppleEventCode': 'DTrf'}, 'user': {'AppleEventCode': 'DTus'}}},
    'downloadJsonCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd9b', 'Arguments': {'agent': {'AppleEventCode': 'DTag'}, 'method': {'AppleEventCode': 'DTme'}, 'password': {'AppleEventCode': 'DTpw'}, 'post': {'AppleEventCode': 'DTps'}, 'referrer': {'AppleEventCode': 'DTrf'}, 'user': {'AppleEventCode': 'DTus'}}},
    'duplicateCmd': {'AppleEventClassCode': 'core', 'AppleEventCode': 'clon', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}, 'to': {'AppleEventCode': 'DTto'}}},
    'enterNameCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd89', 'Arguments': {'defaultAnswer': {'AppleEventCode': 'dtxt'}, 'info': {'AppleEventCode': 'info'}}},
    'enterUserPasswordCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd84'},
    'existsCommentCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd59', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'existsFileCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd91', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'existsLocationCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd53', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'existsPathCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd66', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'existsUrlCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd65', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'exportCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd04', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}, 'to': {'AppleEventCode': 'DTto'}}},
    'exportTagsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd76', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}}},
    'exportWebsiteCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd54', 'Arguments': {'encoding': {'AppleEventCode': 'DTec'}, 'entities': {'AppleEventCode': 'DTen'}, 'indexPages': {'AppleEventCode': 'DTip'}, 'record': {'AppleEventCode': 'DTrc'}, 'template': {'AppleEventCode': 'DTtp'}, 'to': {'AppleEventCode': 'DTto'}}},
    'findTagsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd92', 'Arguments': {'any': {'AppleEventCode': 'any '}, 'in': {'AppleEventCode': 'DTin'}}},
    'getCellCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd61', 'Arguments': {'column': {'AppleEventCode': 'DTcx'}, 'row': {'AppleEventCode': 'DTrx'}}},
    'getDataCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd83', 'Arguments': {'from': {'AppleEventCode': 'DTfr'}}},
    'getDatabaseWithIDCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd42'},
    'getDatabaseWithUUIDCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd44'},
    'getFaviconCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cda1', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}}},
    'getFeedsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd71', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}}},
    'getFramesCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd33', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}}},
    'getImagesCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd31', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}, 'type': {'AppleEventCode': 'DTty'}}},
    'getKeywordsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd81', 'Arguments': {'barcodes': {'AppleEventCode': 'DTbc'}, 'existingTags': {'AppleEventCode': 'DTet'}, 'hashTags': {'AppleEventCode': 'DTht'}, 'imageTags': {'AppleEventCode': 'DTit'}, 'record': {'AppleEventCode': 'DTrc'}}},
    'getLinksCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd30', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}, 'containing': {'AppleEventCode': 'DTct'}, 'type': {'AppleEventCode': 'DTty'}}},
    'getMetadataCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd9c', 'Arguments': {'defaultValue': {'AppleEventCode': 'DTdv'}, 'for': {'AppleEventCode': 'DTfo'}, 'from': {'AppleEventCode': 'DTfr'}}},
    'getObjectsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd32', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}, 'type': {'AppleEventCode': 'DTty'}}},
    'getRecordAtLocationCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd23', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'getRecordWithIDCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd35', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'getRecordWithUUIDCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd86', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'getRichTextCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd69', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}}},
    'getSheetsAndScriptsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd51', 'Arguments': {'baseURL': {'AppleEventCode': 'DTbU'}, 'type': {'AppleEventCode': 'DTty'}}},
    'getTextCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd68'},
    'getTitleCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd38'},
    'getWordsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd87', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}, 'sorting': {'AppleEventCode': 'DTor'}}},
    'hideProgressCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd43'},
    'importCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd01', 'Arguments': {'from': {'AppleEventCode': 'DTfr'}, 'name': {'AppleEventCode': 'pnam'}, 'placeholders': {'AppleEventCode': 'DTph'}, 'to': {'AppleEventCode': 'DTto'}, 'type': {'AppleEventCode': 'DTty'}}},
    'importTemplateCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd67', 'Arguments': {'to': {'AppleEventCode': 'DTto'}}},
    'indexCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd45', 'Arguments': {'to': {'AppleEventCode': 'DTto'}, 'type': {'AppleEventCode': 'DTty'}}},
    'loadWorkspaceCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd99'},
    'logCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd80', 'Arguments': {'info': {'AppleEventCode': 'info'}, 'record': {'AppleEventCode': 'DTrc'}}},
    'lookupCommentCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd58', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'lookupFileCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd90', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'lookupPathCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd50', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'lookupUrlCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd49', 'Arguments': {'in': {'AppleEventCode': 'DTin'}}},
    'mergeCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd94', 'Arguments': {'in': {'AppleEventCode': 'DTin'}, 'records': {'AppleEventCode': 'DTrs'}}},
    'moveCmd': {'AppleEventClassCode': 'core', 'AppleEventCode': 'move', 'Arguments': {'from': {'AppleEventCode': 'DTfr'}, 'record': {'AppleEventCode': 'DTrc'}, 'to': {'AppleEventCode': 'DTto'}}},
    'openDatabaseCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd21'},
    'openTabCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd82', 'Arguments': {'in': {'AppleEventCode': 'DTin'}, 'record': {'AppleEventCode': 'DTrc'}, 'referrer': {'AppleEventCode': 'DTrf'}, 'url': {'AppleEventCode': 'pURL'}}},
    'openWindowCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd75', 'Arguments': {'force': {'AppleEventCode': 'DTfc'}, 'record': {'AppleEventCode': 'DTrc'}}},
    'optimizeDatabaseCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd24', 'Arguments': {'database': {'AppleEventCode': 'DTkb'}}},
    'pasteCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd73', 'Arguments': {'to': {'AppleEventCode': 'DTto'}}},
    'performRuleCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cda0', 'Arguments': {'name': {'AppleEventCode': 'pnam'}, 'record': {'AppleEventCode': 'DTrc'}, 'trigger': {'AppleEventCode': 'DTtr'}}},
    'refreshRecordCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd47', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}}},
    'replicateCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd06', 'Arguments': {'record': {'AppleEventCode': 'DTrc'}, 'to': {'AppleEventCode': 'DTto'}}},
    'saveWorkspaceCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd93'},
    'searchCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd15', 'Arguments': {'comparison': {'AppleEventCode': 'DTcp'}, 'excludeSubgroups': {'AppleEventCode': 'DTqx'}, 'in': {'AppleEventCode': 'DTin'}}},
    'selectGroupCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd39', 'Arguments': {'buttons': {'AppleEventCode': 'DTbt'}, 'for': {'AppleEventCode': 'DTfo'}, 'name': {'AppleEventCode': 'pnam'}, 'tags': {'AppleEventCode': 'tags'}}},
    'setCellCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd62', 'Arguments': {'column': {'AppleEventCode': 'DTcx'}, 'row': {'AppleEventCode': 'DTrx'}, 'to': {'AppleEventCode': 'DTto'}}},
    'showProgressCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd40', 'Arguments': {'cancelBtn': {'AppleEventCode': 'DTcb'}, 'steps': {'AppleEventCode': 'DTsp'}}},
    'similarCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd14', 'Arguments': {'comparison': {'AppleEventCode': 'DTcp'}, 'content': {'AppleEventCode': 'DTcn'}, 'record': {'AppleEventCode': 'DTrc'}, 'to': {'AppleEventCode': 'DTto'}}},
    'startDownloadsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd95'},
    'stepProgressCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd41'},
    'stopDownloadsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd96'},
    'summarizeHighlightsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cdA0', 'Arguments': {'in': {'AppleEventCode': 'DTin'}, 'records': {'AppleEventCode': 'DTrs'}, 'to': {'AppleEventCode': 'DTto'}}},
    'summarizeMentionsCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cdA2', 'Arguments': {'in': {'AppleEventCode': 'DTin'}, 'records': {'AppleEventCode': 'DTrs'}, 'to': {'AppleEventCode': 'DTto'}}},
    'synchronizeCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd48', 'Arguments': {'database': {'AppleEventCode': 'DTkb'}, 'record': {'AppleEventCode': 'DTrc'}}},
    'updateThumbnailCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd18', 'Arguments': {'of': {'AppleEventCode': 'DTof'}}},
    'verifyDataIntegrityCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cdA1', 'Arguments': {'database': {'AppleEventCode': 'DTkb'}}},
    'verifyDatabaseCmd': {'AppleEventClassCode': 'DTpa', 'AppleEventCode': 'cd29', 'Arguments': {'database': {'AppleEventCode': 'DTkb'}}},
}

ENUMERATIONS = {
    'CompareType': {'AppleEventCode': 'Ptyp', 'Enumerators': {'CompareDefault': 'ptp0', 'CompareTags': 'ptp1'}},
    'ConvertType': {'AppleEventCode': 'Ctyp', 'Enumerators': {'HTML': 'html', 'MARKDOWN': 'mkdn', 'Note': 'note', 'PDF': 'pdf ', 'PDFWITHOUTANNOTATIONS': 'ctp3', 'Plain': 'ctp1', 'Rich': 'ctp2', 'SINGLEPAGEPDF': 'ctp4', 'WEBARCHIVE': 'wbar'}},
    'DataType': {'AppleEventCode': 'Dtyp', 'Enumerators': {'BOOKMARK': 'DTnx', 'FEED': 'feed', 'FORMATTEDNOTE': 'DTft', 'GROUP': 'DTgr', 'HTML': 'html', 'MARKDOWN': 'mkdn', 'PDF': 'pdf ', 'PICTURE': 'pict', 'PLIST': 'plis', 'QUICKTIME': 'quti', 'RTF': 'rtf ', 'RTFD': 'rtfd', 'SCRIPT': 'scpt', 'SHEET': 'tabl', 'SMARTGROUP': 'DTsg', 'TXT': 'txt ', 'UNKNOWN': '****', 'WEBARCHIVE': 'wbar', 'XML': 'xml '}},
    'ReminderAlarm': {'AppleEventCode': 'rmda', 'Enumerators': {'AddToReadingList': 'ra26', 'BounceDock': 'ra02', 'DisplayAlert': 'ra27', 'DisplayNotification': 'ra05', 'EmbeddedJXAScript': 'ra98', 'EmbeddedScript': 'ra99', 'ExternalScript': 'ra06', 'LaunchURL': 'ra24', 'NoAlarm': 'ra00', 'OpenExternally': 'ra25', 'OpenInternally': 'ra30', 'PlaySound': 'ra03', 'SendMail': 'ra29', 'SpeakText': 'ra04'}},
    'ReminderDay': {'AppleEventCode': 'Rmdd', 'Enumerators': {'AnyDay': 'rd08', 'Friday': 'rd06', 'Monday': 'rd02', 'NoDay': 'rd00', 'Saturday': 'rd07', 'Sunday': 'rd01', 'Thursday': 'rd05', 'Tuesday': 'rd03', 'Wednesday': 'rd04', 'Weekday': 'rd09', 'Weekend': 'rd10'}},
    'ReminderSchedule': {'AppleEventCode': 'Rmds', 'Enumerators': {'DailyReminder': 'rds3', 'HourlyReminder': 'rds2', 'MonthlyReminder': 'rds5', 'NoReminder': 'rds0', 'OneShotReminder': 'rds1', 'WeeklyReminder': 'rds4', 'YearlyReminder': 'rds6'}},
    'ReminderWeek': {'AppleEventCode': 'rmdw', 'Enumerators': {'FirstWeek': 'rmw1', 'FourthWeek': 'rmw4', 'LastWeek': 'rmw5', 'NoWeek': 'rmw0', 'SecondWeek': 'rmw2', 'ThirdWeek': 'rmw3'}},
    'RuleEvent': {'AppleEventCode': 'ruev', 'Enumerators': {'RuleEventClassify': 'rv0B', 'RuleEventClipping': 'rv03', 'RuleEventConsolidation': 'rv08', 'RuleEventConvert': 'rv14', 'RuleEventCreation': 'rv01', 'RuleEventDeconsolidation': 'rv09', 'RuleEventDownload': 'rv04', 'RuleEventDuplicate': 'rv0F', 'RuleEventFlagging': 'rv13', 'RuleEventImport': 'rv02', 'RuleEventImprint': 'rv11', 'RuleEventLabelling': 'rv12', 'RuleEventLaunchURL': 'rv07', 'RuleEventMove': 'rv0A', 'RuleEventNone': 'rv00', 'RuleEventOCR': 'rv10', 'RuleEventOpen': 'rv05', 'RuleEventOpenExternally': 'rv06', 'RuleEventRename': 'rv0C', 'RuleEventReplicate': 'rv0D', 'RuleEventTagging': 'rv0E'}},
    'SearchCompare': {'AppleEventCode': 'Lkcp', 'Enumerators': {'Fuzzy': 'fuzz', 'NoCase': 'noca', 'NoUmlauts': 'noum'}},
    'SummaryType': {'AppleEventCode': 'Styp', 'Enumerators': {'MARKDOWN': 'mkdn', 'Rich': 'ctp2', 'SHEET': 'tabl'}},
    'TagType': {'AppleEventCode': 'Ttyp', 'Enumerators': {'GroupTag': 'gtag', 'NoTag': 'ntag', 'OrdinaryTag': 'otag'}},
    'WordsSorting': {'AppleEventCode': 'WSrt', 'Enumerators': {'Frequency': 'freq', 'Weight': 'wght'}},
}


def _enum_members(name, enumerations):
    if enumerations is None:
        enumerations = ENUMERATIONS if name in ENUMERATIONS else _DEFINITIONS['extensions']['dt3']['enums']
    return enumerations[name]['Enumerators']


def enum_name(name: str, code: str, *, enumerations=None, version='dt3') -> str | None:
    """Return the public dictionary name of a supported FourCC, if available."""
    if code in _enum_members(name, enumerations).values():
        return _ENUM_NAMES[version].get(name, {}).get(code)
    return None


def resolve_enum(enum_name: str, value: Any, *, enumerations=None, version='dt3') -> EnumValue:
    """Resolve an enumerator code or terminology name."""
    import re
    from .aevent import EnumValue

    enumerators = _enum_members(enum_name, enumerations)
    if isinstance(value, EnumValue):
        if value.code in enumerators.values():
            return value
        raise ValueError(f'Unknown {enum_name} value: {value!r}')
    if isinstance(value, str):
        if value in enumerators.values():
            return EnumValue(value)
        normalized = re.sub(r'[^a-z0-9]', '', value.lower())
        for name, code in enumerators.items():
            if re.sub(r'[^a-z0-9]', '', name.lower()) == normalized:
                return EnumValue(code)
        # Preserve DT3 dictionary labels on DT4 when the wire value still exists.
        for source in dict.fromkeys((version, 'dt3')):
            for code, name in _ENUM_NAMES[source].get(enum_name, {}).items():
                if code in enumerators.values() and re.sub(r'[^a-z0-9]', '', name.lower()) == normalized:
                    return EnumValue(code)
        for code in enumerators.values():
            if normalized and re.sub(r'[^a-z0-9]', '', code.lower()) == normalized:
                return EnumValue(code)
    raise ValueError(f'Unknown {enum_name} value: {value!r}')


# Canonical names reserved for the separately commissioned, source-defined wrappers.
# get_metadata remains the existing custom-metadata API.
DT4_COMMAND_METHODS = {
    'add_front_matter': 'addFrontMatterCmd',
    'add_reminder': 'addReminderCmd',
    'add_tags': 'addTagsCmd',
    'define_custom_metadata': 'defineCustomMetadataCmd',
    'download_image_for_prompt': 'downloadImageForPromptCmd',
    'display_chat_dialog': 'displayChatDialogCmd',
    'display_date_editor': 'displayDateEditorCmd',
    'exists_record_with_content_hash': 'existsRecordWithContentHashCmd',
    'get_chat_capabilities_for_engine': 'getChatCapabilitiesForEngineCmd',
    'get_chat_models_for_engine': 'getChatModelsForEngineCmd',
    'get_chat_response_for_message': 'getChatResponseForMessageCmd',
    'get_feed_items': 'getFeedItemsCmd',
    'get_front_matter': 'getFrontMatterCmd',
    'get_metadata_of': 'getMetadataOfCmd',
    'get_versions': 'getVersionsCmd',
    'import_attachments': 'importAttachmentsCmd',
    'lookup_records_with_content_hash': 'lookupRecordsWithContentHashCmd',
    'mark': 'markCmd',
    'perform_batch_configuration': 'performBatchConfigurationCmd',
    'perform_chat_research': 'performChatResearchCmd',
    'perform_chat_skill': 'performChatSkillCmd',
    'remove_tags': 'removeTagsCmd',
    'resolve_doi_metadata': 'resolveDOIMetadataCmd',
    'resolve_book_metadata': 'resolveBookMetadataCmd',
    'download_pdf_from_doi': 'downloadPDFFromDOICmd',
    'search_crossref': 'searchCrossRefCmd',
    'restore_record_with': 'restoreRecordWithCmd',
    'save_version': 'saveVersionCmd',
    'show_search': 'showSearchCmd',
    'summarize_contents': 'summarizeContentsCmd',
    'summarize_text': 'summarizeTextCmd',
    'transcribe': 'transcribeCmd',
    'update': 'updateCmd',
    'update_front_matter': 'updateFrontMatterCmd',
}

EXTENSION_COMMAND_METHODS = {
    'close': 'closeCmd', 'save': 'saveCmd', 'print_document': 'printCmd',
    'quit': 'quitCmd', 'count': 'countCmd', 'exists': 'existsCmd', 'make': 'makeCmd',
    'bold': 'boldCmd', 'italicize': 'italicizeCmd', 'plain': 'plainCmd',
    'reformat': 'reformatCmd', 'scroll_to_visible': 'scrollToVisibleCmd', 'strike': 'strikeCmd',
    'unbold': 'unboldCmd', 'underline': 'underlineCmd', 'unitalicize': 'unitalicizeCmd',
    'unstrike': 'unstrikeCmd', 'ununderline': 'ununderlineCmd',
    'convert_image': 'convertImageCmd', 'ocr': 'ocrCmd',
    'imprinter_configuration_names': 'imprinterConfigurationNamesCmd',
    'imprint_configuration': 'imprintConfigurationCmd', 'imprint': 'imprintCmd',
}

BUNDLE_IDS = {'dt3': 'com.devon-technologies.think3', 'dt4': 'com.devon-technologies.think'}


class UnsupportedFeatureError(NotImplementedError):
    """The selected dictionary does not support this API feature (no event sent)."""


class TerminologyProfile:
    """Per-client snapshot of shared tables plus explicit dictionary differences."""
    def __init__(self, name: str):
        if name not in BUNDLE_IDS:
            raise ValueError('terminology must be dt3, dt4, or a TerminologyProfile')
        self.name = name
        self.dictionary_version = _DEFINITIONS[name + '_version']
        extension = _DEFINITIONS['extensions'][name]
        self.commands = deepcopy({**extension['commands'], **COMMANDS})
        self.classes = deepcopy(CLASSES)
        self.enumerations = deepcopy({**extension['enums'], **ENUMERATIONS})
        self.properties = {}
        self.read_only_properties = {}
        self.class_codes = {}
        other = 'dt4' if name == 'dt3' else 'dt3'
        self._extension_arguments = {key: set(command['Arguments'])
                                     for key, command in _DEFINITIONS['extensions'][other]['commands'].items()}
        self.class_names = {**_DEFINITIONS['class_names'][other], **_DEFINITIONS['class_names'][name]}
        self.enum_aliases = {}
        self.direct_arguments = deepcopy({**_DEFINITIONS['direct_arguments'], **extension['direct_arguments']})
        self.required_arguments = deepcopy(extension['required_arguments'])
        self.result_types = deepcopy(extension['result_types'])
        self.record_types = deepcopy(_DEFINITIONS['dt4']['record_types'])
        self.record_type_properties = deepcopy(_DEFINITIONS['record_type_properties'])
        if name == 'dt3':
            self.properties = {
                code: {**_DEFINITIONS['dt3_unsupported_properties'].get(code, {}),
                       **_DEFINITIONS['dt3_property_overrides'].get(code, {})}
                for code in _DEFINITIONS['dt3_unsupported_properties'] | _DEFINITIONS['dt3_property_overrides']
            }
            self.read_only_properties = deepcopy(_DEFINITIONS['dt3_read_only_properties'])
            self.class_codes = deepcopy(_DEFINITIONS['dt3_class_codes'])
            self.result_types.update(deepcopy(_DEFINITIONS['dt3_result_types']))
        if name == 'dt4':
            delta = _DEFINITIONS['dt4']
            self.commands.update(deepcopy(delta['new_commands']))
            self.enumerations.update(deepcopy(delta['new_enums']))
            self.result_types.update(deepcopy(delta['result_types']))
            for key, arguments in delta['commands'].items():
                if arguments is None:
                    self.commands.pop(key, None)
                else:
                    for argument, code in arguments.items():
                        self.commands[key]['Arguments'][argument] = {'AppleEventCode': code}
            self.direct_arguments.update(deepcopy(delta['direct_arguments']))
            self.required_arguments.update(deepcopy(delta['required_arguments']))
            self.properties = deepcopy(delta['properties'])
            self.class_codes = deepcopy(delta['classes'])
            for value in self.classes.values():
                value['AppleEventCode'] = self.class_codes.get(value['AppleEventCode'], value['AppleEventCode'])
            for key, changes in delta['enums'].items():
                values = self.enumerations[key]['Enumerators']
                for label, code in changes.items():
                    if label in values and code is not None:
                        self.enum_aliases.setdefault(key, {})[values[label]] = code
                    if code is None:
                        values.pop(label, None)
                    else:
                        values[label] = code

    def enum_values(self, name: str) -> tuple[str, ...]:
        """List one accepted name per code, preferring public dictionary labels."""
        if name not in self.enumerations:
            raise UnsupportedFeatureError(f'{self.name}: enum domain {name!r} is not supported')
        return tuple(label for code in dict.fromkeys(_enum_members(name, self.enumerations).values())
                     if (label := self.enum_name(name, code)) is not None)

    def enum_name(self, name: str, code: str) -> str | None:
        return enum_name(name, code, enumerations=self.enumerations, version=self.name)

    def resolve_enum(self, name, value):
        from .aevent import EnumValue

        if name not in self.enumerations:
            raise UnsupportedFeatureError(f'{self.name}: enum domain {name!r} is not supported')
        code = value.code if isinstance(value, EnumValue) else value
        if isinstance(code, str) and code in self.enum_aliases.get(name, {}):
            value = self.enum_aliases[name][code]
        return resolve_enum(name, value, enumerations=self.enumerations, version=self.name)

    def property_code(self, class_code, code):
        mapped = self.properties.get(class_code, {}).get(code, code)
        if mapped is None:
            raise UnsupportedFeatureError(f'{self.name}: property {class_code}/{code} is not supported')
        return mapped

    def check_writable(self, class_code, code):
        if code in self.read_only_properties.get(class_code, ()):
            raise UnsupportedFeatureError(f'{self.name}: property {class_code}/{code} is read-only')
        return self.property_code(class_code, code)

    def class_code(self, code):
        code = self.class_names.get(code.lower(), code)
        mapped = self.class_codes.get(code, code)
        if mapped is None:
            raise UnsupportedFeatureError(f'{self.name}: class {code!r} is not supported')
        return mapped

    def with_script_suite(self, path):
        """Return an extended copy; neither this profile nor any client changes."""
        profile = deepcopy(self)
        suite = _read_script_suite(path)
        for name, table in [('Commands', profile.commands), ('Classes', profile.classes),
                            ('Enumerations', profile.enumerations)]:
            _merge(table, suite.get(name, {}))
        return profile


def select_terminology(bundle_id=None, terminology=None):
    """Select without launching apps; explicit terminology wins auto-discovery."""
    if terminology is None:
        if bundle_id is None:
            bundle_id = BUNDLE_IDS['dt4'] if Path('/Applications/DEVONthink.app').exists() else BUNDLE_IDS['dt3']
        name = next((name for name, ident in BUNDLE_IDS.items() if ident == bundle_id), None)
        if name is None:
            raise ValueError('Unknown bundle_id requires explicit terminology=dt3 or dt4')
        profile = TerminologyProfile(name)
    else:
        profile = deepcopy(terminology) if isinstance(terminology, TerminologyProfile) else TerminologyProfile(terminology)
        if bundle_id is None:
            bundle_id = BUNDLE_IDS[profile.name]
        if bundle_id in BUNDLE_IDS.values() and bundle_id != BUNDLE_IDS[profile.name]:
            raise ValueError('bundle_id and terminology select different DEVONthink versions')
    return bundle_id, profile
