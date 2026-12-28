"""Write completed drives independently of AC session changes and Viewer readers."""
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
import tempfile
from threading import Thread
import time
import uuid


def iso(ns):
    return datetime.fromtimestamp(ns / 1e9, timezone.utc).isoformat(timespec='microseconds')


def encode(drive, stem, saved_ns, synthetic=False):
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
        'sample_count': len(drive.rows)
    }
    raw = csv_bytes(drive.rows)
    metadata['csv_sha256'] = hashlib.sha256(raw).hexdigest()
    return metadata, raw


def csv_bytes(rows):
    data = io.StringIO(newline='')
    writer = csv.writer(data, lineterminator='\n')
    writer.writerow(['elapsed_s', 'speed_kmh', 'throttle_pct', 'brake_pct', 'distance_m',
                     'x_m', 'y_m', 'z_m', 'utc_ns', 'tick_ns', 'graphics_id', 'physics_id',
                     'gas_raw', 'brake_raw', 'current_ms', 'last_ms', 'completed_laps',
                     'spline_raw', 'in_pit', 'status', 'session_type'])
    for row in rows:
        s = row.sample
        writer.writerow([row.elapsed, s.speed, round(s.gas * 100, 6), round(s.brake * 100, 6),
                         row.distance, s.x, s.y, s.z, s.utc_ns, s.tick_ns, s.graphics_id,
                         s.physics_id, s.gas, s.brake, s.current_ms, s.last_ms,
                         s.laps, s.spline, s.in_pit, s.state, s.session])
    return data.getvalue().encode('utf-8')


def publish(path, data):
    """Publish a complete file without replacing an unrelated existing recording."""
    if path.exists():
        if path.read_bytes() != data:
            raise FileExistsError('Recording name already in use: ' + str(path))
        return
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.recording-')
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        if os.name == 'nt':
            os.rename(temporary, path)  # On Windows this fails if the destination exists.
        else:
            os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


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
            meta, csv_data = encode(drive, stem, time.time_ns())
            publish(path, json.dumps(meta, allow_nan=False).encode() + b'\n' + csv_data)
        return path

    def deliver(self, path):
        if not re.fullmatch(r'AC_[a-f0-9]{32}_[0-9]+\.pending', path.name):
            raise ValueError('Unknown pending recording name')
        header, data = path.read_bytes().split(b'\n', 1)
        meta = json.loads(header)
        if (not isinstance(meta, dict) or meta['csv'] != path.stem + '.csv'
                or not data or meta['completed'] is not True
                or meta['csv_sha256'] != hashlib.sha256(data).hexdigest()
                or not isinstance(meta.get('lap_time_s'), (float, int))):
            raise ValueError('Incomplete pending recording')
        self.destination.mkdir(parents=True, exist_ok=True)
        csv_path = self.destination / meta['csv']
        if csv_path.exists() and csv_path.read_bytes() != data:
            raise FileExistsError('Conflicting CSV in ' + str(self.destination))
        # Viewer enumerates CSV files. Install metadata first, then make the CSV visible.
        publish(csv_path.with_suffix('.json'), header + b'\n')
        publish(csv_path, data)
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
        self.thread = Thread(target=self.work, name='completed exports')
        self.thread.start()

    def close(self):
        self.queue.put(None)
        self.thread.join()

    def recover(self, rows, reason):
        if rows:
            self.queue.put(Interrupted(rows, reason))

    def save_partial(self, attempt):
        # One atomic, durable decision per attempt. The window may already be closing.
        rows = attempt.rows
        first = rows[0].sample
        header = dict(reason=attempt.reason, destination=str(self.outbox.destination),
                      track=first.track, started=iso(first.utc_ns),
                      duration=f'{rows[-1].elapsed:.1f} s')
        path = self.outbox.review / (uuid.uuid4().hex + '.review')
        data = json.dumps(header).encode() + b'\n' + csv_bytes(rows)
        while True:
            try:
                path.parent.mkdir(exist_ok=True)
                publish(path, data)
                break
            except OSError as error:
                self.report('error', 'Cannot store unfinished run. Free local space to finish: ' + str(error))
                time.sleep(2)
        self.report('review', path.stem)

    def work(self):
        self.retry()
        while True:
            try:
                drive = self.queue.get(timeout=2)
            except Empty:
                self.retry()
                continue
            if drive is None:
                self.retry()
                return
            if isinstance(drive, Interrupted):
                self.save_partial(drive)
                continue
            # Do not release the only copy if even the local staging disk is full.
            while True:
                try:
                    self.outbox.stage(drive)
                    break
                except OSError as error:
                    self.report('error', 'Cannot stage save. Free local space to finish: ' + str(error))
                    time.sleep(2)
            self.retry()

    def retry(self):
        for path in self.outbox.folder.glob('*.pending'):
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
        self.thread = Thread(target=self.work, name='live snapshot', daemon=True)
        self.thread.start()

    def update(self, state, session_id=None, sample=None):
        value = {'schema_version': 1, 'state': state, 'utc_ns': time.time_ns(),
                 'session_id': session_id, 'sample': sample}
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
