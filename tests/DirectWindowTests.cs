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
        int starts = 0, stops = 0;
        using (var bar = new GameOverlay(() => starts++, () => stops++, () => game) { Opacity = 0 })
        {
            bar.EnableOverlay(true);
            Check(bar.Visible && bar.Right == game.Value.Right - 16 && bar.Top == 116, "Wrong game corner.");
            var start = bar.Controls.OfType<Button>().Single(b => b.Text == "Start");
            var stop = bar.Controls.OfType<Button>().Single(b => b.Text == "Stop");
            var state = bar.Controls.OfType<Label>().Single();
            var click = typeof(Button).GetMethod("OnClick", Members);
            Check(start.Enabled && !stop.Enabled && !start.CanSelect, "Overlay took keyboard focus.");
            click.Invoke(start, new object[] { EventArgs.Empty });
            bar.UpdateState("Ready - cross start gate", false, true);
            Check(state.Text.Contains("Ready") && !start.Enabled && stop.Enabled, "Ready looked like recording.");
            bar.UpdateState("Recording Michigan 18", false, true);
            Check(state.Text.Contains("Recording"), "Recording state missing.");
            click.Invoke(stop, new object[] { EventArgs.Empty });
            Check(starts == 1 && stops == 1, "Duplicate overlay command.");
            bar.UpdateState("Stopping", false, false);
            Check(!start.Enabled && !stop.Enabled, "Could restart during stop.");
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
        using (var window = new DirectWindow { Opacity = 0, ShowInTaskbar = false })
        {
            window.Show();
            window.Size = window.MinimumSize;
            Application.DoEvents();
            var viewer = Field<Button>(window, "viewer");
            var count = Field<Label>(window, "count");
            var duration = Field<Label>(window, "lastTime");
            var path = Field<TextBox>(window, "output");
            Check(!viewer.Enabled && count.Text == "0", "Expected a fresh session.");
            Check(viewer.Right <= viewer.Parent.Width && Field<TextBox>(window, "log").Height > 20,
                  "Controls clipped at minimum size.");
            var toggle = Field<CheckBox>(window, "showOverlay");
            Check(toggle.Checked && Field<Panel>(window, "options").Bottom <= Field<LiveTelemetry>(window, "live").Top,
                  "Unexpected overlay default or settings below live telemetry.");
            toggle.Checked = false;
            CheckReview(window);

            var controls = typeof(DirectWindow).GetMethod("SetRecording", Members);
            controls.Invoke(window, new object[] { true });
            Check(path.Enabled && path.ReadOnly && Field<Button>(window, "stop").Enabled, "Folder was editable.");
            Send(window, "{\"event\":\"error\",\"text\":\"Retrying\"}");
            Check(!viewer.Enabled && count.Text == "0", "A pending save was counted.");
            Send(window, "{\"event\":\"saved\",\"text\":\"64.321 s  |  run.csv\"}");
            Send(window, "{\"event\":\"status\",\"text\":\"Ready\"}");
            Check(viewer.Enabled && count.Text == "1" && duration.Text == "64.321 s", "Save summary missing.");
            Check(Field<Label>(window, "saved").Text.Contains("run.csv"), "Status replaced the saved path.");
            controls.Invoke(window, new object[] { false });
            Check(!path.ReadOnly && viewer.Enabled, "Expected editable settings and a saved run after Stop.");

            var live = Field<LiveTelemetry>(window, "live");
            const long now = 1790000000000000000L;
            const string payload = "{\"schema_version\":1,\"state\":\"recording\",\"utc_ns\":1790000000000000000," +
                "\"sample\":{\"speed\":53.75,\"gas\":0.82,\"brake\":0.05}}";
            File.WriteAllText("direct-live.json", payload);
            live.RefreshPreview(now);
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
