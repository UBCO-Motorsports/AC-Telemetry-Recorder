using System;
using System.Globalization;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class DirectWindowTests
{
    private const BindingFlags Members = BindingFlags.Instance | BindingFlags.NonPublic;

    private static void Check(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static T Field<T>(DirectWindow window, string name)
    {
        return (T)typeof(DirectWindow).GetField(name, Members).GetValue(window);
    }

    private static void Send(DirectWindow window, string message)
    {
        typeof(DirectWindow).GetMethod("Receive", Members).Invoke(window, new object[] { message });
        Application.DoEvents();
    }

    private static void WaitFor(Func<bool> done)
    {
        var deadline = DateTime.UtcNow.AddSeconds(5);
        while (!done() && DateTime.UtcNow < deadline)
        {
            Application.DoEvents();
            Thread.Sleep(10);
        }
        Check(done(), "Timed out waiting for review.");
    }

    private static void CheckOverlay()
    {
        Check(GameOverlay.IsGame("ACS") && GameOverlay.IsGame("acs_x86"), "Game not recognized.");
        Check(!GameOverlay.IsGame("acShowroom") && !GameOverlay.IsGame("explorer"), "Overlay leaked.");
        Rectangle? game = new Rectangle(-1920, 100, 1600, 900);
        int clicks = 0;
        using (var bar = new GameOverlay(() => clicks++, () => game) { Opacity = 0 })
        {
            bar.EnableOverlay(true);
            Check(bar.Visible && bar.Right == game.Value.Right - 16 && bar.Top == 116, "Wrong game corner.");
            var action = bar.Controls.OfType<Button>().Single();
            Check(bar.Controls.OfType<RecorderBanner>().Single().Controls.Count == 0, "Expected compact banner.");
            var state = bar.Controls.OfType<Label>().Single(l => l.Text == "Recorder off");
            bar.UpdateLap("Last 64.001s", "Dropped samples");
            Check(bar.Controls.OfType<Label>().Any(l => l.Text.Contains("Dropped samples") &&
                  l.Text.Contains("64.001")), "Missing lap metrics.");
            var click = typeof(Button).GetMethod("OnClick", Members);
            Check(action.Enabled && action.Text == "Start recording" && !action.CanSelect, "Unexpected start control.");
            click.Invoke(action, new object[] { EventArgs.Empty });
            bar.UpdateState("Ready - cross start line", true, false);
            Check(state.Text == "Ready\nCross start line" && action.Enabled && action.Text == "Stop recording",
                  "Ready looked like recording.");
            bar.UpdateState("Recording Michigan 18", true, false);
            Check(state.Text.Contains("Recording"), "Recording state missing.");
            click.Invoke(action, new object[] { EventArgs.Empty });
            Check(clicks == 2, "Duplicate overlay command.");
            bar.UpdateState("Stopping", true, true);
            Check(!action.Enabled, "Could restart during stop.");
            bar.UpdateState("Stopped", false, false);
            Check(action.Enabled && action.Text == "Start recording", "Start did not return.");
            game = null;
            bar.RefreshPosition();
            Check(!bar.Visible, "Overlay remained after switching away.");
            game = new Rectangle(120, 150, 900, 480);
            bar.RefreshPosition();
            Check(bar.Visible && bar.Right == 1004 && bar.Top == 166, "Overlay did not follow AC.");
            bar.EnableOverlay(false);
            Check(!bar.Visible, "Disabled overlay remained visible.");
        }
    }

    // Keep these tests independent of the user's global shortcuts and Windows desktop permissions.
    private static readonly System.Collections.Generic.Dictionary<IntPtr, int> bindings =
        new System.Collections.Generic.Dictionary<IntPtr, int>();

    private static RecordingHotkey TestHotkey()
    {
        return new RecordingHotkey((handle, id, mods, code) =>
        {
            Check(mods == (0x4000 | 2 | 4), "Missing Ctrl, Shift or repeat suppression.");
            if (bindings.ContainsValue(code)) return false;
            bindings.Add(handle, code);
            return true;
        }, (handle, id) => bindings.Remove(handle), new ControllerInput((handle, on) => true));
    }

    private static void CheckHotkey(DirectWindow window)
    {
        var key = Field<RecordingHotkey>(window, "hotkey");
        var clear = Field<Button>(window, "clear");
        Check(!clear.Enabled && key.Preference == "", "Hotkey should start unset.");
        Check(RecordingHotkey.Valid(Keys.W) && !RecordingHotkey.Valid(Keys.F12)
              && !RecordingHotkey.Valid(Keys.Alt | Keys.F4) && RecordingHotkey.Valid(Keys.Control | Keys.R),
              "Unexpected hotkey validation.");
        var input = typeof(RecordingHotkey).GetMethod("ProcessCmdKey", Members);
        key.PerformClick();
        input.Invoke(key, new object[] { new Message(), Keys.R });
        Check(key.Text == "R" && clear.Enabled && bindings.Count == 0 &&
              Program.Paths(File.ReadAllText("direct-settings.json"))["hotkey"] == ((int)Keys.R).ToString(),
              "One-key shortcut was rejected or reserved across all apps.");
        key.PerformClick();
        var wheel = new ControllerInput.Buttons(new string('B', 32), 1);
        wheel.Update(new ushort[] { 42 }, 1, true, key.ControllerPressed);
        Check(key.Text == "Controller button 42" && clear.Enabled &&
              Program.Paths(File.ReadAllText("direct-settings.json"))["hotkey"] == key.Preference,
              "Wheel assignment was not saved.");
        key.PerformClick();
        input.Invoke(key, new object[] { new Message(), Keys.Escape });
        Check(ControllerInput.ButtonNumber(key.Preference) == 42, "Esc lost the wheel binding.");
        const Keys first = Keys.Control | Keys.Shift | Keys.F22;
        const Keys other = Keys.Control | Keys.Shift | Keys.F23;
        key.PerformClick();
        input.Invoke(key, new object[] { new Message(), first });
        string saved = key.Preference;
        Check(saved == ((int)first).ToString() && clear.Enabled &&
              Program.Paths(File.ReadAllText("direct-settings.json"))["hotkey"] == saved,
              "Could not bind hotkey. " + key.Text + " " + Field<TextBox>(window, "log").Text);
        key.PerformClick();
        input.Invoke(key, new object[] { new Message(), Keys.Escape });
        Check(key.Preference == saved && !key.Text.Contains("busy"), "Escape lost the hotkey.");
        using (var second = TestHotkey())
        {
            second.CreateControl();
            int toggles = 0;
            second.Toggle += () => toggles++;
            second.Assign(other);
            key.Assign(other);
            Check(key.Preference == saved && Field<TextBox>(window, "log").Text.Contains("unavailable"),
                  "Collision lost the original hotkey.");
            second.Restore(saved);
            Check(second.Text.Contains("busy"), "Original hotkey was released on conflict.");
            clear.PerformClick();
            Check(!clear.Enabled && key.Preference == "" &&
                  Program.Paths(File.ReadAllText("direct-settings.json"))["hotkey"] == "", "Clear was not saved.");
            second.Restore(saved);
            Check(second.Preference == saved && !second.Text.Contains("busy"), "Clear did not release the hotkey.");
            var dispatch = typeof(RecordingHotkey).GetMethod("WndProc", Members);
            var message = Message.Create(second.Handle, 0x0312, (IntPtr)0x4143, IntPtr.Zero);
            dispatch.Invoke(second, new object[] { message });
            second.Assign(Keys.None);
            dispatch.Invoke(second, new object[] { message });
            Check(toggles == 1, "Wrong number of recording commands.");
        }
    }

    private static void ReplayRawReports()
    {
        // Synthetic raw reports with a single button bit. Substitute only the Windows
        // usage parser so the production framing, report routing and edges are exercised.
        var single = new byte[][] {
            new byte[] { 0 }, new byte[] { 1 }, new byte[] { 1 }, new byte[] { 0 }, new byte[] { 1 }
        };
        var multi = new byte[][] {
            new byte[] { 2, 0 }, new byte[] { 5, 0 }, new byte[] { 2, 1 }, new byte[] { 5, 1 },
            new byte[] { 2, 1 }, new byte[] { 5, 0 }, new byte[] { 2, 1 }, new byte[] { 5, 1 }
        };
        foreach (var fixture in new[] { single, multi })
        {
            bool numbered = fixture == multi;
            var caps = (numbered ? new byte[] { 2, 5 } : new byte[] { 0 })
                .Select(id => new ControllerInput.ButtonCaps { Page = 9, ReportId = id }).ToArray();
            var events = new System.Collections.Generic.List<string>();
            var reader = new ControllerInput.Reader("TEST", caps, 2, 1, (report, usages) =>
            {
                Check(numbered || report[0] == 0, "Unnumbered report needs zero prefix.");
                usages[0] = 1;
                return report[1] & 1;
            });
            foreach (var raw in fixture) reader.Read(raw, 0, raw.Length, false, events.Add);
            var expected = numbered ? new[] { "hid:TEST:02:1", "hid:TEST:05:1", "hid:TEST:05:1" }
                                    : new[] { "hid:TEST:00:1", "hid:TEST:00:1" };
            Check(events.SequenceEqual(expected), "Raw report edge or report ID mismatch.");
        }
    }

    private static void CheckControllerAndKeys()
    {
        bool watching = false;
        var source = new ControllerInput((handle, on) => { watching = on; return true; });
        using (var key = new RecordingHotkey((h, id, mod, code) => false, (h, id) => true, source))
        {
            key.CreateControl();
            int toggles = 0;
            key.Toggle += () => toggles++;
            foreach (Keys code in new[] { Keys.R, Keys.D3, Keys.NumPad0, Keys.Space, Keys.OemMinus, Keys.Left })
            {
                Check(RecordingHotkey.Valid(code) && RecordingHotkey.LocalKey(code), "Single key rejected.");
                key.Assign(code);
                Check(key.HandleLocalKey(code, false) && key.HandleLocalKey(code, true)
                      && !key.HandleLocalKey(code | Keys.Control, false), "Wrong shortcut matching.");
            }
            Check(toggles == 6 && !watching, "Repeated or modified keystroke toggled recording.");
            Check(!RecordingHotkey.Valid(Keys.Escape) && !RecordingHotkey.Valid(Keys.ControlKey) &&
                  !RecordingHotkey.Valid(Keys.LWin) && !RecordingHotkey.LocalKey(Keys.F9),
                  "Reserved keys or global shortcut scope changed.");

            const string token = "0123456789ABCDEF0123456789ABCDEF";
            string saved = "hid:" + token + ":03:64";
            key.Restore(saved);
            Check(watching && key.Preference == saved && key.Text == "Controller button 64",
                  "Saved controller binding did not resume.");
            key.Restore("hid:" + token + ":03:99999");
            Check(key.Preference == saved, "Malformed binding was accepted.");
            var wheel = new ControllerInput.Buttons(token, 3);
            var other = new ControllerInput.Buttons(new string('A', 32), 3);
            var otherReport = new ControllerInput.Buttons(token, 4);
            ushort[] empty = new ushort[0], held = { 64 }, both = { 2, 64 };
            Action<ControllerInput.Buttons, ushort[]> sample = (device, buttons) =>
                device.Update(buttons, buttons.Length, source.Learning, key.ControllerPressed);
            sample(wheel, held);
            sample(wheel, held);
            sample(wheel, empty);
            sample(other, empty);
            sample(other, held);
            sample(otherReport, empty);
            sample(otherReport, held);
            Check(toggles == 6, "Reconnect or a different controller or report triggered the binding.");
            sample(wheel, both);
            sample(wheel, both);
            sample(wheel, held);
            Check(toggles == 7, "Held wheel button should toggle once.");
            sample(wheel, empty);
            sample(wheel, held);
            Check(toggles == 8, "Release and press failed.");
            key.Assign(Keys.None);
            sample(wheel, empty);
            sample(wheel, held);
            Check(!watching && key.Preference == "" && toggles == 8, "Cleared wheel binding is active.");
        }
    }

    private static void CheckReview(DirectWindow window)
    {
        string folder = Directory.CreateDirectory("direct-review").FullName;
        string destination = Path.GetFullPath("saved runs");
        string header = new JavaScriptSerializer().Serialize(new { reason = "Lap timer reset.",
            started = "2026-12-28T16:37:01.000000+00:00", duration = "12.4 s", track = "imola", destination });
        const string csv = "elapsed_s,speed_kmh\n0,14\n0.4,15\n";
        string id = Guid.NewGuid().ToString("N");
        string file = Path.Combine(folder, id + ".review");
        File.WriteAllText(file, header + "\n" + csv);
        var review = Field<RunReview>(window, "review");
        Send(window, "{\"event\":\"review\",\"text\":\"" + id + "\"}");
        Check(review.Visible && review.Controls.OfType<Label>().Any(l => l.Text.Contains("Lap timer reset.")),
              "No reason for interrupted run.");
        Check(File.Exists(file) && !Directory.Exists(destination), "Run was resolved without asking.");
        Check(review.PendingBytes() == new FileInfo(file).Length &&
              review.Controls.OfType<Button>().Any(b => b.Text == "Cleanup"), "Missing cleanup or pending size.");
        var keep = review.Controls.OfType<Button>().Single(b => b.Text == "Keep run");
        File.WriteAllText(destination, "occupied");
        keep.PerformClick();
        WaitFor(() => keep.Enabled);
        Check(File.Exists(file) && review.Visible, "Failed export lost review.");
        File.Delete(destination);
        keep.PerformClick();
        WaitFor(() => !review.Visible);
        string saved = Directory.GetFiles(Path.Combine(destination, "Incomplete")).Single();
        Check(!File.Exists(file) && File.ReadAllText(saved) == csv, "Partial CSV was not preserved.");
        Check(Field<Label>(window, "count").Text == "0", "Incomplete attempt counted as complete.");
        File.WriteAllText(file, header + "\n" + csv);
        File.Delete(saved);
        try
        {
            RunReview.Resolve(file, true, _ => { throw new IOException("Injected delete failure"); });
            Check(false, "Expected delete failure.");
        }
        catch (IOException) { }
        Check(File.Exists(file) && File.ReadAllText(saved) == csv, "Missing staged review after failed cleanup.");
        File.WriteAllText(saved, "other");
        try { RunReview.Resolve(file, true); Check(false, "Replaced unrelated partial."); }
        catch (IOException) { }
        Check(File.Exists(file) && File.ReadAllText(saved) == "other", "Conflict lost data.");
        File.WriteAllText(saved, csv);
        Check(RunReview.Resolve(file, true) == saved && !File.Exists(file), "Review retry failed.");
        File.WriteAllText(file, header + "\n" + csv);
        using (var restored = new DirectWindow { Opacity = 0, ShowInTaskbar = false })
        {
            restored.Show();
            Application.DoEvents();
            var pending = Field<RunReview>(restored, "review");
            Check(pending.Visible && !Field<CheckBox>(restored, "showOverlay").Checked,
                  "Restart lost pending run or overlay preference.");
            pending.Controls.OfType<Button>().Single(b => b.Text == "Discard").PerformClick();
            WaitFor(() => !pending.Visible);
            Check(!File.Exists(file) && File.ReadAllText(saved) == csv, "Discard touched a kept run.");
        }
    }

    [STAThread]
    private static void Main()
    {
        // Use the temporary test directory, never the driver's settings or live feed.
        Thread.CurrentThread.CurrentCulture = CultureInfo.InvariantCulture;
        const BindingFlags fields = BindingFlags.Static | BindingFlags.NonPublic;
        typeof(Program).GetField("Home", fields).SetValue(null, Environment.CurrentDirectory);
        typeof(Program).GetField("Settings", fields).SetValue(null, "settings.json");
        CheckOverlay();
        ReplayRawReports();
        CheckControllerAndKeys();
        using (var window = new DirectWindow(TestHotkey()) { Opacity = 0, ShowInTaskbar = false })
        {
            window.Show();
            window.Size = window.MinimumSize;
            Application.DoEvents();
            var action = Field<Button>(window, "toggle");
            var banner = window.Controls.OfType<RecorderBanner>().Single();
            Check(window.FormBorderStyle == FormBorderStyle.Sizable && window.Padding == Padding.Empty &&
                  banner.Bounds.Left == 0 && banner.Width == window.ClientSize.Width &&
                  banner.Controls.OfType<Button>().Count() == 3,
                  "Custom caption controls missing.");
            var maximize = banner.Controls.OfType<Button>().Single(b => b.AccessibleName == "Maximize");
            maximize.PerformClick();
            Application.DoEvents();
            Check(window.WindowState == FormWindowState.Maximized && maximize.AccessibleName == "Restore",
                  "Could not maximize the Recorder.");
            maximize.PerformClick();
            Application.DoEvents();
            Check(window.WindowState == FormWindowState.Normal && maximize.AccessibleName == "Maximize",
                  "Could not restore the Recorder.");
            Check(Field<Button>(window, "openViewer").Enabled, "Viewer action missing.");
            var count = Field<Label>(window, "count");
            var duration = Field<Label>(window, "lastTime");
            var path = Field<TextBox>(window, "output");
            Check(action.Text == "Start recording" && count.Text == "0", "Expected a fresh session.");
            Check(action.Right <= action.Parent.Width && Field<TextBox>(window, "log").Height > 20,
                  "Controls clipped at minimum size.");
            var toggle = Field<CheckBox>(window, "showOverlay");
            Check(toggle.Checked && Field<Panel>(window, "options").Bottom <= Field<LiveTelemetry>(window, "live").Top,
                  "Unexpected overlay default or settings below live telemetry.");
            toggle.Checked = false;
            path.Text = Path.GetFullPath("chosen recordings");
            bool launched = false;
            window.OpenInViewer(() => launched =
                Program.Paths(File.ReadAllText("direct-settings.json"))["recordings_dir"] == path.Text);
            Check(launched && Directory.Exists(path.Text), "Viewer started without the selected folder.");
            var data = Field<System.Collections.Generic.Dictionary<string, string>>(window, "context");
            data["note"] = "Dry | \"test\"";
            var encoded = Convert.FromBase64String(window.EncodedContext());
            Check(Program.Paths(System.Text.Encoding.UTF8.GetString(encoded))["note"] == data["note"],
                "Run context did not survive the backend argument.");
            CheckHotkey(window);
            CheckReview(window);

            var controls = typeof(DirectWindow).GetMethod("SetRecording", Members);
            var binding = Field<RecordingHotkey>(window, "hotkey");
            binding.Assign(Keys.R);
            controls.Invoke(window, new object[] { true });
            binding.Assign(Keys.None);
            Check(!binding.Enabled && !Field<Button>(window, "clear").Enabled &&
                  binding.HandleLocalKey(Keys.R, true), "Editing not locked or Stop binding lost.");
            Check(path.Enabled && path.ReadOnly && action.Enabled && action.Text == "Stop recording",
                  "Expected locked folders and a Stop button.");
            Send(window, "{\"event\":\"error\",\"text\":\"Retrying\"}");
            Check(count.Text == "0", "A pending save was counted.");
            Send(window, "{\"event\":\"saved\",\"text\":\"64.321 s  |  run.csv\"}");
            Send(window, "{\"event\":\"status\",\"text\":\"Ready\"}");
            Check(count.Text == "1" && duration.Text == "64.321 s", "Save summary missing.");
            Check(Field<Label>(window, "saved").Text.Contains("run.csv"), "Status replaced the saved path.");
            controls.Invoke(window, new object[] { false });
            Check(binding.Enabled && Field<Button>(window, "clear").Enabled, "Binding remained locked.");
            Check(!path.ReadOnly && action.Enabled && action.Text == "Start recording", "Unexpected state after Stop.");

            var live = Field<LiveTelemetry>(window, "live");
            const long now = 1790000000000000000L;
            const string payload = "{\"schema_version\":1,\"state\":\"recording\",\"utc_ns\":1790000000000000000," +
                "\"sample\":{\"speed\":53.75,\"gas\":0.82,\"brake\":0.05}}";
            string stats = null;
            live.LapChanged += (text, warning) => stats = text + warning;
            File.WriteAllText("direct-live.json", payload.Replace("\"sample\":", "\"last_lap_s\":64.1," +
                "\"best_lap_s\":63.2,\"live_delta_s\":-0.4,\"health\":\"Dropped samples\",\"sample\":"));
            live.RefreshPreview(now);
            Check(stats.Contains("64.100") && stats.Contains("63.200") && stats.Contains("-0.400") &&
                  stats.Contains("Dropped samples"), "Overlay lost live lap metrics.");
            Check(live.AccessibleDescription == "Speed 53.8 km/h, throttle 82%, brake 5%", "Live units incorrect.");
            live.RefreshPreview(now + 1000000001L);
            Check(live.AccessibleDescription == "No live data", "Stale values remained visible.");
            foreach (var invalid in new[] { "{", payload.Replace("recording", "waiting"),
                    payload.Replace("0.82", "1.9"), payload.Replace("schema_version\":1", "schema_version\":2") })
            {
                File.WriteAllText("direct-live.json", invalid);
                live.RefreshPreview(now);
                Check(live.AccessibleDescription == "No live data", "Invalid snapshot displayed.");
            }
            File.WriteAllText("direct-live.json", payload);
            live.RefreshPreview(now);
            live.Stop();
            Check(live.AccessibleDescription == "No live data", "Stop left values on screen.");
        }
    }
}
