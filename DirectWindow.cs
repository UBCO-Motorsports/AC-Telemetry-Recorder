using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class DirectWindow : Form
{
    private readonly TextBox game = new TextBox(), output = new TextBox(), log = new TextBox();
    private readonly Button start = new Button(), stop = new Button(), open = new Button(), viewer = new Button();
    private readonly CheckBox correction = new CheckBox();
    private readonly Label status = new Label(), saved = new Label();
    private readonly Panel options = new Panel();
    private readonly string preferences = Path.Combine(Program.Home, "direct-settings.json");
    private Process process;
    private bool closing;

    internal DirectWindow()
    {
        Text = Program.AppName + " | Direct capture pilot";
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(690, 496);
        MaximizeBox = false;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        Controls.Add(new Label { Text = "Assetto Corsa   /   Practice", AutoSize = true,
            Font = new Font("Segoe UI", 17, FontStyle.Bold), Location = new Point(19, 14) });
        status.SetBounds(22, 57, 644, 44);
        status.Text = "Stopped. Start before crossing the line.";
        status.AccessibleName = "Feed status";
        options.SetBounds(22, 104, 646, 118);
        AddFolder("Game folder", game, 0);
        AddFolder("Recordings", output, 38);
        correction.SetBounds(0, 78, 644, 30);
        correction.Text = "Use the installed Michigan 18 profile for gate timing and distance";
        correction.Checked = true;

        start.Text = "Start recording";
        stop.Text = "Stop";
        open.Text = "Open recordings";
        viewer.Text = "Open in Telemetry Viewer";
        start.SetBounds(22, 230, 150, 35);
        stop.SetBounds(180, 230, 100, 35);
        viewer.SetBounds(288, 230, 206, 35);
        viewer.Enabled = false;
        open.SetBounds(502, 230, 166, 35);
        stop.Enabled = false;
        start.Click += async (sender, args) => await StartCapture();
        stop.Click += (sender, args) => RequestStop();
        open.Click += (sender, args) =>
        {
            try { Process.Start(new ProcessStartInfo(OutputFolder()) { UseShellExecute = true }); }
            catch (Exception error) { Note(error.Message); }
        };
        viewer.Click += (sender, args) =>
        {
            try { Program.OpenViewer(); }
            catch (Exception error)
            {
                Note(error.Message);
                saved.Text = "Saved run kept. " + error.Message;
            }
        };
        saved.SetBounds(22, 282, 644, 48);
        saved.AutoEllipsis = true;
        saved.Text = "No completed runs saved this session.";
        log.SetBounds(22, 336, 646, 138);
        log.Multiline = log.ReadOnly = true;
        log.ScrollBars = ScrollBars.Vertical;
        log.AccessibleName = "Recorder activity";
        options.Controls.Add(correction);
        Controls.AddRange(new Control[] { status, options, start, stop, viewer, open, saved, log });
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
                if (source == preferences && paths.ContainsKey("mode"))
                    correction.Checked = paths["mode"] == "correct";
            }
        }
        catch (Exception error) { Note("Check the folder choices. " + error.Message); }
    }

    private void AddFolder(string name, TextBox field, int top)
    {
        var label = new Label { Text = name };
        label.SetBounds(0, top + 4, 110, 26);
        field.SetBounds(113, top, 435, 28);
        field.AccessibleName = name;
        var browse = new Button { Text = "Browse..." };
        browse.SetBounds(555, top - 1, 90, 29);
        browse.Click += (sender, args) =>
        {
            using (var picker = new FolderBrowserDialog { Description = name, SelectedPath = field.Text })
                if (picker.ShowDialog(this) == DialogResult.OK) field.Text = picker.SelectedPath;
        };
        options.Controls.AddRange(new Control[] { label, field, browse });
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
                if (item["event"] == "saved")
                {
                    saved.Text = "Saved: " + text;
                    viewer.Enabled = true;
                    Note(saved.Text);
                }
                else
                {
                    if (item["event"] == "status" && stop.Enabled) status.Text = text;
                    if (item["event"] == "error") saved.Text = "Save pending. See activity below.";
                    if (log.Lines.Length == 0 || !log.Text.EndsWith(text + Environment.NewLine)) Note(text);
                }
            }
            catch (Exception) { Note(line); }
        }));
    }

    private async Task StartCapture()
    {
        if (process != null) return;
        try
        {
            string destination = OutputFolder();
            string mode = correction.Checked ? "correct" : "native";
            string root = game.Text.Trim();
            if (correction.Checked && root.Length > 0 && !Directory.Exists(Path.Combine(root, "content", "tracks")))
                throw new ArgumentException("Select the Assetto Corsa folder containing content\\tracks.");
            var config = new { game = root, recordings_dir = destination, mode = mode };
            File.WriteAllText(preferences, new JavaScriptSerializer().Serialize(config));
            options.Enabled = start.Enabled = false;
            status.Text = "Connecting to Assetto Corsa...";
            saved.Text = "No completed runs saved this session.";
            process = Program.Backend(Receive, Receive, root, destination, mode);
            stop.Enabled = true;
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
            if (process != null) process.Dispose();
            process = null;
            stop.Enabled = false;
            options.Enabled = start.Enabled = true;
            if (closing) Close();
        }
    }

    private void RequestStop()
    {
        if (!stop.Enabled || process == null) return;
        status.Text = "Stopping and finishing pending saves...";
        stop.Enabled = false;
        try { process.StandardInput.Close(); }
        catch (IOException error) { Note(error.Message); }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (process != null)
        {
            e.Cancel = true;
            closing = true;
            RequestStop();
        }
        base.OnFormClosing(e);
    }
}
