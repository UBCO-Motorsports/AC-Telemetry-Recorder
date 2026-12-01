import argparse
import difflib
import hashlib
import json
from pathlib import Path
import shutil

from michigan_position import TRACK_ID, file_hash, load_installed_course


PLUGIN_SHA256 = '3f0facdadec1d8e60cd559a60c4ab24d2941f88e1bdb36de2b638f07f0b191ea'
PATCHED_PLUGIN_SHA256 = 'af277e829927fe846b3f0c7898b3ddd2fd1735cb5a9118929216a6cdb5667049'
PROFILE_PLUGIN_SHA256 = '8ede28193819ad4f0e44642f8d6292b42776180dfe2f394941fc33e1f28caffa'
TOOL_SHA256 = 'f99d04e75d0fed561f1fc336b236c60a17ada07c89f90deaa7f3e70d59e80324'
RELAY_SHA256 = '2d99596d228b7cd7cf4bff305a8c733fc89b33f42110ecfc0caaf4385848c2a5'


def patch_plugin(raw):
    fingerprint = hashlib.sha256(raw).hexdigest()
    if fingerprint == PROFILE_PLUGIN_SHA256:
        return raw
    if fingerprint not in (PLUGIN_SHA256, PATCHED_PLUGIN_SHA256):
        raise ValueError('Unsupported plugin: expected the inspected Telemetry Tool plugin 1.3')
    text = raw.decode('utf-8').replace('\r\n', '\n')
    if fingerprint == PATCHED_PLUGIN_SHA256:
        text = text.replace(
            '    michigan_course = michigan_position.load_course()\n'
            '    michigan_relay = michigan_position.Relay(michigan_course, (UDP_IP, 9995))\n'
            '    ac.log("Michigan route integration: relay 19995 -> 9995, open length " + str(michigan_course.length))\n',
            '    michigan_relay = michigan_position.Relay(michigan_position.load_config(), (UDP_IP, 9995), ac.log)\n',
            1).replace('michigan_course.normalized(', 'michigan_relay.course.normalized(', 1)
        return text.replace('\n', '\r\n').encode('utf-8')
    edits = [
        ('from third_party.ttp_info import *',
         'from third_party.ttp_info import *\nimport michigan_position\n\nmichigan_course = None\nmichigan_relay = None'),
        ('    # get the count of drivers\n',
         '    global michigan_course, michigan_relay\n'
         '    michigan_relay = michigan_position.Relay(michigan_position.load_config(), (UDP_IP, 9995), ac.log)\n\n'
         '    # get the count of drivers\n'),
        ('def acUpdate(deltaT):#-------------------------------- AC UPDATE',
         'def acUpdate(deltaT):#-------------------------------- AC UPDATE\n'
         '    if michigan_relay is not None:\n'
         '        michigan_relay.update()'),
        ('def acShutdown():\n',
         'def acShutdown():\n'
         '    if michigan_relay is not None:\n'
         '        michigan_relay.close()\n'),
        ('        self.spline_position = ac.getCarState(id, acsys.CS.NormalizedSplinePosition)',
         '        self.spline_position = ac.getCarState(id, acsys.CS.NormalizedSplinePosition)\n'
         '        if michigan_relay is not None and michigan_relay.enabled:\n'
         '            self.spline_position = michigan_relay.course.normalized(*ac.getCarState(id, acsys.CS.WorldPosition))'),
    ]
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError('Plugin anchor mismatch: ' + old)
        text = text.replace(old, new)
    return text.replace('\n', '\r\n').encode('utf-8')


def digest(path):
    return file_hash(path)


def validate_track(track, definition):
    if track.name != TRACK_ID:
        raise ValueError('Select the installed Michigan 18 track folder (michigan18_complete)')
    course = load_installed_course(str(track.parent), TRACK_ID, '', definition)
    if digest(track / 'cone_colliders_static.kn5') != '2824977b337de8f57914f6bda4d818813f4b22fad25917f5898f3e69c5d1257d':
        raise ValueError('Static-cone collider differs from the supported base')
    model_text = (track / 'models.ini').read_text(encoding='utf-8-sig')
    if 'FILE=' + TRACK_ID + '.kn5' not in model_text or 'FILE=cone_colliders_static.kn5' not in model_text:
        raise ValueError('Unsupported Michigan 18 models.ini')
    return course


def prepare(plugin, tool, output, track, data):
    root = Path(__file__).resolve().parent
    if output.exists():
        raise FileExistsError('Refusing to overwrite ' + str(output))
    definition = json.loads((root / 'course_definition.json').read_text())
    validate_track(track, definition)
    config = {'tracks': str(track.parent), 'legacy': definition}
    raw = (plugin / 'Telemetry_Tool_plugin.py').read_bytes()
    patched = patch_plugin(raw)
    if hashlib.sha256(patched).hexdigest() != PROFILE_PLUGIN_SHA256:
        raise ValueError('The prepared plugin does not match the supported profile patch.')
    required = ['Telemetry.jar', 'bin/ac_relay/AC_SharedMemory_Relay_x64.exe', 'bin/win/bin/javaw.exe']
    for name in required:
        if not (tool / name).is_file():
            raise FileNotFoundError(tool / name)
    if hashlib.sha256((tool / 'Telemetry.jar').read_bytes()).hexdigest() != TOOL_SHA256:
        raise ValueError('Unsupported Tool: expected inspected 15.09 rev. 3474')
    if digest(tool / 'bin/ac_relay/AC_SharedMemory_Relay_x64.exe') != RELAY_SHA256:
        raise ValueError('Unsupported AC relay: expected the inspected v1.07 binary')
    output.mkdir(parents=True)
    backup = output / 'original_plugin'
    shutil.copytree(plugin, backup)
    patched_dir = output / 'Telemetry_Tool_plugin'
    shutil.copytree(plugin, patched_dir)
    (patched_dir / 'Telemetry_Tool_plugin.py').write_bytes(patched)
    shutil.copy2(root / 'michigan_position.py', patched_dir)
    (patched_dir / 'michigan_course.json').write_text(json.dumps(config, indent=2))
    diff = ''.join(difflib.unified_diff(raw.decode().splitlines(True), patched.decode().splitlines(True),
                                      fromfile='original/Telemetry_Tool_plugin.py', tofile='modified/Telemetry_Tool_plugin.py'))
    (output / 'plugin_changes.diff').write_text(diff)
    (output / 'relay').mkdir()
    (output / 'relay/relay_settings.ini').write_text('# ip\n127.0.0.1\n# port\n19995\n# mode\n1\n# verbose\n0\n# sleep\n5\n')
    (output / 'integration_paths.json').write_text(json.dumps({
        'tool': str(tool), 'plugin': str(plugin), 'data': str(data),
        'tool_sha256': TOOL_SHA256,
        'relay_sha256': hashlib.sha256((tool / 'bin/ac_relay/AC_SharedMemory_Relay_x64.exe').read_bytes()).hexdigest(),
        'patched_plugin_sha256': hashlib.sha256(patched).hexdigest(),
        'helper_sha256': hashlib.sha256((root / 'michigan_position.py').read_bytes()).hexdigest(),
        'course_sha256': digest(patched_dir / 'michigan_course.json'),
        'track': str(track), 'profile_protocol': 1, 'definition': definition}, indent=2))
    print('Prepared isolated integration at ' + str(output))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Prepare a reversible Michigan plugin mod; originals are only read.')
    parser.add_argument('--plugin', type=Path, required=True)
    parser.add_argument('--tool', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--track', type=Path, required=True)
    args = parser.parse_args()
    prepare(args.plugin.resolve(), args.tool.resolve(), args.output.resolve(), args.track.resolve(), args.tool.resolve())
