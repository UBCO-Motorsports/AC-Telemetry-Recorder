using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Threading;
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

    [STAThread]
    private static void Main()
    {
        // Use the temporary test directory, never the driver's settings or live feed.
        Thread.CurrentThread.CurrentCulture = CultureInfo.InvariantCulture;
        const BindingFlags fields = BindingFlags.Static | BindingFlags.NonPublic;
        typeof(Program).GetField("Home", fields).SetValue(null, Environment.CurrentDirectory);
        typeof(Program).GetField("Settings", fields).SetValue(null, "settings.json");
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
