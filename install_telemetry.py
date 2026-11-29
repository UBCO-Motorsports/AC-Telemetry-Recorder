"""Windows setup backend shared by the setup and recording windows."""
import argparse
import configparser
import ctypes
import json
import os
from pathlib import Path
import re
import sys
import uuid
import winreg
from xml.etree import ElementTree

from deploy_integration import (TOOL_SETTINGS, classify, deploy, journal, rollback,
                                save_json, settings_values)
from prepare_integration import (TRACK_ID, TOOL_SHA256, RELAY_SHA256, digest, prepare,
                                 validate_track)

ROOT = Path(__file__).resolve().parent
SESSION_TOOL = Path('bin/win/bin/javaw.exe')
RELAY = Path('bin/ac_relay/AC_SharedMemory_Relay_x64.exe')


def shared_root():
    return Path(os.environ['MICHIGAN_APP_DIR'])


def load_profile():
    return json.loads((shared_root() / 'settings.json').read_bytes())


def registry_value(key, name, hive=winreg.HKEY_CURRENT_USER):
    try:
        with winreg.OpenKey(hive, key) as registry:
            return os.path.expandvars(winreg.QueryValueEx(registry, name)[0])
    except OSError:
        return None


def documents():
    path = registry_value(r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders', 'Personal')
    return Path(path) if path else Path.home() / 'Documents'


def default_recordings():
    return str(documents() / 'Michigan Telemetry Recordings')


def discover():
    candidates = [Path('C:/Games/Assetto Corsa'), Path('C:/Assetto Corsa')]
    steam = registry_value(r'Software\Valve\Steam', 'SteamPath')
    if steam:
        steam = Path(steam)
        libraries = [steam]
        metadata = steam / 'steamapps/libraryfolders.vdf'
        if metadata.is_file():
            libraries += [Path(folder.replace('\\\\', '\\')) for folder in
                          re.findall(r'"path"\s+"([^"]+)"', metadata.read_text(encoding='utf-8-sig'))]
        candidates += [library / 'steamapps/common/assettocorsa' for library in libraries]
    game_paths = unique_folders(candidates, 'acs.exe')
    tool_candidates = [Path('C:/ACTools/Telemetry Tool'), Path('C:/AC-Tools/Telemetry Tool'),
                       Path('C:/Games/Telemetry Tool'), documents() / 'Telemetry Tool',
                       Path(os.environ['LOCALAPPDATA']) / 'Telemetry Tool',
                       Path.home() / 'Downloads/Telemetry Tool',
                       Path.home() / 'Dev/UBC/Clubs/UBCO Motorsports/AC-Tools/Telemetry Tool']
    # Installations extracted under Codex or another user folder can still be selected with Browse.
    tool_paths = unique_folders(tool_candidates, 'Telemetry.jar')
    return {'game': str(game_paths[0]) if len(game_paths) == 1 else '',
            'tool': str(tool_paths[0]) if len(tool_paths) == 1 else '',
            'recordings_dir': default_recordings()}


def unique_folders(paths, marker):
    return sorted({path.resolve() for path in paths if (path / marker).is_file()})


def tool_data(tool):
    user_base = Path(os.environ['APPDATA']) / 'TelemetryTool/baseSettings.xml'
    base = user_base if user_base.is_file() else tool / 'baseSettings.xml'
    if not base.is_file():
        raise ValueError('Start Telemetry Tool in AC mode once to finish its initial setup.')
    location = ElementTree.parse(base).findtext("./entry[@key='dataDir']")
    if location in ('jarDir', 'jarLocation', 'userDir'):
        return tool
    if location and location.startswith('path!'):
        data = Path(location[5:]).expanduser()
        if data.is_absolute():
            return data.resolve()
    raise ValueError('Telemetry Tool has an unsupported data folder setting. Set an explicit folder in Settings > Base Settings.')


def active_processes():
    """Read executable names from a Windows process snapshot."""
    class Entry(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint32), ('usage', ctypes.c_uint32),
                    ('pid', ctypes.c_uint32), ('heap', ctypes.c_size_t),
                    ('module', ctypes.c_uint32), ('threads', ctypes.c_uint32),
                    ('parent', ctypes.c_uint32), ('priority', ctypes.c_int32),
                    ('flags', ctypes.c_uint32), ('name', ctypes.c_wchar * 260)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        names = {}
        if kernel.Process32FirstW(handle, ctypes.byref(entry)):
            while True:
                names.setdefault(entry.name.lower(), set()).add(entry.pid)
                if not kernel.Process32NextW(handle, ctypes.byref(entry)):
                    break
        return names
    finally:
        kernel.CloseHandle(handle)


def need_closed(tool):
    names = active_processes()
    if names.keys() & {'acs.exe', 'acs_x86.exe', RELAY.name.lower()}:
        raise ValueError('Close Assetto Corsa and the existing relay, then try again.')
    if names.keys() & {'java.exe', 'javaw.exe'}:
        # Check Telemetry Tool's own Java binaries without blocking unrelated Java applications.
        from record_michigan import tool_pids
        if tool_pids(tool):
            raise ValueError('Close Telemetry Tool, then try again.')


def check_install(game, tool):
    if not (game / 'acs.exe').is_file():
        raise ValueError('Select the Assetto Corsa folder that contains acs.exe.')
    if not (tool / 'Telemetry.jar').is_file():
        raise ValueError('Select the Telemetry Tool folder that contains Telemetry.jar.')
    if digest(tool / 'Telemetry.jar') != TOOL_SHA256 or digest(tool / RELAY) != RELAY_SHA256:
        raise ValueError('Use Telemetry Tool 15.09 rev. 3474 with AC relay 1.07.')
    if not (tool / SESSION_TOOL).is_file():
        raise ValueError('Select the Windows Telemetry Tool package that includes Java.')
    track = game / 'content/tracks' / TRACK_ID
    if not track.is_dir():
        raise ValueError('Install Michigan 18 (Complete) in Content Manager, then return here.')
    validate_track(track, json.loads((ROOT / 'course_definition.json').read_bytes()))
    plugin = game / 'apps/python/Telemetry_Tool_plugin'
    if not (plugin / 'Telemetry_Tool_plugin.py').is_file():
        raise ValueError('Install the vendor AC plugin from the Telemetry Tool bin/ac_relay folder first.')
    state = classify(plugin)
    config = configparser.ConfigParser()
    config.read(plugin / 'config.ini')
    if (config.get('telemetry_tool_plugin', 'to_ip', fallback='127.0.0.1'),
        config.get('telemetry_tool_plugin', 'to_port', fallback='10101')) != ('127.0.0.1', '10101'):
        raise ValueError('Set the vendor AC plugin output to 127.0.0.1:10101.')
    python_config = configparser.ConfigParser()
    python_config.read(documents() / 'Assetto Corsa/cfg/python.ini', encoding='utf-8-sig')
    if python_config.get('TELEMETRY_TOOL_PLUGIN', 'ACTIVE', fallback='0') != '1':
        raise ValueError('In Content Manager > Settings > Assetto Corsa > Python Apps, enable Python apps and Telemetry Tool Plugin.')
    data = tool_data(tool)
    settings = data / 'settings/ac/settings.xml'
    if not settings.is_file():
        raise ValueError('Launch Telemetry Tool in AC mode once, save its AC settings, and close it.')
    settings_values(settings.read_bytes(), TOOL_SETTINGS)
    return state, plugin, track, data


def install(game, tool, recordings):
    need_closed(tool)
    state, plugin, track, data = check_install(game, tool)
    path = shared_root() / 'settings.json'
    profile = {'schema_version': 1, 'game': str(game), 'tool': str(tool), 'track_id': TRACK_ID,
               'recordings_dir': str(recordings)}
    source = data / 'lapdata' / 'ac'
    if recordings == source or recordings.is_relative_to(source):
        raise ValueError('Choose a separate recordings folder for verified Michigan runs.')
    recordings.mkdir(parents=True, exist_ok=True)
    if path.exists():
        previous = load_profile()
        prepared = Path(previous['prepared'])
        if prepared.is_dir() and journal(prepared).is_file():
            status = json.loads(journal(prepared).read_bytes())['state']
            if status == 'installed' and previous['game'] == str(game) and previous['tool'] == str(tool):
                from record_michigan import check_deployed
                check_deployed(prepared)
                save_json(path, dict(profile, prepared=str(prepared)))
                return
            if status != 'rolled_back':
                raise ValueError('Undo the current setup before changing the Assetto Corsa or Telemetry Tool folder.')
    prepared = shared_root() / 'backups' / uuid.uuid4().hex
    prepare(plugin, tool, prepared, track, data)
    save_json(path, dict(profile, prepared=str(prepared)))
    try:
        deploy(prepared)
    except Exception:
        if journal(prepared).exists():
            rollback(prepared)
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['discover', 'check', 'install', 'rollback', 'record'])
    parser.add_argument('--ac', type=Path)
    parser.add_argument('--tool', type=Path)
    parser.add_argument('--recordings', type=Path)
    parser.add_argument('--wait-seconds', type=int, default=480)
    opts = parser.parse_args()
    if opts.action == 'discover':
        paths = load_profile() if (shared_root() / 'settings.json').exists() else discover()
        paths['default_recordings_dir'] = default_recordings()
        print(json.dumps(paths))
    elif opts.action == 'check':
        game, tool = opts.ac.resolve(), opts.tool.resolve()
        need_closed(tool)
        print(check_install(game, tool)[0])
    elif opts.action == 'install':
        install(opts.ac.resolve(), opts.tool.resolve(), opts.recordings.resolve())
        print('Setup complete.')
    elif opts.action == 'rollback':
        profile = load_profile()
        need_closed(Path(profile['tool']))
        rollback(Path(profile['prepared']))
        print('Previous telemetry files and settings restored. Recordings were kept.')
    else:
        from record_michigan import record
        record(load_profile(), opts.wait_seconds)


if __name__ == '__main__':
    # Use UTF-8 over the WinForms process pipe even when Windows uses a different locale.
    sys.stdout.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    try:
        main()
    except (OSError, ValueError, KeyError, configparser.Error, ElementTree.ParseError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)

