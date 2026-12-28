import csv
from dataclasses import replace
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from direct_capture import Capture, TRACK_ID
from direct_exports import Live, Outbox, Writer, encode
from direct_recorder import record
from make_examples import frames, install_fixture, replay


class PilotTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.tracks = self.home / 'content/tracks'
        self.output = self.home / 'recordings'

    def test_michigan_profile_gates_and_raw_fields(self):
        install_fixture(self.tracks)
        drive, = replay(Capture(self.tracks), frames(True))
        meta, raw = encode(drive, 'test', 0)
        self.assertEqual(meta['lap_time_s'], 64)
        self.assertEqual(meta['course_version'], '1')
        self.assertEqual(meta['track_release_version'], '0.1')
        rows = list(csv.DictReader(io.StringIO(raw.decode())))
        self.assertEqual(len(rows), meta['sample_count'])
        self.assertEqual(float(rows[0]['distance_m']), 0)
        self.assertEqual(float(rows[-1]['distance_m']), 1137.918)
        self.assertEqual(float(rows[-1]['x_m']), drive.rows[-1].sample.x)
        self.assertLess(drive.finish_ns, drive.rows[-1].sample.tick_ns)
        self.assertEqual(float(rows[0]['throttle_pct']), 100 * float(rows[0]['gas_raw']))

    def test_michigan_native_wrap_just_before_gate(self):
        install_fixture(self.tracks)
        samples = list(frames(True))
        for lap, clock in [(0, 0), (1, 63800), (1, 0)]:
            with self.subTest(lap=lap, clock=clock):
                near = replace(samples[-1], x=1137.318, current_ms=clock, laps=lap)
                finish = replace(near, graphics_id=200, physics_id=600,
                                 tick_ns=near.tick_ns + 50_000_000, x=1138.318,
                                 current_ms=50, laps=1)
                capture = Capture(self.tracks)
                self.assertFalse(replay(capture, samples[:-1] + [near]))
                self.assertIn('finish gate', capture.status)
                drive, = replay(capture, [finish, finish])
                self.assertAlmostEqual(drive.rows[-1].elapsed, 64.13)  # 64.1 s to near sample, then 60% of 50 ms.
                self.assertEqual(drive.rows[-1].distance, 1137.918)

    def test_michigan_wrap_cannot_replace_a_gate_or_extend_deadline(self):
        install_fixture(self.tracks)
        samples = list(frames(True))
        near = replace(samples[-1], x=1137.318, current_ms=0)
        def later(i, **changes):
            return replace(near, graphics_id=200+i, physics_id=600+i,
                           tick_ns=near.tick_ns + i*400_000_000, **changes)
        for ending in [
                [replace(near, x=1130), later(1, x=1139)],
                [near, later(1, in_pit=1), later(2, x=1139)],
                [near, later(1, x=5000), later(2, x=1139)],
                [near, later(1), later(2, laps=1), later(3, laps=1), later(4, x=1139, laps=1)]]:
            self.assertFalse(replay(Capture(self.tracks), samples[:-1] + ending))

    def test_every_partial_waits_for_review_outside_viewer(self):
        events = []
        writer = Writer(Outbox(self.home, self.output), lambda *e: events.append(e))
        drive, = replay(Capture(self.tracks), frames())
        try:
            for i in range(4):
                writer.recover(drive.rows[i:i+5], 'Lap timer reset.')
        finally:
            writer.close()
        paths = list(self.home.rglob('*.review'))
        self.assertEqual(len(paths), 4)
        self.assertEqual(set(events), {('review', path.stem) for path in paths})
        for path in paths:
            header, *data = path.read_bytes().splitlines()
            self.assertEqual(json.loads(header)['reason'], 'Lap timer reset.')
            self.assertEqual(Path(json.loads(header)['destination']), self.output.resolve())
            self.assertEqual(len(data), 6)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.home.rglob('*.pending')))

    def test_interrupted_attempts_have_one_reason_and_keep_their_samples(self):
        install_fixture(self.tracks)
        for corrected in (True, False):
            samples = list(frames(corrected))
            for fault, reason in [
                (None, 'Lost connection'), (dict(state=3), 'paused'), (dict(in_pit=1), 'pits'),
                (dict(session=1), 'Practice ended'), (dict(car='other'), 'Session restarted'),
                (dict(x=5000), 'position jumped'), (dict(current_ms=0), 'reset'),
                (dict(tick_ns=samples[89].tick_ns + 800_000_000), 'stopped updating')
            ]:
                with self.subTest(corrected=corrected, fault=fault):
                    queue = []
                    cap = Capture(self.tracks, on_incomplete=lambda rows, why: queue.append((rows, why)))
                    replay(cap, samples[:90])
                    rows_before = list(cap.rows)
                    cap.observe(replace(samples[90], **fault) if fault else None)
                    cap.observe(None)
                    cap.interrupt('Stopped')
                    (rows, why), = queue
                    self.assertIn(reason, why)
                    self.assertEqual(rows, rows_before)
                    self.assertGreater(len(rows), 1)

    def test_skipped_progress_invalid_finish_and_single_sample(self):
        samples = list(frames())
        for end, changes, expected in [
            (55, dict(spline=.9), 'skipped'), (55, dict(spline=.01), 'moved back'),
            (55, dict(spline=-1), 'invalid'), (len(samples)-1, dict(last_ms=0), 'verified'),
            (2, dict(in_pit=1), 'pits')
        ]:
            queue = []
            cap = Capture(self.tracks, on_incomplete=lambda rows, why: queue.append((rows, why)))
            replay(cap, samples[:end])
            self.assertFalse(cap.observe(replace(samples[end], **changes)))
            (rows, why), = queue
            self.assertEqual(len(rows), end-1)
            self.assertIn(expected, why)

    def test_clean_finish_does_not_prompt_for_duplicate_finish_frame(self):
        install_fixture(self.tracks)
        for michigan in (True, False):
            queue = []
            cap = Capture(self.tracks, on_incomplete=lambda *args: queue.append(args))
            self.assertEqual(len(replay(cap, frames(michigan))), 1)
            cap.interrupt('Stopped')
            self.assertFalse(queue)

    def test_missing_mismatched_or_damaged_profile(self):
        first = next(frames(True))
        with self.assertRaisesRegex(ValueError, 'Install'):
            Capture(self.tracks).observe(first)
        path = install_fixture(self.tracks)
        profile = json.loads(path.read_text())
        path.write_text(json.dumps(dict(profile, reported_length_m=1124.772)))
        with self.assertRaisesRegex(ValueError, 'Inconsistent'):
            Capture(self.tracks).observe(first)
        path.write_text(json.dumps(profile))
        (path.parent.parent / 'example.kn5').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'differs'):
            Capture(self.tracks).observe(first)

    def test_custom_profiles_apply_only_to_matching_track_and_layout(self):
        for layout in ('', 'sprint', 'east'):
            with self.subTest(layout=layout):
                track = 'club_autox_' + (layout or 'default')
                path = install_fixture(self.tracks)
                profile = json.loads(path.read_text())
                (self.tracks / TRACK_ID).rename(self.tracks / track)
                folder = self.tracks / track
                target = folder / 'telemetry' / layout / 'course_profile.json'
                if layout == 'east':
                    target = folder / layout / 'telemetry/course_profile.json'
                if layout:
                    (folder / 'telemetry/course_profile.json').unlink()
                target.parent.mkdir(parents=True, exist_ok=True)
                profile.update(track_id=track, layout_id=layout, reported_length_m=1150,
                               course_version='1', track_release_version='3.1')
                target.write_text(json.dumps(profile))
                samples = [replace(s, track=track, layout=layout) for s in frames(True)]
                capture = Capture(self.tracks)
                drive, = replay(capture, samples)
                meta, _ = encode(drive, 'custom', 0)
                self.assertEqual((meta['track_id'], meta['layout_id'], meta['course_length_m']),
                                 (track, layout, 1150))
                self.assertEqual(meta['lap_time_s'], 64)
                self.assertEqual(drive.rows[-1].distance, 1150)
                self.assertIn(track, drive.route.label)
                self.assertNotIn('Michigan', drive.route.label)
                # A session change must not leak the last route into the next layout.
                native, = replay(capture, [replace(s, track=track, layout='unprofiled') for s in frames()])
                self.assertIsNone(native.route)
                target.write_text('{"broken":')
                with self.assertRaises(ValueError):
                    Capture(self.tracks).observe(samples[0])

    def test_michigan_v02_and_unknown_layout(self):
        path = install_fixture(self.tracks)
        profile = json.loads(path.read_text())
        profile.update(reported_length_m=1124.772, track_release_version='0.2', course_version='2')
        path.write_text(json.dumps(profile))
        drive, = replay(Capture(self.tracks), frames(True))
        self.assertEqual(drive.rows[-1].distance, 1124.772)
        with self.assertRaisesRegex(ValueError, 'Install the Michigan'):
            Capture(self.tracks).observe(replace(next(frames(True)), layout='unknown'))

    def test_both_gates_required_and_forward_only(self):
        install_fixture(self.tracks)
        samples = list(frames(True))
        for attempt in [samples[3:], samples[:-1], [replace(s, z=6) for s in samples],
                        [replace(s, x=1137.918-s.x) for s in samples]]:
            self.assertFalse(replay(Capture(self.tracks), attempt))

    def test_native_lap_and_duplicate_packets_without_profile(self):
        for track in ('imola', 'Test Course (2026)'):
            capture = Capture(self.tracks)
            samples = [replace(s, track=track) for s in frames()]
            drive, = replay(capture, [s for s in samples for _ in range(2)])
            self.assertEqual(len(drive.rows), 321)
            meta, raw = encode(drive, 'test', 0)
            self.assertEqual((meta['lap_number'], meta['lap_time_s']), (1, 128))
            self.assertIsNone(meta['course_version'])
            self.assertIsNone(meta['course_length_m'])
            self.assertEqual(drive.rows[-1].sample.current_ms, 0)
            self.assertEqual(drive.rows[-1].elapsed, 128)
            self.assertIsNone(drive.rows[-1].distance)
            self.assertTrue(capture.rows)  # Next lap seeded from the crossing.

    def test_partial_reset_paused_teleport_and_wrong_session_never_complete(self):
        install_fixture(self.tracks)
        for corrected in (False, True):
            samples = list(frames(corrected))
            for fault in [None, dict(state=3), dict(in_pit=1), dict(session=1), dict(car='other'),
                          dict(x=5000), dict(current_ms=0), dict(graphics_id=1), dict(physics_id=1)]:
                with self.subTest(corrected=corrected, fault=fault):
                    broken = samples.copy()
                    broken[90] = replace(samples[90], **fault) if fault else None
                    self.assertFalse(replay(Capture(self.tracks), broken))
            self.assertFalse(replay(Capture(self.tracks), samples[:50] + samples[120:]))
        samples = list(frames())
        for change in [dict(laps=0), dict(last_ms=0), dict(last_ms=80000), dict(spline=.5)]:
            self.assertFalse(replay(Capture(self.tracks), samples[:-1] + [replace(samples[-1], **change)]))

    def test_pending_recovery_and_conflicts(self):
        drive, = replay(Capture(self.tracks), frames())
        box = Outbox(self.home, self.output)
        path = box.stage(drive)
        original = path.read_bytes()
        self.output.write_bytes(b'blocked')
        events = []
        writer = Writer(box, lambda *entry: events.append(entry))
        writer.close()
        self.assertTrue(path.is_file())
        self.assertEqual({e[0] for e in events}, {'error'})
        self.output.unlink()
        restored = Outbox(self.home, self.output)
        writer = Writer(restored, lambda *entry: events.append(entry))
        writer.close()
        self.assertEqual(events[-1][0], 'saved')
        self.assertFalse(path.exists())
        csv_path, = self.output.glob('*.csv')
        self.assertTrue(csv_path.with_suffix('.json').is_file())
        path.write_bytes(original)  # Process exited after both renames but before cleanup.
        restored.deliver(path)
        self.assertEqual(len(list(self.output.glob('*.csv'))), 1)
        path.write_bytes(original)
        csv_path.write_bytes(b'other run')
        with self.assertRaises(FileExistsError):
            restored.deliver(path)
        self.assertEqual(csv_path.read_bytes(), b'other run')
        path.write_bytes(original[:-8])
        with self.assertRaises(ValueError):
            restored.deliver(path)

    def test_stop_and_session_restart_while_client_locks_snapshot(self):
        stop = threading.Event()
        first = list(frames())
        samples = iter(first + [None] + first + [None] + first[:60])
        events = []

        class Reader:
            def sample(self):
                try:
                    return next(samples)
                except StopIteration:
                    stop.set()
                    return first[60]

        with patch.object(stop, 'wait', return_value=False), patch(
                'direct_exports.os.replace', side_effect=PermissionError('client lock')) as locked:
            record(self.home, self.home, self.output, stop, Reader(), lambda *e: events.append(e))
        self.assertTrue(locked.called)
        self.assertEqual(len([e for e in events if e[0] == 'saved']), 2)
        self.assertEqual(len([e for e in events if e[0] == 'review']), 1)
        path, = self.home.rglob('*.review')
        header = json.loads(path.read_bytes().splitlines()[0])
        self.assertEqual(header['reason'], 'Recording stopped before the finish.')
        metadata = [json.loads(path.read_text()) for path in self.output.glob('*.json')]
        self.assertEqual(len({m['session_id'] for m in metadata}), 2)
        self.assertEqual(len(list(self.output.glob('*.csv'))), 2)

    def test_live_client_reads_disconnects_and_reopens(self):
        live = Live(self.home)
        try:
            for state in ['ready', 'disconnected', 'recording']:
                live.update(state)
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if live.path.exists() and json.loads(live.path.read_bytes())['state'] == state:
                        break
                    time.sleep(.01)
                else:
                    self.fail('No snapshot for ' + state)
        finally:
            live.close()
        self.assertEqual(json.loads(live.path.read_bytes())['state'], 'stopped')
