using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// Read the existing optional snapshot. Preview failures never affect capture or exports.
internal sealed class LiveTelemetry : Control
{
    private const int WindowSeconds = 10;
    private static readonly DateTime Epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
    private readonly Timer timer = new Timer { Interval = 200 };
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 16384 };
    private readonly List<Snapshot> history = new List<Snapshot>();
    private readonly string path = Path.Combine(Program.Home, "direct-live.json");
    private readonly Font nameFont = RecorderTheme.Bold(10), valueFont = RecorderTheme.Bold(18);
    private long started;
    internal event Action<string, string> LapChanged;

    private sealed class Snapshot
    {
        public int schema_version { get; set; }
        public string state { get; set; }
        public string session_id { get; set; }
        public long utc_ns { get; set; }
        public Sample sample { get; set; }
        public double? last_lap_s { get; set; }
        public double? best_lap_s { get; set; }
        public double? live_delta_s { get; set; }
        public string health { get; set; }
    }

    private sealed class Sample
    {
        public long? utc_ns { get; set; }
        public int graphics_id { get; set; }
        public int physics_id { get; set; }
        public double? speed { get; set; }
        public double? gas { get; set; }
        public double? brake { get; set; }
    }

    internal LiveTelemetry()
    {
        AccessibleName = "Live telemetry, last 10 seconds";
        AccessibleRole = AccessibleRole.Chart;
        AccessibleDescription = "No live data";
        Dock = DockStyle.Top;
        BackColor = RecorderTheme.Background;
        Height = 88;
        DoubleBuffered = ResizeRedraw = true;
        timer.Tick += (s, e) => RefreshPreview(Now());
    }

    private static long Now() { return (DateTime.UtcNow - Epoch).Ticks * 100; }

    internal void Start()
    {
        started = Now();
        timer.Start();
    }

    internal void Stop()
    {
        timer.Stop();
        if (LapChanged != null) LapChanged("", "");
        ClearPreview();
    }

    private Snapshot ReadSnapshot()
    {
        try
        {
            // The writer replaces the file atomically. Allow replacement even during a read.
            using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(file))
            {
                if (file.Length > json.MaxJsonLength) return null;
                return json.Deserialize<Snapshot>(reader.ReadToEnd());
            }
        }
        catch (IOException) { return null; }
        catch (UnauthorizedAccessException) { return null; }
        catch (ArgumentException) { return null; }
        catch (InvalidOperationException) { return null; }
        catch (FormatException) { return null; }
        catch (OverflowException) { return null; }
    }

    internal void RefreshPreview(long now)
    {
        Snapshot next = ReadSnapshot();
        Sample s = next == null ? null : next.sample;
        bool fresh = next != null && next.schema_version == 1 && next.utc_ns >= started &&
            next.utc_ns <= now + 50000000L && now - next.utc_ns <= 1000000000L;
        if (!fresh || s == null || (next.state != "ready" && next.state != "recording")
            || s.utc_ns > now + 50000000L || s.utc_ns < now - 1000000000L
            || !(s.speed >= 0 && s.speed < 1500 && s.gas >= 0 && s.gas <= 1 && s.brake >= 0 && s.brake <= 1))
        {
            if (LapChanged != null) LapChanged("", fresh ? next.health : "");
            ClearPreview();
            return;
        }
        if (LapChanged != null)
            LapChanged("Last " + LapTime(next.last_lap_s) + "   Best " + LapTime(next.best_lap_s) +
                "   \u0394 " + (next.live_delta_s.HasValue ? next.live_delta_s.Value.ToString("+0.000;-0.000;0.000") + "s" : "\u2014"),
                next.health);
        if (history.Count > 0)
        {
            var last = history[history.Count - 1];
            if (last.session_id != next.session_id || next.utc_ns - last.utc_ns > 1000000000L)
                history.Clear();
            else if (next.utc_ns <= last.utc_ns || s.graphics_id == last.sample.graphics_id ||
                     s.physics_id == last.sample.physics_id) return;
        }
        history.RemoveAll(item => next.utc_ns - item.utc_ns > WindowSeconds * 1000000000L);
        history.Add(next);
        AccessibleDescription = String.Format("Speed {0:0.0} km/h, throttle {1:0}%, brake {2:0}%",
            s.speed, s.gas * 100, s.brake * 100);
        Invalidate();
    }

    private static string LapTime(double? value)
    {
        return value.HasValue ? value.Value.ToString("0.000") + "s" : "\u2014";
    }

    private void ClearPreview()
    {
        if (history.Count == 0) return;
        history.Clear();
        AccessibleDescription = "No live data";
        Invalidate();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        double speedRange = 100;
        foreach (Snapshot item in history)
            speedRange = Math.Max(speedRange, Math.Ceiling(item.sample.speed.Value / 50) * 50);
        DrawChannel(g, 0, "Speed (km/h)", s => s.speed.Value, speedRange);
        DrawChannel(g, 1, "Throttle (%)", s => s.gas.Value * 100, 100);
        DrawChannel(g, 2, "Brake (%)", s => s.brake.Value * 100, 100);
    }

    private void DrawChannel(Graphics g, int index, string title, Func<Sample, double> read, double range)
    {
        int left = Width * index / 3, right = Width * (index + 1) / 3;
        using (var divider = new Pen(RecorderTheme.Border))
            if (index > 0) g.DrawLine(divider, left, 0, left, Height);
        TextRenderer.DrawText(g, title, nameFont, new Point(left + 14, 15), Color.White);
        var latest = history.Count > 0 ? history[history.Count - 1] : null;
        string value = latest == null ? "\u2014" : read(latest.sample).ToString("0.0");
        TextRenderer.DrawText(g, value, valueFont, new Point(left + 12, 36),
            latest == null ? RecorderTheme.Edge : RecorderTheme.Accent);

        var plot = Rectangle.FromLTRB(left + 122, 16, right - 18, Height - 16);
        if (plot.Width <= 0) return;
        using (var grid = new Pen(RecorderTheme.Grid))
        {
            for (int i = 0; i <= 5; i++)
                g.DrawLine(grid, plot.X + plot.Width * i / 5, plot.Top, plot.X + plot.Width * i / 5, plot.Bottom);
            for (int i = 0; i <= 2; i++)
                g.DrawLine(grid, plot.Left, plot.Y + plot.Height * i / 2, plot.Right, plot.Y + plot.Height * i / 2);
        }
        if (latest == null) return;
        using (var line = new Pen(RecorderTheme.Accent, 2))
        using (var dot = new SolidBrush(RecorderTheme.Accent))
        {
            var state = g.Save();
            g.SmoothingMode = SmoothingMode.AntiAlias;
            PointF last = PointF.Empty;
            foreach (Snapshot item in history)
            {
                double age = (latest.utc_ns - item.utc_ns) / 1e9;
                var point = new PointF((float)(plot.Right - age / WindowSeconds * plot.Width),
                    (float)(plot.Bottom - read(item.sample) / range * plot.Height));
                if (!last.IsEmpty) g.DrawLine(line, last, point);
                last = point;
            }
            g.FillEllipse(dot, last.X - 3, last.Y - 3, 6, 6);
            g.Restore(state);
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            timer.Dispose();
            nameFont.Dispose();
            valueFont.Dispose();
        }
        base.Dispose(disposing);
    }
}
