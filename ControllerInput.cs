using System;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

// Windows Raw Input lets AC continue to own the wheel. Subscribe only to game
// controllers, and decode only HID button usages (page 9), never axes or pedals.
internal sealed class ControllerInput
{
    private const uint InputSink = 0x100, DeviceNotify = 0x2000, Remove = 1;
    private const uint DeviceName = 0x20000007, PreparsedData = 0x20000005, Input = 0x10000003;
    private const int Hid = 2, Success = 0x110000;
    private const ushort ButtonPage = 9;
    private static readonly uint HeaderSize = (uint)(8 + 2 * IntPtr.Size);

    [StructLayout(LayoutKind.Sequential)]
    private struct Device
    {
        internal ushort page, usage;
        internal uint flags;
        internal IntPtr target;
        internal Device(ushort page, ushort usage, IntPtr window, uint flags)
        {
            this.page = page; this.usage = usage; target = window; this.flags = flags;
        }
    }

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterRawInputDevices(Device[] devices, uint count, int size);
    [DllImport("user32.dll")]
    private static extern uint GetRawInputData(IntPtr input, uint command, [Out] byte[] buffer,
        ref uint size, uint headerSize);
    [DllImport("user32.dll")]
    private static extern uint GetRawInputDeviceInfoW(IntPtr device, uint command, [Out] byte[] buffer, ref uint size);
    [DllImport("hid.dll")]
    private static extern uint HidP_MaxUsageListLength(int type, ushort page, byte[] descriptor);
    [DllImport("hid.dll")]
    private static extern int HidP_GetUsages(int type, ushort page, ushort collection,
        [Out] ushort[] usages, ref uint count, byte[] descriptor, byte[] report, uint length);

    private readonly Dictionary<IntPtr, Reader> devices = new Dictionary<IntPtr, Reader>();
    private readonly Func<IntPtr, bool, bool> subscribe;
    private byte[] packet = new byte[1024];
    private bool enabled;
    internal event Action<string> Pressed;
    internal bool Learning { get; set; }

    internal ControllerInput() : this(Subscribe) { }
    internal ControllerInput(Func<IntPtr, bool, bool> subscribe) { this.subscribe = subscribe; }

    private static bool Subscribe(IntPtr window, bool start)
    {
        uint flags = start ? InputSink | DeviceNotify : Remove;
        if (!start) window = IntPtr.Zero;
        var items = new[] {
            new Device(1, 4, window, flags), // joystick
            new Device(1, 5, window, flags), // gamepad
            new Device(1, 8, window, flags), // multi-axis controller
            new Device(2, 2, window, flags)  // automobile simulation
        };
        return RegisterRawInputDevices(items, (uint)items.Length, Marshal.SizeOf(typeof(Device)));
    }

    internal bool Watch(IntPtr handle, bool start)
    {
        if (start == enabled) return true;
        if (!subscribe(handle, start) && start) return false;
        enabled = start;
        if (!enabled) devices.Clear();
        return true;
    }

    internal static int ButtonNumber(string preference)
    {
        if (preference == null || !Regex.IsMatch(preference, @"\Ahid:[0-9A-F]{32}:[0-9A-F]{2}:[1-9][0-9]{0,4}\z"))
            return 0;
        int button = int.Parse(preference.Substring(preference.LastIndexOf(':') + 1), CultureInfo.InvariantCulture);
        return button <= ushort.MaxValue ? button : 0;
    }

    private static byte[] Info(IntPtr device, uint command)
    {
        uint size = 0;
        if (GetRawInputDeviceInfoW(device, command, null, ref size) != 0 || size == 0 || size > 1048576)
            return null;
        var buffer = new byte[command == DeviceName ? size * 2 : size];
        return GetRawInputDeviceInfoW(device, command, buffer, ref size) == uint.MaxValue ? null : buffer;
    }

    private static Reader Open(IntPtr device)
    {
        var descriptor = Info(device, PreparsedData);
        if (descriptor == null) return null;
        uint capacity = HidP_MaxUsageListLength(0, ButtonPage, descriptor);
        if (capacity == 0 || capacity > ushort.MaxValue) return null;
        var path = Info(device, DeviceName);
        if (path == null) return null;
        // Match the same device across launches without storing its Windows path.
        string name = Encoding.Unicode.GetString(path).TrimEnd('\0').ToUpperInvariant();
        using (var sha = SHA256.Create())
        {
            var digest = sha.ComputeHash(Encoding.UTF8.GetBytes(name));
            return new Reader(BitConverter.ToString(digest, 0, 16).Replace("-", ""), descriptor, capacity);
        }
    }

    internal void Process(int message, IntPtr input)
    {
        if (!enabled) return;
        if (message == 0x00FE) { devices.Remove(input); return; } // WM_INPUT_DEVICE_CHANGE
        if (message != 0x00FF) return; // WM_INPUT
        uint size = 0;
        if (GetRawInputData(input, Input, null, ref size, HeaderSize) != 0 ||
            size < HeaderSize + 8 || size > 1048576) return;
        if (packet.Length < size) packet = new byte[size];
        if (GetRawInputData(input, Input, packet, ref size, HeaderSize) != size ||
            BitConverter.ToInt32(packet, 0) != Hid) return;

        var device = IntPtr.Size == 8 ? new IntPtr(BitConverter.ToInt64(packet, 8))
                                      : new IntPtr(BitConverter.ToInt32(packet, 8));
        int offset = (int)HeaderSize;
        int length = BitConverter.ToInt32(packet, offset), count = BitConverter.ToInt32(packet, offset + 4);
        offset += 8;
        if (length < 1 || count < 1 || (long)length * count > size - offset) return;
        Reader reader;
        if (!devices.TryGetValue(device, out reader)) devices[device] = reader = Open(device);
        if (reader == null) return;
        for (int i = 0; i < count && enabled; i++, offset += length)
            reader.Read(packet, offset, length, Learning, Pressed);
    }

    // Track each report ID separately. Alternating steering and button reports
    // must never look like a release and a second press of the same button.
    internal sealed class Buttons
    {
        private HashSet<ushort> down = new HashSet<ushort>(), next = new HashSet<ushort>();
        private readonly string prefix;
        private bool first = true;
        internal Buttons(string token, byte report)
        {
            prefix = "hid:" + token + ":" + report.ToString("X2") + ":";
        }

        internal void Update(ushort[] usages, int count, bool learning, Action<string> pressed)
        {
            // Restoring a saved binding or reconnecting a wheel with a button
            // held must not start a run. Learn an explicit binding immediately.
            next.Clear();
            for (int i = 0; i < count; i++)
            {
                ushort code = usages[i];
                if (code != 0 && next.Add(code) && !down.Contains(code) && (!first || learning) && pressed != null)
                    pressed(prefix + code.ToString(CultureInfo.InvariantCulture));
            }
            var previous = down;
            down = next;
            next = previous;
            first = false;
        }
    }

    private sealed class Reader
    {
        private readonly string token;
        private readonly byte[] descriptor;
        private readonly ushort[] usages;
        private readonly Dictionary<byte, Buttons> states = new Dictionary<byte, Buttons>();
        private byte[] report;

        internal Reader(string token, byte[] descriptor, uint capacity)
        {
            this.token = token; this.descriptor = descriptor; usages = new ushort[capacity];
        }

        internal void Read(byte[] packet, int offset, int length, bool learning, Action<string> pressed)
        {
            if (report == null || report.Length != length) report = new byte[length];
            Buffer.BlockCopy(packet, offset, report, 0, length);
            uint count = (uint)usages.Length;
            if (HidP_GetUsages(0, ButtonPage, 0, usages, ref count, descriptor, report, (uint)length) != Success)
                return;
            Buttons buttons;
            if (!states.TryGetValue(report[0], out buttons))
                states[report[0]] = buttons = new Buttons(token, report[0]);
            buttons.Update(usages, (int)count, learning, pressed);
        }
    }
}
