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

    internal RecorderBanner()
    {
        using (var stream = typeof(RecorderBanner).Assembly.GetManifestResourceStream("ubco-motorsports.png"))
        using (var image = Image.FromStream(stream))
            logo = new Bitmap(image);
        DoubleBuffered = ResizeRedraw = true;
        AccessibleName = "UBCO Motorsports | " + Program.AppName;
        AccessibleRole = AccessibleRole.StaticText;
        BackColor = RecorderTheme.Background;
        Height = 52;
        Dock = DockStyle.Top;
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) logo.Dispose();
        base.Dispose(disposing);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        const string team = "UBCO MOTORSPORTS";
        using (var brand = new Font("Segoe UI Black", 14, FontStyle.Italic))
        using (var title = new Font("Segoe UI", 14))
        {
            var g = e.Graphics;
            int teamWidth = TextRenderer.MeasureText(g, team, brand).Width;
            int titleWidth = TextRenderer.MeasureText(g, Program.AppName, title).Width;
            int markHeight = Height * 21 / 52;
            int markWidth = (int)Math.Round((double)markHeight * logo.Width / logo.Height);
            int x = (Width - teamWidth - titleWidth - markWidth - 36) / 2;
            var state = g.Save();
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.DrawImage(logo, x, (Height - markHeight) / 2, markWidth, markHeight);
            g.Restore(state);
            var flags = TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine;
            x += markWidth + 10;
            TextRenderer.DrawText(g, team, brand, new Rectangle(x, 0, teamWidth, Height), Color.White, flags);
            x += teamWidth + 13;
            g.DrawLine(Pens.LightSteelBlue, x, 14, x, Height - 14);
            TextRenderer.DrawText(g, Program.AppName, title, new Rectangle(x + 13, 0, titleWidth, Height), Color.White, flags);
        }
    }
}

internal enum Symbol { Record, Stop, Folder, Viewer }

internal sealed class RecorderButton : Button
{
    private readonly Symbol symbol;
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
        int x = (Width - width - 22) / 2;
        DrawIcon(g, x, (Height - 16) / 2, ink);
        TextRenderer.DrawText(g, Text, Font, new Rectangle(x + 22, 0, width, Height), ink,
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
                case Symbol.Viewer:
                    g.DrawLines(pen, new[] { new Point(0, 9), new Point(4, 9), new Point(7, 1),
                        new Point(10, 15), new Point(13, 7), new Point(17, 7) });
                    break;
            }
        }
        g.Restore(state);
    }
}
