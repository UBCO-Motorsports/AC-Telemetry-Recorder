"""Isolated Recorder regressions. No game, wheel or driver files required."""
import csv
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest.mock import patch

from ac_memory import decode
from direct_capture import Capture, MAX_ROWS, jump_limit
from direct_exports import Live, Outbox, Writer, encode
from direct_recorder import record
from make_examples import frames, replay
from michigan_position import Course
from test_ac_memory import pages


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.box = Outbox(self.root, self.root / "runs")
        self.drive, = replay(Capture(self.root), frames())

    def test_persistent_disk_errors_allow_wait_then_force_exit(self):
        for partial in (False, True):
            with self.subTest(partial=partial), patch('direct_exports.publish', side_effect=OSError('disk full')):
                events = []
                failed = threading.Event()

                def report(kind, text):
                    events.append((kind, text))
                    if kind == 'error':
                        failed.set()

                writer = Writer(self.box, report)
                if partial:
                    writer.recover(self.drive.rows, 'Disconnected')
                else:
                    writer.submit(self.drive)
                self.assertTrue(failed.wait(1))
                start = time.monotonic()
                self.assertFalse(writer.close(.05))
                self.assertIn('Interrupted' if partial else 'Completed #1', events[-1][1])
                self.assertTrue(writer.thread.is_alive())
                writer.force_exit()
                self.assertFalse(writer.thread.is_alive())
                self.assertLess(time.monotonic() - start, 1)
                self.assertFalse(list(self.root.rglob('*.csv')))

    def test_record_shutdown_reports_unsaved_before_parent_forces_exit(self):
        stop, force = threading.Event(), threading.Event()
        samples = iter(frames())
        events = []

        class Reader:
            def sample(self):
                frame = next(samples)
                if frame.laps:
                    stop.set()
                return frame

        def report(kind, text):
            if kind == 'unsaved':
                events.append(text)
                force.set()

        with patch.object(stop, 'wait', return_value=False), patch.object(
                Outbox, 'stage', side_effect=OSError('disk full')):
            started = time.monotonic()
            self.assertFalse(record(self.root, self.root, self.box.destination, stop, Reader(), report, force=force))
            self.assertLess(time.monotonic() - started, 4)
        self.assertIn('Completed #1', events[0])

    def test_retry_after_space_returns(self):
        with patch.object(self.box, 'stage', side_effect=OSError('disk full')):
            writer = Writer(self.box, lambda *_: None)
            writer.submit(self.drive)
            self.assertFalse(writer.close(.1))
        self.assertTrue(writer.close(3))
        self.assertEqual(len(list(self.root.rglob('*.csv'))), 1)

    def test_near_cap_staging_and_delivery_have_bounded_extra_memory(self):
        drive = replace(self.drive, rows=[self.drive.rows[3]] * (MAX_ROWS - 1))
        tracemalloc.start()
        try:
            path = self.box.stage(drive)
            self.assertGreater(path.stat().st_size, 20 * 1024**2)
            target, _ = self.box.deliver(path)
            self.assertLess(tracemalloc.get_traced_memory()[1], 4 * 1024**2)
        finally:
            tracemalloc.stop()
        meta = json.loads(target.with_suffix('.json').read_bytes())
        self.assertEqual(meta['sample_count'], MAX_ROWS - 1)
        with target.open('rb') as saved:
            self.assertEqual(hashlib.file_digest(saved, 'sha256').hexdigest(), meta['csv_sha256'])

    def test_dynamics_offsets_units_context_and_old_pages(self):
        static, graphics, physics = pages()
        struct.pack_into('<f', static, 520, 1200)
        for offset, value in ((72, 500), (152, 60), (348, 210)):
            struct.pack_into('<4f', physics, offset, *range(value, value + 4))
        sample = decode(static, graphics, physics, 1, 2)
        self.assertEqual((sample.tire_temp, sample.brake_temp, sample.suspension_load, sample.spline_length),
                         (61.5, 211.5, 501.5, 1200))
        self.assertIsNone(decode(static, graphics, physics[:32], 1, 2).tire_temp)
        ctx = dict(driver='Test', setup_id='S1', tires='Soft', pressures='12 psi', weather='Dry', note='Test, #1')
        drive, = replay(Capture(self.root, context=ctx),
                        (replace(f, tire_temp=61.5, brake_temp=211.5, suspension_load=501.5) for f in frames()))
        meta, raw = encode(drive, 'fixture', 0)
        self.assertEqual(meta['context'], ctx)
        self.assertEqual(meta['channel_units'], {'tire_temp': '°C', 'brake_temp': '°C', 'suspension_load': 'N'})
        row = next(csv.DictReader(io.StringIO(raw.decode())))
        self.assertEqual([row[k] for k in meta['channel_units']], ['61.5', '211.5', '501.5'])
        self.assertNotIn('context', encode(self.drive, 'fixture', 0)[0])

    def test_jump_and_reverse_boundaries(self):
        a, b = list(frames())[:2]
        a = replace(a, speed=36, x=0, y=0, z=0, spline_length=1000)
        b = replace(b, speed=36, y=0, z=0, tick_ns=a.tick_ns + 100_000_000, spline_length=1000)
        self.assertAlmostEqual(jump_limit(a, b), 2.55)
        self.assertAlmostEqual(jump_limit(a, replace(b, speed=1400)), 12)
        for x, allowed in [(2.55, True), (2.551, False)]:
            cap = Capture(self.root)
            cap.observe(a)
            cap.observe(replace(b, x=x))
            self.assertEqual(bool(cap.rows), allowed)
        cap = Capture(self.root)
        cap.observe(a)
        self.assertTrue(cap.advance(.1))
        self.assertTrue(cap.advance(.097))
        self.assertFalse(cap.advance(.096999))

    def test_real_michigan_return_loop_does_not_win_projection(self):
        # Michigan 18 v0.1 fast_lane.ai. CI can replay the decisive segments
        # without distributing the complete third-party track.
        sha = '1a23753c06ac8917caa12130e27ca14498258817093ba849199a25ff5ee863a9'
        if os.environ.get('MICHIGAN_AI'):
            course = Course(os.environ['MICHIGAN_AI'], dict(
                ai_sha256=sha, track_id='michigan18_complete', layout_id='', course_version='1',
                track_release_version='0.1', reported_length_m=1137.918,
                start_gate_xz=[[-86.645401, 160.414001], [-73.428482, 163.684341]],
                finish_gate_xz=[[-38.177414, 158.087570], [-46.957371, 155.576141]]))
        else:
            course = Course.__new__(Course)
            course.start, course.finish = 47.26029325, 1172.03214891
            course.scored_geometry_length = course.finish - course.start
            course.segments = [
                (-80.61486, 163.02101, .32917, -1.44641, 2.20046, 46.1779, 1.4834),
                (-80.28569, 161.5746, .32747, -1.44972, 2.20893, 47.6613, 1.48625),
                (-79.95822, 160.12488, .6603, -2.92819, 9.01031, 49.14754, 3.00172),
                (-79.29792, 157.19669, .31549, -1.47601, 2.27815, 52.14926, 1.50935),
                (-45.733, 155.41104, -3.48306, 3.60402, 25.12068, 1171.47071, 5.01206),
                (-53.49467, 163.07895, -4.89542, 4.34038, 42.80405, 1182.38375, 6.54248)]
            course._clip_segments()
        self.assertAlmostEqual(course.normalized(-68, 0, 161), .00325761, places=6)

    def test_lap_delta_is_elapsed_minus_session_best_at_equal_progress(self):
        cap = Capture(self.root)
        samples = list(frames())
        replay(cap, samples)
        self.assertEqual((cap.last_lap, cap.best_lap), (128, 128))
        self.assertEqual(cap.health, 'Dropped samples')
        last = samples[-1]
        cap.observe(replace(samples[2], current_ms=550, laps=1, graphics_id=last.graphics_id + 1,
                            physics_id=last.physics_id + 1, tick_ns=last.tick_ns + 550_000_000))
        self.assertAlmostEqual(cap.delta, .15)
        cap.observe(None)
        self.assertEqual((cap.delta, cap.best_lap, cap.last_lap, cap.health), (None, None, None, None))

    def test_invalid_gate_profile_publishes_health(self):
        stop = threading.Event()

        class Reader:
            def sample(self):
                stop.set()
                return next(frames(True))

        with patch('direct_recorder.Live') as live:
            record(self.root, self.root, self.root / 'runs', stop, Reader(), lambda *_: None)
            self.assertIn('gate profile', live.return_value.update.call_args.kwargs['health'])

    def test_idle_heartbeat_and_immediate_changes(self):
        with patch('direct_exports.Thread.start'), patch('direct_exports.time.monotonic') as clock:
            live = Live(self.root)
            for now, state, speed, expected in [(0, 'ready', 0, True), (.2, 'ready', 0, False),
                                                (1, 'ready', 0, True), (1.01, 'ready', 1, True),
                                                (1.02, 'recording', 1, True), (1.03, 'recording', 1, False),
                                                (1.04, 'disconnected', 0, True)]:
                clock.return_value = now
                live.update(state, sample=dict(gas=0, brake=0, speed=speed, utc_ns=now * 1e9))
                self.assertEqual(not live.queue.empty(), expected)
                if expected:
                    live.queue.get_nowait()
