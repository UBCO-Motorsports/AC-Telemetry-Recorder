using System;
using System.Drawing;
using System.Windows.Forms;

// Keep the normal system move, resize, snap and keyboard commands. The branded
// banner occupies the caption and Windows handles dragging and double-clicks.
internal class RecorderFrame : Form
{
    private const int Grip = 4;
    private const int WM_NCCALCSIZE = 0x0083, WM_NCHITTEST = 0x0084,
        WM_NCPAINT = 0x0085, WM_NCACTIVATE = 0x0086;
    private const int HTCAPTION = 2, HTLEFT = 10, HTRIGHT = 11, HTTOP = 12,
        HTTOPLEFT = 13, HTTOPRIGHT = 14, HTBOTTOM = 15, HTBOTTOMLEFT = 16, HTBOTTOMRIGHT = 17;

    protected RecorderFrame()
    {
        FormBorderStyle = FormBorderStyle.None;
        ResizeRedraw = true;
    }

    protected override CreateParams CreateParams
    {
        get
        {
            var parameters = base.CreateParams;
            parameters.Style |= 0x00040000 | 0x00080000 | 0x00020000 | 0x00010000;
            return parameters;
        }
    }

    protected override void WndProc(ref Message m)
    {
        // Suppress the system frame even when a modal folder picker changes activation.
        if (m.Msg == WM_NCCALCSIZE || m.Msg == WM_NCPAINT)
        {
            m.Result = IntPtr.Zero;
            return;
        }
        if (m.Msg == WM_NCACTIVATE) m.LParam = (IntPtr)(-1);
        if (m.Msg == WM_NCHITTEST)
        {
            var point = ClientPoint(m.LParam);
            int hit = ResizeHit(point);
            if (hit == 0 && GetChildAtPoint(point) is RecorderBanner) hit = HTCAPTION;
            if (hit != 0)
            {
                m.Result = (IntPtr)hit;
                return;
            }
        }
        base.WndProc(ref m);
    }

    private Point ClientPoint(IntPtr position)
    {
        int packed = unchecked((int)position.ToInt64());
        return PointToClient(new Point((short)packed, (short)(packed >> 16)));
    }

    private int ResizeHit(Point point)
    {
        if (WindowState == FormWindowState.Normal)
        {
            bool left = point.X < Grip, right = point.X >= ClientSize.Width - Grip;
            if (point.Y < Grip) return left ? HTTOPLEFT : right ? HTTOPRIGHT : HTTOP;
            if (point.Y >= ClientSize.Height - Grip) return left ? HTBOTTOMLEFT : right ? HTBOTTOMRIGHT : HTBOTTOM;
            if (left || right) return left ? HTLEFT : HTRIGHT;
        }
        return 0;
    }

    // Dock controls flush to all edges. Pass only resize hits through to the form.
    protected override void OnControlAdded(ControlEventArgs e)
    {
        base.OnControlAdded(e);
        if (!(e.Control is RecorderBanner)) new ResizeEdge(this, e.Control);
    }

    private sealed class ResizeEdge : NativeWindow
    {
        private readonly RecorderFrame frame;

        internal ResizeEdge(RecorderFrame frame, Control section)
        {
            this.frame = frame;
            section.HandleCreated += (s, e) => AssignHandle(section.Handle);
            section.HandleDestroyed += (s, e) => ReleaseHandle();
            if (section.IsHandleCreated) AssignHandle(section.Handle);
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == WM_NCHITTEST && frame.ResizeHit(frame.ClientPoint(m.LParam)) != 0)
            {
                m.Result = (IntPtr)(-1); // HTTRANSPARENT
                return;
            }
            base.WndProc(ref m);
        }
    }

    protected override void OnLocationChanged(EventArgs e)
    {
        base.OnLocationChanged(e);
        if (WindowState == FormWindowState.Normal && IsHandleCreated)
        {
            var screen = Screen.FromHandle(Handle);
            Rectangle work = screen.WorkingArea;
            work.Offset(-screen.Bounds.X, -screen.Bounds.Y);
            if (MaximizedBounds != work) MaximizedBounds = work;
        }
    }

}
