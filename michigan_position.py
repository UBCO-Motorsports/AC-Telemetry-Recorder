import hashlib
import json
import math
import os
import socket
import struct


AI_SHA256 = '1a23753c06ac8917caa12130e27ca14498258817093ba849199a25ff5ee863a9'
RELAY_PORT = 19995


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


class Course:
    def __init__(self, filename, config):
        with open(filename, 'rb') as stream:
            raw = stream.read()
        if hashlib.sha256(raw).hexdigest() != AI_SHA256:
            raise ValueError('Restore ai/fast_lane.ai from a supported Michigan 18 track ZIP before using this patch')
        version, count, lap_time, samples = struct.unpack_from('<4i', raw)
        if version != 7 or count != 765:
            raise ValueError('Unsupported Michigan AI reference')
        points = [struct.unpack_from('<3f', raw, 16 + i * 20) for i in range(count)]
        if not all(math.isfinite(v) for p in points for v in p):
            raise ValueError('Non-finite Michigan reference')
        self.track_id = config['track_id']
        self.length = float(config['reported_length_m'])
        if not math.isfinite(self.length) or self.length <= 0:
            raise ValueError('Invalid reported course length')
        self.points = points
        self.segments = []
        self.raw_length = 0.0
        for a, b in zip(points, points[1:]):
            dx, dy, dz = (b[i] - a[i] for i in range(3))
            horizontal = dx * dx + dz * dz
            length = math.sqrt(horizontal + dy * dy)
            if horizontal <= 0 or length > 10:
                raise ValueError('Invalid Michigan reference spacing')
            self.segments.append((a[0], a[2], dx, dz, horizontal, self.raw_length, length))
            self.raw_length += length
        self.start = self.gate_station(config['start_gate_xz'])
        self.finish = self.gate_station(config['finish_gate_xz'])
        if not 0 <= self.start < self.finish <= self.raw_length:
            raise ValueError('Invalid start/finish order')
        self.scored_geometry_length = self.finish - self.start

    def gate_station(self, gate):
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
        for ax, az, dx, dz, horizontal, start, length in self.segments:
            t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / horizontal))
            distance = (x - ax - t * dx) ** 2 + (z - az - t * dz) ** 2
            if distance < nearest:
                nearest = distance
                station = start + t * length
        return max(0.0, min(1.0, (station - self.start) / self.scored_geometry_length))


class Relay:
    def __init__(self, course, target):
        self.course = course
        self.target = target
        self.enabled = False
        self.static_seen = False
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.bind(('127.0.0.1', RELAY_PORT))
            self.socket.setblocking(False)
        except Exception:
            self.socket.close()
            raise

    def transform(self, packet):
        if len(packet) in (684, 685):
            offset = len(packet) - 684
            if offset and packet[0] not in (3, 7):
                return packet
            track = packet[offset + 134:offset + 200].decode('utf-16-le').split('\0')[0]
            layout = packet[offset + 524:offset + 590].decode('utf-16-le').split('\0')[0]
            self.enabled = track == self.course.track_id and not layout
            self.static_seen = True
            if self.enabled:
                packet = bytearray(packet)
                struct.pack_into('<f', packet, offset + 520, self.course.length)
                packet = bytes(packet)
        elif len(packet) in (296, 297):
            offset = len(packet) - 296
            if offset and packet[0] not in (2, 6):
                return packet
            if not self.static_seen:
                return None
            if self.enabled:
                xyz = struct.unpack_from('<3f', packet, offset + 252)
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
            packet = self.transform(packet)
            if packet is not None:
                try:
                    self.socket.sendto(packet, self.target)
                except ConnectionResetError:
                    continue

    def close(self):
        self.socket.close()


def load_course():
    with open(os.path.join(os.path.dirname(__file__), 'michigan_course.json')) as stream:
        config = json.load(stream)
    return Course(config['ai_file'], config)
