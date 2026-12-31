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
    private readonly Label lap = RecorderTheme.Caption("", 9, RecorderTheme.Secondary);
    private readonly RecorderButton toggle = new RecorderButton("Start recording", Symbol.Record, 174, false);
    private readonly Func<Rectangle?> foreground;

    internal GameOverlay(Action onToggle, Func<Rectangle?> foreground = null)
    {
        this.foreground = foreground ?? GameBounds;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        TopMost = true;
        BackColor = RecorderTheme.Background;
        Text = "AC Telemetry Recorder overlay";
        ClientSize = new Size(348, 142);
        Padding = new Padding(2);
        DoubleBuffered = true;
        state.SetBounds(5, 40, 155, 48);
        state.TextAlign = ContentAlignment.MiddleCenter;
        toggle.Location = new Point(162, 47);
        toggle.Click += (s, e) => onToggle();
        lap.SetBounds(6, 89, 336, 47);
        lap.TextAlign = ContentAlignment.MiddleCenter;
        Controls.AddRange(new Control[] { new RecorderBanner(), state, toggle, lap });
        timer.Tick += (s, e) => RefreshPosition();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        using (var border = new Pen(RecorderTheme.Edge))
        {
            e.Graphics.DrawRectangle(border, 0, 0, Width - 1, Height - 1);
            e.Graphics.DrawLine(border, 1, 36, Width - 2, 36);
        }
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

    internal void UpdateLap(string times, string warning)
    {
        lap.Text = times + (String.IsNullOrEmpty(warning) ? "" : "\n" + warning);
        lap.ForeColor = String.IsNullOrEmpty(warning) ? RecorderTheme.Secondary : RecorderTheme.Warning;
    }

    internal void UpdateState(string status, bool active, bool stopping)
    {
        toggle.SetCaptureState(active, stopping);
        string message;
        Color ink = RecorderTheme.Accent;
        if (stopping) message = "Finishing saves";
        else if (status.StartsWith("Cannot") || status.StartsWith("Recorder stopped.") || status.StartsWith("Check"))
        {
            message = "Check Recorder";
            ink = RecorderTheme.Warning;
        }
        else if (!active)
        {
            message = "Recorder off";
            ink = RecorderTheme.Secondary;
        }
        else if (status.StartsWith("Recording "))
        {
            message = "●  Recording";
            ink = RecorderTheme.Success;
        }
        else if (status.StartsWith("Ready")) message = "Ready\nCross start line";
        else if (status.StartsWith("Completed")) message = "Saving run...";
        else message = "Waiting for AC";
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

    internal static Rectangle? GameBounds()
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
