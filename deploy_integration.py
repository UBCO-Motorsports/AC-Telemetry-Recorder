"""Deploy and restore only the files/settings owned by Michigan telemetry."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from prepare_integration import (PLUGIN_SHA256, PATCHED_PLUGIN_SHA256, PROFILE_PLUGIN_SHA256,
                                 digest, validate_track)

OLD_HELPERS = {
    'b36d8f9f0c83a849f5cb228952383b4664a367ea66c071d219a584841561f9ff',
    '841e0b0b4f62243d4463198a4dcdda3f923e0bb08b0c15508e986a60b7a2d057',
    'fb03c0ecffebe3427eb215189fd63bafc9c45ad2631e07871a2d4e3a024a2477',
}
LEGACY_ROUTE = '08aa48b11c9d1281cb7a257a9f009a26d9d5d6b5007f4160a26f43fa1843f122'
PRIOR_COURSE_HELPER = '03a48899d83a295234b722a7f0fd0e7cc78c1d4cedaad0bcd01146caede41712'
TOOL_SETTINGS = {'in_port': '9995', 'in_protocol': 'UDP', 'shmem_wait_time': '0',
                 'ac_plugin_data_port': '10101', 'writeLapsToFile': 'true',
                 'save_partial_laps': 'false'}


def atomic_write(path, raw):
    descriptor, pending = tempfile.mkstemp(dir=path.parent, prefix='.michigan-')
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(raw)
        os.replace(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


def save_json(path, value):
    atomic_write(path, (json.dumps(value, indent=2) + '\n').encode('utf-8'))


def settings_values(raw, keys):
    values = {}
    for key in keys:
        tag = rb'<entry key="' + key.encode() + rb'">([^<]*)</entry>'
        matches = re.findall(tag, raw)
        if len(matches) != 1:
            raise ValueError('Telemetry Tool AC settings missing or ambiguous: ' + key +
                             '. Open the supported Tool in AC mode once and save its AC settings.')
        values[key] = matches[0].decode()
    return values


def update_settings(raw, values):
    for key, value in values.items():
        tag = rb'(<entry key="' + key.encode() + rb'">)([^<]*)(</entry>)'
        raw = re.sub(tag, lambda match: match[1] + value.encode() + match[3], raw)
    return raw


def classify(plugin):
    main = digest(plugin / 'Telemetry_Tool_plugin.py')
    helper = plugin / 'michigan_position.py'
    route = plugin / 'michigan_route.csv'
    course = plugin / 'michigan_course.json'
    if main == PLUGIN_SHA256 and not any(p.exists() for p in (helper, route, course)):
        return 'vendor'
    if main == PATCHED_PLUGIN_SHA256 and helper.is_file():
        if (digest(helper) in OLD_HELPERS and not course.exists()
                and route.is_file() and digest(route) == LEGACY_ROUTE):
            return 'legacy'
        if digest(helper) == PRIOR_COURSE_HELPER and course.is_file():
            return 'legacy'
    if (main == PROFILE_PLUGIN_SHA256 and helper.is_file() and course.is_file()
            and digest(helper) == digest(Path(__file__).with_name('michigan_position.py'))):
        return 'complete'
    raise ValueError('An unrecognized telemetry correction is installed. Restore it using its original '
                     'rollback or reinstall the supported vendor plugin after backing up your files.')


def journal(prepared):
    return prepared / 'deployment_backup' / 'deployment.json'


def deploy(prepared):
    paths = json.loads((prepared / 'integration_paths.json').read_text())
    plugin, track, data = (Path(paths[key]) for key in ('plugin', 'track', 'data'))
    validate_track(track, paths['definition'])
    state = classify(plugin)
    source = prepared / 'Telemetry_Tool_plugin'
    changes = []
    for name, key in [('Telemetry_Tool_plugin.py', 'patched_plugin_sha256'),
                      ('michigan_position.py', 'helper_sha256'),
                      ('michigan_course.json', 'course_sha256')]:
        src, dst = source / name, plugin / name
        if digest(src) != paths[key]:
            raise ValueError('Prepared file changed: ' + name)
        original = prepared / 'original_plugin' / name
        if original.exists() != dst.exists() or (dst.exists() and digest(original) != digest(dst)):
            raise ValueError('Installed file changed after preparation: ' + name)
        if name == 'michigan_course.json' and dst.exists() and state == 'complete':
            current = json.loads(dst.read_bytes())
            desired = json.loads(src.read_bytes())
            current.pop('tracks', None)
            desired.pop('tracks', None)
            if current != desired:
                raise ValueError('A different Michigan course configuration is installed. Roll it back first.')
        changes.append((dst, src.read_bytes()))

    settings = data / 'settings/ac/settings.xml'
    raw = settings.read_bytes()
    before = settings_values(raw, TOOL_SETTINGS)
    after = {key: value for key, value in TOOL_SETTINGS.items() if before[key] != value}
    if after:
        changes.append((settings, update_settings(raw, after)))

    log = journal(prepared)
    log.parent.mkdir()
    records = []
    for index, (target, payload) in enumerate(changes):
        entry = {'target': str(target), 'after': hashlib.sha256(payload).hexdigest()}
        if target.exists():
            backup = log.parent / f'{index}.original'
            original = target.read_bytes()
            atomic_write(backup, original)
            entry.update(backup=backup.name, before=hashlib.sha256(original).hexdigest())
        if target == settings:
            entry.update(before_values={key: before[key] for key in after}, after_values=after)
        records.append(entry)
    save_json(log, {'state': 'installing', 'files': records})
    for target, payload in changes:
        atomic_write(target, payload)
    for entry in records:
        if digest(Path(entry['target'])) != entry['after']:
            raise OSError('Deployed file could not be verified: ' + entry['target'])
    save_json(log, {'state': 'installed', 'files': records})


def rollback(prepared):
    log = journal(prepared)
    transaction = json.loads(log.read_bytes())
    if transaction['state'] == 'rolled_back':
        return
    restorations = []
    for entry in reversed(transaction['files']):
        target = Path(entry['target'])
        current = digest(target) if target.is_file() else None
        if current == entry.get('before'):
            continue
        if 'after_values' in entry:
            raw = target.read_bytes()
            values = settings_values(raw, entry['after_values'])
            if values == entry['before_values']:
                continue
            if values != entry['after_values']:
                raise ValueError('Telemetry Tool settings were edited. Restore the Michigan settings before undoing setup.')
            restorations.append((target, update_settings(raw, entry['before_values'])))
            continue
        if current != entry['after']:
            raise ValueError('A deployed file has changed. Restore the installed copy before undoing setup: ' + str(target))
        payload = None
        if 'backup' in entry:
            backup = log.parent / entry['backup']
            if digest(backup) != entry['before']:
                raise ValueError('The backup failed verification: ' + str(backup))
            payload = backup.read_bytes()
        restorations.append((target, payload))
    for target, payload in restorations:
        if payload is None:
            target.unlink()
        else:
            atomic_write(target, payload)
    save_json(log, {'state': 'rolled_back', 'files': transaction['files']})
