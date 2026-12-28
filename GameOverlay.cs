using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// An independent, non-activating window over the AC client area. No game hooks.
internal sealed class GameOverlay : Form
{
    private readonly Timer timer = new Timer { Interval = 250 };
    private readonly Label state = RecorderTheme.Caption("Recorder off", 10, RecorderTheme.Secondary);
    private readonly RecorderButton start = new RecorderButton("Start", Symbol.Record, 92, false);
    private readonly RecorderButton stop = new RecorderButton("Stop", Symbol.Stop, 92, false);
    private readonly Func<Rectangle?> foreground;

    internal GameOverlay(Action onStart, Action onStop, Func<Rectangle?> foreground = null)
    {
        this.foreground = foreground ?? GameBounds;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        TopMost = true;
        BackColor = RecorderTheme.Background;
        Text = "AC Telemetry Recorder overlay";
        ClientSize = new Size(212, 82);
        state.SetBounds(6, 4, 200, 29);
        state.TextAlign = ContentAlignment.MiddleCenter;
        start.Location = new Point(10, 36);
        stop.Location = new Point(110, 36);
        stop.Enabled = false;
        start.Click += (s, e) => onStart();
        stop.Click += (s, e) => onStop();
        Controls.AddRange(new Control[] { state, start, stop });
        timer.Tick += (s, e) => RefreshPosition();
    }

    protected override bool ShowWithoutActivation { get { return true; } }

    protected override CreateParams CreateParams
    {
        get
        {
            var options = base.CreateParams;
            options.ExStyle |= 0x08000000 | 0x00000080; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            return options;
        }
    }

    protected override void WndProc(ref Message message)
    {
        if (message.Msg == 0x0021) // WM_MOUSEACTIVATE
        {
            message.Result = (IntPtr)3; // MA_NOACTIVATE: deliver click, leave AC focused
            return;
        }
        base.WndProc(ref message);
    }

    internal void EnableOverlay(bool enabled)
    {
        timer.Enabled = enabled;
        RefreshPosition();
    }

    internal void RefreshPosition()
    {
        Rectangle? area = timer.Enabled ? foreground() : null;
        if (!area.HasValue || area.Value.Width < Width + 32 || area.Value.Height < Height + 32)
        {
            if (Visible) Hide();
            return;
        }
        var location = new Point(area.Value.Right - Width - 16, area.Value.Top + 16);
        if (Location != location) Location = location;
        if (!Visible) Show();
    }

    internal void UpdateState(string status, bool canStart, bool canStop)
    {
        start.Enabled = canStart;
        stop.Enabled = canStop;
        string message;
        Color ink = RecorderTheme.Yellow;
        if (status.StartsWith("Cannot") || status.StartsWith("Recorder stopped.") || status.StartsWith("Check"))
        {
            message = "Check Recorder";
            ink = RecorderTheme.Warning;
        }
        else if (canStart)
        {
            message = "Recorder off";
            ink = RecorderTheme.Secondary;
        }
        else if (!canStop) message = "Stopping...";
        else if (status.StartsWith("Recording "))
        {
            message = "●  Recording";
            ink = RecorderTheme.Success;
        }
        else if (status.StartsWith("Ready")) message = "Armed  ·  Ready";
        else if (status.StartsWith("Completed")) message = "Saving run...";
        else message = "Armed  ·  Waiting";
        state.Text = message;
        state.ForeColor = ink;
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) timer.Dispose();
        base.Dispose(disposing);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Rect { public int Left, Top, Right, Bottom; }

    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] private static extern bool GetClientRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] private static extern bool ClientToScreen(IntPtr window, ref Point point);

    internal static bool IsGame(string name)
    {
        return string.Equals(name, "acs", StringComparison.OrdinalIgnoreCase) ||
               string.Equals(name, "acs_x86", StringComparison.OrdinalIgnoreCase);
    }

    private static Rectangle? GameBounds()
    {
        IntPtr window = GetForegroundWindow();
        int pid;
        if (window == IntPtr.Zero || IsIconic(window) || GetWindowThreadProcessId(window, out pid) == 0)
            return null;
        try
        {
            using (var app = Process.GetProcessById(pid))
                if (!IsGame(app.ProcessName)) return null;
        }
        catch (ArgumentException) { return null; }
        catch (InvalidOperationException) { return null; }
        catch (Win32Exception) { return null; }

        Rect rect;
        Point origin = Point.Empty;
        if (!GetClientRect(window, out rect) || !ClientToScreen(window, ref origin)) return null;
        return new Rectangle(origin.X, origin.Y, rect.Right, rect.Bottom);
    }
}
