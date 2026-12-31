using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Security.Cryptography;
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
    private readonly Button cleanup = ActionButton("Cleanup", RecorderTheme.Input, Color.White);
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
        question.SetBounds(16, 5, 406, 24);
        detail.SetBounds(16, 28, 406, 24);
        question.Anchor = detail.Anchor = AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Top;
        cleanup.SetBounds(434, 11, 104, 36);
        cleanup.Click += (s, e) => ShowCleanup();
        keep.SetBounds(548, 11, 114, 36);
        discard.SetBounds(672, 11, 112, 36);
        cleanup.Anchor = keep.Anchor = discard.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        keep.Click += async (s, e) => await Decide(true);
        discard.Click += async (s, e) => await Decide(false);
        Controls.AddRange(new Control[] { question, detail, cleanup, keep, discard });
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

    internal long PendingBytes()
    {
        long total = 0;
        foreach (var path in pending)
        {
            var info = new FileInfo(path);
            if (info.Exists) total += info.Length;
        }
        return total;
    }

    private void ShowCleanup()
    {
        if (Busy || pending.Count == 0) return;
        try
        {
            using (var form = new Form { Text = "Pending interrupted runs", ClientSize = new Size(650, 320),
                StartPosition = FormStartPosition.CenterParent, Font = Font, MinimizeBox = false, MaximizeBox = false })
            {
                var list = new ListBox { Dock = DockStyle.Fill, HorizontalScrollbar = true, AccessibleName = "Pending runs" };
                var action = new Button { Text = "Discard selected run...", Dock = DockStyle.Bottom, Height = 36 };
                var total = new Label { Text = string.Format("{0:N0} bytes pending. Select one run to discard.", PendingBytes()),
                    Height = 30, Dock = DockStyle.Top };
                var files = pending.ToArray();
                foreach (var path in files)
                {
                    using (var input = File.OpenRead(path))
                    {
                        var header = ReadHeader(input);
                        list.Items.Add(string.Format("{0}   {1}   {2}   {3:N0} bytes   {4}",
                            header["started"], header["track"], header["duration"], input.Length, header["reason"]));
                    }
                }
                action.Click += (s, e) =>
                {
                    if (list.SelectedIndex < 0 || MessageBox.Show(form, "Permanently discard this unfinished run?\n" +
                        list.SelectedItem, "Discard run", MessageBoxButtons.YesNo, MessageBoxIcon.Warning,
                        MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
                    form.DialogResult = DialogResult.OK;
                };
                form.Controls.AddRange(new Control[] { list, total, action });
                if (form.ShowDialog(this) == DialogResult.OK)
                {
                    string path = files[list.SelectedIndex];
                    Resolve(path, false);
                    queued.Remove(path);
                    for (int i = pending.Count; i > 0; i--)
                    {
                        string item = pending.Dequeue();
                        if (item != path) pending.Enqueue(item);
                    }
                    note("Discarded unfinished run.");
                    ShowNext();
                }
            }
        }
        catch (Exception error) { note("Could not clean up. " + error.Message); }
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
                    detail.Text = string.Format("{0} pending ({1:N1} KiB) | {2} | {3:MMM d, HH:mm} | {4}",
                        pending.Count, PendingBytes() / 1024.0, info["track"], start, info["duration"]);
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

    internal static string Resolve(string path, bool save, Action<string> delete = null)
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
                    if (File.Exists(destination))
                    {
                        using (var existing = File.OpenRead(destination))
                        using (var hash = SHA256.Create())
                            if (input.Length - input.Position != existing.Length ||
                                !hash.ComputeHash(input).SequenceEqual(hash.ComputeHash(existing)))
                                throw new IOException("An unrelated partial recording already exists.");
                    }
                    else
                    {
                        using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write))
                        {
                            input.CopyTo(output);
                            output.Flush(true);
                        }
                        File.Move(temporary, destination);
                    }
                }
                finally { if (File.Exists(temporary)) File.Delete(temporary); }
            }
        }
        if (delete == null) File.Delete(path);
        else delete(path);
        return destination;
    }

    private async Task Decide(bool save)
    {
        if (Busy || pending.Count == 0) return;
        Busy = true;
        cleanup.Enabled = keep.Enabled = discard.Enabled = false;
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
            if (!IsDisposed) cleanup.Enabled = keep.Enabled = discard.Enabled = true;
            if (Finished != null) Finished();
        }
    }
}
