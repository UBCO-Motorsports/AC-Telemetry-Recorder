import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from michigan_position import PROFILE_ACK, Relay, TRACK_ID, load_installed_course
from deploy_integration import TOOL_SETTINGS, classify, deploy, rollback, settings_values
from install_telemetry import install
from prepare_integration import prepare
from record_michigan import Exports, RelayFeed, Session, capture, read_export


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

    def test_session_restart_drains_delayed_export_under_previous_profile(self):
        data = self.tracks / 'data'
        source = data / 'lapdata/ac'
        source.mkdir(parents=True)
        destination = self.tracks / 'recordings'
        destination.mkdir()
        previous = self.load()
        self.write_profile()
        current = self.load()
        vendor_csv = source / (TRACK_ID + '_run.csv')
        frames = iter([(TRACK_ID, '', 2, 0, counter, counter) for counter in (10, 11, 12, 1, 2, 3, 4)])
        old_relay = Mock(confirmed=True)
        new_relay = Mock(confirmed=False)
        for relay in (old_relay, new_relay):
            relay.process.poll.return_value = None
        new_relay.live.return_value = False
        drain_polls = 0

        def sleep(_seconds):
            nonlocal drain_polls
            if not old_relay.close.called or new_relay.close.called:
                return
            drain_polls += 1
            if drain_polls == 2:
                vendor_csv.write_bytes(b'partial CSV')
            elif drain_polls == 6:
                vendor_csv.write_bytes(self.export(previous, previous.length))

        def new_session(_tool, _prepared, course):
            if course is previous:
                return old_relay
            self.assertTrue(old_relay.close.called)
            details, = [json.loads(path.read_bytes()) for path in destination.glob('*.json')]
            self.assertEqual((details['course_version'], details['course_length_m']), ('1', 1137.918))
            return new_relay

        process = Mock(pid=1)
        process.poll.return_value = None
        paths = {'track': str(self.track), 'definition': self.legacy, 'data': str(data)}
        with (patch('record_michigan.SharedMemory') as memory,
              patch('record_michigan.udp_owners', return_value={}),
              patch('record_michigan.port_claimed', return_value=True),
              patch('record_michigan.process_snapshot', return_value={'acs.exe': {2}}),
              patch('record_michigan.load_installed_course', side_effect=[previous, current]),
              patch('record_michigan.RelayFeed', side_effect=new_session) as feed,
              patch('record_michigan.time.sleep', side_effect=sleep),
              patch('record_michigan.status')):
            memory.return_value.frame.side_effect = frames
            capture(process, self.tracks, self.tracks, paths, destination, 60,
                    lambda: feed.call_count == 2)
        self.assertEqual(len(list(destination.glob('*.csv'))), 1)


class SetupRegressionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_upgrade_and_repeated_rollback_restore_prior_files_and_settings(self):
        plugin, track, tool = (self.root / name for name in ('plugin', TRACK_ID, 'tool'))
        for path in (plugin, track, tool):
            path.mkdir()
        original = {'Telemetry_Tool_plugin.py': b'prior plugin',
                    'michigan_position.py': b'prior helper', 'michigan_course.json': b'prior config'}
        for name, content in original.items():
            (plugin / name).write_bytes(content)
        for relative in ('Telemetry.jar', 'bin/ac_relay/AC_SharedMemory_Relay_x64.exe',
                         'bin/win/bin/javaw.exe'):
            path = tool / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'vendor fixture')
        settings = self.root / 'settings/ac/settings.xml'
        settings.parent.mkdir(parents=True)
        prior_settings = ('<properties>' + ''.join('<entry key="{}">prior</entry>'.format(key)
                                                  for key in TOOL_SETTINGS) + '</properties>').encode()
        settings.write_bytes(prior_settings)
        saved = self.root / 'recordings/prior.csv'
        saved.parent.mkdir()
        saved.write_bytes(b'prior recording')
        prepared = self.root / 'prepared'
        checksum = lambda data: hashlib.sha256(data).hexdigest()
        patched = b'profile-aware plugin'
        with (patch('prepare_integration.patch_plugin', return_value=patched),
              patch('prepare_integration.TOOL_SHA256', checksum(b'vendor fixture')),
              patch('prepare_integration.RELAY_SHA256', checksum(b'vendor fixture')),
              patch('prepare_integration.PROFILE_PLUGIN_SHA256', checksum(patched)),
              patch('deploy_integration.PROFILE_PLUGIN_SHA256', checksum(patched)),
              patch('deploy_integration.PATCHED_PLUGIN_SHA256', checksum(original['Telemetry_Tool_plugin.py'])),
              patch('deploy_integration.PRIOR_COURSE_HELPER', checksum(original['michigan_position.py'])),
              patch('prepare_integration.validate_track'), patch('deploy_integration.validate_track')):
            self.assertEqual(classify(plugin), 'legacy')
            prepare(plugin, tool, prepared, track, self.root)
            deploy(prepared)
            self.assertEqual(classify(plugin), 'complete')
            self.assertEqual(settings_values(settings.read_bytes(), TOOL_SETTINGS), TOOL_SETTINGS)
            rollback(prepared)
            rollback(prepared)
            self.assertEqual(classify(plugin), 'legacy')
        self.assertEqual({name: (plugin / name).read_bytes() for name in original}, original)
        self.assertEqual(settings.read_bytes(), prior_settings)
        self.assertEqual(saved.read_bytes(), b'prior recording')

    def test_install_requires_undo_for_an_active_old_setup(self):
        game, tool, recordings = (self.root / name for name in ('game', 'tool', 'recordings'))
        prepared = self.root / 'prepared'
        backup = prepared / 'deployment_backup'
        backup.mkdir(parents=True)
        (backup / 'deployment.json').write_text('{"state": "installed"}')
        (prepared / 'integration_paths.json').write_text('{}')
        settings = self.root / 'settings.json'
        settings.write_text(json.dumps({'prepared': str(prepared), 'game': str(game), 'tool': str(tool)}))
        with (patch('install_telemetry.shared_root', return_value=self.root),
              patch('install_telemetry.need_closed'),
              patch('install_telemetry.check_install', return_value=('legacy', None, None, tool))):
            with self.assertRaisesRegex(ValueError, 'Undo Setup'):
                install(game, tool, recordings)
        self.assertEqual(json.loads(settings.read_bytes())['prepared'], str(prepared))

    def test_fresh_save_banner_survives_versioned_and_transition_statuses(self):
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        harness = self.root / 'RecorderUiTest.cs'
        harness.write_text(r'''
using System;
using System.Reflection;
using System.Windows.Forms;

internal static class RecorderUiTest
{
    [STAThread]
    private static void Main()
    {
        using (var window = new RecordingWindow())
        {
            const BindingFlags members = BindingFlags.Instance | BindingFlags.NonPublic;
            var type = typeof(RecordingWindow);
            var status = (Label)type.GetField("status", members).GetValue(window);
            var timer = (Timer)type.GetField("savedNotice", members).GetValue(window);
            var update = type.GetMethod("UpdateStatus", members);
            var saved = type.GetMethod("ShowSavedRun", members);
            const string recording = "Recording Michigan 18 v0.2 (course 2)";
            const string waiting = "Waiting for Practice";
            const string run = "{\"csv\":\"run.csv\",\"saved_at_utc\":\"2026-11-30T20:00:00Z\",\"lap_time_s\":42.0}";
            update.Invoke(window, new object[] { recording });
            saved.Invoke(window, new object[] { run, false });
            Check(status.Text == recording, "Historical entry displayed a save banner.");
            saved.Invoke(window, new object[] { run, true });
            Check(status.Text == "Run saved" && timer.Enabled, "Versioned recording lost its save banner.");
            update.Invoke(window, new object[] { waiting });
            Check(status.Text == "Run saved", "A transition hid the save banner.");
            typeof(Timer).GetMethod("OnTick", members).Invoke(timer, new object[] { EventArgs.Empty });
            Check(status.Text == waiting && !timer.Enabled, "The latest status was not restored.");
            saved.Invoke(window, new object[] { run, true });
            Check(status.Text == "Run saved", "A delayed save during a transition did not show confirmation.");
        }
    }

    private static void Check(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
''', encoding='utf-8')
        source = self.root / 'Setup.cs'
        shutil.copyfile(Path(__file__).with_name('Setup.cs'), source)
        output = self.root / 'RecorderUiTest.exe'
        references = ('System.Windows.Forms', 'System.Drawing', 'System.Web.Extensions',
                      'System.IO.Compression', 'System.IO.Compression.FileSystem', 'Microsoft.CSharp')
        for command in (
            [str(compiler), '/nologo', '/main:RecorderUiTest', '/out:' + str(output),
             *('/reference:' + name + '.dll' for name in references), str(source), str(harness)],
            [str(output)],
        ):
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_viewer_button_enables_after_save_and_missing_viewer_explains_recovery(self):
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        harness = self.root / 'ViewerButtonTest.cs'
        harness.write_text(r'''
using System;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

internal static class ViewerButtonTest
{
    [STAThread]
    private static void Main()
    {
        const BindingFlags members = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Static;
        var type = typeof(RecordingWindow);
        using (var window = new RecordingWindow())
        {
            var viewer = (Button)type.GetField("viewer", members).GetValue(window);
            var saved = type.GetMethod("ShowSavedRun", members);
            const string run = "{\"csv\":\"run.csv\",\"saved_at_utc\":\"2026-11-30T20:00:00Z\",\"lap_time_s\":42.0}";
            Check(!viewer.Enabled, "Viewer was offered before a save.");
            saved.Invoke(window, new object[] { run, false });
            Check(!viewer.Enabled, "A historical run enabled the Viewer button.");
            saved.Invoke(window, new object[] { run, true });
            Check(viewer.Enabled, "A complete save did not enable the Viewer button.");
        }
        Program.ViewerPath = Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N") + ".exe");
        try
        {
            Program.OpenViewer();
            throw new InvalidOperationException("Missing Viewer did not fail.");
        }
        catch (FileNotFoundException error)
        {
            Check(error.Message.Contains("not installed") && error.Message.Contains("saved run is kept"),
                  "Recovery message is incomplete.");
        }
    }

    private static void Check(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
''', encoding='utf-8')
        source = self.root / 'Setup.cs'
        shutil.copyfile(Path(__file__).with_name('Setup.cs'), source)
        direct = self.root / 'DirectWindow.cs'
        shutil.copyfile(Path(__file__).with_name('DirectWindow.cs'), direct)
        output = self.root / 'ViewerButtonTest.exe'
        references = ('System.Windows.Forms', 'System.Drawing', 'System.Web.Extensions',
                      'System.IO.Compression', 'System.IO.Compression.FileSystem', 'Microsoft.CSharp')
        for command in (
            [str(compiler), '/nologo', '/main:ViewerButtonTest', '/out:' + str(output),
             *('/reference:' + name + '.dll' for name in references), str(source), str(direct), str(harness)],
            [str(output)],
        ):
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
