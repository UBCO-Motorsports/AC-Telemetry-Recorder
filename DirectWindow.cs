using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class DirectWindow : RecorderFrame
{
    private readonly TextBox game = new TextBox(), output = new TextBox(), log = new TextBox();
    private readonly RecorderButton toggle = new RecorderButton("Start recording", Symbol.Record, 188);
    private readonly Button open = new RecorderButton("Open recordings", Symbol.Folder, 188);
    private readonly Button openViewer = new RecorderButton("Open in Viewer", Symbol.None, 158);
    private readonly Button editContext = new RecorderButton("Run context", Symbol.None, 144);
    private readonly Dictionary<string, string> context = new Dictionary<string, string>();
    private readonly RecordingHotkey hotkey;
    private readonly Button clear = new RecorderButton("Clear", Symbol.None, 74) { AccessibleName = "Clear recording hotkey" };
    private readonly CheckBox showOverlay = new CheckBox { Text = "Show in-game overlay", Checked = true };
    private readonly GameOverlay overlay;
    private readonly RunReview review;
    private readonly Label status = RecorderTheme.Caption("Stopped", 14, Color.White);
    private readonly Label saved = new Label { AutoEllipsis = true, UseMnemonic = false };
    private readonly Label count = RecorderTheme.Caption("0", 15, Color.White);
    private readonly Label lastTime = RecorderTheme.Caption("\u2014", 15, RecorderTheme.Accent);
    private readonly Panel options = new Panel { Height = 146, Dock = DockStyle.Top };
    private readonly LiveTelemetry live = new LiveTelemetry();
    private readonly string preferences = Path.Combine(Program.Home, "direct-settings.json");
    private int runs;
    private Process process;
    private bool closing, active, stopping, watchingReview, leaveReview;
    private string unsaved;
    private string lastFolder;

    internal DirectWindow() : this(new RecordingHotkey()) { }

    internal DirectWindow(RecordingHotkey hotkey)
    {
        this.hotkey = hotkey;
        SuspendLayout();
        Text = Program.AppName;
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(864, 662);
        MinimumSize = SizeFromClientSize(new Size(792, 592));
        RecorderTheme.Apply(this);
        BuildSettings();
        overlay = new GameOverlay(ToggleCapture);
        live.LapChanged += overlay.UpdateLap;
        review = new RunReview(Note);
        review.Finished += () => { if (closing && process == null) Close(); };
        review.VisibleChanged += (s, e) =>
        {
            if (Visible) MinimumSize = SizeFromClientSize(new Size(792, review.Visible ? 650 : 592));
        };
        // WinForms docks the last child first. The activity log takes all remaining space.
        Controls.AddRange(new Control[] {
            Activity(), RecorderTheme.Section("Session activity"), live, RecorderTheme.Section("Live telemetry"),
            options, RecorderTheme.Section("Recording settings"), review, Summary(), Toolbar(), new RecorderBanner(this)
        });
        ResumeLayout(true);

        status.TextChanged += (s, e) => SyncOverlay();
        toggle.Click += (sender, args) => ToggleCapture();
        hotkey.Toggle += ToggleCapture;
        hotkey.Warning += Note;
        hotkey.Changed += () =>
        {
            clear.Enabled = !active && hotkey.Preference.Length != 0;
            SaveOptions();
        };
        clear.Click += (s, e) => hotkey.Assign(Keys.None);
        open.Click += (sender, args) =>
        {
            try { Process.Start(new ProcessStartInfo(OutputFolder()) { UseShellExecute = true }); }
            catch (Exception error) { Note(error.Message); }
        };
        editContext.Click += (s, e) => EditContext();
        openViewer.Click += (s, e) =>
        {
            try { OpenInViewer(LaunchViewer); }
            catch (Exception error) { Note(error.Message); }
        };
        string savedHotkey = "";
        game.Text = Directory.Exists(@"C:\Games\Assetto Corsa") ? @"C:\Games\Assetto Corsa" : "";
        output.Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments),
                                   "Michigan Telemetry Recordings");
        try
        {
            string source = File.Exists(preferences) ? preferences : Program.Settings;
            if (File.Exists(source))
            {
                var paths = Program.Paths(File.ReadAllText(source));
                if (paths.ContainsKey("game")) game.Text = paths["game"];
                if (paths.ContainsKey("recordings_dir")) output.Text = paths["recordings_dir"];
                if (source == preferences && paths.ContainsKey("hotkey"))
                    savedHotkey = paths["hotkey"];
                if (source == preferences && paths.ContainsKey("overlay"))
                    showOverlay.Checked = paths["overlay"] != "off";
            }
        }
        catch (Exception error) { Note("Check the folder choices. " + error.Message); }
        lastFolder = output.Text;
        Activated += (s, e) =>
        {
            // Respect changes made by the Viewer without replacing an unsaved edit or active destination.
            if (active || output.Text != lastFolder || !File.Exists(preferences)) return;
            try
            {
                var settings = Program.Paths(File.ReadAllText(preferences));
                if (settings.ContainsKey("recordings_dir")) output.Text = lastFolder = settings["recordings_dir"];
            }
            catch (Exception error) { Note(error.Message); }
        };
        showOverlay.CheckedChanged += (s, e) =>
        {
            overlay.EnableOverlay(showOverlay.Checked);
            SaveOptions();
        };
        Shown += (s, e) =>
        {
            review.Restore();
            hotkey.Restore(savedHotkey);
            clear.Enabled = !active && hotkey.Preference.Length != 0;
            SyncOverlay();
            overlay.EnableOverlay(showOverlay.Checked);
        };
    }

    internal void OpenInViewer(Action launch)
    {
        SavePreferences(OutputFolder());
        launch();
    }

    private static void LaunchViewer()
    {
        string shortcut = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
            "AC Telemetry Viewer.lnk");
        if (File.Exists(shortcut)) Process.Start(new ProcessStartInfo(shortcut) { UseShellExecute = true });
        else Program.OpenViewer();
    }

    internal string EncodedContext()
    {
        return Convert.ToBase64String(Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(context)));
    }

    private void EditContext()
    {
        using (var form = new Form { Text = "Optional context for upcoming runs", Font = Font,
            StartPosition = FormStartPosition.CenterParent, ClientSize = new Size(492, 316),
            FormBorderStyle = FormBorderStyle.FixedDialog, MaximizeBox = false, MinimizeBox = false })
        {
            var fields = new Dictionary<string, TextBox>();
            var keys = new[] { "driver", "setup_id", "tires", "pressures", "weather", "note" };
            var labels = new[] { "Driver", "Setup ID", "Tire set / compound", "Pressures (add units)", "Weather", "Short note" };
            for (int i = 0; i < keys.Length; i++)
            {
                int top = 16 + i * 41;
                var label = new Label { Text = labels[i], AutoSize = true, Location = new Point(12, top + 3) };
                var input = new TextBox { MaxLength = i == 5 ? 160 : 60, AccessibleName = labels[i] };
                input.SetBounds(178, top, 298, 30);
                if (context.ContainsKey(keys[i])) input.Text = context[keys[i]];
                fields.Add(keys[i], input);
                form.Controls.AddRange(new Control[] { label, input });
            }
            var save = new Button { Text = "Apply", DialogResult = DialogResult.OK };
            var cancel = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel };
            save.SetBounds(264, 268, 100, 34);
            cancel.SetBounds(376, 268, 100, 34);
            form.Controls.AddRange(new Control[] { save, cancel });
            form.AcceptButton = save;
            form.CancelButton = cancel;
            if (form.ShowDialog(this) != DialogResult.OK) return;
            context.Clear();
            foreach (var item in fields)
                if (item.Value.Text.Trim().Length != 0) context[item.Key] = item.Value.Text.Trim();
            editContext.Text = context.Count == 0 ? "Run context" : "Edit context (" + context.Count + ")";
        }
    }

    private void SyncOverlay()
    {
        overlay.UpdateState(status.Text, active, stopping);
    }

    private void SaveOptions()
    {
        try { SavePreferences(output.Text.Trim()); }
        catch (Exception error) { Note("Could not save settings. " + error.Message); }
    }

    private void SavePreferences(string destination)
    {
        var config = new { game = game.Text.Trim(), recordings_dir = destination,
            hotkey = hotkey.Preference, overlay = showOverlay.Checked ? "on" : "off" };
        File.WriteAllText(preferences, new JavaScriptSerializer().Serialize(config));
        lastFolder = destination;
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing && overlay != null) overlay.Dispose();
        base.Dispose(disposing);
    }

    private Panel Toolbar()
    {
        var bar = new Panel { Dock = DockStyle.Top, Height = 60, BackColor = RecorderTheme.Toolbar, TabIndex = 0 };
        var actions = new FlowLayoutPanel { AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, WrapContents = false };
        foreach (var button in new[] { toggle, open, openViewer, editContext })
        {
            button.Margin = new Padding(5, 0, 5, 0);
            actions.Controls.Add(button);
        }
        bar.Controls.Add(actions);
        bar.Layout += (s, e) => actions.Location = new Point((bar.Width - actions.Width) / 2, (bar.Height - actions.Height) / 2);
        return bar;
    }

    private Panel Summary()
    {
        var strip = new Panel { Dock = DockStyle.Top, Height = 82, Width = ClientSize.Width };
        var dot = new Panel();
        dot.SetBounds(18, 21, 14, 14);
        dot.Paint += (s, e) =>
        {
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            using (var brush = new SolidBrush(status.ForeColor)) e.Graphics.FillEllipse(brush, 1, 1, 12, 12);
        };
        status.SetBounds(40, 10, strip.Width - 362, 34);
        status.Anchor |= AnchorStyles.Right;
        status.AccessibleName = "Feed status";
        status.ForeColor = RecorderTheme.Secondary;
        status.TextChanged += (s, e) =>
        {
            string text = status.Text;
            if (text.StartsWith("Recording ") || text.StartsWith("Ready")) status.ForeColor = RecorderTheme.Success;
            else if (text.StartsWith("Cannot") || text.StartsWith("Check") || text.StartsWith("Recorder stopped."))
                status.ForeColor = RecorderTheme.Warning;
            else status.ForeColor = text == "Stopped" ? RecorderTheme.Secondary : RecorderTheme.Accent;
            dot.Invalidate();
        };
        saved.SetBounds(41, 44, strip.Width - 363, 26);
        saved.Anchor |= AnchorStyles.Right;
        saved.ForeColor = RecorderTheme.Secondary;
        saved.Text = "Start recording before crossing the line in Practice.";
        strip.Controls.AddRange(new Control[] { dot, status, saved });
        AddMetric(strip, "Runs saved", count, 310, 137);
        AddMetric(strip, "Last run", lastTime, 173, 173);
        return strip;
    }

    private static void AddMetric(Panel strip, string text, Label value, int offset, int width)
    {
        int left = strip.Width - offset;
        var line = new Panel { BackColor = RecorderTheme.Grid };
        line.SetBounds(left, 14, 1, 54);
        var caption = RecorderTheme.Caption(text, 10, RecorderTheme.Secondary);
        caption.SetBounds(left, 11, width, 23);
        value.SetBounds(left, 33, width, 36);
        caption.TextAlign = value.TextAlign = ContentAlignment.MiddleCenter;
        line.Anchor = caption.Anchor = value.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        strip.Controls.AddRange(new Control[] { line, caption, value });
    }

    private Panel Activity()
    {
        var panel = new Panel { Dock = DockStyle.Fill, Padding = new Padding(18, 10, 12, 8),
            BackColor = RecorderTheme.Background, TabIndex = 2 };
        log.Dock = DockStyle.Fill;
        log.Multiline = log.ReadOnly = true;
        log.BackColor = panel.BackColor;
        log.ForeColor = RecorderTheme.Secondary;
        log.BorderStyle = BorderStyle.None;
        log.ScrollBars = ScrollBars.Vertical;
        RecorderTheme.DarkScrollBar(log);
        log.AccessibleName = "Recorder activity";
        panel.Controls.Add(log);
        Note("Completed runs and save locations will appear here.");
        return panel;
    }

    private void BuildSettings()
    {
        options.Width = ClientSize.Width;
        options.TabIndex = 1;
        AddFolder("Game folder", game, 12);
        AddFolder("Recordings", output, 56);
        var label = RecorderTheme.Caption("Record hotkey", 10, Color.White);
        label.SetBounds(16, 100, 128, 34);
        hotkey.SetBounds(148, 100, 174, 34);
        clear.SetBounds(332, 100, 74, 34);
        clear.Enabled = false;
        var hint = new Label { ForeColor = RecorderTheme.Secondary, Text = "Key or wheel button",
            TextAlign = ContentAlignment.MiddleLeft, Font = new Font("Segoe UI", 9) };
        hint.SetBounds(418, 100, 145, 34);
        showOverlay.SetBounds(options.Width - 206, 100, 190, 34);
        showOverlay.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        options.Controls.AddRange(new Control[] { label, hotkey, clear, hint, showOverlay });
    }

    protected override bool ProcessCmdKey(ref Message msg, Keys keys)
    {
        if (hotkey != null && !(ActiveControl is TextBoxBase) &&
            hotkey.HandleLocalKey(keys, (msg.LParam.ToInt64() & (1L << 30)) != 0)) return true;
        return base.ProcessCmdKey(ref msg, keys);
    }

    private void SetRecording(bool active)
    {
        // Read-only fields keep saved paths legible and selectable while driving.
        game.ReadOnly = output.ReadOnly = active;
        game.ForeColor = output.ForeColor = active ? RecorderTheme.Secondary : Color.White;
        foreach (Control control in options.Controls)
            if (control is RecorderButton && control != clear) control.Enabled = !active;
        hotkey.LockEditing(active);
        clear.Enabled = !active && hotkey.Preference.Length != 0;
        editContext.Enabled = !active;
        this.active = active;
        stopping = false;
        toggle.SetCaptureState(active, false);
        SyncOverlay();
    }

    private void AddFolder(string name, TextBox field, int top)
    {
        var label = RecorderTheme.Caption(name, 10, Color.White);
        label.SetBounds(16, top, 126, 34);
        var border = new Panel { Padding = new Padding(1), BackColor = RecorderTheme.Border };
        border.SetBounds(148, top, options.Width - 296, 34);
        border.Anchor |= AnchorStyles.Right;
        var inset = new Panel { Dock = DockStyle.Fill, Padding = new Padding(9, 6, 9, 0), BackColor = RecorderTheme.Background };
        field.BorderStyle = BorderStyle.None;
        field.Dock = DockStyle.Fill;
        field.BackColor = inset.BackColor;
        field.ForeColor = Color.White;
        field.AccessibleName = name;
        field.Enter += (s, e) => border.BackColor = RecorderTheme.Accent;
        field.Leave += (s, e) => border.BackColor = RecorderTheme.Border;
        inset.Controls.Add(field);
        border.Controls.Add(inset);
        var browse = new RecorderButton("Browse", Symbol.Folder, 118) { AccessibleName = "Browse " + name };
        browse.SetBounds(options.Width - 136, top, 118, 34);
        browse.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        browse.Click += (sender, args) =>
        {
            try
            {
                string selected = FolderPicker.Choose(this, "Choose " + name.ToLowerInvariant(), field.Text);
                if (selected != null) { field.Text = selected; SaveOptions(); }
            }
            catch (Exception error) { Note("Cannot open folder picker. " + error.Message); }
        };
        options.Controls.AddRange(new Control[] { label, border, browse });
    }

    private string OutputFolder()
    {
        string path = output.Text.Trim();
        if (!Path.IsPathRooted(path) || Path.GetPathRoot(path).Length < 3)
            throw new ArgumentException("Choose a recordings folder.");
        return Directory.CreateDirectory(path).FullName;
    }

    private void Note(string message)
    {
        log.AppendText(DateTime.Now.ToString("HH:mm:ss") + "   " + message + Environment.NewLine);
    }

    private void Receive(string line)
    {
        BeginInvoke((Action)(() =>
        {
            try
            {
                var item = Program.Paths(line);
                string text = item["text"];
                if (item["event"] == "unsaved") unsaved = text;
                else if (item["event"] == "review")
                {
                    review.Add(text);
                }
                else if (item["event"] == "saved")
                {
                    count.Text = (++runs).ToString();
                    const string separator = "  |  ";
                    int split = text.IndexOf(separator, StringComparison.Ordinal);
                    lastTime.Text = split > 0 ? text.Substring(0, split) : "\u2014";
                    saved.Text = "Saved: " + (split > 0 ? text.Substring(split + separator.Length) : text);
                    saved.ForeColor = RecorderTheme.Success;
                    Note("Saved: " + text);
                }
                else
                {
                    if (item["event"] == "status" && active && !stopping) status.Text = text;
                    if (item["event"] == "error")
                    {
                        saved.ForeColor = RecorderTheme.Warning;
                        saved.Text = "Save pending. See session activity.";
                    }
                    if (log.Lines.Length == 0 || !log.Text.EndsWith(text + Environment.NewLine)) Note(text);
                }
            }
            catch (Exception) { Note(line); }
        }));
    }

    private async void ToggleCapture()
    {
        if (closing || stopping || !Enabled) return;
        if (active) RequestStop();
        else await StartCapture();
    }

    private async Task StartCapture()
    {
        if (closing || process != null) return;
        try
        {
            string destination = OutputFolder();
            string root = game.Text.Trim();
            if (root.Length == 0 || !Directory.Exists(Path.Combine(root, "content", "tracks")))
                throw new ArgumentException("Select the Assetto Corsa folder containing content\\tracks.");
            SavePreferences(destination);
            status.Text = "Connecting to Assetto Corsa...";
            saved.Text = "No completed runs saved this session.";
            saved.ForeColor = RecorderTheme.Secondary;
            runs = 0;
            count.Text = "0";
            lastTime.Text = "\u2014";
            unsaved = null;
            process = Program.Backend(Receive, Receive, root, destination, EncodedContext());
            SetRecording(true);
            live.Start();
            await Task.Run(() => process.WaitForExit());
            status.Text = process.ExitCode == 0 ? "Stopped" : "Recorder stopped. Check the activity below.";
        }
        catch (Exception error)
        {
            status.Text = "Cannot start recording";
            Note(error.Message);
        }
        finally
        {
            live.Stop();
            if (process != null) process.Dispose();
            process = null;
            SetRecording(false);
            if (closing) Close();
        }
    }

    private async void RequestStop()
    {
        if (stopping || process == null) return;
        stopping = true;
        toggle.SetCaptureState(true, true);
        status.Text = "Stopping and finishing pending saves...";
        SyncOverlay();
        live.Stop();
        var child = process;
        try
        {
            child.StandardInput.BaseStream.WriteByte(1);
            child.StandardInput.BaseStream.Flush();
        }
        catch (IOException error) { Note(error.Message); }
        // Even a disk operation stuck inside the OS must leave the driver a choice.
        while (process == child)
        {
            await Task.Delay(4000);
            if (process != child || child.HasExited) return;
            string pending = unsaved ?? "The current run and queued saves have not been confirmed.";
            var choice = MessageBox.Show(this, pending + "\n\nForce exit? Unsaved data in memory will be lost." +
                "\nChoose No to keep waiting. Staged files remain on disk.", "Pending recordings",
                MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2);
            if (process != child || choice != DialogResult.Yes) continue;
            try
            {
                child.StandardInput.Close();
                await Task.Delay(2600);
                if (process == child && !child.HasExited) child.Kill();
                return;
            }
            catch (Exception error) { Note(error.Message); }
        }
    }

    private async void WaitForReview()
    {
        if (watchingReview) return;
        watchingReview = true;
        while (!IsDisposed && review.Busy)
        {
            await Task.Delay(4000);
            if (IsDisposed || !review.Busy) return;
            if (MessageBox.Show(this, "An interrupted run is still being exported. Force exit?\n" +
                "Choose No to keep waiting. An unfinished export keeps its local review file.",
                "Pending review", MessageBoxButtons.YesNo, MessageBoxIcon.Warning,
                MessageBoxDefaultButton.Button2) == DialogResult.Yes)
            {
                leaveReview = true;
                if (!IsDisposed) Close();
                return;
            }
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (process != null || (review.Busy && !leaveReview))
        {
            e.Cancel = true;
            closing = true;
            if (process != null) RequestStop();
            else WaitForReview();
        }
        base.OnFormClosing(e);
    }
}
