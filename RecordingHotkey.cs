using System;
using System.Drawing;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Register one user-selected shortcut with Windows. No keyboard hook or polling.
internal sealed class RecordingHotkey : Button
{
    private const int Id = 0x4143, WM_HOTKEY = 0x0312, MOD_NOREPEAT = 0x4000;
    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(IntPtr window, int id, int modifiers, int key);
    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(IntPtr window, int id);

    private readonly Func<IntPtr, int, int, int, bool> bind;
    private readonly Func<IntPtr, int, bool> unbind;
    internal event Action Toggle;
    internal event Action Changed;
    internal event Action<string> Warning;
    private Keys shortcut;
    private bool registered, listening;

    internal RecordingHotkey() : this(RegisterHotKey, UnregisterHotKey) { }

    internal RecordingHotkey(Func<IntPtr, int, int, int, bool> bind, Func<IntPtr, int, bool> unbind)
    {
        this.bind = bind;
        this.unbind = unbind;
        AccessibleName = "Set recording hotkey";
        Font = RecorderTheme.Bold(10);
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderColor = RecorderTheme.Edge;
        Cursor = Cursors.Hand;
        RefreshCaption();
    }

    internal string Preference
    {
        get { return shortcut == Keys.None ? "" : ((int)shortcut).ToString(CultureInfo.InvariantCulture); }
    }

    internal static bool Valid(Keys keys)
    {
        Keys code = keys & Keys.KeyCode;
        if ((keys & ~(Keys.Control | Keys.Alt | Keys.Shift | Keys.KeyCode)) != 0 ||
            code == Keys.F12 || keys == (Keys.Alt | Keys.F4)) return false;
        if (code >= Keys.F1 && code <= Keys.F24) return true;
        return (keys & (Keys.Control | Keys.Alt)) != 0 &&
            ((code >= Keys.A && code <= Keys.Z) || (code >= Keys.D0 && code <= Keys.D9) ||
             (code >= Keys.NumPad0 && code <= Keys.NumPad9) || code == Keys.Space);
    }

    private static string Display(Keys keys)
    {
        return new KeysConverter().ConvertToInvariantString(keys).Replace("+", " + ");
    }

    private void RefreshCaption()
    {
        Text = listening ? "Press keys..." : shortcut == Keys.None ? "Set hotkey" : Display(shortcut);
        BackColor = listening ? RecorderTheme.Yellow : RecorderTheme.Input;
        ForeColor = listening ? RecorderTheme.Background : registered || shortcut == Keys.None
            ? Color.White : RecorderTheme.Warning;
        if (!listening && shortcut != Keys.None && !registered) Text += " (busy)";
    }

    private void Release()
    {
        if (registered) unbind(Handle, Id);
        registered = false;
    }

    private bool Register(Keys keys)
    {
        if (keys == Keys.None) return true;
        int modifiers = MOD_NOREPEAT;
        if ((keys & Keys.Control) != 0) modifiers |= 2;
        if ((keys & Keys.Alt) != 0) modifiers |= 1;
        if ((keys & Keys.Shift) != 0) modifiers |= 4;
        registered = bind(Handle, Id, modifiers, (int)(keys & Keys.KeyCode));
        if (!registered && Warning != null)
        {
            int error = Marshal.GetLastWin32Error();
            Warning(Display(keys) + " is unavailable. Choose another recording hotkey. " +
                new System.ComponentModel.Win32Exception(error).Message);
        }
        return registered;
    }

    internal void Restore(string value)
    {
        int raw;
        if (!int.TryParse(value, out raw) || !Valid((Keys)raw)) return;
        Release();
        shortcut = (Keys)raw;
        Register(shortcut);
        RefreshCaption();
    }

    internal void Assign(Keys keys)
    {
        if (keys != Keys.None && !Valid(keys))
        {
            if (Warning != null) Warning("Use a function key (except F12) or Ctrl / Alt with a letter, number or Space.");
            return;
        }
        listening = false;
        Release();
        bool success = Register(keys);
        if (success) shortcut = keys;
        else Register(shortcut);
        RefreshCaption();
        if (success && Changed != null) Changed();
    }

    private void CancelEdit()
    {
        if (!listening) return;
        listening = false;
        Register(shortcut);
        RefreshCaption();
    }

    protected override void OnClick(EventArgs e)
    {
        base.OnClick(e);
        if (listening) { CancelEdit(); return; }
        Focus();
        Release();
        listening = true;
        RefreshCaption();
    }

    protected override bool ProcessCmdKey(ref Message msg, Keys keys)
    {
        if (!listening || keys == Keys.Tab || keys == (Keys.Shift | Keys.Tab))
            return base.ProcessCmdKey(ref msg, keys);
        Keys code = keys & Keys.KeyCode;
        if (code == Keys.Escape) CancelEdit();
        else if (code != Keys.ControlKey && code != Keys.Menu && code != Keys.ShiftKey)
            Assign(keys);
        return true;
    }

    protected override void OnLostFocus(EventArgs e)
    {
        CancelEdit();
        base.OnLostFocus(e);
    }

    protected override void OnHandleDestroyed(EventArgs e)
    {
        Release();
        base.OnHandleDestroyed(e);
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        if (shortcut != Keys.None && !listening) Register(shortcut);
        RefreshCaption();
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_HOTKEY && m.WParam == (IntPtr)Id)
        {
            if (registered && !listening && Enabled && Toggle != null) Toggle();
            return;
        }
        base.WndProc(ref m);
    }
}
