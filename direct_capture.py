"""State machine for completed AC Practice laps and profiled gate-to-gate runs."""
from bisect import bisect_left
from dataclasses import dataclass
from math import dist
import uuid

from ac_memory import Sample
from michigan_position import TRACK_ID, cross, load_installed_course

LIVE, PRACTICE = 2, 0
MAX_ROWS = 240_000
FINISH_WINDOW_NS = 1_000_000_000
FINISH_APPROACH_M = 5.0
REVERSE_LIMIT_M = 3.0


def jump_limit(previous, current):
    # One metre for asynchronous position/physics updates. Allow acceleration
    # and speed error, but cap even an implausible speed reading at 396 km/h.
    dt = (current.tick_ns - previous.tick_ns) / 1e9
    speed = max(previous.speed, current.speed) / 3.6
    return 1.0 + min(110.0, 1.25 * speed + 3.0) * dt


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
    def installed(cls, tracks, track, layout):
        # Only an absent, optional profile selects native timing. A bad file must fail visibly.
        michigan = track.lower() == TRACK_ID
        course = load_installed_course(str(tracks), track, layout, legacy=None, allow_missing=not michigan)
        if course is None:
            return None
        if michigan and not layout:
            expected = {'1': (1137.918, '0.1'), '2': (1124.772, '0.2')}.get(course.version)
            if expected and (abs(course.length - expected[0]) >= .001 or course.release != expected[1]):
                raise ValueError('Inconsistent Michigan release, version or distance scale.')
        return cls(course, Gate.from_profile(course, course.start_gate, course.start),
                   Gate.from_profile(course, course.finish_gate, course.finish))

    @property
    def label(self):
        course = self.course
        name = 'Michigan 18' if course.track_id == TRACK_ID else course.track_id
        layout = ' / ' + course.layout_id if course.layout_id else ''
        return name + layout + ' v' + course.release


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
    context: dict | None = None


class Capture:
    def __init__(self, tracks, *, on_incomplete=None, context=None):
        self.context = context
        self.tracks = tracks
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
        self.last_lap = self.best_lap = None
        self.best_trace = []
        self.health = None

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
        self.reverse_m = 0.0
        self.delta = None

    def connect(self, frame):
        self.route = Route.installed(self.tracks, frame.track, frame.layout)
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
            if gap:
                self.health = 'Dropped samples'
            prev = None
        if not prev:
            self.connect(frame)
            return None
        if frame.graphics_id == prev.graphics_id or frame.physics_id == prev.physics_id:
            return None
        if frame.tick_ns - prev.tick_ns > 100_000_000:
            self.health = 'Dropped samples'
        self.previous = frame
        if frame.in_pit:
            self.interrupt('Car returned to the pits.')
            self.status = 'Ready - cross start line'
            return None
        if (frame.laps < 0 or frame.tick_ns <= prev.tick_ns
                or dist((prev.x, prev.y, prev.z), (frame.x, frame.y, frame.z)) >
                jump_limit(prev, frame)):
            self.interrupt('Car position jumped.' if frame.laps >= 0 and frame.tick_ns > prev.tick_ns
                           else 'Lap timing became invalid.')
            self.status = 'Waiting for a clean start outside the pits'
            return None
        if len(self.rows) >= MAX_ROWS:
            self.reset('Attempt too long. Waiting for a new start.', 'Run reached the recording limit.')
            return None
        if self.route:
            return self.gated(prev, frame)
        return self.circuit(prev, frame)

    def advance(self, fraction, elapsed=0.0, previous=None):
        eighth = min(7, int(fraction * 8))
        length = self.route.course.scored_geometry_length if self.route else self.previous.spline_length
        if length:
            self.reverse_m = (self.progress - fraction) * length
        elif previous and fraction < self.progress:
            # A few native tracks omit spline length. Measure retreat in world metres.
            self.reverse_m += dist((previous.x, previous.z), (self.previous.x, self.previous.z))
        else:
            self.reverse_m = 0.0
        if eighth > self.next_eighth or self.reverse_m > REVERSE_LIMIT_M + 1e-6:
            self.interrupt('Part of the lap was skipped.' if eighth > self.next_eighth
                           else 'Car moved back along the track.')
            self.status = 'Waiting for a new start'
            return False
        if eighth == self.next_eighth:
            self.next_eighth += 1
        self.progress = max(fraction, self.progress)
        self.delta = None
        if self.best_trace:
            i = bisect_left(self.best_trace, (fraction,))
            if i < len(self.best_trace):
                x, t = self.best_trace[i]
                if x == fraction:
                    self.delta = elapsed - t
                elif i:
                    x0, t0 = self.best_trace[i-1]
                    self.delta = elapsed - (t0 + (fraction-x0) * (t-t0) / (x-x0))
        return True

    def complete(self, finish_ns):
        self.number += 1
        drive = Drive(self.session_id, self.number, self.rows, self.route, self.start_ns, finish_ns, self.context)
        self.last_lap = self.rows[-1].elapsed
        if self.best_lap is None or self.last_lap < self.best_lap:
            self.best_lap = self.last_lap
            self.best_trace = []
            for row in self.rows:
                x = row.distance / self.route.course.length if self.route else row.sample.spline
                if row is self.rows[-1]:
                    x = 1.0  # Native finish packet is already at the start of the next lap.
                if not self.best_trace or x > self.best_trace[-1][0]:
                    self.best_trace.append((x, row.elapsed))
        self._clear_attempt()
        self.status = 'Completed. Saving recording...'
        return drive

    def gated(self, prev, frame):
        route = self.route
        course = route.course
        fraction = course.normalized(frame.x, frame.y, frame.z)
        if not self.rows:
            self.status = 'Ready - cross start line'
            start = route.start.crossing(prev, frame)
            if start is not None and fraction < .05 and not prev.in_pit:
                self.start_ns = start
                self.rows.append(Row(frame, 0.0, 0.0))
                self.advance(0.0)
                self.status = 'Recording ' + route.label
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
        elapsed = (frame.tick_ns - self.start_ns) / 1e9
        if not self.advance(fraction, elapsed):
            return None
        self.status = 'Recording ' + route.label
        if self.finish_deadline is not None:
            self.status = 'Recording - waiting for finish gate'
        if finish is not None and self.next_eighth == 8 and fraction >= .95:
            self.rows.append(Row(frame, (finish - self.start_ns) / 1e9, course.length))
            return self.complete(finish)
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
            self.status = 'Ready - cross start line'
            if frame.current_ms > 1000 or frame.spline > .05:
                return completed
            self.start_ns = frame.tick_ns
            self.finish_seed = completed is not None
        if self.advance(frame.spline, frame.current_ms / 1000, prev):
            self.rows.append(Row(frame, frame.current_ms / 1000, None))
            self.status = 'Recording ' + frame.track + ' - native lap ' + str(frame.laps + 1)
        return completed
