using System;
using System.Drawing;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Windows.Forms;

internal sealed class RecordingHotkey : Button
{
    private const int Id = 0x4143, WM_HOTKEY = 0x0312, MOD_NOREPEAT = 0x4000;
    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(IntPtr window, int id, int modifiers, int key);
    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(IntPtr window, int id);
    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int key);

    private readonly Func<IntPtr, int, int, int, bool> bind;
    private readonly Func<IntPtr, int, bool> unbind;
    private readonly ControllerInput controller;
    private readonly Timer singleKey = new Timer { Interval = 15 };
    internal event Action Toggle;
    internal event Action Changed;
    internal event Action<string> Warning;
    private Keys shortcut;
    private string button = "";
    private bool registered, wasDown;


    internal RecordingHotkey() : this(RegisterHotKey, UnregisterHotKey, new ControllerInput()) { }

    internal RecordingHotkey(Func<IntPtr, int, int, int, bool> bind, Func<IntPtr, int, bool> unbind,
                              ControllerInput controller)
    {
        this.bind = bind;
        this.unbind = unbind;
        this.controller = controller;
        controller.Pressed += ControllerPressed;
        singleKey.Tick += (s, e) => SampleSingleKey();
        AccessibleName = "Set recording hotkey";
        Font = RecorderTheme.Bold(10);
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderColor = RecorderTheme.Edge;
        Cursor = Cursors.Hand;
        RefreshCaption();
    }

    internal string Preference
    {
        get { return shortcut == Keys.None ? button : ((int)shortcut).ToString(CultureInfo.InvariantCulture); }
    }

    internal static bool Valid(Keys keys)
    {
        Keys code = keys & Keys.KeyCode;
        if ((keys & ~(Keys.Control | Keys.Alt | Keys.Shift | Keys.KeyCode)) != 0 ||
            code == Keys.F12 || keys == (Keys.Alt | Keys.F4)) return false;
        return (code >= Keys.F1 && code <= Keys.F24) || (code >= Keys.A && code <= Keys.Z) ||
               (code >= Keys.D0 && code <= Keys.D9) || (code >= Keys.NumPad0 && code <= Keys.Divide) ||
               (code >= Keys.Space && code <= Keys.Down) || code == Keys.Insert || code == Keys.Delete ||
               code == Keys.Back || code == Keys.Enter || (code >= Keys.Oem1 && code <= Keys.Oemtilde) ||
               (code >= Keys.OemOpenBrackets && code <= Keys.OemQuotes) || code == Keys.OemBackslash;
    }

    // Never reserve a driver's normal typing keys system-wide. Existing function
    // keys and Ctrl/Alt combinations keep their Windows global hotkey behavior.
    internal static bool LocalKey(Keys keys)
    {
        var code = keys & Keys.KeyCode;
        return keys != Keys.None && (keys & (Keys.Control | Keys.Alt)) == 0 &&
               !(code >= Keys.F1 && code <= Keys.F24);
    }

    private static string Display(Keys keys)
    {
        return new KeysConverter().ConvertToInvariantString(keys).Replace("+", " + ");
    }

    private void RefreshCaption()
    {
        Text = controller.Learning ? "Press key or button" : button != "" ? "Controller button " + ControllerInput.ButtonNumber(button)
            : shortcut == Keys.None ? "Set hotkey" : Display(shortcut);
        BackColor = controller.Learning ? RecorderTheme.Accent : RecorderTheme.Input;
        bool busy = !controller.Learning && Preference != "" && !registered;
        ForeColor = controller.Learning ? RecorderTheme.Background : busy ? RecorderTheme.Warning : Color.White;
        if (busy) Text += " (busy)";
        AccessibleDescription = Text;
    }

    private void Release()
    {
        singleKey.Stop();
        if (registered && shortcut != Keys.None && !LocalKey(shortcut)) unbind(Handle, Id);
        registered = false;
    }

    private bool WatchController(bool start)
    {
        if (controller.Watch(Handle, start)) return true;
        if (Warning != null) Warning("Controller input unavailable. Try a keyboard key or restart the Recorder.");
        return false;
    }

    private bool Register(Keys keys)
    {
        if (LocalKey(keys))
        {
            wasDown = true; // The press that assigned this key must be released first.
            singleKey.Start();
            registered = true;
            return true;
        }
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

    private void ResumeBinding()
    {
        if (button != "") registered = WatchController(true);
        else
        {
            WatchController(false);
            Register(shortcut);
        }
        RefreshCaption();
    }

    internal void Restore(string value)
    {
        int raw;
        if (ControllerInput.ButtonNumber(value) != 0)
        {
            Release();
            shortcut = Keys.None;
            button = value;
        }
        else if (int.TryParse(value, out raw) && Valid((Keys)raw))
        {
            Release();
            shortcut = (Keys)raw;
            button = "";
        }
        else return;
        ResumeBinding();
    }

    private bool locked;

    internal void LockEditing(bool value)
    {
        if (value) CancelEdit();
        locked = value;
        Enabled = !value;
    }

    internal void Assign(Keys keys)
    {
        if (locked) return;
        if (keys != Keys.None && !Valid(keys))
        {
            if (Warning != null) Warning("Try another key or a wheel button. Esc cancels. F12 is reserved.");
            return;
        }
        controller.Learning = false;
        Release();
        if (!Register(keys)) { ResumeBinding(); return; }
        shortcut = keys;
        button = "";
        WatchController(false);
        RefreshCaption();
        if (Changed != null) Changed();
    }

    internal void ControllerPressed(string selection)
    {
        if (!Enabled && !locked) return;
        if (controller.Learning)
        {
            controller.Learning = false;
            shortcut = Keys.None;
            button = selection;
            registered = true;
            RefreshCaption();
            if (Changed != null) Changed();
        }
        else if (registered && selection == button && Toggle != null) Toggle();
    }

    private void SampleSingleKey()
    {
        // Read only the selected key. Windows sends normal key messages to the
        // Recorder itself; this path is for running AC with the Recorder minimized.
        bool down = GetAsyncKeyState((int)(shortcut & Keys.KeyCode)) < 0;
        bool pressed = down && !wasDown;
        wasDown = down;
        if (!pressed || (!Enabled && !locked) || !registered || controller.Learning || !GameOverlay.GameBounds().HasValue) return;
        if (GetAsyncKeyState((int)Keys.ControlKey) < 0 || GetAsyncKeyState((int)Keys.Menu) < 0 ||
            GetAsyncKeyState((int)Keys.LWin) < 0 || GetAsyncKeyState((int)Keys.RWin) < 0) return;
        if ((GetAsyncKeyState((int)Keys.ShiftKey) < 0) == ((shortcut & Keys.Shift) != 0) && Toggle != null)
            Toggle();
    }

    internal bool HandleLocalKey(Keys keys, bool repeat)
    {
        if (!registered || controller.Learning || (!Enabled && !locked) || keys != shortcut || !LocalKey(keys)) return false;
        if (!repeat && Toggle != null) Toggle();
        return true;
    }

    private void CancelEdit()
    {
        if (!controller.Learning) return;
        controller.Learning = false;
        ResumeBinding();
    }

    protected override void OnClick(EventArgs e)
    {
        if (locked) return;
        base.OnClick(e);
        if (controller.Learning) { CancelEdit(); return; }
        Focus();
        Release();
        controller.Learning = true;
        WatchController(true);
        RefreshCaption();
    }

    protected override bool ProcessCmdKey(ref Message msg, Keys keys)
    {
        if (!controller.Learning || keys == Keys.Tab || keys == (Keys.Shift | Keys.Tab))
            return base.ProcessCmdKey(ref msg, keys);
        Keys code = keys & Keys.KeyCode;
        if (code == Keys.Escape) CancelEdit();
        else if (code != Keys.ControlKey && code != Keys.Menu && code != Keys.ShiftKey && code != Keys.None)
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
        controller.Watch(IntPtr.Zero, false);
        controller.Learning = false;
        base.OnHandleDestroyed(e);
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        if (!controller.Learning) ResumeBinding();
    }

    protected override void Dispose(bool disposing)
    {
        base.Dispose(disposing);
        if (disposing) singleKey.Dispose();
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_HOTKEY && m.WParam == (IntPtr)Id)
        {
            if (registered && !controller.Learning && (Enabled || locked) && button == "" && !LocalKey(shortcut) && Toggle != null)
                Toggle();
            return;
        }
        if (m.Msg == 0x00FF || m.Msg == 0x00FE) controller.Process(m.Msg, m.LParam);
        base.WndProc(ref m);
    }
}
