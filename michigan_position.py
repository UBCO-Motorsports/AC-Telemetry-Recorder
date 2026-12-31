import hashlib
import json
import math
import os
import re
import socket
import struct


RELAY_PORT = 19995
PROFILE_ACK = b'MI18_PROFILE:'
TRACK_ID = 'michigan18_complete'


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError('Duplicate course profile field: ' + key)
        fields[key] = value
    return fields


def file_hash(filename):
    check = hashlib.sha256()
    with open(filename, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            check.update(block)
    return check.hexdigest()


def asset_path(folder, relative):
    if not isinstance(relative, str) or any(
            not re.match(r'^[A-Za-z0-9_-][A-Za-z0-9_. -]*\Z', part)
            or part.endswith(('.', ' ')) for part in relative.split('/')):
        raise ValueError('Use a track-relative timing asset path with / separators')
    return os.path.join(folder, *relative.split('/'))


def load_installed_course(tracks, track_id, layout_id, legacy, allow_missing=False):
    """Resolve and validate a profile using AC IDs. This also runs in AC's Python 3.3."""
    def safe_id(value):
        return (value and not value.endswith(('.', ' ')) and
                not re.search(r'[\\/:*?"<>|\x00-\x1f]', value))

    if not safe_id(track_id) or (layout_id and not safe_id(layout_id)):
        raise ValueError('Invalid Assetto Corsa track or layout ID')
    folder = os.path.join(tracks, track_id)
    telemetry = os.path.join(folder, 'telemetry')
    if layout_id:
        candidates = [os.path.join(telemetry, layout_id, 'course_profile.json'),
                      os.path.join(folder, layout_id, 'telemetry', 'course_profile.json')]
    else:
        candidates = [os.path.join(telemetry, 'course_profile.json')]
    found = []
    for path in candidates:
        try:
            os.lstat(path)
        except FileNotFoundError:
            continue
        found.append(path)
    if len(found) > 1:
        raise ValueError('Multiple course profiles match this layout. Keep one course_profile.json.')
    if found:
        with open(found[0], encoding='utf-8-sig') as stream:
            profile = json.load(stream, object_pairs_hook=unique_fields)
    elif legacy is not None and (track_id, layout_id) == (TRACK_ID, ''):
        profile = dict(legacy, schema_version=1, track_id=TRACK_ID, layout_id='',
                       track_release_version='0.1', course_version='1',
                       ai_path='ai/fast_lane.ai',
                       timing_file_sha256={'ai/fast_lane.ai': legacy['ai_sha256'],
                                           TRACK_ID + '.kn5': legacy['model_sha256']})
    elif allow_missing:
        return None
    elif legacy is None and track_id == TRACK_ID:
        raise ValueError('Install the Michigan 18 course profile for the selected layout.')
    else:
        raise ValueError('No course profile for this track layout. Install its course_profile.json.')
    if (not isinstance(profile, dict) or type(profile.get('schema_version')) is not int
            or profile['schema_version'] != 1
            or (profile.get('track_id'), profile.get('layout_id')) != (track_id, layout_id)):
        raise ValueError('Expected a schema 1 course profile matching the active track and layout IDs')
    for field in ('course_version', 'distance_basis', 'gate_source'):
        if not isinstance(profile.get(field), str) or not profile[field].strip():
            raise ValueError('Provide ' + field + ' in course_profile.json')
    release = profile.get('track_release_version')
    if not isinstance(release, str) or not re.match(r'^[0-9]+\.[0-9]+(?:\.[0-9]+)?\Z', release):
        raise ValueError('Set track_release_version to a version such as 0.2')
    ai = profile.get('ai_path')
    ai_file = asset_path(folder, ai)
    hashes = profile.get('timing_file_sha256')
    if (not ai.endswith('/fast_lane.ai') or not isinstance(hashes, dict) or ai not in hashes
            or not any(path.lower().endswith('.kn5') for path in hashes)):
        raise ValueError('Pin the fast_lane.ai and timing model hashes in course_profile.json')
    seen = set()
    for relative, expected in hashes.items():
        path = asset_path(folder, relative)
        if relative.lower() in seen:
            raise ValueError('Duplicate timing asset path: ' + relative)
        seen.add(relative.lower())
        if not isinstance(expected, str) or not re.match(r'^[0-9a-f]{64}\Z', expected):
            raise ValueError('Invalid SHA-256 for ' + relative)
        if relative != ai and file_hash(path) != expected:
            raise ValueError('Timing file differs from course_profile.json. Restore ' + relative)
    return Course(ai_file, dict(profile, ai_sha256=hashes[ai]))


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


class Course:
    def __init__(self, filename, config):
        with open(filename, 'rb') as stream:
            raw = stream.read()
        if hashlib.sha256(raw).hexdigest() != config['ai_sha256']:
            raise ValueError('Timing file differs from the course profile. Restore fast_lane.ai.')
        if len(raw) < 16:
            raise ValueError('Incomplete fast_lane.ai header')
        version, count, lap_time, samples = struct.unpack_from('<4i', raw)
        if version != 7 or count < 2 or len(raw) < 16 + 20 * count:
            raise ValueError('Unsupported course AI reference')
        points = [struct.unpack_from('<3f', raw, 16 + i * 20) for i in range(count)]
        if not all(math.isfinite(v) for p in points for v in p):
            raise ValueError('Non-finite course reference')
        self.track_id = config['track_id']
        self.layout_id = config['layout_id']
        self.release = config['track_release_version']
        self.version = config['course_version']
        self.length = config['reported_length_m']
        if type(self.length) not in (int, float) or not math.isfinite(self.length) or self.length <= 0:
            raise ValueError('Invalid reported course length')
        token = json.dumps(config, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
        self.token = hashlib.sha256(token.encode('ascii')).hexdigest().encode('ascii')
        self.points = points
        self.segments = []
        self.raw_length = 0.0
        for a, b in zip(points, points[1:]):
            dx, dy, dz = (b[i] - a[i] for i in range(3))
            horizontal = dx * dx + dz * dz
            length = math.sqrt(horizontal + dy * dy)
            if horizontal <= 0 or length > 10:
                raise ValueError('Invalid course reference spacing')
            self.segments.append((a[0], a[2], dx, dz, horizontal, self.raw_length, length))
            self.raw_length += length
        self.start_gate = config['start_gate_xz']
        self.finish_gate = config['finish_gate_xz']
        self.start = self.gate_station(self.start_gate)
        self.finish = self.gate_station(self.finish_gate)
        if not 0 <= self.start < self.finish <= self.raw_length:
            raise ValueError('Invalid start/finish order')
        self.scored_geometry_length = self.finish - self.start
        self._clip_segments()

    def _clip_segments(self):
        # Clip even the two segments straddling the gates before choosing the nearest point.
        self.scored_segments = []
        for segment in self.segments:
            start, length = segment[-2:]
            lo = max(0.0, (self.start - start) / length)
            hi = min(1.0, (self.finish - start) / length)
            if lo < hi:
                self.scored_segments.append(segment + (lo, hi))

    def gate_station(self, gate):
        if (not isinstance(gate, list) or len(gate) != 2
                or any(not isinstance(point, list) or len(point) != 2
                       or any(type(v) not in (int, float) or not math.isfinite(v) for v in point)
                       for point in gate) or gate[0] == gate[1]):
            raise ValueError('Each course timing gate needs two distinct, finite X/Z endpoints')
        left, right = gate
        direction = (right[0] - left[0], right[1] - left[1])
        hits = []
        for ax, az, dx, dz, horizontal, station, length in self.segments:
            offset = (left[0] - ax, left[1] - az)
            denominator = cross((dx, dz), direction)
            if abs(denominator) < 1e-12:
                continue
            t = cross(offset, direction) / denominator
            u = cross(offset, (dx, dz)) / denominator
            if 0 <= t <= 1 and 0 <= u <= 1:
                value = station + t * length
                if not hits or abs(value - hits[-1]) > 1e-6:
                    hits.append(value)
        if len(hits) != 1:
            raise ValueError('Expected exactly one AI crossing of each timing gate')
        return hits[0]

    def normalized(self, x, y, z):
        if not all(math.isfinite(v) for v in (x, y, z)):
            raise ValueError('Non-finite world position')
        nearest = float('inf')
        station = 0.0
        for ax, az, dx, dz, horizontal, start, length, lo, hi in self.scored_segments:
            t = max(lo, min(hi, ((x - ax) * dx + (z - az) * dz) / horizontal))
            distance = (x - ax - t * dx) ** 2 + (z - az - t * dz) ** 2
            if distance < nearest:
                nearest = distance
                station = start + t * length
        return max(0.0, min(1.0, (station - self.start) / self.scored_geometry_length))


class Relay:
    def __init__(self, config, target, logger):
        self.config = config
        self.course = None
        self.target = target
        self.logger = logger
        self.enabled = False
        self.session = None
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.bind(('127.0.0.1', RELAY_PORT))
            self.socket.setblocking(False)
        except Exception:
            self.socket.close()
            raise

    def transform(self, packet, source):
        if len(packet) in (684, 685):
            offset = len(packet) - 684
            if offset and packet[0] not in (3, 7):
                return packet
            track = packet[offset + 134:offset + 200].decode('utf-16-le').split('\0')[0]
            layout = packet[offset + 524:offset + 590].decode('utf-16-le').split('\0')[0]
            session = (source, track, layout)
            if session != self.session:
                self.session = session
                self.course = None
                try:
                    self.course = load_installed_course(self.config['tracks'], track, layout,
                                                        self.config['legacy'])
                except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
                    self.logger('Michigan course profile rejected: ' + str(error))
            self.enabled = self.course is not None
            if not self.enabled:
                return None
            packet = bytearray(packet)
            struct.pack_into('<f', packet, offset + 520, self.course.length)
            packet = bytes(packet)
        elif len(packet) in (296, 297):
            offset = len(packet) - 296
            if offset and packet[0] not in (2, 6):
                return packet
            if not self.enabled or source != self.session[0]:
                return None
            xyz = struct.unpack_from('<3f', packet, offset + 252)
            if not all(math.isfinite(value) for value in xyz):
                return None
            packet = bytearray(packet)
            struct.pack_into('<f', packet, offset + 248, self.course.normalized(*xyz))
            packet = bytes(packet)
        return packet

    def update(self):
        for unused in range(128):
            try:
                packet, source = self.socket.recvfrom(65535)
            except BlockingIOError:
                break
            except ConnectionResetError:
                continue
            static = len(packet) == 684 or (len(packet) == 685 and packet[0] in (3, 7))
            packet = self.transform(packet, source)
            if packet is not None:
                try:
                    self.socket.sendto(packet, self.target)
                    if static:
                        self.socket.sendto(PROFILE_ACK + self.course.token, source)
                except ConnectionResetError:
                    continue

    def close(self):
        self.socket.close()


def load_config():
    with open(os.path.join(os.path.dirname(__file__), 'michigan_course.json')) as stream:
        config = json.load(stream)
    return config
