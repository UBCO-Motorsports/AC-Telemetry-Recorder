"""Write completed drives independently of AC session changes and Viewer readers."""
from contextlib import contextmanager
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import tempfile
from threading import Event, Lock, Thread
import time
import uuid


def iso(ns):
    return datetime.fromtimestamp(ns / 1e9, timezone.utc).isoformat(timespec='microseconds')


def metadata_for(drive, stem, saved_ns, synthetic=False):
    first = drive.rows[0].sample
    last = drive.rows[-1]
    course = drive.route.course if drive.route else None
    metadata = {
        'format': 'ac-standalone', 'schema_version': 1, 'completed': True,
        'csv': stem + '.csv', 'saved_at_utc': iso(saved_ns), 'synthetic': synthetic,
        'ac_version': first.ac_version, 'shared_memory_version': first.shared_version,
        'track_id': first.track, 'layout_id': first.layout, 'car': first.car,
        'session_id': drive.session_id, 'session_type': 'Practice', 'run_number': drive.number,
        'lap_number': None if course else last.sample.laps,
        'lap_time_s': last.elapsed, 'lap_boundaries_s': [0, last.elapsed],
        'boundary_ticks_ns': [drive.start_ns, drive.finish_ns],
        'timing_basis': 'interpolated gates / monotonic clock' if course else 'AC iLastTime',
        'course_source': 'installed course_profile.json' if course else 'AC native',
        'track_release_version': course.release if course else None,
        'course_version': course.version if course else None,
        'profile_token': course.token.decode('ascii') if course else None,
        'course_length_m': course.length if course else None,
        'direction': 'forward' if course else None,
        'sample_count': len(drive.rows),
        'channel_units': {'tire_temp': '°C', 'brake_temp': '°C', 'suspension_load': 'N'},
        'channel_source': 'AC four-wheel means of tyreCoreTemperature, brakeTemp and wheelLoad'
    }
    if drive.context:
        metadata['context'] = drive.context
    return metadata


def encode(drive, stem, saved_ns, synthetic=False):
    # In-memory convenience for small example fixtures only.
    meta = metadata_for(drive, stem, saved_ns, synthetic)
    output = io.BytesIO()
    meta['csv_sha256'] = write_csv(output, drive.rows)
    return meta, output.getvalue()


def write_csv(output, rows):
    digest = hashlib.sha256()

    class Sink:
        def write(self, line):
            raw = line.encode('utf-8')
            digest.update(raw)
            output.write(raw)

    writer = csv.writer(Sink(), lineterminator='\n')
    writer.writerow(['elapsed_s', 'speed_kmh', 'throttle_pct', 'brake_pct', 'distance_m',
                     'x_m', 'y_m', 'z_m', 'utc_ns', 'tick_ns', 'graphics_id', 'physics_id',
                     'gas_raw', 'brake_raw', 'current_ms', 'last_ms', 'completed_laps',
                     'spline_raw', 'in_pit', 'status', 'session_type',
                     'tire_temp', 'brake_temp', 'suspension_load'])
    for row in rows:
        s = row.sample
        writer.writerow([row.elapsed, s.speed, round(s.gas * 100, 6), round(s.brake * 100, 6),
                         row.distance, s.x, s.y, s.z, s.utc_ns, s.tick_ns, s.graphics_id,
                         s.physics_id, s.gas, s.brake, s.current_ms, s.last_ms,
                         s.laps, s.spline, s.in_pit, s.state, s.session,
                         s.tire_temp, s.brake_temp, s.suspension_load])
    return digest.hexdigest()


@contextmanager
def publish(path):
    # No replacement of an unrelated recording. Keep staging and delivery bounded in memory.
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.recording-')
    try:
        with os.fdopen(fd, 'wb') as output:
            yield output
            output.flush()
            os.fsync(output.fileno())
        if path.exists():
            with open(temporary, 'rb') as src, path.open('rb') as dst:
                if hashlib.file_digest(src, 'sha256').digest() != hashlib.file_digest(dst, 'sha256').digest():
                    raise FileExistsError('Recording name already in use: ' + str(path))
        elif os.name == 'nt':
            os.rename(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def header_bytes(meta):
    return json.dumps(meta, allow_nan=False).encode() + b'\n'


class Outbox:
    """A pending file is one compact JSON line followed by the exact CSV bytes."""
    def __init__(self, home, destination):
        self.destination = Path(destination).resolve()
        key = hashlib.sha256(os.fsencode(os.path.normcase(self.destination))).hexdigest()[:24]
        self.folder = home / 'direct-pending' / key
        self.review = home / 'direct-review'
        self.folder.mkdir(parents=True, exist_ok=True)

    def stage(self, drive):
        stem = 'AC_' + drive.session_id + '_' + str(drive.number)
        path = self.folder / (stem + '.pending')
        if not path.exists():
            meta = metadata_for(drive, stem, time.time_ns())
            with publish(path) as output:
                # Reserve the exact length of the final header, then fill in the digest.
                meta['csv_sha256'] = '0' * 64
                output.write(header_bytes(meta))
                meta['csv_sha256'] = write_csv(output, drive.rows)
                output.seek(0)
                output.write(header_bytes(meta))
        return path

    def deliver(self, path):
        if not re.fullmatch(r'AC_[a-f0-9]{32}_[0-9]+\.pending', path.name):
            raise ValueError('Unknown pending recording name')
        with path.open('rb') as source:
            header = source.readline(262144)
            meta = json.loads(header)
            if (not isinstance(meta, dict) or meta['csv'] != path.stem + '.csv'
                    or not header.endswith(b'\n') or not source.peek(1) or meta['completed'] is not True
                    or meta['csv_sha256'] != hashlib.file_digest(source, 'sha256').hexdigest()
                    or not isinstance(meta.get('lap_time_s'), (float, int))):
                raise ValueError('Incomplete pending recording')
            self.destination.mkdir(parents=True, exist_ok=True)
            csv_path = self.destination / meta['csv']
            if csv_path.exists():
                with csv_path.open('rb') as existing:
                    if hashlib.file_digest(existing, 'sha256').hexdigest() != meta['csv_sha256']:
                        raise FileExistsError('Conflicting CSV in ' + str(self.destination))
            with publish(csv_path.with_suffix('.json')) as output:
                output.write(header)
            source.seek(len(header))
            with publish(csv_path) as output:
                shutil.copyfileobj(source, output, 256 * 1024)
        path.unlink()
        return csv_path, meta['lap_time_s']


@dataclass(frozen=True)
class Interrupted:
    rows: list
    reason: str


class Writer:
    def __init__(self, outbox, report):
        self.outbox, self.report = outbox, report
        self.queue = Queue()
        self.stop = Event()
        self.closing = False
        self.lock = Lock()
        self.unsaved = {}
        self.thread = Thread(target=self.work, name='completed exports', daemon=True)
        self.thread.start()

    def submit(self, item):
        name = 'Interrupted' if isinstance(item, Interrupted) else 'Completed #' + str(item.number)
        with self.lock:
            self.unsaved[id(item)] = f'{name} · {item.rows[0].sample.track} · {item.rows[-1].elapsed:.2f} s'
        self.queue.put(item)

    def close(self, timeout=2):
        if not self.closing:
            self.closing = True
            self.queue.put(None)
        self.thread.join(timeout)
        if not self.thread.is_alive():
            return True
        with self.lock:
            pending = list(self.unsaved.values())
        self.report('unsaved', '\n'.join(pending) or 'Finishing delivery of locally staged runs.')
        return False

    def force_exit(self):
        self.stop.set()
        self.thread.join(.25)

    def recover(self, rows, reason):
        if rows:
            self.submit(Interrupted(rows, reason))

    def save_partial(self, attempt):
        rows = attempt.rows
        first = rows[0].sample
        header = dict(reason=attempt.reason, destination=str(self.outbox.destination),
                      track=first.track, started=iso(first.utc_ns),
                      duration=f'{rows[-1].elapsed:.1f} s')
        path = self.outbox.review / (uuid.uuid4().hex + '.review')
        path.parent.mkdir(exist_ok=True)
        with publish(path) as output:
            output.write(header_bytes(header))
            write_csv(output, rows)
        self.report('review', path.stem)

    def work(self):
        self.retry()
        while not self.stop.is_set():
            try:
                drive = self.queue.get(timeout=2)
            except Empty:
                self.retry()
                continue
            if drive is None:
                self.retry()
                return
            while not self.stop.is_set():
                try:
                    if isinstance(drive, Interrupted):
                        self.save_partial(drive)
                    else:
                        self.outbox.stage(drive)
                    with self.lock:
                        self.unsaved.pop(id(drive), None)
                    break
                except OSError as error:
                    self.report('error', 'Cannot store run. Check local disk space and access. ' + str(error))
                    self.stop.wait(2)
            self.retry()

    def retry(self):
        for path in self.outbox.folder.glob('*.pending'):
            if self.stop.is_set():
                return
            try:
                csv_path, seconds = self.outbox.deliver(path)
            except (OSError, ValueError, KeyError) as error:
                self.report('error', 'Save pending. Retry with the same output folder: ' + str(error))
            else:
                self.report('saved', f'{seconds:.3f} s  |  {csv_path}')


class Live:
    """At most one unpublished snapshot. No client handshake or blocking client IO."""
    def __init__(self, home):
        self.path = home / 'direct-live.json'
        self.queue = Queue(maxsize=1)
        self.last_update = None
        self.published_at = 0
        self.thread = Thread(target=self.work, name='live snapshot', daemon=True)
        self.thread.start()

    def update(self, state, session_id=None, sample=None, **metrics):
        now = time.monotonic()
        # Ignore advancing wall clocks and packet counters while idle. Never
        # refresh the timestamp of a frozen physics sample to make it look live.
        key = (state, session_id, metrics.get('health'), metrics.get('last_lap_s'),
               state != 'recording' and sample and (sample['speed'], sample['gas'], sample['brake']))
        if key == self.last_update and now - self.published_at < (0.1 if state == 'recording' else 1):
            return
        self.last_update, self.published_at = key, now
        value = {'schema_version': 1, 'state': state, 'utc_ns': time.time_ns(),
                 'session_id': session_id, 'sample': sample, **metrics}
        try:
            self.queue.get_nowait()
        except Empty:
            pass
        self.queue.put_nowait(value)

    def work(self):
        while True:
            snapshot = self.queue.get()
            try:
                with tempfile.NamedTemporaryFile(dir=self.path.parent, delete_on_close=False) as tmp:
                    tmp.write(json.dumps(snapshot, allow_nan=False).encode())
                    tmp.close()
                    os.replace(tmp.name, self.path)
            except OSError:
                pass  # An exclusively locked snapshot can be skipped.
            if snapshot['state'] == 'stopped':
                return

    def close(self):
        self.update('stopped')
        self.thread.join(timeout=.5)
