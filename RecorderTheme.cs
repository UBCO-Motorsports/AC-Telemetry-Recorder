using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Match the offline Viewer palette. Keep native Windows input, focus and keyboard behavior.
internal static class RecorderTheme
{
    internal static readonly Color Background = Hex("#090F1D"), Panel = Hex("#0D1930"),
        Header = Hex("#21366F"), Toolbar = Hex("#283E80"), Input = Hex("#142443"),
        Edge = Hex("#92A8CD"), Secondary = Hex("#C0CEE5"), Border = Hex("#687DA1"),
        Grid = Hex("#334363"), Yellow = Hex("#FFDA22"), Success = Hex("#83E5AC"),
        Warning = Hex("#FFA39B"),
        Disabled = Hex("#192742"), Stop = Hex("#C42A38");

    private static Color Hex(string value) { return ColorTranslator.FromHtml(value); }
    internal static Font Bold(float size) { return new Font("Segoe UI", size, FontStyle.Bold); }

    [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)]
    private static extern int SetWindowTheme(IntPtr window, string theme, string classes);

    internal static void DarkScrollBar(TextBox field)
    {
        field.HandleCreated += (s, e) => SetWindowTheme(field.Handle, "DarkMode_Explorer", null);
    }

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

    internal static void Apply(Form window, Button primary = null)
    {
        window.BackColor = Panel;
        window.ForeColor = Color.White;
        window.HandleCreated += (sender, args) =>
        {
            // DWMWA_USE_IMMERSIVE_DARK_MODE is ignored on older versions of Windows.
            int dark = 1;
            DwmSetWindowAttribute(window.Handle, 20, ref dark, sizeof(int));
            if (window.FormBorderStyle == FormBorderStyle.None)
            {
                int none = -2; // DWMWA_BORDER_COLOR = DWMWA_COLOR_NONE on Windows 11.
                DwmSetWindowAttribute(window.Handle, 34, ref none, sizeof(int));
            }
        };
        foreach (Control item in window.Controls)
        {
            Button button = item as Button;
            if (button != null)
            {
                button.FlatStyle = FlatStyle.Flat;
                button.FlatAppearance.BorderColor = Edge;
                button.BackColor = button == primary ? Yellow : Input;
                button.ForeColor = button == primary ? Background : Color.White;
            }
            if (item is TextBox)
            {
                DarkScrollBar((TextBox)item);
                item.BackColor = Background;
                item.ForeColor = Color.White;
            }
            if (item.ForeColor == SystemColors.GrayText) item.ForeColor = Secondary;
        }
    }

    internal static Label Caption(string text, float size, Color ink)
    {
        return new Label { Text = text, Font = Bold(size), ForeColor = ink, AutoEllipsis = true,
            UseMnemonic = false, TextAlign = ContentAlignment.MiddleLeft };
    }

    internal static Label Section(string title)
    {
        var label = Caption(title, 11, Color.White);
        label.BackColor = Header;
        label.Height = 34;
        label.Dock = DockStyle.Top;
        label.TextAlign = ContentAlignment.MiddleCenter;
        label.Paint += (sender, args) =>
        {
            using (var line = new Pen(Border))
            {
                args.Graphics.DrawLine(line, 0, 0, label.Width, 0);
                args.Graphics.DrawLine(line, 0, label.Height - 1, label.Width, label.Height - 1);
            }
        };
        return label;
    }
}

internal sealed class RecorderBanner : Control
{
    private readonly Bitmap logo;
    private readonly bool compact;

    internal RecorderBanner(Form owner = null)
    {
        compact = owner == null;
        using (var stream = typeof(RecorderBanner).Assembly.GetManifestResourceStream("ubco-motorsports.png"))
        using (var image = Image.FromStream(stream))
            logo = new Bitmap(image);
        DoubleBuffered = ResizeRedraw = true;
        AccessibleName = "UBCO Motorsports | " + Program.AppName;
        AccessibleRole = AccessibleRole.StaticText;
        BackColor = RecorderTheme.Background;
        Height = compact ? 34 : 46;
        Dock = DockStyle.Top;
        if (compact) return;
        var minimize = WindowButton("Minimize", "\uE921");
        var maximize = WindowButton("Maximize", "\uE922");
        var close = WindowButton("Close", "\uE8BB");
        close.FlatAppearance.MouseOverBackColor = RecorderTheme.Stop;
        minimize.Click += (s, e) => owner.WindowState = FormWindowState.Minimized;
        maximize.Click += (s, e) => owner.WindowState = owner.WindowState == FormWindowState.Maximized
            ? FormWindowState.Normal : FormWindowState.Maximized;
        close.Click += (s, e) => owner.Close();
        owner.Resize += (s, e) =>
        {
            bool full = owner.WindowState == FormWindowState.Maximized;
            maximize.Text = full ? "\uE923" : "\uE922";
            maximize.AccessibleName = full ? "Restore" : "Maximize";
        };
        Controls.AddRange(new Control[] { minimize, maximize, close });
    }

    private static Button WindowButton(string name, string glyph)
    {
        var button = new Button { AccessibleName = name, Text = glyph, Width = 42,
            Font = new Font("Segoe MDL2 Assets", 9), FlatStyle = FlatStyle.Flat,
            Dock = DockStyle.Right, TabStop = false, ForeColor = Color.White,
            BackColor = RecorderTheme.Background };
        button.FlatAppearance.BorderSize = 0;
        button.FlatAppearance.MouseOverBackColor = RecorderTheme.Grid;
        return button;
    }

    protected override void WndProc(ref Message message)
    {
        if (!compact && message.Msg == 0x0084) // Let the form hit-test the draggable caption.
        {
            message.Result = (IntPtr)(-1);
            return;
        }
        base.WndProc(ref message);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) logo.Dispose();
        base.Dispose(disposing);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        const string team = "UBCO MOTORSPORTS";
        float size = compact ? 8.5f : 13.5f;
        using (var brand = new Font("Segoe UI Black", size, FontStyle.Italic))
        using (var title = new Font("Segoe UI", size))
        {
            var g = e.Graphics;
            int teamWidth = TextRenderer.MeasureText(g, team, brand).Width;
            int titleWidth = TextRenderer.MeasureText(g, Program.AppName, title).Width;
            int gap = compact ? 5 : 11;
            int markHeight = compact ? 13 : 21;
            int markWidth = (int)Math.Round((double)markHeight * logo.Width / logo.Height);
            int x = (Width - teamWidth - titleWidth - markWidth - 3 * gap) / 2;
            var state = g.Save();
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.DrawImage(logo, x, (Height - markHeight) / 2, markWidth, markHeight);
            g.Restore(state);
            var flags = TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine;
            x += markWidth + gap;
            TextRenderer.DrawText(g, team, brand, new Rectangle(x, 0, teamWidth, Height), Color.White, flags);
            x += teamWidth + gap;
            g.DrawLine(Pens.LightSteelBlue, x, Height / 4, x, Height - Height / 4);
            TextRenderer.DrawText(g, Program.AppName, title, new Rectangle(x + gap, 0, titleWidth, Height), Color.White, flags);
        }
    }
}

internal enum Symbol { None, Record, Stop, Folder }

internal sealed class RecorderButton : Button
{
    private Symbol symbol;
    private bool hover, pressed;

    internal RecorderButton(string text, Symbol symbol, int width, bool focusable = true)
    {
        if (!focusable) SetStyle(ControlStyles.Selectable, false);
        this.symbol = symbol;
        Text = text;
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderSize = 0;
        Font = RecorderTheme.Bold(10);
        Size = new Size(width, 36);
        Cursor = Cursors.Hand;
        DoubleBuffered = true;
        MouseEnter += (s, e) => { hover = true; Invalidate(); };
        MouseLeave += (s, e) => { hover = pressed = false; Invalidate(); };
        MouseDown += (s, e) => { pressed = e.Button == MouseButtons.Left; Invalidate(); };
        MouseUp += (s, e) => { pressed = false; Invalidate(); };
        EnabledChanged += (s, e) => { hover = pressed = false; Invalidate(); };
    }

    internal void SetCaptureState(bool active, bool stopping)
    {
        symbol = active ? Symbol.Stop : Symbol.Record;
        Text = stopping ? "Stopping..." : active ? "Stop recording" : "Start recording";
        Enabled = !stopping;
        Invalidate();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        bool record = symbol == Symbol.Record;
        Color ink = !Enabled ? RecorderTheme.Edge : record ? RecorderTheme.Background : Color.White;
        Color fill = !Enabled ? RecorderTheme.Disabled : record ? RecorderTheme.Yellow :
            symbol == Symbol.Stop ? RecorderTheme.Stop : RecorderTheme.Input;
        if (Enabled && (hover || pressed))
            fill = pressed ? ControlPaint.Dark(fill, .08f) : ControlPaint.Light(fill, .18f);
        Color edge = !Enabled ? RecorderTheme.Border : record ? fill : RecorderTheme.Edge;
        var g = e.Graphics;
        g.Clear(Parent.BackColor);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        using (var box = new GraphicsPath())
        using (var brush = new SolidBrush(fill))
        using (var outline = new Pen(edge))
        {
            box.AddArc(0, 0, 8, 8, 180, 90);
            box.AddArc(Width - 9, 0, 8, 8, 270, 90);
            box.AddArc(Width - 9, Height - 9, 8, 8, 0, 90);
            box.AddArc(0, Height - 9, 8, 8, 90, 90);
            box.CloseFigure();
            g.FillPath(brush, box);
            g.DrawPath(outline, box);
        }
        int width = TextRenderer.MeasureText(g, Text, Font).Width;
        int spacing = symbol == Symbol.None ? 0 : 22;
        int x = (Width - width - spacing) / 2;
        if (spacing != 0) DrawIcon(g, x, (Height - 16) / 2, ink);
        TextRenderer.DrawText(g, Text, Font, new Rectangle(x + spacing, 0, width, Height), ink,
            TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine);
        if (Focused && ShowFocusCues)
            ControlPaint.DrawFocusRectangle(g, Rectangle.Inflate(ClientRectangle, -4, -4), ink, fill);
    }

    private void DrawIcon(Graphics g, int x, int y, Color color)
    {
        var state = g.Save();
        g.TranslateTransform(x, y);
        using (var brush = new SolidBrush(color))
        using (var pen = new Pen(color, 1.6f) { LineJoin = LineJoin.Round })
        {
            switch (symbol)
            {
                case Symbol.Record:
                    g.DrawEllipse(pen, 1, 1, 14, 14);
                    g.FillEllipse(brush, 4, 4, 8, 8);
                    break;
                case Symbol.Stop:
                    g.FillRectangle(brush, 2, 2, 12, 12);
                    break;
                case Symbol.Folder:
                    g.DrawPolygon(pen, new[] { new Point(0, 2), new Point(6, 2), new Point(8, 4),
                        new Point(16, 4), new Point(16, 14), new Point(0, 14) });
                    g.DrawLine(pen, 0, 7, 16, 7);
                    break;
            }
        }
        g.Restore(state);
    }
}
