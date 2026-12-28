"""State machine for completed AC Practice laps and Michigan gate-to-gate runs."""
from dataclasses import dataclass
import json
from math import dist
import uuid

from ac_memory import Sample
from michigan_position import TRACK_ID, cross, load_installed_course, unique_fields

LIVE, PRACTICE = 2, 0
MAX_ROWS = 240_000
FINISH_WINDOW_NS = 1_000_000_000
FINISH_APPROACH_M = 5.0


@dataclass(frozen=True)
class Gate:
    left: tuple
    right: tuple
    sign: float

    @classmethod
    def from_profile(cls, course, points, station):
        left, right = points
        edge = right[0] - left[0], right[1] - left[1]
        for _, _, dx, dz, _, start, length in course.segments:
            if start <= station <= start + length:
                sign = cross((dx, dz), edge)
                if abs(sign) > 1e-9:
                    return cls(left, right, sign)
        raise ValueError('Timing gate does not cross the course.')

    def crossing(self, a, b):
        # Finite gate, forward travel only. Return fraction of the sample interval.
        motion = b.x - a.x, b.z - a.z
        edge = self.right[0] - self.left[0], self.right[1] - self.left[1]
        offset = self.left[0] - a.x, self.left[1] - a.z
        divisor = cross(motion, edge)
        if divisor * self.sign <= 0:
            return None
        t, u = cross(offset, edge) / divisor, cross(offset, motion) / divisor
        if 0 <= t <= 1 and 0 <= u <= 1:
            return a.tick_ns + round(t * (b.tick_ns - a.tick_ns))
        return None


@dataclass(frozen=True)
class Route:
    course: object
    start: Gate
    finish: Gate

    @classmethod
    def installed(cls, tracks, layout):
        # The pilot never silently substitutes the bundled legacy profile.
        if layout:
            raise ValueError('Select the default Michigan 18 layout or turn off correction.')
        path = tracks / TRACK_ID / 'telemetry' / 'course_profile.json'
        if not path.is_file():
            raise ValueError('Install the Michigan 18 course profile or turn off correction.')
        data = path.read_bytes()
        config = json.loads(data.decode('utf-8-sig'), object_pairs_hook=unique_fields)
        course = load_installed_course(str(tracks), TRACK_ID, layout, {})
        if data != path.read_bytes():
            raise ValueError('Course profile changed. Restart recording.')
        expected = {'1': (1137.918, '0.1'), '2': (1124.772, '0.2')}.get(course.version)
        if expected and (abs(course.length - expected[0]) >= .001 or course.release != expected[1]):
            raise ValueError('Inconsistent Michigan release, version or distance scale.')
        return cls(course, Gate.from_profile(course, config['start_gate_xz'], course.start),
                   Gate.from_profile(course, config['finish_gate_xz'], course.finish))


@dataclass(frozen=True, slots=True)
class Row:
    sample: Sample
    elapsed: float
    distance: float | None


@dataclass(frozen=True)
class Drive:
    session_id: str
    number: int
    rows: list[Row]
    route: Route | None
    start_ns: int
    finish_ns: int


class Capture:
    def __init__(self, tracks, correct=True, on_incomplete=None):
        self.tracks, self.correct = tracks, correct
        self.on_incomplete = on_incomplete
        self.rows = []
        self.reset('Waiting for Assetto Corsa Practice')

    def reset(self, status, reason=None):
        self.interrupt(reason or status)
        self.previous = None
        self.session_id = None
        self.status = status
        self.number = 0
        self.route = None

    def interrupt(self, reason):
        # Give the writer the old list. It must never see a list still being appended to.
        # A native finish also seeds the next lap. That one row is already saved.
        if self.rows and not (self.finish_seed and len(self.rows) == 1) and self.on_incomplete:
            self.on_incomplete(self.rows, reason)
        self._clear_attempt()

    def _clear_attempt(self):
        self.rows = []
        self.finish_seed = False
        self.finish_deadline = None
        self.start_ns = None
        self.progress = 0
        self.next_eighth = 0

    def connect(self, frame):
        if self.correct and frame.track == TRACK_ID:
            self.route = Route.installed(self.tracks, frame.layout)
        self.session_id = uuid.uuid4().hex
        self.previous = frame
        self.status = 'Waiting for advancing telemetry'

    def observe(self, frame):
        if not frame or frame.session != PRACTICE or frame.state != LIVE:
            reason = ('Lost connection to the game.' if not frame else
                      'Practice ended.' if frame.session != PRACTICE else
                      'Game paused.' if frame.state == 3 else 'Practice interrupted.')
            self.reset('Waiting for live Practice' if frame else 'Waiting for Assetto Corsa', reason)
            return None
        prev = self.previous
        if prev and (prev.identity != frame.identity or frame.laps < prev.laps
                     or frame.laps > prev.laps + 1 or frame.graphics_id < prev.graphics_id
                     or frame.physics_id < prev.physics_id or frame.tick_ns - prev.tick_ns > 750_000_000):
            gap = frame.tick_ns - prev.tick_ns > 750_000_000
            self.reset('Session changed', 'Telemetry stopped updating.' if gap else 'Session restarted or changed.')
            prev = None
        if not prev:
            self.connect(frame)
            return None
        if frame.graphics_id == prev.graphics_id or frame.physics_id == prev.physics_id:
            return None
        self.previous = frame
        if frame.in_pit:
            self.interrupt('Car returned to the pits.')
            self.status = 'Ready - leave the pits and cross the start line'
            return None
        if (frame.laps < 0 or frame.tick_ns <= prev.tick_ns
                or dist((prev.x, prev.y, prev.z), (frame.x, frame.y, frame.z)) >
                4 + 165 * (frame.tick_ns - prev.tick_ns) / 1e9):
            self.interrupt('Car position jumped.' if frame.laps >= 0 and frame.tick_ns > prev.tick_ns
                           else 'Lap timing became invalid.')
            self.status = 'Waiting for a clean start outside the pits'
            return None
        if len(self.rows) >= MAX_ROWS:
            self.reset('Attempt too long. Waiting for a new start.', 'Run reached the recording limit.')
            return None
        if self.route:
            return self.michigan(prev, frame)
        return self.circuit(prev, frame)

    def advance(self, fraction):
        eighth = min(7, int(fraction * 8))
        if eighth > self.next_eighth or fraction < self.progress - .05:
            self.interrupt('Part of the lap was skipped.' if eighth > self.next_eighth
                           else 'Car moved back along the track.')
            self.status = 'Waiting for a new start'
            return False
        if eighth == self.next_eighth:
            self.next_eighth += 1
        self.progress = max(fraction, self.progress)
        return True

    def complete(self, finish_ns):
        self.number += 1
        drive = Drive(self.session_id, self.number, self.rows, self.route, self.start_ns, finish_ns)
        self._clear_attempt()
        self.status = 'Completed. Saving recording...'
        return drive

    def michigan(self, prev, frame):
        route = self.route
        course = route.course
        fraction = course.normalized(frame.x, frame.y, frame.z)
        if not self.rows:
            self.status = 'Ready - Michigan 18 v' + course.release + ' - cross the start gate'
            start = route.start.crossing(prev, frame)
            if start is not None and fraction < .05 and not prev.in_pit:
                self.start_ns = start
                self.rows.append(Row(frame, 0.0, 0.0))
                self.advance(0.0)
                self.status = 'Recording Michigan 18 v' + course.release
            return None
        finish = route.finish.crossing(prev, frame)
        # AC can count the lap before the sampled car centre reaches the gate.
        # A counter change and a clock reset may arrive on different packets.
        reset = frame.laps != prev.laps or (
            frame.current_ms + 100 < prev.current_ms and self.progress > .01)
        if reset and finish is None and self.finish_deadline is None:
            remaining = (1 - fraction) * course.scored_geometry_length
            if self.next_eighth != 8 or remaining > FINISH_APPROACH_M:
                self.reset('Timing reset before finish. Waiting for start.', 'Timer reset before the finish.')
                return None
            self.finish_deadline = frame.tick_ns + FINISH_WINDOW_NS
        if self.finish_deadline is not None and (
                finish if finish is not None else frame.tick_ns) > self.finish_deadline:
            self.reset('Finish gate not crossed after timing reset. Waiting for start.', 'Finish gate missed.')
            return None
        if not self.advance(fraction):
            return None
        self.status = 'Recording Michigan 18 v' + course.release
        if self.finish_deadline is not None:
            self.status = 'Recording - waiting for Michigan finish gate'
        if finish is not None and self.next_eighth == 8 and fraction >= .95:
            self.rows.append(Row(frame, (finish - self.start_ns) / 1e9, course.length))
            return self.complete(finish)
        elapsed = (frame.tick_ns - self.start_ns) / 1e9
        self.rows.append(Row(frame, elapsed, round(fraction * course.length, 6)))
        return None

    def circuit(self, prev, frame):
        # A timer wrap alone is also seen on reset. Require an actual counted lap.
        completed = None
        if self.rows and frame.laps == prev.laps + 1:
            if (self.next_eighth == 8 and prev.spline >= .95 and 0 <= frame.spline <= .05
                    and 0 <= frame.current_ms <= 1000 and frame.last_ms > 0
                    and 0 <= frame.last_ms - prev.current_ms <= 750):
                self.rows.append(Row(frame, frame.last_ms / 1000, None))
                completed = self.complete(frame.tick_ns)
            else:
                self.interrupt('Lap finish could not be verified.')
        if frame.current_ms < prev.current_ms and frame.laps == prev.laps and self.rows:
            self.reset('Lap clock reset. Waiting for a new lap.', 'Lap timer reset.')
            return None
        if not 0 <= frame.spline <= 1 or frame.current_ms < 0:
            self.interrupt('Lap timing or position became invalid.')
            self.status = 'Waiting for valid native lap data'
            return completed
        if not self.rows:
            self.status = 'Ready - ' + frame.track + ' - waiting for native lap start'
            if frame.current_ms > 1000 or frame.spline > .05:
                return completed
            self.start_ns = frame.tick_ns
            self.finish_seed = completed is not None
        if self.advance(frame.spline):
            self.rows.append(Row(frame, frame.current_ms / 1000, None))
            self.status = 'Recording ' + frame.track + ' - native lap ' + str(frame.laps + 1)
        return completed
