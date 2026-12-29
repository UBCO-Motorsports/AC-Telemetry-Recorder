using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

// A review file contains one JSON line and the exact partial CSV. Keep the only
// copy until the driver explicitly discards it or an export has finished.
internal sealed class RunReview : Panel
{
    private readonly string folder = Path.Combine(Program.Home, "direct-review");
    private readonly Queue<string> pending = new Queue<string>();
    private readonly HashSet<string> queued = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    private readonly Action<string> note;
    private readonly Label question = RecorderTheme.Caption("", 11, Color.White);
    private readonly Label detail = RecorderTheme.Caption("", 10, RecorderTheme.Secondary);
    private readonly Button keep = ActionButton("Keep run", RecorderTheme.Accent, RecorderTheme.Background);
    private readonly Button discard = ActionButton("Discard", RecorderTheme.Input, Color.White);
    internal bool Busy { get; private set; }
    internal event Action Finished;

    internal RunReview(Action<string> note)
    {
        this.note = note;
        Dock = DockStyle.Top;
        Height = 58;
        Width = 800;
        Visible = false;
        BackColor = RecorderTheme.Input;
        question.SetBounds(16, 5, 518, 24);
        detail.SetBounds(16, 28, 518, 24);
        question.Anchor = detail.Anchor = AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Top;
        keep.SetBounds(548, 11, 114, 36);
        discard.SetBounds(672, 11, 112, 36);
        keep.Anchor = discard.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        keep.Click += async (s, e) => await Decide(true);
        discard.Click += async (s, e) => await Decide(false);
        Controls.AddRange(new Control[] { question, detail, keep, discard });
    }

    private static Button ActionButton(string title, Color background, Color ink)
    {
        var button = new Button { Text = title, BackColor = background, ForeColor = ink,
            Font = RecorderTheme.Bold(10), FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
        button.FlatAppearance.BorderColor = RecorderTheme.Edge;
        return button;
    }

    internal void Restore()
    {
        try
        {
            if (!Directory.Exists(folder)) return;
            foreach (string file in Directory.GetFiles(folder, "*.review").OrderBy(File.GetCreationTimeUtc))
                Enqueue(Path.GetFileNameWithoutExtension(file));
            ShowNext();
        }
        catch (Exception error) { note("Could not check unfinished runs. " + error.Message); }
    }

    internal void Add(string id)
    {
        Enqueue(id);
        if (!Busy) ShowNext();
    }

    private void Enqueue(string id)
    {
        Guid parsed;
        if (!Guid.TryParseExact(id, "N", out parsed)) return;
        string path = Path.Combine(folder, id + ".review");
        if (!File.Exists(path) || !queued.Add(path)) return;
        pending.Enqueue(path);
    }

    private string RemoveFirst()
    {
        string path = pending.Dequeue();
        queued.Remove(path);
        return path;
    }

    private static Dictionary<string, string> ReadHeader(Stream input)
    {
        // Avoid a buffered reader consuming the first CSV rows before CopyTo.
        using (var bytes = new MemoryStream())
        {
            int value;
            while ((value = input.ReadByte()) != '\n')
            {
                if (value < 0 || bytes.Length >= 65536) throw new InvalidDataException("Missing review header.");
                bytes.WriteByte((byte)value);
            }
            if (input.Position >= input.Length) throw new InvalidDataException("Missing telemetry.");
            return Program.Paths(Encoding.UTF8.GetString(bytes.ToArray()));
        }
    }

    private void ShowNext()
    {
        while (pending.Count > 0)
        {
            try
            {
                using (var file = File.OpenRead(pending.Peek()))
                {
                    var info = ReadHeader(file);
                    var start = DateTimeOffset.Parse(info["started"], CultureInfo.InvariantCulture).LocalDateTime;
                    question.Text = info["reason"] + " Keep this run?";
                    detail.Text = string.Format("{0}   |   {1:MMM d, HH:mm:ss}   |   {2}   |   {3} pending",
                        info["track"], start, info["duration"], pending.Count);
                }
                Visible = true;
                return;
            }
            catch (Exception error)
            {
                // Leave unrecognized or locked files untouched. Other attempts remain reviewable.
                note("Could not read unfinished run " + RemoveFirst() + ". " + error.Message);
            }
        }
        Visible = false;
    }

    internal static string Resolve(string path, bool save)
    {
        string destination = null;
        if (save)
        {
            using (var input = File.OpenRead(path))
            {
                var info = ReadHeader(input);
                string root = info["destination"];
                if (!Path.IsPathRooted(root)) throw new InvalidDataException("Missing recordings folder.");
                string directory = Directory.CreateDirectory(Path.Combine(root, "Incomplete")).FullName;
                string id = Path.GetFileNameWithoutExtension(path);
                destination = Path.Combine(directory, "AC_" + id + ".partial.csv");
                string temporary = Path.Combine(directory, Guid.NewGuid().ToString("N") + ".tmp");
                try
                {
                    using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write))
                    {
                        input.CopyTo(output);
                        output.Flush(true);
                    }
                    File.Move(temporary, destination);
                }
                finally { if (File.Exists(temporary)) File.Delete(temporary); }
            }
        }
        File.Delete(path);
        return destination;
    }

    private async Task Decide(bool save)
    {
        if (Busy || pending.Count == 0) return;
        Busy = true;
        keep.Enabled = discard.Enabled = false;
        string path = pending.Peek();
        string reason = question.Text;
        try
        {
            string destination = await Task.Run(() => Resolve(path, save));
            RemoveFirst();
            if (IsDisposed) return;
            note(save ? "Kept incomplete run: " + destination : "Discarded unfinished run.");
            ShowNext();
        }
        catch (Exception error)
        {
            if (IsDisposed) return;
            question.Text = reason;
            detail.Text = "Still pending. Check folder access and try again.";
            note("Could not finish review. " + error.Message);
        }
        finally
        {
            Busy = false;
            if (!IsDisposed) keep.Enabled = discard.Enabled = true;
            if (Finished != null) Finished();
        }
    }
}
