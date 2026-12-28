using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Retain the normal resizable Windows frame. Only the caption is client-drawn.
internal class RecorderFrame : Form
{
    private const int WM_NCCALCSIZE = 0x0083, WM_NCHITTEST = 0x0084,
        WM_NCPAINT = 0x0085, WM_NCACTIVATE = 0x0086;
    private const int HTCAPTION = 2, HTTOP = 12;
    [DllImport("user32.dll")]
    private static extern bool IsZoomed(IntPtr window);

    protected RecorderFrame()
    {
        FormBorderStyle = FormBorderStyle.Sizable;
        ResizeRedraw = true;
    }

    protected override CreateParams CreateParams
    {
        get
        {
            var style = base.CreateParams;
            style.Style &= ~0x00C00000; // WS_CAPTION only. Keep WS_THICKFRAME and the system menu.
            return style;
        }
    }

    protected override void WndProc(ref Message m)
    {
        // DWM draws the normal outer frame. Do not let the classic frame painter
        // draw a second resize strip over the custom header on activation.
        if (m.Msg == WM_NCPAINT)
        {
            m.Result = IntPtr.Zero;
            return;
        }
        if (m.Msg == WM_NCACTIVATE) m.LParam = (IntPtr)(-1);
        if (m.Msg == WM_NCCALCSIZE && m.LParam != IntPtr.Zero)
        {
            // Both forms of WM_NCCALCSIZE start with a RECT. Let Windows determine
            // the side/bottom insets, preserving its resize area, shadow and corners.
            int left = Marshal.ReadInt32(m.LParam);
            int top = Marshal.ReadInt32(m.LParam, 4);
            base.WndProc(ref m);
            int inset = IsZoomed(m.HWnd) ? Marshal.ReadInt32(m.LParam) - left : 1;
            Marshal.WriteInt32(m.LParam, 4, top + inset);
            m.Result = IntPtr.Zero;
            return;
        }
        if (m.Msg == WM_NCHITTEST)
        {
            int packed = unchecked((int)m.LParam.ToInt64());
            var point = PointToClient(new Point((short)packed, (short)(packed >> 16)));
            if (ClientRectangle.Contains(point) && GetChildAtPoint(point) is RecorderBanner)
            {
                m.Result = (IntPtr)(point.Y < 4 && WindowState == FormWindowState.Normal ? HTTOP : HTCAPTION);
                return;
            }
        }
        base.WndProc(ref m);
    }
}
