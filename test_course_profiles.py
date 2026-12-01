import csv
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from michigan_position import PROFILE_ACK, Relay, TRACK_ID, load_installed_course
from record_michigan import Exports, RelayFeed, Session, read_export


class CourseProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tracks = Path(directory.name)
        self.track = self.tracks / TRACK_ID
        self.ai = self.track / 'ai/fast_lane.ai'
        self.ai.parent.mkdir(parents=True)
        self.model = self.track / (TRACK_ID + '.kn5')
        self.model.write_bytes(b'timing model')
        self.path = self.track / 'telemetry/course_profile.json'
        self.path.parent.mkdir()
        self.profile = {
            'schema_version': 1, 'track_id': TRACK_ID, 'layout_id': '',
            'track_release_version': '0.2', 'course_version': '2',
            'start_gate_xz': [[1, -1], [1, 1]],
            'finish_gate_xz': [[33, -1], [33, 1]],
            'gate_source': 'test model', 'reported_length_m': 1124.772,
            'distance_basis': 'test profile', 'ai_path': 'ai/fast_lane.ai',
        }
        self.write_spline(5)
        self.legacy = dict(self.profile, reported_length_m=1137.918, release='historical',
                           ai_sha256=self.profile['timing_file_sha256']['ai/fast_lane.ai'],
                           model_sha256=self.profile['timing_file_sha256'][self.model.name])

    def write_spline(self, count):
        self.ai.write_bytes(struct.pack('<4i', 7, count, 0, 0) + b''.join(
            struct.pack('<5f', 40 * index / (count - 1), 0, 0, 0, 0)
            for index in range(count)))
        self.profile['timing_file_sha256'] = {
            path.relative_to(self.track).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (self.ai, self.model)
        }

    def load(self, layout=''):
        return load_installed_course(str(self.tracks), TRACK_ID, layout, self.legacy)

    def write_profile(self, path=None):
        (path or self.path).write_text(json.dumps(self.profile), encoding='utf-8')

    def test_both_course_versions_and_different_point_counts(self):
        legacy = self.load()
        self.assertEqual((legacy.version, legacy.length), ('1', 1137.918))
        for count in (5, 9):
            with self.subTest(count=count):
                self.write_spline(count)
                self.write_profile()
                current = self.load()
                self.assertEqual((current.release, current.version, current.length), ('0.2', '2', 1124.772))
                self.assertEqual(len(current.points), count)
                self.assertAlmostEqual(current.normalized(17, 0, 0), 0.5)

    def test_layout_selection_and_ambiguity(self):
        with self.assertRaisesRegex(ValueError, 'No course profile'):
            self.load('test')
        self.profile['layout_id'] = 'test'
        first = self.path.parent / 'test/course_profile.json'
        second = self.track / 'test/telemetry/course_profile.json'
        for path in (first, second):
            path.parent.mkdir(parents=True)
            self.write_profile(path)
            if path == first:
                self.assertEqual(self.load('test').layout_id, 'test')
        with self.assertRaisesRegex(ValueError, 'Multiple course profiles'):
            self.load('test')

    def test_invalid_installed_profile_never_falls_back(self):
        for change, message in (
            ({'schema_version': True}, 'schema 1'),
            ({'layout_id': 'wrong'}, 'active track and layout'),
            ({'ai_path': '../ai/fast_lane.ai'}, 'track-relative'),
            ({'reported_length_m': float('inf')}, 'reported course length'),
            ({'start_gate_xz': [[1, 1], [1, 1]]}, 'distinct'),
            ({'finish_gate_xz': [[0, -1], [0, 1]]}, 'start/finish order'),
        ):
            with self.subTest(change=change):
                self.path.write_text(json.dumps(dict(self.profile, **change)), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, message):
                    self.load()

    def test_changed_timing_files_block_profiles_and_legacy_fallback(self):
        self.model.write_bytes(b'other model')
        with self.assertRaisesRegex(ValueError, 'Restore michigan18_complete.kn5'):
            self.load()
        self.write_spline(5)
        self.write_profile()
        self.ai.write_bytes(b'other AI line')
        with self.assertRaisesRegex(ValueError, 'Restore fast_lane.ai'):
            self.load()

    def test_relay_corrects_distance_and_confirms_same_profile(self):
        self.write_profile()
        course = self.load()
        static = bytearray(684)
        encoded = TRACK_ID.encode('utf-16-le')
        static[134:134 + len(encoded)] = encoded
        graphics = bytearray(296)
        struct.pack_into('<3f', graphics, 252, 17, 0, 0)
        client = ('127.0.0.1', 12000)
        vendor = ('127.0.0.1', 9995)
        with patch('michigan_position.socket.socket') as socket:
            relay = Relay({'tracks': str(self.tracks), 'legacy': self.legacy}, vendor, Mock())
            self.assertIsNone(relay.transform(graphics, client))
            socket.return_value.recvfrom.side_effect = [(bytes(static), client), BlockingIOError]
            relay.update()
            calls = socket.return_value.sendto.call_args_list
            self.assertAlmostEqual(struct.unpack_from('<f', calls[0].args[0], 520)[0], 1124.772, places=3)
            self.assertEqual(calls[1].args, (PROFILE_ACK + course.token, client))
            packet = relay.transform(graphics, client)
            self.assertEqual(struct.unpack_from('<f', packet, 248)[0], 0.5)
            self.assertIsNone(relay.transform(graphics, ('127.0.0.1', 12001)))

    def export(self, course, length):
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerows([
            ['run'], ['track', 'event', 'date', 'car', 'laptime [s]'],
            [TRACK_ID, 'Practice', 'date', 'car', 33],
            ['Tracklen [m]'], [length], [], [],
            ['LapTime [s]', 'LapDistance [m]', 'X [m]', 'Y [m]', 'Z [m]'],
        ])
        for index in range(33):
            writer.writerow((index + 1, course.length * index / 32, index + 1, 0, 0))
        return output.getvalue().encode()

    def test_export_records_profile_and_keeps_earlier_metadata(self):
        legacy = self.load()
        self.write_profile()
        current = self.load()
        source = self.tracks / 'vendor'
        destination = self.tracks / 'recordings'
        source.mkdir()
        destination.mkdir()
        vendor_file = source / (TRACK_ID + '_run.csv')
        for course in (legacy, current):
            exports = Exports(source, destination, course)
            raw = self.export(course, course.length)
            vendor_file.write_bytes(raw)
            self.assertEqual(list(exports.poll()), [])
            with patch('record_michigan.report_saved_run'):
                self.assertEqual(len(list(exports.poll())), 1)
            details = read_export(raw, course)
            self.assertEqual(details['track_id'], TRACK_ID)
            self.assertEqual(details['layout_id'], '')
            self.assertEqual(details['course_version'], course.version)
            other = current if course is legacy else legacy
            with self.assertRaisesRegex(ValueError, 'incorrect track length'):
                read_export(raw, other)
        metadata = [json.loads(path.read_bytes()) for path in destination.glob('*.json')]
        self.assertEqual({(run['course_version'], run['course_length_m']) for run in metadata},
                         {('1', 1137.918), ('2', 1124.772)})
        restarted = Exports(source, destination, current)
        raw = vendor_file.read_bytes()
        vendor_file.unlink()
        vendor_file.write_bytes(raw)
        self.assertEqual(list(restarted.poll()), [])
        self.assertEqual(list(restarted.poll()), [])
        self.assertEqual(len(list(destination.glob('*.csv'))), 2)

    def test_session_waits_for_advancing_practice_and_rechecks_layout(self):
        session = Session()
        for packet in (1, 2, 3):
            ready, _ = session.observe((TRACK_ID, '', 2, 0, packet, packet), True)
        self.assertTrue(ready)
        ready, _ = session.observe((TRACK_ID, 'other', 2, 0, 4, 4), True)
        self.assertFalse(ready)

    def test_relay_feed_requires_confirmation_and_rejects_different_profile(self):
        feed = RelayFeed.__new__(RelayFeed)
        feed.confirmed, feed.arrival = False, 100
        self.assertFalse(feed.live(101))
        feed.expected = PROFILE_ACK + b'match'
        feed.socket = Mock()
        feed.socket.recvfrom.side_effect = [(PROFILE_ACK + b'different', ('127.0.0.1', 19995))]
        with patch('record_michigan.select.select', return_value=([feed.socket], [], [])):
            with self.assertRaisesRegex(ValueError, 'different course profile'):
                feed.pump(0.25)


if __name__ == '__main__':
    unittest.main()
