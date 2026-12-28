using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle(Program.AppName)]
[assembly: AssemblyProduct(Program.AppName)]

internal static class Program
{
    internal const string AppName = "AC Telemetry Recorder";
    internal static readonly string Home = Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.LocalApplicationData), "UBCO Motorsports", "Michigan Telemetry");
    internal static readonly string Settings = Path.Combine(Home, "settings.json");
    internal static readonly string StopRequest = Path.Combine(Home, "stop-recording");
    internal static readonly string PauseRequest = Path.Combine(Home, "pause-recording");
    private static string payloadDirectory;

    [STAThread]
    private static void Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
#if DIRECT_PILOT
        bool record = true;
#else
        bool record = args.SequenceEqual(new[] {"--record"});
#endif
        bool created;
        using (new Mutex(true, @"Local\UBCO-Michigan-Telemetry-" + (record ? "Recording" : "Setup"), out created))
        {
            if (!created)
            {
                MessageBox.Show(record ? "Recording is already open. Check its status window."
                                       : "The setup window is already open.", AppName);
                return;
            }
            try
            {
                Extract();
#if DIRECT_PILOT
                using (Icon icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath))
                    Application.Run(new DirectWindow { Icon = icon });
#else
                if (record && !File.Exists(Settings))
                    throw new InvalidOperationException("Run the AC Telemetry Recorder installer first.");
                using (Icon icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath))
                {
                    if (record)
                    {
                        Application.Run(new RecordingWindow { Icon = icon });
                        return;
                    }

                    bool setupComplete;
                    using (var setup = new SetupWindow { Icon = icon })
                        setupComplete = setup.ShowDialog() == DialogResult.OK;
                    if (setupComplete)
                        Application.Run(new SetupCompleteWindow { Icon = icon });
                }
#endif
            }
            catch (Exception error)
            {
                MessageBox.Show(error.Message, AppName, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }
    }

    private static void Extract()
    {
        Directory.CreateDirectory(Home);
        using (Stream payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("michigan.zip"))
        using (SHA256 sha = SHA256.Create())
        {
            string version = BitConverter.ToString(sha.ComputeHash(payload)).Replace("-", "").Substring(0, 24);
            payloadDirectory = Path.Combine(Home, "payload-" + version);
            if (Directory.Exists(payloadDirectory))
                return;
            payload.Position = 0;
            string staging = payloadDirectory + "-" + Guid.NewGuid().ToString("N");
            Directory.CreateDirectory(staging);
            try
            {
                using (ZipArchive archive = new ZipArchive(payload))
                {
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string target = Path.GetFullPath(Path.Combine(staging, entry.FullName));
                        if (!target.StartsWith(staging + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException("The installer has an invalid bundled path.");
                        if (entry.Name.Length == 0)
                            continue;
                        Directory.CreateDirectory(Path.GetDirectoryName(target));
                        entry.ExtractToFile(target);
                    }
                }
                try { Directory.Move(staging, payloadDirectory); }
                catch (IOException) { if (!Directory.Exists(payloadDirectory)) throw; }
            }
            finally
            {
                if (Directory.Exists(staging))
                    Directory.Delete(staging, true);
            }
        }
    }

    private static string Quote(string value)
    {
        if (value.Contains("\""))
            throw new ArgumentException("A folder path contains a quote.");
        int backslashes = value.Length - value.TrimEnd('\\').Length;
        return "\"" + value + new string('\\', backslashes) + "\"";
    }

    internal static Process Backend(Action<string> output, Action<string> errors, params string[] arguments)
    {
        string python = Path.Combine(payloadDirectory, "python", "python.exe");
#if DIRECT_PILOT
        string script = Path.Combine(payloadDirectory, "direct_recorder.py");
#else
        string script = Path.Combine(payloadDirectory, "install_telemetry.py");
#endif
        var options = new ProcessStartInfo(python, "-I -B -u " + Quote(script) + " " +
                                           string.Join(" ", arguments.Select(Quote)));
        options.UseShellExecute = false;
        options.CreateNoWindow = true;
#if DIRECT_PILOT
        options.RedirectStandardInput = true;
#endif
        options.RedirectStandardOutput = options.RedirectStandardError = true;
        options.StandardOutputEncoding = options.StandardErrorEncoding = Encoding.UTF8;
        options.EnvironmentVariables["MICHIGAN_APP_DIR"] = Home;
        var process = new Process { StartInfo = options };
        process.OutputDataReceived += (sender, args) => { if (args.Data != null) output(args.Data); };
        process.ErrorDataReceived += (sender, args) => { if (args.Data != null) errors(args.Data); };
        process.Start();
        process.BeginOutputReadLine();
        process.BeginErrorReadLine();
        return process;
    }

    internal static async Task<string> Run(params string[] args)
    {
        var output = new StringBuilder();
        var errors = new StringBuilder();
        using (Process process = Backend(line => output.AppendLine(line), line => errors.AppendLine(line), args))
        {
            await Task.Run(() => process.WaitForExit());
            if (process.ExitCode != 0)
                throw new InvalidOperationException(errors.Length == 0 ? "Michigan setup could not finish." : errors.ToString().Trim());
            return output.ToString().Trim();
        }
    }

    internal static Dictionary<string, string> Paths(string json)
    {
        var input = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
        return input.Where(item => item.Value is string).ToDictionary(item => item.Key, item => (string)item.Value);
    }

    private static string DesktopLink(string name)
    {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), name + ".lnk");
    }

    private static string InstalledExecutable { get { return Path.Combine(Home, "Michigan Telemetry.exe"); } }

    internal static void WriteShortcut()
    {
        string source = Application.ExecutablePath;
        string installed = InstalledExecutable;
        if (!string.Equals(source, installed, StringComparison.OrdinalIgnoreCase))
        {
            string pending = installed + "." + Guid.NewGuid().ToString("N");
            try
            {
                File.Copy(source, pending);
                if (File.Exists(installed))
                    File.Replace(pending, installed, null);
                else
                    File.Move(pending, installed);
            }
            finally { File.Delete(pending); }
        }
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        dynamic shell = Activator.CreateInstance(shellType);
        dynamic link = shell.CreateShortcut(DesktopLink(AppName));
        link.TargetPath = installed;
        link.IconLocation = installed + ",0";
        link.Arguments = "--record";
        link.WorkingDirectory = Home;
        link.Description = "Open Telemetry Tool and wait for Michigan 18 Practice.";
        link.Save();
        DeleteOwnedShortcut(shell, DesktopLink("Record Michigan Runs"));
    }

    internal static void RemoveShortcuts()
    {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        DeleteOwnedShortcut(shell, DesktopLink(AppName));
        DeleteOwnedShortcut(shell, DesktopLink("Record Michigan Runs"));
    }

    private static void DeleteOwnedShortcut(dynamic shell, string path)
    {
        if (!File.Exists(path))
            return;
        dynamic link = shell.CreateShortcut(path);
        if (string.Equals((string)link.TargetPath, InstalledExecutable, StringComparison.OrdinalIgnoreCase)
            && (string)link.Arguments == "--record")
            File.Delete(path);
    }

    internal static void StartRecorder()
    {
        Process.Start(new ProcessStartInfo(InstalledExecutable, "--record")
        {
            WorkingDirectory = Home,
            UseShellExecute = false
        });
    }

    private static string RecordingsDirectory()
    {
        if (!File.Exists(Settings))
            throw new InvalidOperationException("Finish setup to choose a recordings folder.");
        return Paths(File.ReadAllText(Settings))["recordings_dir"];
    }

    internal static void OpenRecordings()
    {
        string folder = RecordingsDirectory();
        Directory.CreateDirectory(folder);
        Process.Start(new ProcessStartInfo(folder) { UseShellExecute = true });
    }

    internal static string ViewerPath = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "Programs", "AC Telemetry Viewer", "AC Telemetry Viewer.exe");

    internal static void OpenViewer()
    {
        if (!File.Exists(ViewerPath))
            throw new FileNotFoundException(
                "AC Telemetry Viewer is not installed. Install it from the AC Telemetry Viewer Windows installer, " +
                "then choose Open in Telemetry Viewer again. Your saved run is kept in the recordings folder.");
        // The Viewer is single-instance. A second launch focuses the open window and refreshes the latest run.
        Process.Start(new ProcessStartInfo(ViewerPath)
        {
            WorkingDirectory = Path.GetDirectoryName(ViewerPath),
            UseShellExecute = true
        });
    }

    internal static void OpenRun(string filename)
    {
        if (string.IsNullOrEmpty(filename) || Path.GetFileName(filename) != filename ||
            !string.Equals(Path.GetExtension(filename), ".csv", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("The saved run filename is invalid.");
        string path = Path.Combine(RecordingsDirectory(), filename);
        if (!File.Exists(path))
            throw new FileNotFoundException("The saved run was moved or deleted. Open the recordings folder to find other runs.");
        Process.Start(new ProcessStartInfo(path) { UseShellExecute = true });
    }
}

internal sealed class SetupWindow : Form
{
    private readonly TextBox game = new TextBox(), tool = new TextBox(), recordings = new TextBox();
    private readonly Label status = new Label();
    private readonly Button install = new Button(), undo = new Button(), useDefaultRecordings = new Button();
    private string defaultRecordingsPath;
    private bool busy;
    private bool completed;

    internal SetupWindow()
    {
        Text = "Set Up " + Program.AppName;
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(675, 474);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        Font = new Font("Segoe UI", 10);
        Controls.Add(new Label { Text = Text, AutoSize = true, Font = new Font("Segoe UI", 18, FontStyle.Bold),
                                 Location = new Point(22, 19) });
        Controls.Add(new Label { Text = "Close Assetto Corsa and Telemetry Tool. Confirm the folders below.",
                                 AutoSize = true, Location = new Point(24, 60) });
        AddFolder("Assetto Corsa", game, 92,
                  "Game folder (folder that conatins acs.exe)" + Environment.NewLine +
                  @"(eg. Program File\(x86)\Steam\steamapps\common\assettocorsa)");
        AddFolder("Telemetry Tool", tool, 186,
                  "Telemetry Tool Folder (folder containg Telemetry.jar)" + Environment.NewLine +
                  @"(eg. \AC-Tools\Telemetry Tool)");
        AddFolder("Recordings", recordings, 280,
                  "Folder where CSV files from future runs will be saved" + Environment.NewLine +
                  @"(default is \Documents\Michigan Telemetry Recordings)");
        status.SetBounds(24, 375, 625, 45);
        Controls.Add(status);
        ButtonAction(install, "Set Up", 24, async () => await Install());
        ButtonAction(undo, "Undo Setup", 133, async () => await Undo());
        RecorderTheme.Apply(this, install);
        AcceptButton = install;
        Shown += async (sender, args) => await Perform(async () =>
        {
            status.Text = "Checking for installed folders…";
            var paths = Program.Paths(await Program.Run("discover"));
            game.Text = paths["game"];
            tool.Text = paths["tool"];
            recordings.Text = paths["recordings_dir"];
            defaultRecordingsPath = paths["default_recordings_dir"];
            status.Text = "Use Browse if a folder is blank or needs to be changed.";
        });
    }

    private void AddFolder(string label, TextBox field, int y, string description)
    {
        bool isRecordings = field == recordings;
        int browseLeft = isRecordings ? 464 : 558;
        Controls.Add(new Label { Text = label, AutoSize = true, Location = new Point(24, y) });
        field.SetBounds(24, y + 21, browseLeft - 34, 27);
        field.AccessibleName = label;
        field.AccessibleDescription = description;
        Controls.Add(field);
        var help = new Label { Text = description, ForeColor = SystemColors.GrayText, UseMnemonic = false };
        help.SetBounds(24, y + 49, 627, 44);
        Controls.Add(help);
        var browse = new Button { Text = "Browse…" };
        browse.SetBounds(browseLeft, y + 20, 93, 29);
        browse.Click += (sender, args) =>
        {
            using (var picker = new FolderBrowserDialog { Description = "Choose " + label, SelectedPath = field.Text,
                                                         ShowNewFolderButton = isRecordings })
                if (picker.ShowDialog(this) == DialogResult.OK)
                    field.Text = picker.SelectedPath;
        };
        Controls.Add(browse);
        if (isRecordings)
        {
            useDefaultRecordings.Text = "Default";
            useDefaultRecordings.AccessibleDescription = "Restore the default recordings folder.";
            useDefaultRecordings.SetBounds(565, y + 20, 86, 29);
            useDefaultRecordings.Enabled = false;
            useDefaultRecordings.Click += (sender, args) => recordings.Text = defaultRecordingsPath;
            Controls.Add(useDefaultRecordings);
        }
    }

    private void ButtonAction(Button button, string title, int x, Func<Task> action)
    {
        button.Text = title;
        button.SetBounds(x, 428, 101, 31);
        button.Click += async (sender, args) => await Perform(action);
        Controls.Add(button);
    }

    private async Task Perform(Func<Task> action)
    {
        busy = true;
        var inputs = Controls.Cast<Control>().Where(item => item is Button || item is TextBox).ToArray();
        foreach (Control item in inputs)
            item.Enabled = false;
        try { await action(); }
        catch (Exception error)
        {
            status.Text = "Setup needs attention.";
            MessageBox.Show(this, error.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            foreach (Control item in inputs)
                item.Enabled = true;
            undo.Enabled = File.Exists(Program.Settings);
            useDefaultRecordings.Enabled = !string.IsNullOrEmpty(defaultRecordingsPath);
            busy = false;
        }
        if (completed)
            DialogResult = DialogResult.OK;
    }

    private async Task Install()
    {
        foreach (TextBox field in new[] {game, tool, recordings})
            if (field.Text.Length < 3 || !Path.IsPathRooted(field.Text) || field.Text[1] != ':')
                throw new InvalidOperationException("Use Browse to choose each folder on a local drive.");
        status.Text = "Checking the installed track, recorder and plugin…";
        string state = await Program.Run("check", "--ac", game.Text, "--tool", tool.Text);
        if (state == "legacy" && MessageBox.Show(this,
            "Setup found an older Michigan telemetry patch. It changes how your position and distance " +
            "along the course are reported in Assetto Corsa.\r\n\r\n" +
            "Click OK to back up the old patch and install the telemetry patch for Michigan 18.\r\n\r\n" +
            "To restore the old patch later, reopen this installer and choose Undo Setup.", "Update Michigan Telemetry",
            MessageBoxButtons.OKCancel, MessageBoxIcon.Information) != DialogResult.OK)
        {
            status.Text = "Setup paused.";
            return;
        }
        status.Text = "Installing the correction and creating your shortcut…";
        await Program.Run("install", "--ac", game.Text, "--tool", tool.Text, "--recordings", recordings.Text);
        Program.WriteShortcut();
        completed = true;
    }

    private async Task Undo()
    {
        if (MessageBox.Show(this, "Restore the previous telemetry files and settings? Saved runs will stay in the recordings folder.",
                           Text, MessageBoxButtons.OKCancel) != DialogResult.OK)
            return;
        status.Text = await Program.Run("rollback");
        Program.RemoveShortcuts();
    }

    protected override void OnFormClosing(FormClosingEventArgs args)
    {
        args.Cancel = busy;
        base.OnFormClosing(args);
    }
}

internal sealed class SetupCompleteWindow : Form
{
    internal SetupCompleteWindow()
    {
        Text = Program.AppName + " Setup Complete";
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(500, 165);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        Font = new Font("Segoe UI", 10);

        Controls.Add(new Label { Text = "Setup complete", AutoSize = true,
                                 Font = new Font("Segoe UI", 18, FontStyle.Bold), Location = new Point(22, 18) });
        var message = new Label { Text = "Start the recorder now or open AC Telemetry Recorder from your desktop before driving." };
        message.SetBounds(24, 62, 452, 42);
        Controls.Add(message);

        var launch = new Button { Text = "Start Recorder" };
        launch.SetBounds(24, 114, 130, 31);
        launch.Click += (sender, args) =>
        {
            try
            {
                Program.StartRecorder();
                Close();
            }
            catch (Exception error) { MessageBox.Show(this, error.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error); }
        };
        Controls.Add(launch);

        var folder = new Button { Text = "Open Recordings Folder" };
        folder.SetBounds(164, 114, 191, 31);
        folder.Click += (sender, args) =>
        {
            try { Program.OpenRecordings(); }
            catch (Exception error) { MessageBox.Show(this, error.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error); }
        };
        Controls.Add(folder);

        var close = new Button { Text = "Close" };
        close.SetBounds(365, 114, 86, 31);
        close.Click += (sender, args) => Close();
        Controls.Add(close);
        RecorderTheme.Apply(this, launch);
        AcceptButton = launch;
        CancelButton = close;
    }
}

internal sealed class RecordingWindow : Form
{
    private readonly TextBox log = new TextBox();
    private readonly Button start = new Button(), stop = new Button();
    private readonly Label status = new Label(), lastRun = new Label(), lastFile = new Label();
    private readonly Button openLast = new Button(), viewer = new Button();
    private readonly System.Windows.Forms.Timer savedNotice = new System.Windows.Forms.Timer { Interval = 4000 };
    private string currentStatus = "Starting Telemetry Tool";
    private string lastFilename;
    private Process process;
    private bool closing;

    internal RecordingWindow()
    {
        Text = Program.AppName;
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(655, 392);
        MinimumSize = new Size(550, 400);
        Font = new Font("Segoe UI", 10);
        Controls.Add(new Label { Text = "Michigan 18 • Practice", AutoSize = true,
                                 Font = new Font("Segoe UI", 16, FontStyle.Bold), Location = new Point(20, 17) });
        status.Font = new Font("Segoe UI", 12, FontStyle.Bold);
        status.SetBounds(23, 58, 609, 27);
        status.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
        status.AccessibleName = "Recorder status";
        status.Text = currentStatus;
        Controls.Add(status);
        savedNotice.Tick += (sender, args) =>
        {
            savedNotice.Stop();
            status.Text = currentStatus;
        };

        log.Multiline = log.ReadOnly = true;
        log.ScrollBars = ScrollBars.Vertical;
        log.SetBounds(23, 92, 609, 175);
        log.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom;
        Controls.Add(log);
        lastRun.Text = "Last saved run: none yet";
        lastRun.SetBounds(23, 279, 305, 24);
        lastRun.Anchor = AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
        Controls.Add(lastRun);
        lastFile.AutoEllipsis = true;
        lastFile.SetBounds(23, 305, 305, 25);
        lastFile.Anchor = AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
        Controls.Add(lastFile);
        viewer.Text = "Open in Telemetry Viewer";
        viewer.AccessibleName = "Open in Telemetry Viewer";
        viewer.Enabled = false;
        viewer.SetBounds(339, 284, 203, 31);
        viewer.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
        viewer.Click += (sender, args) =>
        {
            try { Program.OpenViewer(); }
            catch (Exception error) { Add("Saved run kept. " + error.Message); }
        };
        Controls.Add(viewer);
        openLast.Text = "Open";
        openLast.AccessibleName = "Open last saved run";
        openLast.Enabled = false;
        openLast.SetBounds(548, 284, 84, 31);
        openLast.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
        openLast.Click += (sender, args) =>
        {
            try { Program.OpenRun(lastFilename); }
            catch (Exception error) { Add(error.Message); }
        };
        Controls.Add(openLast);

        var folder = new Button { Text = "Open Recordings Folder" };
        folder.SetBounds(23, 341, 184, 31);
        folder.Anchor = AnchorStyles.Left | AnchorStyles.Bottom;
        folder.Click += (sender, args) =>
        {
            try { Program.OpenRecordings(); }
            catch (Exception error) { Add(error.Message); }
        };
        Controls.Add(folder);
        start.Text = "Start Recording";
        start.SetBounds(217, 341, 139, 31);
        start.Anchor = AnchorStyles.Left | AnchorStyles.Bottom;
        start.Click += async (sender, args) => await StartRecording();
        Controls.Add(start);
        stop.Text = "Stop Recording";
        stop.SetBounds(366, 341, 139, 31);
        stop.Anchor = AnchorStyles.Left | AnchorStyles.Bottom;
        stop.Enabled = false;
        stop.Click += (sender, args) =>
        {
            try
            {
                File.WriteAllText(Program.PauseRequest, "");
                stop.Enabled = false;
                UpdateStatus("Stopping");
                Add("Stopping recording...");
            }
            catch (Exception error) { Add(error.Message); }
        };
        Controls.Add(stop);
        RecorderTheme.Apply(this, start);
        Shown += async (sender, args) => await StartRecording();
    }

    private async Task StartRecording()
    {
        if (process != null)
        {
            try
            {
                File.Delete(Program.PauseRequest);
                UpdateStatus("Waiting for Practice");
                start.Enabled = false;
                stop.Enabled = true;
            }
            catch (Exception error) { Add(error.Message); }
            return;
        }

        start.Enabled = false;
        try
        {
            UpdateStatus("Starting Telemetry Tool");
            File.Delete(Program.StopRequest);
            File.Delete(Program.PauseRequest);
            process = Program.Backend(FromBackend, FromBackend, "record");
            stop.Enabled = true;
            await Task.Run(() => process.WaitForExit());
            if (!closing && process.ExitCode != 0)
                UpdateStatus("Needs attention");
        }
        catch (Exception error)
        {
            UpdateStatus("Needs attention");
            Add(error.Message);
        }
        finally
        {
            if (process != null)
                process.Dispose();
            process = null;
            stop.Enabled = false;
            if (closing)
                Close();
            else
                start.Enabled = true;
        }
    }

    private void FromBackend(string line)
    {
        if (!IsDisposed && IsHandleCreated)
            BeginInvoke((Action)(() =>
            {
                const string statusPrefix = "@recorder:status:";
                const string savedPrefix = "@recorder:saved:";
                const string lastPrefix = "@recorder:last:";
                if (line == "@recorder:paused")
                {
                    if (!closing)
                    {
                        UpdateStatus("Stopped");
                        stop.Enabled = false;
                        start.Enabled = true;
                    }
                }
                else if (line.StartsWith(statusPrefix, StringComparison.Ordinal))
                {
                    if (!closing && stop.Enabled)
                        UpdateStatus(line.Substring(statusPrefix.Length));
                }
                else if (line.StartsWith(savedPrefix, StringComparison.Ordinal))
                    ShowSavedRun(line.Substring(savedPrefix.Length), true);
                else if (line.StartsWith(lastPrefix, StringComparison.Ordinal))
                    ShowSavedRun(line.Substring(lastPrefix.Length), false);
                else
                    Add(line);
            }));
    }

    private void Add(string line)
    {
        log.AppendText(line + Environment.NewLine);
    }

    private void UpdateStatus(string value)
    {
        currentStatus = value;
        if (!savedNotice.Enabled)
            status.Text = value;
    }

    private void ShowSavedRun(string json, bool justSaved)
    {
        var details = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
        DateTimeOffset savedAt;
        if (!DateTimeOffset.TryParse((string)details["saved_at_utc"], CultureInfo.InvariantCulture,
                                     DateTimeStyles.None, out savedAt))
            return;
        var duration = Convert.ToDouble(details["lap_time_s"], CultureInfo.InvariantCulture);
        lastFilename = (string)details["csv"];
        lastRun.Text = string.Format("Last saved run: {0:F3} s   {1:g}", duration, savedAt.ToLocalTime());
        lastFile.Text = lastFilename;
        openLast.Enabled = true;
        if (justSaved)
        {
            viewer.Enabled = true;
            status.Text = "Run saved";
            savedNotice.Stop();
            savedNotice.Start();
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
            savedNotice.Dispose();
        base.Dispose(disposing);
    }

    protected override void OnFormClosing(FormClosingEventArgs args)
    {
        if (process != null)
        {
            args.Cancel = true;
            try
            {
                File.WriteAllText(Program.StopRequest, "");
                closing = true;
                start.Enabled = stop.Enabled = false;
            }
            catch (Exception error) { Add(error.Message); }
        }
        base.OnFormClosing(args);
    }
}
