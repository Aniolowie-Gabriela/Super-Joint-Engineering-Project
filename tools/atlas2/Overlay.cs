using System.Diagnostics;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using UiTimer = System.Windows.Forms.Timer;

namespace Atlas2;

internal sealed class Overlay : IDisposable
{
    private static readonly TimeSpan TargetCheckInterval = TimeSpan.FromMilliseconds(1500);
    private readonly BorderWindow window = new();
    private readonly UiTimer timer = new() { Interval = 80 };
    private GameFrame? currentFrame;
    private Rectangle screenBounds;
    private long lastTargetCheck;
    private Task<bool>? targetCheck;
    private Func<CancellationToken, Task<bool>>? verifyCampaignOrWidget;
    private CancellationTokenSource? targetLifetime;
    private RectangleF? sceneTarget;
    private bool disposed;

    public Overlay() => timer.Tick += CheckVisibility;
    public event Action? TargetHidden;

    public bool Show(GameFrame frame, RectangleF target, Func<bool> canShow,
        Func<CancellationToken, Task<bool>> verifyCampaignOrWidget, bool verifyScene)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        Hide();
        if (!canShow() || !GameWindow.TryMapTarget(frame, target, out Rectangle targetBounds))
            return false;

        Rectangle bounds = window.PlacePointer(frame, targetBounds);
        if (verifyScene && !GameWindow.IsCurrent(frame, target) || !IsUncovered(frame.Window, bounds))
            return false;

        // Check focus again after the frame comparison and the Z-order check.
        if (!GameWindow.IsCurrent(frame) || !canShow())
            return false;

        screenBounds = bounds;
        window.Bounds = bounds;
        window.BeginEntrance();
        window.Show();
        if (!window.Visible || window.Bounds != bounds || !GameWindow.IsCurrent(frame) || !canShow())
        {
            Hide();
            return false;
        }
        currentFrame = frame;
        sceneTarget = verifyScene ? target : null;
        this.verifyCampaignOrWidget = verifyCampaignOrWidget;
        targetLifetime = new CancellationTokenSource();
        lastTargetCheck = Stopwatch.GetTimestamp();
        timer.Start();
        return true;
    }

    public void Hide()
    {
        bool hadTarget = currentFrame is not null;
        timer.Stop();
        currentFrame = null;
        targetCheck = null;
        targetLifetime?.Cancel();
        targetLifetime?.Dispose();
        targetLifetime = null;
        verifyCampaignOrWidget = null;
        window.EndEntrance();
        window.Hide();
        if (hadTarget) TargetHidden?.Invoke();
    }

    private void CheckVisibility(object? sender, EventArgs args)
    {
        if (currentFrame is not { } frame || !GameWindow.IsCurrent(frame) || !IsUncovered(frame.Window, screenBounds))
        {
            Hide();
            return;
        }

        if (targetCheck is { IsCompleted: true } completed)
        {
            targetCheck = null;
            if (!completed.IsCompletedSuccessfully || !completed.Result)
            {
                _ = completed.Exception;
                Hide();
                return;
            }
        }

        if (targetCheck is null && Stopwatch.GetElapsedTime(lastTargetCheck) >= TargetCheckInterval)
        {
            lastTargetCheck = Stopwatch.GetTimestamp();
            targetCheck = CheckTarget(frame, sceneTarget, verifyCampaignOrWidget!, targetLifetime!.Token);
        }
    }

    private static async Task<bool> CheckTarget(GameFrame frame, RectangleF? target,
        Func<CancellationToken, Task<bool>> verifyCampaignOrWidget, CancellationToken token)
    {
        try
        {
            if (target is { } region && !await Task.Run(() => GameWindow.IsCurrent(frame, region), token))
                return false;
            return !token.IsCancellationRequested && await verifyCampaignOrWidget(token);
        }
        catch (Exception error) when (error is IOException or TimeoutException or InvalidOperationException or
            ExternalException or OperationCanceledException)
        {
            return false;
        }
    }

    private bool IsUncovered(nint game, Rectangle target)
    {
        const uint previousInZOrder = 3;
        nint ownWindow = window.IsHandleCreated ? window.Handle : 0;
        nint above = GetWindow(game, previousInZOrder);
        for (int inspected = 0; above != 0 && inspected < 512;
             inspected++, above = GetWindow(above, previousInZOrder))
        {
            if (above == ownWindow || !IsWindowVisible(above) || IsIconic(above))
                continue;
            if (DwmGetWindowAttribute(above, 14, out int cloaked, sizeof(int)) == 0 && cloaked != 0)
                continue;
            if (DwmGetWindowAttribute(above, 9, out NativeRect visible, Marshal.SizeOf<NativeRect>()) != 0 &&
                !GetWindowRect(above, out visible))
                continue;
            if (target.IntersectsWith(Rectangle.FromLTRB(visible.Left, visible.Top, visible.Right, visible.Bottom)))
                return false;
        }
        return above == 0;
    }

    public void Dispose()
    {
        if (disposed)
            return;
        Hide();
        disposed = true;
        timer.Dispose();
        window.Dispose();
    }

    private sealed class BorderWindow : Form
    {
        private static readonly Color ClearColor = Color.FromArgb(255, 0, 255);
        private static readonly Color HighlightColor = LunaTheme.Gold;
        private readonly UiTimer motion = new() { Interval = 16 };
        private Rectangle target;
        private Point[] arrow = [];
        private long entranceStart;
        private int arrowDirection, travel;

        public BorderWindow()
        {
            AutoScaleMode = AutoScaleMode.None;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            TopMost = true;
            BackColor = ClearColor;
            TransparencyKey = ClearColor;
            DoubleBuffered = true;
            motion.Tick += (_, _) =>
            {
                if (Environment.TickCount64 - entranceStart >= 310) motion.Stop();
                Invalidate();
            };
        }

        protected override bool ShowWithoutActivation => true;

        public Rectangle PlacePointer(GameFrame frame, Rectangle targetBounds)
        {
            int size = Math.Clamp((int)(GetDpiForWindow(frame.Window) * 34 / 96), 26, 68);
            bool fromRight = frame.ClientBounds.Right - targetBounds.Right >= size ||
                targetBounds.Left - frame.ClientBounds.Left < size;
            int tipX = fromRight ? targetBounds.Right - 1 : targetBounds.Left;
            int y = Math.Clamp(targetBounds.Top + targetBounds.Height / 2,
                frame.ClientBounds.Top + size / 3, frame.ClientBounds.Bottom - size / 3 - 1);
            int direction = fromRight ? 1 : -1;
            int length = Math.Min(size, fromRight ? frame.ClientBounds.Right - tipX - 3 :
                tipX - frame.ClientBounds.Left - 2);
            if (length < size / 2)
            {
                direction = -direction;
                length = size;
            }
            int shoulder = length / 2;
            travel = Math.Min(size / 3, direction > 0 ? frame.ClientBounds.Right - (tipX + length) - 3 :
                tipX - length - frame.ClientBounds.Left - 2);
            travel = Math.Max(0, travel);
            arrowDirection = direction;
            Point[] screen = [
                new(tipX, y), new(tipX + shoulder * direction, y - size / 3),
                new(tipX + shoulder * direction, y - size / 7), new(tipX + length * direction, y - size / 7),
                new(tipX + length * direction, y + size / 7), new(tipX + shoulder * direction, y + size / 7),
                new(tipX + shoulder * direction, y + size / 3)
            ];
            var pointer = Rectangle.FromLTRB(screen.Min(p => p.X) - 2, screen.Min(p => p.Y) - 2,
                screen.Max(p => p.X) + 3, screen.Max(p => p.Y) + 3);
            if (direction > 0) pointer.Width += travel;
            else pointer = new Rectangle(pointer.Left - travel, pointer.Top, pointer.Width + travel, pointer.Height);
            Rectangle bounds = Rectangle.Intersect(frame.ClientBounds, Rectangle.Union(targetBounds, pointer));
            target = targetBounds;
            target.Offset(-bounds.Left, -bounds.Top);
            arrow = screen.Select(p => new Point(p.X - bounds.Left, p.Y - bounds.Top)).ToArray();
            Invalidate();
            return bounds;
        }

        internal void BeginEntrance()
        {
            entranceStart = Environment.TickCount64;
            if (LunaMotion.Enabled) motion.Start();
        }

        internal void EndEntrance() => motion.Stop();

        protected override void Dispose(bool disposing)
        {
            if (disposing) motion.Dispose();
            base.Dispose(disposing);
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == 0x0084) // WM_NCHITTEST
            {
                message.Result = -1; // HTTRANSPARENT
                return;
            }
            base.WndProc(ref message);
        }

        protected override CreateParams CreateParams
        {
            get
            {
                const int transparent = 0x20;
                const int toolWindow = 0x80;
                const int layered = 0x80000;
                const int noActivate = 0x08000000;
                CreateParams parameters = base.CreateParams;
                parameters.ExStyle |= transparent | toolWindow | layered | noActivate;
                return parameters;
            }
        }

        protected override void OnPaint(PaintEventArgs args)
        {
            base.OnPaint(args);
            Rectangle outer = target;
            if (outer.Width < 4 || outer.Height < 4)
                return;

            var g = args.Graphics;
            // The layered window uses a color key. Opaque edges avoid magenta fringes over the map.
            g.SmoothingMode = SmoothingMode.None;
            double remaining = motion.Enabled ? 1 - LunaMotion.EaseOut(Environment.TickCount64 - entranceStart, 310) : 0;
            using var outline = new Pen(Color.FromArgb(13, 19, 27), 4);
            using var edge = new Pen(HighlightColor, 2);
            outer.Inflate(-2, -2);
            if (outer.Width > 0 && outer.Height > 0)
            {
                g.DrawRectangle(outline, outer);
                g.DrawRectangle(edge, outer);
            }
            if (arrow.Length == 0) return;
            using var fill = new SolidBrush(HighlightColor);
            g.TranslateTransform((float)(arrowDirection * travel * remaining), 0);
            g.DrawPolygon(outline, arrow);
            g.FillPolygon(fill, arrow);
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct NativeRect
    {
        public int Left, Top, Right, Bottom;
    }

    [DllImport("user32.dll")] private static extern nint GetWindow(nint window, uint command);
    [DllImport("user32.dll")] private static extern uint GetDpiForWindow(nint window);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(nint window);
    [DllImport("user32.dll")] private static extern bool IsIconic(nint window);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(nint window, out NativeRect rect);
    [DllImport("dwmapi.dll")] private static extern int DwmGetWindowAttribute(
        nint window, int attribute, out NativeRect value, int bytes);
    [DllImport("dwmapi.dll")] private static extern int DwmGetWindowAttribute(
        nint window, int attribute, out int value, int bytes);
}
