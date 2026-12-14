#!/usr/bin/env python3
"""Normalize installed DT3/DT4 dictionaries; check bundled compatibility deltas.

Development only: ordinary clients use the bundled tables, never app resources.
No application is launched and no Apple Event is sent.
"""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
from pprint import pformat
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pydt4.sdef import COMMANDS, ENUMERATIONS, DT4_COMMAND_METHODS, EXTENSION_COMMAND_METHODS

# Dictionary names which omit a trailing preposition in the reserved Python API.
DT4_COMMAND_NAMES = {
    'define_custom_metadata': 'define custom meta data',
    'get_feed_items': 'get feed items of', 'get_versions': 'get versions of',
    'import_attachments': 'import attachments of', 'save_version': 'save version of',
    'summarize_contents': 'summarize contents of',
    'update_front_matter': 'update front matter of',
}
DT4_ENUM_DOMAINS = {'ChatEngine': 'ChEg', 'ImageEngine': 'ImEg', 'ChatUsage': 'ChUg',
                    'SummaryStyle': 'Ssty', 'UpdateMode': 'Umod'}
EXTENSION_ENUM_DOMAINS = {'SaveOptions': 'savo', 'PrintingErrorHandling': 'enum',
                          'TextAlignment': 'DAta', 'OCRConvertType': 'OCRd',
                          'BorderStyleType': 'IBSE', 'ImprintPosition': 'IMPE', 'OccurrenceType': 'IMOT'}
COCOA_STANDARD = Path('/System/Library/ScriptingDefinitions/CocoaStandard.sdef')
DT3_EXTENSION_SUITES = (
    'Frameworks/DEVONappkit.framework/Versions/A/Resources/ExtendedText',
    'PlugIns/DTOCRPlugin.bundle/Contents/Resources/OCRPlugin',
    'PlugIns/Imprinter.bundle/Contents/Resources/ImprinterPlugin',
)


def plist(path):
    try:
        return plistlib.loads(path.read_bytes())
    except plistlib.InvalidFileException:
        return json.loads(subprocess.check_output(['plutil', '-convert', 'json', '-o', '-', str(path)]))


def source(path):
    return {'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def normalize_dt3(app):
    resources = app / 'Contents/Resources'
    paths = [resources / ('DEVONthink 3.' + suffix) for suffix in ('scriptSuite', 'scriptTerminology')]
    return {**normalize_script_suite(*paths),
            'version': plist(app / 'Contents/Info.plist')['CFBundleShortVersionString']}


def normalize_script_suite(suite_path, terms_path):
    suite, terms = plist(suite_path), plist(terms_path)

    def field(value, name=None):
        return {**({'name': name} if name else {}),
                'code': value.get('AppleEventCode'), 'types': [value.get('Type', 'void')],
                'optional': str(value.get('Optional', 'NO')).lower() == 'yes'}
    commands = {}
    for key, value in suite.get('Commands', {}).items():
        term = terms['Commands'][key]
        event_class = value['AppleEventClassCode'] or suite['AppleEventCode']
        direct = field(value['UnnamedArgument']) if 'UnnamedArgument' in value else None
        if event_class == 'OETS':  # Cocoa sends the supported command to the target text specifier.
            direct = {'code': None, 'types': ['specifier'], 'optional': False}
        commands[key] = {'name': term['Name'], 'event': event_class + value['AppleEventCode'], 'direct': direct,
            'parameters': {k: field(v, term.get('Arguments', {}).get(k, {}).get('Name', k))
                           for k, v in value.get('Arguments', {}).items()},
            'result': {'types': [value.get('SDEFType', value['Type'])] if 'Type' in value else [],
                       'code': value.get('ResultAppleEventCode')}}
    classes = {}
    for key, value in suite.get('Classes', {}).items():
        properties = {k: {**field(v), 'access': 'r' if v.get('ReadOnly') == 'YES' else 'rw'}
                      for section in ('Attributes', 'ToOneRelationships') for k, v in value.get(section, {}).items()}
        classes[key] = {'name': terms['Classes'][key]['Name'], 'code': value['AppleEventCode'],
            'inherits': value.get('Superclass'), 'properties': properties,
            'elements': {k: field(v) for k, v in value.get('ToManyRelationships', {}).items()}}
    enums = {}
    for key, value in suite.get('Enumerations', {}).items():
        labels = terms.get('Enumerations', {}).get(key, {})
        labels = labels.get('Enumerators', labels)
        enums[key] = {'code': value['AppleEventCode'], 'values': {
            name: {'code': code, 'name': labels.get(name, {}).get('Name', name)}
            for name, code in value['Enumerators'].items()}}
    return {'sources': list(map(source, (suite_path, terms_path))),
            'commands': commands, 'classes': classes, 'enums': enums}


def normalize_sdef(path):
    root = ET.parse(path).getroot()
    def cocoa(node, attr, default=None):
        child = node.find('cocoa')
        return child.get(attr, default) if child is not None else default
    def field(node, describe=False):
        if node is None:
            return None
        types = ([node.get('type')] if node.get('type') else []) + [
            v.get('type') + ('[]' if v.get('list') == 'yes' else '') for v in node.findall('type')]
        result = {'name': node.get('name'), 'code': node.get('code'), 'types': types,
                  'optional': node.get('optional') == 'yes'}
        synonyms = [dict(v.attrib) for v in node.findall('synonym')]
        if synonyms:
            result['synonyms'] = synonyms
        if describe and node.get('description'):
            result['description'] = node.get('description')
        return result
    commands = {}
    new_names = {DT4_COMMAND_NAMES.get(name, name.replace('_', ' ')) for name in DT4_COMMAND_METHODS}
    for node in root.findall('.//command'):
        describe = node.get('name').lower() in new_names
        commands[node.get('code')] = {**field(node, describe), 'event': node.get('code'),
            'direct': field(node.find('direct-parameter'), describe),
            'parameters': {cocoa(p, 'key', p.get('name')): field(p, describe) for p in node.findall('parameter')},
            'result': field(node.find('result'), describe) or {'types': []}}
    nodes = root.findall('.//class')
    class_codes = {n.get('name'): n.get('code') for n in reversed(nodes)}
    classes = {}
    preceding = {}
    for node in nodes + root.findall('.//class-extension'):
        name = node.get('name', node.get('extends'))
        key = node.get('code', preceding.get(name))
        parent = node.get('inherits')
        value = classes.setdefault(key, {'name': name, 'code': key, 'cocoa': cocoa(node, 'class'),
            'inherits': preceding.get(parent, class_codes.get(parent)) if parent else None,
            'synonyms': [dict(v.attrib) for v in node.findall('synonym')],
            'properties': {}, 'elements': {}})
        preceding[name] = key
        for p in node.findall('property'):
            value['properties'][cocoa(p, 'key', p.get('name'))] = {**field(p), 'access': p.get('access', 'rw')}
        for p in node.findall('element'):
            value['elements'][cocoa(p, 'key', p.get('type'))] = {'type': p.get('type'), 'code': class_codes.get(p.get('type'))}
    enums = {node.get('code'): {'name': node.get('name'), 'code': node.get('code'),
        'values': {p.get('name'): field(p, node.get('code') in DT4_ENUM_DOMAINS.values())
                   for p in node.findall('enumerator')}} for node in root.findall('.//enumeration')}
    record_types = {node.get('name'): {**field(node, True),
        'properties': {cocoa(p, 'key', p.get('name')): field(p, True) for p in node.findall('property')}}
        for node in root.findall('.//record-type')}
    return {'sources': [source(path)], 'commands': commands, 'classes': classes,
            'enums': enums, 'record_types': record_types}


def normalize_dt4(app):
    return {**normalize_sdef(app / 'Contents/Resources/DEVONthink.sdef'),
            'version': plist(app / 'Contents/Info.plist')['CFBundleShortVersionString']}


def normalize_dt3_extensions(app):
    standard = normalize_sdef(COCOA_STANDARD)
    result = {'sources': standard['sources'], 'commands': standard['commands'], 'enums': standard['enums'],
              'classes': {value['cocoa']: {**value, 'inherits': None} for value in standard['classes'].values()},
              'record_types': standard['record_types']}
    for relative in DT3_EXTENSION_SUITES:
        path = app / 'Contents' / relative
        suite = normalize_script_suite(path.with_suffix('.scriptSuite'), path.with_suffix('.scriptTerminology'))
        result['sources'].extend(suite.pop('sources'))
        for section, values in suite.items():
            result[section].update(values)
    return result


def codes(field):
    return {field['code']} | {s['code'] for s in field.get('synonyms', []) if 'code' in s}


def inherited(classes, key, section):
    value = classes.get(key, {})
    parent = value.get('inherits')
    return {**(inherited(classes, parent.rsplit('.', 1)[-1], section) if parent else {}), **value.get(section, {})}


def direct_shape(field):
    if field is None:
        return None
    translated = [type_label(value) for value in field['types']]
    return {'optional': field['optional'],
            'types': sorted(value for value in translated if value != 'missing value' or not field['optional'])}


def type_label(value):
    return {'NSString': 'text', 'NSNumber<Int>': 'integer', 'NSNumber<Bool>': 'boolean',
            'NSDictionary': 'dictionary', 'NSArray': 'array', 'NSObject': 'any',
            'NSArray<NSString>': 'text[]', 'DEVONthink 3.DTRecord': 'record'}.get(value, value)


def differences(dt3, dt4):
    """Shared API deltas plus new DT4 vocabulary; code matches include synonyms."""
    delta = {'commands': {}, 'direct_arguments': {}, 'required_arguments': {},
             'properties': {}, 'classes': {}, 'enums': {}}
    for key, old in COMMANDS.items():
        event = old['AppleEventClassCode'] + old['AppleEventCode']
        new = dt4['commands'].get(event)
        if new is None:
            delta['commands'][key] = None
            continue
        old_command = dt3['commands'][key]
        direct = direct_shape(new['direct'])
        if direct != direct_shape(old_command['direct']):
            delta['direct_arguments'][key] = direct
        args = {}
        for name, value in old.get('Arguments', {}).items():
            match = next((p for p in new['parameters'].values() if value['AppleEventCode'] in codes(p)), None)
            if match is None:
                args[name] = None
            elif old_command['parameters'][name]['optional'] and not match['optional']:
                delta['required_arguments'].setdefault(key, []).append(name)
        if args:
            delta['commands'][key] = args
    for key, old in dt3['classes'].items():
        new = next((v for v in dt4['classes'].values() if v['cocoa'] == key), None)
        if new is None or old['code'] not in codes(new):
            delta['classes'][old['code']] = new['code'] if new else None
        if new is None:
            continue
        changes = {}
        new_props = inherited(dt4['classes'], new['code'], 'properties').values()
        for value in old['properties'].values():
            code = value['code']
            if not any(code in codes(p) for p in new_props):
                changes[code] = None
        if changes:
            delta['properties'][old['code']] = changes
    for key, old in ENUMERATIONS.items():
        new = dt4['enums'][old['AppleEventCode']]
        changes = {}
        for name, code in old['Enumerators'].items():
            match = next((p for p in new['values'].values() if code in codes(p)), None)
            if match is None:
                changes[name] = None
            elif match['code'] != code:
                changes[name] = match['code']
        normalize = lambda text: re.sub(r'[^a-z0-9]', '', text.lower())
        known_names = {normalize(label) for label in old['Enumerators']} | {
            normalize(value['name']) for value in dt3['enums'][key]['values'].values()}
        for name, value in new['values'].items():
            names = [name] + [s['name'] for s in value.get('synonyms', []) if 'name' in s]
            for label in names:
                if normalize(label) not in known_names:
                    changes[label] = value['code']
                    known_names.add(normalize(label))
        if changes:
            delta['enums'][key] = changes
    # New commands are complete definitions, not patches to the DT3 templates.
    by_name = {value['name'].lower(): value for value in dt4['commands'].values()}
    delta['new_commands'], delta['new_enums'] = {}, {}
    delta['result_types'] = dict(legacy_result_types(dt4, ('enterUserPasswordCmd', 'selectGroupCmd')))
    delta['record_types'] = {name: value['code'] for name, value in dt4['record_types'].items()}
    for method, key in DT4_COMMAND_METHODS.items():
        new = by_name[DT4_COMMAND_NAMES.get(method, method.replace('_', ' '))]
        delta['new_commands'][key] = command_template(new)
        delta['direct_arguments'][key] = direct_shape(new['direct'])
        required = required_arguments(new)
        if required:
            delta['required_arguments'][key] = required
        delta['result_types'][key] = new['result']['types']
    for name, code in DT4_ENUM_DOMAINS.items():
        delta['new_enums'][name] = {'AppleEventCode': code, 'Enumerators': enum_labels(dt4['enums'][code])}
    return delta


def legacy_result_types(dt4, keys):
    for key in keys:
        old = COMMANDS[key]
        yield key, dt4['commands'][old['AppleEventClassCode'] + old['AppleEventCode']]['result']['types']


def command_template(command):
    event = command['event']
    return {'AppleEventClassCode': event[:4], 'AppleEventCode': event[4:],
            'Arguments': {name: {'AppleEventCode': value['code']} for name, value in command['parameters'].items()}}


def required_arguments(command):
    return sorted(name for name, value in command['parameters'].items() if not value['optional'])


def enum_labels(enum):
    return {label: value['code'] for key, value in enum['values'].items()
            for label in [key, value['name'], *(v['name'] for v in value.get('synonyms', []) if 'name' in v)]}


def extension_definitions(dt3, dt4):
    tables = {}
    for version, dictionary in [('dt3', dt3), ('dt4', dt4)]:
        by_name = {command['name'].lower(): command for command in dictionary['commands'].values()}
        commands = {key: by_name['print' if method == 'print_document' else method.replace('_', ' ')]
                    for method, key in EXTENSION_COMMAND_METHODS.items()}
        domains = {value['code']: value for value in dictionary['enums'].values()}
        tables[version] = {
            'commands': {key: command_template(value) for key, value in commands.items()},
            'direct_arguments': {key: direct_shape(value['direct']) for key, value in commands.items()},
            'required_arguments': {key: required_arguments(value) for key, value in commands.items()},
            'result_types': {key: [type_label(t) for t in value['result']['types']] for key, value in commands.items()},
            'enums': {domain: {'AppleEventCode': code, 'Enumerators': enum_labels(domains[code])}
                      for domain, code in EXTENSION_ENUM_DOMAINS.items()},
        }
    # Shared names and aliases are safe only when the receiving dictionary declares the same wire value.
    for name in EXTENSION_ENUM_DOMAINS:
        old, new = (tables[v]['enums'][name]['Enumerators'] for v in ('dt3', 'dt4'))
        old_codes, new_codes = set(old.values()), set(new.values())
        old.update({key: code for key, code in new.items() if key not in old and code in old_codes})
        new.update({key: code for key, code in old.items() if key not in new and code in new_codes})
    return tables


def dt3_property_definitions(old_classes, new_classes):
    dt3_unsupported, dt3_read_only, dt3_overrides = {}, {}, {}
    for class_code, new in new_classes.items():
        cocoa = new['cocoa']
        if cocoa not in old_classes:
            continue
        old = inherited(old_classes, cocoa, 'properties')
        by_code = {value['code']: value for value in old.values()}
        for key, prop in new['properties'].items():
            code = prop['code']
            # At a subclass, the Cocoa key can identify a local override of an inherited FourCC.
            match = old.get(key)
            if not match or match['code'] not in codes(prop):
                match = next((by_code[c] for c in sorted(codes(prop), key=lambda c: (c != code, c)) if c in by_code), None)
            if match is None:
                dt3_unsupported.setdefault(class_code, {})[code] = None
                continue
            if match['code'] != code:
                dt3_overrides.setdefault(class_code, {})[code] = match['code']
            if match['access'] == 'r' and prop['access'] == 'rw':
                dt3_read_only.setdefault(class_code, []).append(code)
    return {'dt3_unsupported_properties': dt3_unsupported, 'dt3_read_only_properties': dt3_read_only,
            'dt3_property_overrides': dt3_overrides}


def class_names(classes):
    return {label.lower(): value['code'] for key, value in classes.items()
            for label in [key, value['name'], *(s['name'] for s in value.get('synonyms', []) if 'name' in s)]
            if label != value['code']}


def all_definitions(dt3, dt4, extensions, delta):
    old_classes = {**extensions['classes'], **dt3['classes']}
    old_text = old_classes['NSTextStorage']
    remaps = {element['code']: old_classes[element['types'][0]]['code'] for element in old_text['elements'].values()
              if element['code'] != old_classes[element['types'][0]]['code']}
    aliases = {code: old_classes[value['cocoa']]['code'] for code, value in dt4['classes'].items()
               if value['cocoa'] in old_classes and code != old_classes[value['cocoa']]['code']}
    legacy_results = dict(legacy_result_types(dt4, ('enterUserPasswordCmd', 'selectGroupCmd')))
    return {'dt3_version': dt3['version'], 'dt4_version': dt4['version'], 'dt4': delta,
            'extensions': extension_definitions(extensions, dt4),
            'dt3_class_codes': {**aliases, **remaps}, 'dt3_result_types': legacy_results,
            'class_names': {'dt3': class_names(old_classes), 'dt4': class_names(dt4['classes'])},
            'record_type_properties': {name: {label: prop['code'] for key, prop in value['properties'].items()
                                              for label in (key, prop['name'])}
                                       for name, value in dt4['record_types'].items()},
            'direct_arguments': {key: direct_shape(dt3['commands'][key]['direct'])
                                 for key in delta['direct_arguments'] if key in COMMANDS},
            **dt3_property_definitions(old_classes, dt4['classes'])}


def serialized(value):
    # One normalized definition per line, without thousands of formatting-only lines.
    lines = ['{']
    for version, data in value.items():
        lines.append('  ' + json.dumps(version) + ': {')
        for section, definitions in data.items():
            if isinstance(definitions, dict):
                lines.append('    ' + json.dumps(section) + ': {')
                lines.extend('      ' + json.dumps(key) + ': ' + json.dumps(item, sort_keys=True) + ','
                             for key, item in sorted(definitions.items()))
                if definitions: lines[-1] = lines[-1][:-1]
                lines.append('    },')
            else:
                lines.append('    ' + json.dumps(section) + ': ' + json.dumps(definitions, sort_keys=True) + ',')
        lines[-1] = lines[-1][:-1]
        lines.append('  },')
    lines[-1] = lines[-1][:-1]
    return '\n'.join(lines + ['}']) + '\n'


def enum_names_source(dt3, dt4, extensions):
    domains = ({name: definition['AppleEventCode'] for name, definition in ENUMERATIONS.items()}
               | EXTENSION_ENUM_DOMAINS | DT4_ENUM_DOMAINS)
    lines = ['ENUM_NAMES = {']
    for version, enums in [('dt3', extensions['enums'] | dt3['enums']), ('dt4', dt4['enums'])]:
        by_code = {enum['code']: enum['values'] for enum in enums.values()}
        lines.append(f'    {version!r}: {{')
        for domain, code in sorted(domains.items()):
            if code in by_code:
                names = {value['code']: value['name'] for value in by_code[code].values()}
                lines.append(f'        {domain!r}: {dict(sorted(names.items()))!r},')
        lines.append('    },')
    return '\n'.join(lines + ['}', ''])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dt3', type=Path, default=Path('/Applications/DEVONthink 3.app'))
    parser.add_argument('--dt4', type=Path, default=Path('/Applications/DEVONthink.app'))
    parser.add_argument('--write', action='store_true', help='Regenerate bundled deltas and normalized evidence')
    args = parser.parse_args()
    dt3, dt4 = normalize_dt3(args.dt3), normalize_dt4(args.dt4)
    delta = differences(dt3, dt4)
    extensions = normalize_dt3_extensions(args.dt3)
    definitions = all_definitions(dt3, dt4, extensions, delta)
    targets = {ROOT / 'pydt4/_terminology_data.py': '# Generated by scripts/check_terminology.py --write; do not hand-edit.\nDEFINITIONS = '
               + pformat(definitions, sort_dicts=True) + '\n\n' + enum_names_source(dt3, dt4, extensions),
               ROOT / 'docs/compatibility/dictionaries.json': serialized({'dt3': dt3, 'dt4': dt4, 'dt3_extensions': extensions})}
    for path, text in targets.items():
        if args.write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        elif not path.exists() or path.read_text() != text:
            raise SystemExit(f'Stale normalization: {path.relative_to(ROOT)}; inspect dictionaries, then use --write')
    existing = {v['AppleEventClassCode'] + v['AppleEventCode'] for v in COMMANDS.values()}
    print(json.dumps({'dt3': dt3['version'], 'dt4': dt4['version'], 'shared_commands': len(existing & dt4['commands'].keys()), 'delta': delta}, indent=2))


if __name__ == '__main__':
    main()
