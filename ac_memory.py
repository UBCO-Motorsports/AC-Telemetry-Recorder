"""Read-only AC 1.x page prefixes. See docs/direct.md for byte offsets and units."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
import struct
import time

MAP_NAMES = ('acpmf_static', 'acpmf_graphics', 'acpmf_physics')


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

    def sample(self):
        # Never hold a mapping across polls. A retained handle can outlive acs.exe.
        static = self.read(MAP_NAMES[0], 590)
        if not static:
            return None
        for _ in range(3):
            graphics = self.read(MAP_NAMES[1], 264)
            physics = self.read(MAP_NAMES[2], 364) or self.read(MAP_NAMES[2], 32)
            if not graphics or not physics:
                return None
            if (self.read(MAP_NAMES[2], 4) == physics[:4]
                    and self.read(MAP_NAMES[1], 4) == graphics[:4]):
                return decode(static, graphics, physics, time.time_ns(), time.monotonic_ns())
        raise UnstableFrame


class UnstableFrame(Exception):
    """The producer advanced while reading. Try the next poll."""


@dataclass(frozen=True, slots=True)
class Sample:
    ac_version: str
    shared_version: str
    car: str
    track: str
    layout: str
    graphics_id: int
    state: int
    session: int
    laps: int
    current_ms: int
    last_ms: int
    in_pit: int
    spline: float
    x: float
    y: float
    z: float
    physics_id: int
    gas: float
    brake: float
    speed: float
    utc_ns: int
    tick_ns: int
    tire_temp: float | None = None
    brake_temp: float | None = None
    suspension_load: float | None = None
    spline_length: float | None = None

    @property
    def identity(self):
        return self.track, self.layout, self.car, self.session, self.ac_version, self.shared_version


def decode(static, graphics, physics, utc_ns, tick_ns):
    def string(offset, size):
        return static[offset:offset + size].decode('utf-16-le').split('\0', 1)[0]

    def wheel_mean(offset):
        if len(physics) < offset + 16:
            return None
        values = struct.unpack_from('<4f', physics, offset)
        return round(sum(values) / 4, 3) if all(map(math.isfinite, values)) else None

    spline_length, = struct.unpack_from('<f', static, 520)
    graphics_id, state, session = struct.unpack_from('<iii', graphics)
    laps, current, last, pit = struct.unpack_from('<i4xii12xi', graphics, 132)
    spline, x, y, z = struct.unpack_from('<4f', graphics, 248)
    physics_id, gas, brake, speed = struct.unpack_from('<iff16xf', physics)
    car, track = string(68, 66), string(134, 66)
    if not car or not track or state == 0:
        return None
    if (not all(math.isfinite(v) for v in (spline, x, y, z, speed, gas, brake))
            or not (0 <= gas <= 1 and 0 <= brake <= 1 and 0 <= speed < 1500)):
        raise ValueError('Invalid AC telemetry. Check the game and shared memory versions.')
    return Sample(string(30, 30), string(0, 30), car, track, string(524, 66),
                  graphics_id, state, session, laps, current, last, pit, spline,
                  x, y, z, physics_id, gas, brake, speed, utc_ns, tick_ns,
                  wheel_mean(152), wheel_mean(348), wheel_mean(72),
                  spline_length if math.isfinite(spline_length) and spline_length > 0 else None)
