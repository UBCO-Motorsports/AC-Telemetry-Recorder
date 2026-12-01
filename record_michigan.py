"""Start the supported recorder, observe AC readiness, and publish completed vendor CSVs."""
import csv
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import json
import math
import select
import socket
from pathlib import Path
import struct
import subprocess
import tempfile
import time

from deploy_integration import TOOL_SETTINGS, journal, atomic_write, settings_values
from install_telemetry import RELAY, SESSION_TOOL, need_closed, shared_root, tool_data
from michigan_position import PROFILE_ACK, RELAY_PORT, TRACK_ID, load_installed_course
from prepare_integration import digest

END_TOLERANCE_M = 20
EXPORT_POLL_INTERVAL_S = 0.25
EXPORT_FLUSH_INTERVALS = 12
MAP_NAMES = ('acpmf_static', 'acpmf_graphics', 'acpmf_physics')


def status(message):
    print(message, flush=True)


def report_saved_run(details, event='saved'):
    status('@recorder:' + event + ':' + json.dumps({
        key: details[key] for key in ('csv', 'saved_at_utc', 'lap_time_s')
    }))


def latest_saved_run(destination):
    latest = None
    for path in destination.glob('*.json'):
        try:
            details = json.loads(path.read_bytes())
            if (details['schema_version'] == 1
                    and details['csv'] == path.with_suffix('.csv').name
                    and path.with_suffix('.csv').is_file()
                    and math.isfinite(details['lap_time_s']) and details['lap_time_s'] > 0):
                stamp = datetime.fromisoformat(details['saved_at_utc'])
                if stamp.tzinfo and (latest is None or stamp > latest[0]):
                    latest = stamp, details
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return latest[1] if latest else None


def check_deployed(prepared):
    if json.loads(journal(prepared).read_bytes())['state'] != 'installed':
        raise ValueError('Run the AC Telemetry Recorder installer first.')
    paths = json.loads((prepared / 'integration_paths.json').read_bytes())
    if paths.get('profile_protocol') != 1:
        raise ValueError('Use Undo Setup, then Set Up again to enable installed course profiles.')
    tool, plugin, data = (Path(paths[key]) for key in ('tool', 'plugin', 'data'))
    for file, key in [(tool / 'Telemetry.jar', 'tool_sha256'), (tool / RELAY, 'relay_sha256'),
                      (plugin / 'Telemetry_Tool_plugin.py', 'patched_plugin_sha256'),
                      (plugin / 'michigan_position.py', 'helper_sha256'),
                      (plugin / 'michigan_course.json', 'course_sha256')]:
        if not file.is_file() or digest(file) != paths[key]:
            raise ValueError('File changed or missing. Check the installed version in setup: ' + file.name)
    if tool_data(tool) != data:
        raise ValueError('The Telemetry Tool data folder changed. Undo setup and set up again.')
    if settings_values((data / 'settings/ac/settings.xml').read_bytes(), TOOL_SETTINGS) != TOOL_SETTINGS:
        raise ValueError('Michigan recording settings changed. Restore them in Telemetry Tool or rerun setup after rollback.')
    return paths


def udp_owners():
    size = wintypes.ULONG(0)
    table = ctypes.WinDLL('iphlpapi').GetExtendedUdpTable
    table.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL,
                      wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
    if table(None, ctypes.byref(size), 0, 2, 1, 0) != 122:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if table(buffer, ctypes.byref(size), 0, 2, 1, 0) != 0:
        return None
    owners = {}
    count, = struct.unpack_from('<I', buffer)
    for index in range(count):
        address, port, pid = struct.unpack_from('<III', buffer, 4 + index * 12)
        port = int.from_bytes(port.to_bytes(4, 'little')[:2], 'big')
        owners.setdefault(port, set()).add(pid)
    return owners


def port_claimed(port, owners, expected_pids=None):
    if owners is not None:
        pids = owners.get(port, set())
        return bool(pids if expected_pids is None else pids & expected_pids)
    # Restricted Windows sessions can deny the UDP process table. A local exclusive
    # bind still detects a port claimed after our preflight and process checks.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(('127.0.0.1', port))
        except OSError as error:
            if error.winerror in (10013, 10048):
                return True
            raise
        return False


def tool_pids(tool):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                 wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    expected = [tool / SESSION_TOOL, (tool / SESSION_TOOL).with_name('java.exe')]
    pids = {pid for name, process_ids in process_snapshot().items()
            if name in ('java.exe', 'javaw.exe') for pid in process_ids}
    found = set()
    for pid in pids:
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buffer))
            if kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                if Path(buffer.value) in expected:
                    found.add(pid)
        finally:
            kernel.CloseHandle(handle)
    return found


def process_snapshot():
    from install_telemetry import active_processes
    return active_processes()


class SharedMemory:
    def __init__(self):
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel.OpenFileMappingW.restype = wintypes.HANDLE
        self.kernel.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                             wintypes.DWORD, ctypes.c_size_t]
        self.kernel.MapViewOfFile.restype = ctypes.c_void_p
        self.kernel.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    def read(self, name, size):
        # Open the mapping created by AC. Creating a missing mapping could mask a stale session.
        handle = self.kernel.OpenFileMappingW(4, False, 'Local\\' + name)
        if not handle:
            return None
        try:
            view = self.kernel.MapViewOfFile(handle, 4, 0, 0, size)
            if not view:
                return None
            try:
                return ctypes.string_at(view, size)
            finally:
                self.kernel.UnmapViewOfFile(view)
        finally:
            self.kernel.CloseHandle(handle)

    def frame(self):
        static = self.read(MAP_NAMES[0], 590)
        graphics = self.read(MAP_NAMES[1], 12)
        physics = self.read(MAP_NAMES[2], 4)
        if not all((static, graphics, physics)):
            return None
        track = static[134:200].decode('utf-16-le', errors='replace').split('\0', 1)[0]
        layout = static[524:590].decode('utf-16-le', errors='replace').split('\0', 1)[0]
        graphic_id, state, session = struct.unpack('<iii', graphics)
        physics_id, = struct.unpack('<i', physics)
        return track, layout, state, session, graphic_id, physics_id


class Session:
    def __init__(self):
        self.reset()

    def reset(self):
        self.identity = self.previous = None
        self.advances = 0

    def observe(self, frame, plugin_ready):
        if not frame or not frame[0]:
            self.reset()
            return False, 'Waiting for Assetto Corsa. Open Michigan 18 in Practice in Content Manager.'
        track, layout, state, session, graphic_id, physics_id = frame
        if (track, layout) != self.identity:
            self.reset()
            self.identity = track, layout
        if session != 0:
            self.reset()
            return False, 'Start a Practice session.'
        if state != 2:
            self.previous = None
            self.advances = 0
            return False, 'Waiting for live Practice. Resume driving if the session is paused.'
        sample = graphic_id, physics_id
        if self.previous is None or min(sample) <= 0:
            self.advances = 0
        elif all(now > previous for now, previous in zip(sample, self.previous)):
            self.advances += 1
        else:
            self.advances = 0
        self.previous = sample
        if not plugin_ready:
            return False, 'Waiting for the AC plugin. Check that Telemetry Tool Plugin is enabled in Content Manager.'
        return self.advances >= 2, 'Waiting for advancing Practice telemetry.'


def read_export(raw, course):
    """Verify genuine samples at each gate. The Tool can append a synthetic 100% distance row."""
    reader = csv.reader(raw.decode('utf-8-sig').splitlines())
    header = next(reader)
    metadata = dict(zip(next(reader), next(reader)))
    track = metadata.get('track', '').strip().lower()
    export_ids = {course.track_id + '_' + course.layout_id}
    if not course.layout_id:
        export_ids.add(course.track_id)
    if track not in export_ids or metadata.get('event', '').strip().lower() != 'practice':
        raise ValueError('different track or session')
    info = dict(zip(next(reader), next(reader)))
    lap_time = float(metadata['laptime [s]'])
    track_length = float(info['Tracklen [m]'])
    if not (abs(track_length - course.length) < 0.1 and math.isfinite(lap_time) and lap_time > 0):
        raise ValueError('incorrect track length or timing')
    next(reader)
    next(reader)
    columns = next(reader)
    indexes = [columns.index(key) for key in ('LapTime [s]', 'LapDistance [m]', 'X [m]', 'Y [m]', 'Z [m]')]
    start = finish = None
    checkpoints = [None] * 8
    for row in reader:
        if len(row) <= max(indexes):
            continue
        elapsed, distance, x, y, z = (float(row[index]) for index in indexes)
        if not all(map(math.isfinite, (elapsed, distance, x, y, z))):
            continue
        if 0 < elapsed <= lap_time and 0 <= distance < course.length:
            # Coverage guards against a restart or jump directly from start to finish.
            section = min(len(checkpoints) - 1, int(distance / course.length * len(checkpoints)))
            if checkpoints[section] is None or elapsed < checkpoints[section]:
                checkpoints[section] = elapsed
        if 0 < elapsed <= 2 and 0 <= distance <= END_TOLERANCE_M:
            if course.normalized(x, y, z) * course.length <= END_TOLERANCE_M:
                start = elapsed if start is None else min(start, elapsed)
        if abs(elapsed - lap_time) <= 2 and course.length - END_TOLERANCE_M <= distance <= course.length + 0.5:
            if course.normalized(x, y, z) * course.length >= course.length - END_TOLERANCE_M:
                finish = elapsed if finish is None else max(finish, elapsed)
    if start is None or finish is None or finish <= start:
        raise ValueError('the samples do not cover both gates')
    if None in checkpoints or any(a >= b for a, b in zip(checkpoints, checkpoints[1:])):
        raise ValueError('the samples do not cover the course in the expected order')
    return {'track_id': course.track_id, 'layout_id': course.layout_id,
            'track_release_version': course.release, 'course_version': course.version,
            'event': metadata['event'], 'recorded_at_vendor': metadata['date'],
            'car': metadata['car'], 'lap_time_s': lap_time, 'course_length_m': course.length,
            'vendor_run_id': header[-1]}


def files_in(folder, track_id):
    files = {}
    for path in folder.glob(track_id + '*.csv'):
        try:
            stamp = path.stat()
        except FileNotFoundError:
            continue
        if stamp.st_size:
            files[path] = stamp.st_mtime_ns, stamp.st_size
    return files


class Exports:
    def __init__(self, source, destination, course):
        self.source = source
        self.destination = destination
        self.track_id = course.track_id
        self.course = course
        self.baseline = files_in(source, self.track_id)
        self.observed = {}
        self.checked = {}

    def poll(self):
        current = files_in(self.source, self.track_id)
        for path, signature in current.items():
            if signature == self.baseline.get(path) or signature == self.checked.get(path):
                continue
            if self.observed.get(path) != signature:
                self.observed[path] = signature
                continue
            try:
                raw = path.read_bytes()
                stamp = path.stat()
            except (FileNotFoundError, PermissionError):
                continue
            if signature != (stamp.st_mtime_ns, stamp.st_size):
                continue
            try:
                details = read_export(raw, self.course)
            except (ValueError, KeyError, StopIteration, UnicodeError) as error:
                self.checked[path] = signature
                yield 'Telemetry Tool saved an interim file. Waiting for a complete run (' + str(error) + ').'
                continue
            digest_suffix = hashlib.sha256(raw).hexdigest()[:12]
            name = path.stem[:115] + '_' + digest_suffix
            destination = self.destination / (name + '.csv')
            if destination.is_file() and destination.with_suffix('.json').is_file():
                self.checked[path] = signature
                continue
            details.update(schema_version=1, csv=destination.name,
                           saved_at_utc=datetime.now(timezone.utc).isoformat())
            atomic_write(destination.with_suffix('.json'), (json.dumps(details, indent=2) + '\n').encode('utf-8'))
            atomic_write(destination, raw)
            self.checked[path] = signature
            report_saved_run(details)
            yield 'Saved a complete run: ' + destination.name


def stop_relay(relay):
    if relay and relay.poll() is None:
        relay.terminate()
        relay.wait(timeout=5)


def finish_session(relay, exports):
    relay.close()
    if not relay.confirmed:
        return
    # Keep the previous profile and file baseline while Telemetry Tool finishes writing.
    for _ in range(EXPORT_FLUSH_INTERVALS):
        for result in exports.poll():
            status(result)
        time.sleep(EXPORT_POLL_INTERVAL_S)
    for result in exports.poll():
        status(result)


def record(profile, seconds):
    destination = Path(profile['recordings_dir'])
    latest = latest_saved_run(destination)
    if latest:
        report_saved_run(latest, 'last')
    prepared = Path(profile['prepared'])
    paths = check_deployed(prepared)
    tool = Path(paths['tool'])
    need_closed(tool)
    owners = udp_owners()
    if any(port_claimed(port, owners) for port in (9995, 10101, 19995)):
        raise ValueError('Close other telemetry readers using UDP 9995, 10101, or 19995.')
    stop_file = shared_root() / 'stop-recording'
    pause_file = shared_root() / 'pause-recording'

    def interrupted():
        return stop_file.exists() or pause_file.exists()

    status('@recorder:status:Starting Telemetry Tool')
    status('Starting Telemetry Tool. Wait for the status below before opening Practice.')
    process = subprocess.Popen([str(tool / SESSION_TOOL), '-Djava.net.preferIPv4Stack=true', '-Dsun.jnu.encoding=UTF-8',
                                '-Dfile.encoding=UTF-8', '-cp', 'Telemetry.jar', 'apps.RunMe', '--game=AC'],
                               cwd=tool, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while not stop_file.exists():
        retry_message = capture(process, tool, prepared, paths, destination, seconds, interrupted)
        if stop_file.exists():
            return
        if retry_message:
            status(retry_message)
        pause_file.touch()
        status('Recording stopped. Click Start Recording before starting your next run.')
        status('@recorder:paused')
        while pause_file.exists() and not stop_file.exists():
            if process.poll() is not None:
                raise ValueError('Telemetry Tool was closed. Close Assetto Corsa before starting recording again.')
            time.sleep(0.25)
        if not stop_file.exists():
            status('Starting recording. Wait for the recorder to confirm Michigan Practice.')


class RelayFeed:
    """Forward the vendor relay's datagrams and watch for advancing graphics packets."""
    def __init__(self, tool, prepared, course):
        self.arrival = None
        self.previous = None
        self.expected = PROFILE_ACK + course.token
        self.confirmed = False
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.socket.bind(('127.0.0.1', 0))
            self.socket.setblocking(False)
            self.directory = tempfile.TemporaryDirectory(dir=prepared)
            try:
                settings = (prepared / 'relay' / 'relay_settings.ini').read_text()
                marker = '# port\n19995\n'
                if settings.count(marker) != 1:
                    raise ValueError('The relay port configuration has changed. Run setup again.')
                settings = settings.replace(marker, '# port\n{}\n'.format(self.socket.getsockname()[1]), 1)
                (Path(self.directory.name) / 'relay_settings.ini').write_text(settings)
                self.process = subprocess.Popen([str(tool / RELAY)], cwd=self.directory.name,
                                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            except Exception:
                self.directory.cleanup()
                raise
        except Exception:
            self.socket.close()
            raise

    def pump(self, duration):
        until = time.monotonic() + duration
        while time.monotonic() < until:
            if not select.select([self.socket], [], [], max(0, until - time.monotonic()))[0]:
                return
            try:
                packet, source = self.socket.recvfrom(65535)
                if source == ('127.0.0.1', RELAY_PORT):
                    if packet.startswith(PROFILE_ACK):
                        if packet != self.expected:
                            self.confirmed = False
                            raise ValueError('The plugin loaded a different course profile. Restart Practice.')
                        self.confirmed = True
                    continue
                self.socket.sendto(packet, ('127.0.0.1', RELAY_PORT))
            except (BlockingIOError, ConnectionResetError):
                continue
            if len(packet) == 296 or (len(packet) == 297 and packet[0] in (2, 6)):
                current, game_status, session = struct.unpack_from('<iii', packet, len(packet) - 296)
                if game_status == 2 and session == 0 and current > 0:
                    if self.previous is not None and current > self.previous:
                        self.arrival = time.monotonic()
                    self.previous = current
                else:
                    self.previous = self.arrival = None

    def live(self, now):
        return self.confirmed and self.arrival is not None and now - self.arrival < 2

    def close(self):
        try:
            stop_relay(self.process)
        finally:
            self.socket.close()
            self.directory.cleanup()


def capture(process, tool, prepared, paths, destination, seconds, interrupted):
    until = time.monotonic() + min(seconds, 60)
    while not port_claimed(9995, udp_owners(), {process.pid}):
        if interrupted():
            return None
        if process.poll() is not None:
            raise ValueError('Telemetry Tool closed during startup. Open it in AC mode once and finish its setup.')
        if time.monotonic() >= until:
            return 'Telemetry Tool did not open UDP 9995. Finish any startup prompts and check AC settings.'
        time.sleep(0.25)

    relay = None
    exports = None
    observer = Session()
    maps = SharedMemory()
    waiting_since = time.monotonic()
    last_scan = 0
    last_message = None
    last_status = None
    try:
        while not interrupted():
            if process.poll() is not None:
                raise ValueError('Telemetry Tool was closed. Close Assetto Corsa before starting recording again.')
            now = time.monotonic()
            frame = maps.frame()
            owners = udp_owners()
            ac_pids = process_snapshot().get('acs.exe', set()) if frame else set()
            previous = observer.previous
            ready, message = observer.observe(frame, bool(ac_pids) and port_claimed(RELAY_PORT, owners, ac_pids))
            if relay and (not frame or frame[:2] != (course.track_id, course.layout_id)
                          or frame[2] in (0, 1) or frame[3] != 0
                          or previous and frame[2] == 2 and any(
                              now_id < old_id for now_id, old_id in zip(frame[4:], previous))):
                previous_relay, relay = relay, None
                finish_session(previous_relay, exports)
                exports = None
                observer.reset()
                ready = False
                waiting_since = time.monotonic()
                last_scan = 0
                last_message = None
            if relay and relay.process.poll() is not None:
                return 'The telemetry relay stopped. Start Recording will try to reconnect.'
            if relay is None:
                if ready:
                    if RELAY.name.lower() in process_snapshot():
                        return 'A separate relay is already running. Close it before trying again.'
                    try:
                        course = load_installed_course(str(Path(paths['track']).parent),
                                                       frame[0], frame[1], paths['definition'])
                    except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
                        return 'Course profile rejected: ' + str(error)
                    exports = Exports(Path(paths['data']) / 'lapdata/ac', destination, course)
                    relay = RelayFeed(tool, prepared, course)
                    waiting_since = now
                elif now - waiting_since >= seconds:
                    return 'Timed out waiting for Practice. ' + message
            live = relay is not None and frame[2] == 2 and relay.live(now)
            if live:
                track_name = 'Michigan 18' if course.track_id == TRACK_ID else course.track_id
                label = f'Recording {track_name} v{course.release} (course {course.version})'
                message = f'{label}. Drive through the start and finish gates.'
            elif relay is not None or (frame and frame[0] and frame[3] == 0):
                label = 'Waiting for telemetry'
                if relay is not None and frame[2] == 2:
                    message = 'Waiting for the plugin to confirm the active course profile and send live data.'
            else:
                label = 'Waiting for Practice'
            if label != last_status:
                status('@recorder:status:' + label)
                last_status = label
            if message != last_message:
                status(message)
                last_message = message
            if relay is not None and (not relay.confirmed or relay.arrival is None) and now - waiting_since >= seconds:
                return 'The plugin did not confirm the active course. Check setup and restart Practice.'
            if live and now - last_scan >= 1:
                for result in exports.poll():
                    status(result)
                last_scan = now
            if relay:
                relay.pump(0.25)
            else:
                time.sleep(0.25)
    finally:
        if relay:
            finish_session(relay, exports)
