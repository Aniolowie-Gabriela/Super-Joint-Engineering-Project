using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;

namespace Atlas2;

internal static class LunaTheme
{
    internal static readonly Color Canvas = Color.FromArgb(15, 20, 29);
    internal static readonly Color Surface = Color.FromArgb(24, 31, 44);
    internal static readonly Color Field = Color.FromArgb(17, 24, 36);
    internal static readonly Color Border = Color.FromArgb(64, 77, 94);
    internal static readonly Color Ink = Color.FromArgb(249, 246, 239);
    internal static readonly Color Muted = Color.FromArgb(181, 193, 205);
    internal static readonly Color Gold = Color.FromArgb(246, 199, 123);
    internal static readonly Color Red = Color.FromArgb(255, 158, 158);

    internal static void UseDarkCaption(nint window)
    {
        int enabled = SystemInformation.HighContrast ? 0 : 1;
        DwmSetWindowAttribute(window, 20, in enabled, sizeof(int)); // DWMWA_USE_IMMERSIVE_DARK_MODE
    }

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(nint window, int attribute, in int value, int bytes);

    internal static Color Mix(Color from, Color to, double progress) =>
        Color.FromArgb(Channel(from.R, to.R, progress), Channel(from.G, to.G, progress), Channel(from.B, to.B, progress));

    private static int Channel(int from, int to, double progress) => (int)Math.Round(from + (to - from) * progress);

    internal static GraphicsPath Rounded(Rectangle area, int radius)
    {
        var path = new GraphicsPath();
        int diameter = Math.Min(Math.Min(area.Width, area.Height), 2 * radius);
        if (diameter < 2)
        {
            path.AddRectangle(area);
            return path;
        }
        path.AddArc(area.Left, area.Top, diameter, diameter, 180, 90);
        path.AddArc(area.Right - diameter, area.Top, diameter, diameter, 270, 90);
        path.AddArc(area.Right - diameter, area.Bottom - diameter, diameter, diameter, 0, 90);
        path.AddArc(area.Left, area.Bottom - diameter, diameter, diameter, 90, 90);
        path.CloseFigure();
        return path;
    }

    internal static void Progress(Graphics graphics, Rectangle bounds, long timestamp, bool animated, Color accent)
    {
        if (bounds.Width < 4 || bounds.Height < 1) return;
        using var track = new SolidBrush(Mix(Field, accent, .22));
        graphics.FillRectangle(track, bounds);
        if (!animated) return;
        int segment = Math.Max(6, bounds.Width / 4);
        double trip = (timestamp % 1350) / 1350d;
        int x = bounds.Left + (int)(trip * (bounds.Width + segment)) - segment;
        var sweep = new Rectangle(x, bounds.Y, segment, bounds.Height);
        var visible = Rectangle.Intersect(sweep, bounds);
        if (visible.IsEmpty) return;
        using var brush = new LinearGradientBrush(sweep, accent, accent, LinearGradientMode.Horizontal);
        brush.InterpolationColors = new ColorBlend
        {
            Colors = [Color.FromArgb(0, accent), Color.FromArgb(224, accent), Color.FromArgb(0, accent)],
            Positions = [0, .55f, 1]
        };
        graphics.FillRectangle(brush, visible);
    }
}

internal static class LunaMotion
{
    internal static bool Enabled => !SystemInformation.HighContrast &&
        SystemParametersInfo(0x1042, 0, out bool enabled, 0) && enabled;
    internal static double EaseOut(long elapsed, int duration)
    {
        double remaining = 1 - Math.Clamp(elapsed / (double)duration, 0, 1);
        return 1 - remaining * remaining * remaining;
    }

    [DllImport("user32.dll", EntryPoint = "SystemParametersInfoW")]
    private static extern bool SystemParametersInfo(uint action, uint param, out bool value, uint flags);
}

internal enum LunaButtonStyle { Quiet, Primary, Tab, SelectedTab }

internal sealed class LunaButton : Button
{
    private const int HoverDuration = 145;
    private bool hovered, pressed;
    private LunaButtonStyle appearance;
    private System.Windows.Forms.Timer? hoverMotion;
    private double hoverFrom, hoverTo;
    private long hoverStarted;

    internal LunaButtonStyle Appearance
    {
        get => appearance;
        set
        {
            if (appearance == value) return;
            appearance = value;
            Invalidate();
        }
    }

    internal LunaButton()
    {
        SetStyle(ControlStyles.SupportsTransparentBackColor | ControlStyles.OptimizedDoubleBuffer, true);
        BackColor = Color.Transparent;
        UseVisualStyleBackColor = true;
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderSize = 0;
        Cursor = Cursors.Hand;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        if (SystemInformation.HighContrast)
        {
            base.OnPaint(e);
            return;
        }
        if (ClientSize.Width < 4 || ClientSize.Height < 4) return;
        OnPaintBackground(e);
        bool primary = appearance == LunaButtonStyle.Primary && Enabled;
        bool tab = appearance is LunaButtonStyle.Tab or LunaButtonStyle.SelectedTab;
        bool selected = appearance == LunaButtonStyle.SelectedTab;
        Color background = primary ? LunaTheme.Gold : selected ? LunaTheme.Surface : LunaTheme.Field;
        Color foreground = primary ? LunaTheme.Canvas : tab && !selected || !Enabled ? LunaTheme.Muted : LunaTheme.Ink;
        double hover = Enabled ? HoverAmount() : 0;
        if (Enabled && (hover > 0 || pressed))
            background = LunaTheme.Mix(background, LunaTheme.Ink, pressed ? .19 : .115 * hover);
        Rectangle shape = Rectangle.Inflate(ClientRectangle, -1, -1);
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using var path = LunaTheme.Rounded(shape, Math.Max(6, 9 * DeviceDpi / 96));
        if (!tab || hover > 0 || selected)
        {
            using var brush = new SolidBrush(background);
            e.Graphics.FillPath(brush, path);
        }
        if (!tab || Focused || selected)
        {
            Color stroke = primary ? LunaTheme.Mix(LunaTheme.Gold, LunaTheme.Ink, .28) : LunaTheme.Border;
            if (Focused || selected) stroke = LunaTheme.Gold;
            using var pen = new Pen(stroke);
            e.Graphics.DrawPath(pen, path);
        }
        if (Focused && primary) ControlPaint.DrawFocusRectangle(e.Graphics, Rectangle.Inflate(shape, -4, -4), foreground, background);

        Rectangle label = Rectangle.FromLTRB(Padding.Left + 4, Padding.Top, Width - Padding.Right - 4, Height - Padding.Bottom);
        if (label.Width <= 0 || label.Height <= 0) return;
        var alignment = TextAlign == ContentAlignment.MiddleLeft
            ? TextFormatFlags.Left | TextFormatFlags.WordBreak
            : TextFormatFlags.HorizontalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis;
        TextRenderer.DrawText(e.Graphics, Text, Font, label, foreground,
            alignment | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix | TextFormatFlags.PreserveGraphicsClipping);
    }

    protected override void OnMouseEnter(EventArgs e) { base.OnMouseEnter(e); SetHover(true); }
    protected override void OnMouseLeave(EventArgs e) { pressed = false; base.OnMouseLeave(e); SetHover(false); }
    protected override void OnMouseDown(MouseEventArgs e) { pressed = e.Button == MouseButtons.Left; base.OnMouseDown(e); Invalidate(); }
    protected override void OnMouseUp(MouseEventArgs e) { pressed = false; base.OnMouseUp(e); Invalidate(); }
    protected override void OnMouseCaptureChanged(EventArgs e) { pressed = false; base.OnMouseCaptureChanged(e); Invalidate(); }
    protected override void OnGotFocus(EventArgs e) { base.OnGotFocus(e); Invalidate(); }
    protected override void OnLostFocus(EventArgs e) { base.OnLostFocus(e); Invalidate(); }

    private double HoverAmount() => hoverMotion is { Enabled: true }
        ? hoverFrom + (hoverTo - hoverFrom) * LunaMotion.EaseOut(Environment.TickCount64 - hoverStarted, HoverDuration)
        : hovered ? 1 : 0;

    private void SetHover(bool value)
    {
        double start = HoverAmount();
        hovered = value;
        hoverMotion?.Stop();
        if (LunaMotion.Enabled && Visible && Enabled)
        {
            hoverFrom = start;
            hoverTo = value ? 1 : 0;
            hoverStarted = Environment.TickCount64;
            if (hoverMotion is null)
            {
                hoverMotion = new System.Windows.Forms.Timer { Interval = 16 };
                hoverMotion.Tick += (_, _) =>
                {
                    if (!Visible || Environment.TickCount64 - hoverStarted >= HoverDuration) hoverMotion.Stop();
                    Invalidate();
                };
            }
            hoverMotion.Start();
        }
        Invalidate();
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) hoverMotion?.Dispose();
        base.Dispose(disposing);
    }
}
