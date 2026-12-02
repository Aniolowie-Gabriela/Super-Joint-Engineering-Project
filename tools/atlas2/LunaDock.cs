using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using UiTimer = System.Windows.Forms.Timer;

namespace Atlas2;

internal enum LunaDockMode { Ready, Recording, Transcribing, Draft, Waiting, Answer, Lesson, Error, Minimized }

internal enum LunaDockAction
{
    Record, Stop, Send, Cancel, Collapse, OpenText, EditText, Next, Show, TakeOver, Resume, Retry, VoiceSettings, Write, FollowUp,
    ChooseSave, Minimize, Restore, WriteReply
}

internal sealed record LunaDockState(LunaDockMode Mode, string Text = "", LunaDockAction? Primary = null,
    LunaDockAction? Secondary = null, bool CanUseVoice = true, string? Headline = null, string? Source = null,
    bool CanCollapse = true, string? VoiceSetup = null);

internal sealed class LunaDock : Form
{
    private const int NoActivate = 0x08000000;
    private const int ToolWindow = 0x80;
    private const int MouseActivate = 0x21;
    private const int DoNotActivate = 3;
    private const uint ForegroundEvent = 3;
    private const int EntranceMilliseconds = 230;
    private readonly LunaDockView view = new() { Dock = DockStyle.Fill };
    private readonly UiTimer timer = new() { Interval = 16 };
    private readonly ForegroundChanged foregroundChanged;
    private nint gameWindow, watchedWindow, focusHook;
    private nint editingWindow;
    private uint editingProcess;
    private LunaDockEditMode editingMode;
    private LunaDockEditor? editor;
    private DockTextSelection? requestedSelection;
    private uint watchedSince;
    private bool focusLost;
    private Rectangle gameBounds;
    private Rectangle? pointerTarget;
    private long enteredAt;
    private bool animate;
    private bool entering;
    private Size measuredFrom, measuredSize;
    private Point? preferredOffset;
    private DockDrag? drag;
    private sealed record DockDrag(Point Pointer, Point Origin, Rectangle Area);

    public LunaDock()
    {
        AutoScaleMode = AutoScaleMode.None;
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = false;
        TopMost = true;
        Text = AccessibleName = "Luna w grze";
        Controls.Add(view);
        foregroundChanged = (_, _, window, _, _, _, when) => OnGameFocusChanged(window, when);
        view.ActionRequested += RequestAction;
        view.MouseDown += (_, e) =>
        {
            if (e.Button != MouseButtons.Left || !Visible || GetForegroundWindow() != gameWindow) return;
            entering = false;
            Opacity = 1;
            drag = new DockDrag(view.PointToScreen(e.Location), Location, PlacementArea());
            UpdateAnimation();
        };
        view.MouseMove += (_, _) => AdvanceDrag();
        view.MouseUp += (_, e) => { if (e.Button == MouseButtons.Left) AdvanceDrag(); };
        view.DraftWordRequested += selection =>
        {
            requestedSelection = selection;
            try { RequestAction(LunaDockAction.EditText); }
            finally { requestedSelection = null; }
        };
        timer.Tick += (_, _) => Advance();
    }

    public event Action<LunaDockAction>? ActionRequested;
    public event Action<nint>? GameFocusLost;
    public event Action<LunaDockEditResult>? EditCompleted;
    public bool IsEditing => editingWindow != 0;
    public bool IsEditorForeground => IsEditing && editor is { IsHandleCreated: true } && GetForegroundWindow() == editor.Handle;

    private void RequestAction(LunaDockAction action)
    {
        if (drag is not null) return;
        if (gameWindow != 0 && GetForegroundWindow() == gameWindow)
            ActionRequested?.Invoke(action);
        else
            HideImmediately();
    }

    public bool BeginEdit(LunaDockEditMode mode, string text)
    {
        nint window = gameWindow;
        if (IsEditing || window == 0 || GetForegroundWindow() != window ||
            GetWindowThreadProcessId(window, out uint process) == 0) return false;

        if (editor is null)
        {
            editor = new LunaDockEditor();
            editor.ActionRequested += reason => CompleteEdit(reason);
        }
        bool hasDraftText = view.State.Mode == LunaDockMode.Draft;
        editor.Configure(hasDraftText ? Bounds : EditorBounds(), view.DisplayDpi, mode, text,
            hasDraftText && view.State.Text == text ? requestedSelection : null);
        if (GetForegroundWindow() != window) return false;

        editingWindow = window;
        editingProcess = process;
        editingMode = mode;
        bool opened = false;
        try
        {
            timer.Stop();
            Hide();
            editor.Show();
            if (!IsEditorForeground && IsEditing && GetForegroundWindow() == window) editor.Activate();
            if (!IsEditorForeground) return false;
            editor.FocusInput();
            opened = true;
            return true;
        }
        finally
        {
            if (!opened)
            {
                editingWindow = 0;
                editor.Hide();
                if (GetForegroundWindow() == window) UpdateGame(window, gameBounds);
            }
        }
    }

    private Rectangle EditorBounds()
    {
        Rectangle area = PlacementArea();
        var size = new Size(Math.Min(view.ScalePixels(464), area.Width), Math.Min(view.ScalePixels(128), area.Height));
        return LunaDockPlacement.Position(area, size, preferredOffset, pointerTarget);
    }

    private void CompleteEdit(LunaDockEditReason reason, bool revealDock = true)
    {
        if (editingWindow == 0 || editor is null) return;
        nint window = editingWindow;
        bool wasEditingInForeground = IsEditorForeground;
        if (!wasEditingInForeground) reason = LunaDockEditReason.Preserve;
        editingWindow = 0;
        string text = editor.EditorText;
        GetWindowThreadProcessId(window, out uint process);
        bool sameGame = process != 0 && process == editingProcess;
        if (reason != LunaDockEditReason.Preserve && wasEditingInForeground && sameGame &&
            GetForegroundWindow() == editor.Handle)
            GameWindow.TryActivate(window, editingProcess, editor.Handle);

        editor.Hide();
        bool gameInForeground = sameGame && GetForegroundWindow() == window;
        EditCompleted?.Invoke(new LunaDockEditResult(editingMode, reason, text, window, gameInForeground));
        if (revealDock && gameInForeground && GetForegroundWindow() == window) UpdateGame(window, gameBounds);
    }

    public void WatchGameFocus(nint window)
    {
        _ = Handle;
        watchedWindow = window;
        watchedSince = unchecked((uint)Environment.TickCount);
        focusLost = false;
    }

    private void OnGameFocusChanged(nint window, uint when)
    {
        nint tracked = watchedWindow;
        // WinEvent delivery is queued. Its timestamp uses the same wrapping system clock as TickCount.
        if (tracked == 0 || unchecked((int)(when - watchedSince)) < 0) return;
        if (IsEditorForeground || editor is { IsHandleCreated: true } && window == editor.Handle) return;
        if (window == tracked)
        {
            focusLost = false;
        }
        else if (!focusLost)
        {
            focusLost = true;
            GameFocusLost?.Invoke(tracked);
            if (gameWindow == tracked && GetForegroundWindow() != tracked) HideImmediately();
        }
    }

    public void UpdateGame(nint window, Rectangle clientBounds)
    {
        if (IsEditorForeground) return;
        if (IsEditing) CompleteEdit(LunaDockEditReason.Preserve, revealDock: false);
        if (window == 0 || GetForegroundWindow() != window)
        {
            HideImmediately();
            return;
        }

        if (window != watchedWindow) WatchGameFocus(window);
        bool moved = window != gameWindow || clientBounds != gameBounds;
        if (moved) drag = null;
        gameWindow = window;
        gameBounds = clientBounds;
        var rectangle = new MonitorRect(clientBounds);
        nint monitor = MonitorFromRect(in rectangle, 2);
        uint dpi = GetDpiForMonitor(monitor, 0, out uint monitorDpi, out _) == 0 ? monitorDpi : GetDpiForWindow(window);
        if (view.SetDpi(dpi == 0 ? 96 : (int)dpi))
        {
            measuredFrom = Size.Empty;
            moved = true;
        }
        if (!Visible)
        {
            animate = LunaMotion.Enabled;
            StartEntrance();
            if (!Place()) return;
            Show();
            if (GetForegroundWindow() != window) HideImmediately();
            else UpdateAnimation();
        }
        else if (moved)
        {
            Place();
        }
    }

    public void SetState(LunaDockState state)
    {
        LunaDockState previous = view.State;
        if (!view.SetState(state)) return;
        measuredFrom = Size.Empty;
        if (!Visible) return;
        bool transition = state.Mode != previous.Mode ||
            state.Mode is LunaDockMode.Answer or LunaDockMode.Lesson && state.Headline != previous.Headline;
        if (transition && drag is null)
        {
            animate = LunaMotion.Enabled;
            StartEntrance();
        }
        view.AnimateActivity = animate;
        Place();
        UpdateAnimation();
    }

    public void SetLevel(float level)
    {
        view.SetLevel(level, animate);
        if (Visible && view.NeedsMeterRefresh) timer.Start();
    }

    public void AvoidTarget(Rectangle? screenTarget)
    {
        if (screenTarget == pointerTarget) return;
        pointerTarget = screenTarget;
        if (Visible) Place();
    }

    public void HideImmediately()
    {
        CompleteEdit(LunaDockEditReason.Preserve, revealDock: false);
        gameWindow = 0;
        drag = null;
        entering = false;
        timer.Stop();
        Hide();
        view.ClearLevel();
    }

    private Rectangle PlacementArea()
    {
        Rectangle viewport = Rectangle.Intersect(gameBounds, Screen.FromRectangle(gameBounds).Bounds);
        int margin = view.ScalePixels(16);
        return Rectangle.Inflate(viewport, -margin, -margin);
    }

    private bool Place()
    {
        Rectangle area = PlacementArea();
        Size maximum = area.Size;
        if (maximum != measuredFrom)
        {
            measuredFrom = maximum;
            measuredSize = view.MeasureDock(maximum);
        }
        Size size = measuredSize;
        if (size.IsEmpty)
        {
            HideImmediately();
            return false;
        }

        double remaining = entering ? 1 - LunaMotion.EaseOut(Environment.TickCount64 - enteredAt, EntranceMilliseconds) : 0;
        var bounds = LunaDockPlacement.Position(area, size, preferredOffset, drag is null ? pointerTarget : null);
        if (preferredOffset is null && drag is null)
        {
            int shiftY = (int)Math.Round(view.ScalePixels(8) * remaining);
            var shown = new Rectangle(bounds.X, bounds.Y + (bounds.Top > area.Top ? shiftY : -shiftY), size.Width, size.Height);
            if (pointerTarget is not { } target || !shown.IntersectsWith(target)) bounds = shown;
        }
        double opacity = 1 - .18 * remaining;
        if (Opacity != opacity) Opacity = opacity;
        if (Bounds != bounds) Bounds = bounds;
        return true;
    }

    private void AdvanceDrag()
    {
        if (drag is not { } active) return;
        var pointer = Cursor.Position;
        int dx = pointer.X - active.Pointer.X, dy = pointer.Y - active.Pointer.Y;
        if (Math.Abs(dx) >= view.ScalePixels(3) || Math.Abs(dy) >= view.ScalePixels(3))
        {
            var desired = new Point(active.Origin.X + dx, active.Origin.Y + dy);
            Location = LunaDockPlacement.Clamp(active.Area, Size, desired);
            preferredOffset = new Point(Left - active.Area.Left, Top - active.Area.Top);
        }
        if ((MouseButtons & MouseButtons.Left) == 0) EndDrag();
    }

    private void EndDrag()
    {
        if (drag is null) return;
        drag = null;
        if (Visible) Place();
        UpdateAnimation();
    }

    private void StartEntrance()
    {
        enteredAt = Environment.TickCount64;
        entering = animate;
        view.AnimateActivity = animate;
    }

    private void UpdateAnimation()
    {
        if (Visible && (drag is not null || entering || animate && view.ShowsActivity || view.NeedsMeterRefresh)) timer.Start();
        else timer.Stop();
    }

    private void Advance()
    {
        if (gameWindow == 0 || GetForegroundWindow() != gameWindow)
        {
            HideImmediately();
            return;
        }
        if (entering)
        {
            entering = Environment.TickCount64 - enteredAt < EntranceMilliseconds;
            Place();
        }
        // A non-activating window does not own screen-wide mouse capture.
        // Poll while held so quick drags continue even outside the overlay.
        AdvanceDrag();
        view.AdvanceAnimation();
        UpdateAnimation();
    }

    protected override bool ShowWithoutActivation => true;

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams parameters = base.CreateParams;
            parameters.ExStyle |= NoActivate | ToolWindow;
            return parameters;
        }
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        focusHook = SetWinEventHook(ForegroundEvent, ForegroundEvent, 0, foregroundChanged, 0, 0, 0);
    }

    protected override void OnHandleDestroyed(EventArgs e)
    {
        if (focusHook != 0)
        {
            UnhookWinEvent(focusHook);
            focusHook = 0;
        }
        base.OnHandleDestroyed(e);
    }

    protected override void WndProc(ref Message message)
    {
        if (message.Msg == MouseActivate)
        {
            message.Result = DoNotActivate;
            return;
        }
        base.WndProc(ref message);
    }

    protected override void OnSizeChanged(EventArgs e)
    {
        base.OnSizeChanged(e);
        if (view is null || ClientSize.Width < 2 || ClientSize.Height < 2) return;
        using GraphicsPath shape = LunaTheme.Rounded(ClientRectangle, view.CornerRadius);
        Region = new Region(shape);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            editingWindow = 0;
            editor?.Dispose();
            timer.Dispose();
        }
        base.Dispose(disposing);
    }

    private delegate void ForegroundChanged(nint hook, uint eventType, nint window, int item, int child, uint thread, uint time);
    [StructLayout(LayoutKind.Sequential)]
    private readonly struct MonitorRect(Rectangle bounds)
    {
        public readonly int Left = bounds.Left, Top = bounds.Top, Right = bounds.Right, Bottom = bounds.Bottom;
    }
    [DllImport("user32.dll")] private static extern nint GetForegroundWindow();
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(nint window, out uint process);
    [DllImport("user32.dll")] private static extern uint GetDpiForWindow(nint window);
    [DllImport("user32.dll")] private static extern nint MonitorFromRect(in MonitorRect bounds, uint flags);
    [DllImport("shcore.dll")] private static extern int GetDpiForMonitor(nint monitor, int type, out uint x, out uint y);
    [DllImport("user32.dll")] private static extern nint SetWinEventHook(uint min, uint max, nint dll,
        ForegroundChanged callback, uint process, uint thread, uint flags);
    [DllImport("user32.dll")] private static extern bool UnhookWinEvent(nint hook);
}

internal sealed class LunaDockView : Control
{
    private const TextFormatFlags MetadataFlags = TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix |
        TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis;
    private static readonly Color DockTop = Color.FromArgb(29, 38, 53);
    private static readonly Color DockBottom = LunaTheme.Canvas;
    private static readonly Color Border = LunaTheme.Border;
    private static readonly Color Ink = LunaTheme.Ink;
    private static readonly Color Muted = LunaTheme.Muted;
    private static readonly Color Gold = LunaTheme.Gold;
    private readonly ToolTip tips = new() { InitialDelay = 350, ReshowDelay = 150, ShowAlways = true };
    private readonly Bitmap measureCanvas = new(1, 1);
    private readonly float[] voiceHistory = new float[24];
    private readonly DockButton lead, auxiliary, primary, extra, minimize, writeReply, voiceSetup;
    private readonly LunaDockTextBox draftText = new(passive: true) { Visible = false };
    private int dpi = 96;
    private Font body = new("Segoe UI", 15, FontStyle.Regular, GraphicsUnit.Pixel);
    private Font button = new("Segoe UI Semibold", 14, FontStyle.Regular, GraphicsUnit.Pixel);
    private Font headline = new("Segoe UI Semibold", 20, FontStyle.Regular, GraphicsUnit.Pixel);
    private Rectangle meter;
    private int latestSample;
    private float requestedLevel, displayLevel;

    internal LunaDockView()
    {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
            ControlStyles.ResizeRedraw, true);
        BackColor = DockBottom;
        Cursor = Cursors.SizeAll;
        AccessibleDescription = "Przeciągnij nakładkę, aby ją przesunąć.";
        lead = AddButton();
        auxiliary = AddButton();
        primary = AddButton();
        extra = AddButton();
        minimize = AddButton();
        writeReply = AddButton();
        voiceSetup = AddButton();
        draftText.Font = body;
        draftText.EditWord += selection => DraftWordRequested?.Invoke(selection);
        Controls.Add(draftText);
        ConfigureButtons();
    }

    internal event Action<LunaDockAction>? ActionRequested;
    internal event Action<DockTextSelection>? DraftWordRequested;
    internal LunaDockState State { get; private set; } = new(LunaDockMode.Ready);
    internal int DisplayDpi => dpi;
    internal bool AnimateActivity { get; set; }
    internal bool ShowsActivity => State.Mode is LunaDockMode.Waiting or LunaDockMode.Transcribing;
    internal bool NeedsMeterRefresh => State.Mode == LunaDockMode.Recording && Math.Abs(requestedLevel - displayLevel) >= .003f;
    internal int CornerRadius => ScalePixels(State.Mode == LunaDockMode.Ready ? 25 : 24);
    private int RowHeight => ScalePixels(38);
    private int TextInset => ScalePixels(19);
    private int ChromeHeight => RowHeight + ScalePixels(9) + ScalePixels(4) + TopInset;
    private int TopInset => ScalePixels(minimize.HasAction && State.Mode != LunaDockMode.Ready ? 33 : 17);
    private Font HeadlineFont => State.Mode == LunaDockMode.Lesson ? button : headline;
    private int HeadlineHeight => string.IsNullOrWhiteSpace(State.Headline) ? 0 : HeadlineFont.Height + ScalePixels(3);
    private int SourceHeight => string.IsNullOrWhiteSpace(State.Source) ? 0 : button.Height + ScalePixels(4);
    private int VoiceSetupHeight => State.VoiceSetup is null ? 0 : ScalePixels(30);
    internal int ScalePixels(int pixels) => (int)Math.Round(pixels * dpi / 96.0);

    internal bool SetDpi(int value)
    {
        if (dpi == value) return false;
        dpi = value;
        Font previousBody = body, previousButton = button, previousHeadline = headline;
        // Updating the native draft field can run layout immediately.
        // The layout must see the new fonts before the old fonts are released.
        body = new Font("Segoe UI", ScalePixels(15), FontStyle.Regular, GraphicsUnit.Pixel);
        button = new Font("Segoe UI Semibold", ScalePixels(14), FontStyle.Regular, GraphicsUnit.Pixel);
        headline = new Font("Segoe UI Semibold", ScalePixels(20), FontStyle.Regular, GraphicsUnit.Pixel);
        draftText.Font = body;
        previousBody.Dispose();
        previousButton.Dispose();
        previousHeadline.Dispose();
        PerformLayout();
        Invalidate(true);
        return true;
    }

    internal bool SetState(LunaDockState state)
    {
        if (State == state) return false;
        LunaDockState previous = State;
        State = state;
        AccessibleName = string.Join(Environment.NewLine, new[] { state.Headline, BodyText, state.Source }
            .Where(text => !string.IsNullOrWhiteSpace(text)));
        draftText.Visible = state.Mode == LunaDockMode.Draft && !string.IsNullOrWhiteSpace(state.Text);
        if (state.Mode == LunaDockMode.Draft && (previous.Mode != LunaDockMode.Draft || previous.Text != state.Text))
            draftText.Text = state.Text;
        if (previous.Mode == LunaDockMode.Recording && state.Mode != LunaDockMode.Recording) ClearLevel();
        if (previous.Mode != state.Mode || previous.CanUseVoice != state.CanUseVoice ||
            previous.Primary != state.Primary || previous.Secondary != state.Secondary ||
            previous.CanCollapse != state.CanCollapse || previous.VoiceSetup != state.VoiceSetup)
            ConfigureButtons();
        Invalidate(true);
        return true;
    }

    internal void SetLevel(float level, bool smoothly)
    {
        if (State.Mode != LunaDockMode.Recording) return;
        voiceHistory[latestSample] = requestedLevel;
        latestSample = (latestSample + 1) % voiceHistory.Length;
        requestedLevel = float.IsFinite(level) ? Math.Clamp(level, 0, 1) : 0;
        if (!smoothly) displayLevel = requestedLevel;
        if (!meter.IsEmpty) Invalidate(meter);
    }

    internal void ClearLevel()
    {
        Array.Clear(voiceHistory);
        requestedLevel = displayLevel = 0;
        if (!meter.IsEmpty) Invalidate(meter);
    }

    internal void AdvanceAnimation()
    {
        if (ShowsActivity)
        {
            Invalidate(ActivityBand());
            return;
        }
        if (State.Mode != LunaDockMode.Recording) return;
        float change = requestedLevel - displayLevel;
        displayLevel = Math.Abs(change) < .01f ? requestedLevel : displayLevel + change * (change > 0 ? .52f : .27f);
        if (!meter.IsEmpty) Invalidate(meter);
    }

    internal Size MeasureDock(Size maximum)
    {
        if (State.Mode == LunaDockMode.Minimized)
            return maximum.Width >= ScalePixels(92) && maximum.Height >= ScalePixels(44)
                ? new Size(ScalePixels(92), ScalePixels(44)) : Size.Empty;
        int reserved = ChromeHeight + HeadlineHeight + SourceHeight + VoiceSetupHeight;
        bool canOmitBody = State.Mode == LunaDockMode.Answer && (HeadlineHeight > 0 || SourceHeight > 0);
        int minimumHeight = State.Mode == LunaDockMode.Ready ? ScalePixels(50) : reserved + (canOmitBody ? 0 : body.Height);
        if (maximum.Width < ScalePixels(155) || maximum.Height < minimumHeight) return Size.Empty;
        if (State.Mode == LunaDockMode.Ready)
        {
            int readyWidth = primary.IdealWidth + auxiliary.IdealWidth + minimize.IdealWidth + ScalePixels(53);
            return new Size(Math.Min(maximum.Width, readyWidth), ScalePixels(50));
        }
        int width = Math.Min(maximum.Width, ScalePixels(State.Mode is LunaDockMode.Transcribing or LunaDockMode.Waiting ? 352 : 464));

        using Graphics graphics = Graphics.FromImage(measureCanvas);
        using StringFormat format = TranscriptFormat();
        int maxLines = Math.Clamp((maximum.Height - reserved) / body.Height, 0, 3);
        if (maxLines == 0) return new Size(width, reserved);
        graphics.MeasureString(BodyText, body, new SizeF(width - 2 * TextInset, maxLines * body.Height),
            format, out _, out int lines);
        return new Size(width, reserved + Math.Clamp(lines, 1, maxLines) * body.Height);
    }

    private string BodyText => string.IsNullOrWhiteSpace(State.Text) ? State.Mode switch
    {
        LunaDockMode.Ready => State.CanUseVoice ? "Nagraj pytanie" : "Napisz do Luny",
        LunaDockMode.Minimized => "Rozwiń Lunę",
        LunaDockMode.Recording => "Słucham…",
        LunaDockMode.Transcribing => "Spisuję pytanie…",
        LunaDockMode.Draft => "Sprawdź pytanie przed wysłaniem.",
        LunaDockMode.Waiting => "Luna przygotowuje odpowiedź…",
        LunaDockMode.Error => "Nie udało się dokończyć. Spróbuj ponownie.",
        _ => ""
    } : State.Text;

    private DockButton AddButton()
    {
        var control = new DockButton(this);
        control.Click += (_, _) => ActionRequested?.Invoke(control.Action);
        Controls.Add(control);
        return control;
    }

    private void ConfigureButtons()
    {
        SuspendLayout();
        (LunaDockAction? Left, LunaDockAction? Auxiliary, LunaDockAction? Primary) actions = State.Mode switch
        {
            LunaDockMode.Ready when State.CanUseVoice => (null, LunaDockAction.Write, LunaDockAction.Record),
            LunaDockMode.Ready => (null, LunaDockAction.VoiceSettings, LunaDockAction.Write),
            LunaDockMode.Minimized => (null, null, LunaDockAction.Restore),
            LunaDockMode.Recording => (LunaDockAction.Cancel, LunaDockAction.Stop, LunaDockAction.Send),
            LunaDockMode.Transcribing or LunaDockMode.Waiting => (LunaDockAction.Cancel, null, null),
            LunaDockMode.Draft => (LunaDockAction.Cancel, LunaDockAction.EditText, LunaDockAction.Send),
            LunaDockMode.Answer when State.Primary == LunaDockAction.FollowUp =>
                (LunaDockAction.Collapse, LunaDockAction.OpenText, LunaDockAction.FollowUp),
            LunaDockMode.Lesson when State.Primary == LunaDockAction.Collapse => (null, State.Secondary, State.Primary),
            _ => (State.CanCollapse ? LunaDockAction.Collapse : null, State.Secondary, State.Primary)
        };
        Configure(lead, actions.Left, null, emphasized: false);
        bool canMinimize = State.CanCollapse && State.Mode is
            LunaDockMode.Ready or LunaDockMode.Draft or LunaDockMode.Answer or LunaDockMode.Error or LunaDockMode.Lesson;
        Configure(minimize, canMinimize ? LunaDockAction.Minimize : null, null, emphasized: false);
        bool canWrite = canMinimize && State.Mode is (LunaDockMode.Answer or LunaDockMode.Lesson) &&
            State.Primary != LunaDockAction.ChooseSave &&
            (State.Primary != LunaDockAction.FollowUp || State.CanUseVoice);
        Configure(writeReply, canWrite ? LunaDockAction.WriteReply : null, "Napisz", emphasized: false);
        Configure(voiceSetup, State.VoiceSetup is null ? null : LunaDockAction.VoiceSettings, State.VoiceSetup, emphasized: false);
        Configure(auxiliary, actions.Auxiliary, ButtonLabel(actions.Auxiliary), emphasized: false);
        Configure(extra, State.Mode == LunaDockMode.Answer && State.Primary == LunaDockAction.FollowUp &&
            State.Secondary is LunaDockAction.Resume or LunaDockAction.Show ? State.Secondary : null, null, emphasized: false);
        Configure(primary, actions.Primary, State.Mode switch
        {
            LunaDockMode.Ready when State.CanUseVoice => "Nagraj pytanie",
            LunaDockMode.Ready => "Napisz do Luny",
            LunaDockMode.Minimized => "Luna",
            LunaDockMode.Lesson when actions.Primary == LunaDockAction.Collapse => "Zakończ",
            _ => ButtonLabel(actions.Primary)
        }, emphasized: true);
        ResumeLayout(false);
        PerformLayout();
    }

    private string? ButtonLabel(LunaDockAction? action) => action switch
    {
        LunaDockAction.Write when State.Mode == LunaDockMode.Ready && State.CanUseVoice => "Napisz",
        LunaDockAction.VoiceSettings when State.Mode == LunaDockMode.Ready => "Ustaw mikrofon",
        LunaDockAction.Stop => "Zatrzymaj",
        LunaDockAction.EditText => "Popraw tekst",
        LunaDockAction.Send => "Wyślij",
        LunaDockAction.FollowUp when State.CanUseVoice => "Dopytaj głosem",
        LunaDockAction.FollowUp => "Dopytaj tekstem",
        LunaDockAction.OpenText when State.Mode is LunaDockMode.Answer or LunaDockMode.Lesson => "Pełna odpowiedź",
        _ => null
    };

    private void Configure(DockButton control, LunaDockAction? action, string? name, bool emphasized)
    {
        control.HasAction = action.HasValue;
        control.Visible = action.HasValue;
        if (action is not { } actual) return;
        control.Action = actual;
        control.Emphasized = emphasized;
        control.AccessibleName = name ?? ActionName(actual);
        string help = actual switch
        {
            LunaDockAction.Record => State.CanUseVoice ? "Nagraj pytanie" : "Włącz głos",
            LunaDockAction.Restore => "Rozwiń nakładkę Luny",
            LunaDockAction.WriteReply => "Napisz kolejne pytanie",
            LunaDockAction.FollowUp => State.CanUseVoice ? "Nagraj kolejne pytanie" : "Napisz kolejne pytanie",
            LunaDockAction.Send when State.Mode == LunaDockMode.Recording => "Zakończ nagranie i wyślij pytanie",
            LunaDockAction.OpenText when State.Mode is LunaDockMode.Answer or LunaDockMode.Lesson => "Tekst odpowiedzi i źródło",
            _ => control.AccessibleName
        };
        control.AccessibleDescription = help;
        control.ClearPress();
        tips.SetToolTip(control, help);
        control.Invalidate();
    }

    protected override void OnLayout(LayoutEventArgs e)
    {
        base.OnLayout(e);
        if (voiceSetup is null || Width < ScalePixels(80) || Height < ScalePixels(42)) return;
        int side = ScalePixels(10);
        int height = RowHeight;
        int gap = ScalePixels(5);
        if (State.Mode == LunaDockMode.Minimized)
        {
            primary.SetBounds(ScalePixels(29), ScalePixels(4), Width - ScalePixels(35), Height - ScalePixels(8));
            return;
        }
        int y = State.Mode == LunaDockMode.Ready ? (Height - height) / 2 : Height - height - ScalePixels(9);
        if (voiceSetup.HasAction)
            voiceSetup.SetBounds(side, y - VoiceSetupHeight, Math.Min(Width - 2 * side, voiceSetup.IdealWidth), VoiceSetupHeight);
        if (State.Mode == LunaDockMode.Ready)
        {
            int firstAction = ScalePixels(33);
            int minimizeWidth = Math.Min(ScalePixels(38), Width / 6);
            minimize.SetBounds(Width - side - minimizeWidth, y, minimizeWidth, height);
            int available = minimize.Left - gap - firstAction - gap;
            int promptWidth = Math.Min(primary.IdealWidth, available - height);
            int secondaryWidth = Math.Min(auxiliary.IdealWidth, available - promptWidth);
            primary.SetBounds(firstAction, y, promptWidth, height);
            auxiliary.SetBounds(minimize.Left - gap - secondaryWidth, y, secondaryWidth, height);
            meter = Rectangle.Empty;
            return;
        }

        if (minimize.HasAction)
            minimize.SetBounds(Width - side - ScalePixels(32), ScalePixels(3), ScalePixels(32), ScalePixels(27));
        if (writeReply.HasAction)
            writeReply.SetBounds(minimize.Left - gap - writeReply.IdealWidth, ScalePixels(3), writeReply.IdealWidth, ScalePixels(27));

        if (State.Mode == LunaDockMode.Draft)
        {
            Rectangle area = BodyArea(y);
            draftText.SetBounds(area.X, area.Y, area.Width, Math.Max(1, area.Height));
        }

        if (State.Mode == LunaDockMode.Answer && State.Primary == LunaDockAction.FollowUp)
        {
            int count = extra.HasAction ? 4 : 3;
            int available = Width - 2 * side - (count - 1) * gap;
            int minimum = Math.Min(height, available / (count + (extra.HasAction ? 2 : 1)));
            int remaining = available - count * minimum;
            int followWidth = Math.Min(primary.IdealWidth, minimum + remaining);
            remaining -= followWidth - minimum;
            int fullWidth = Math.Min(auxiliary.IdealWidth, minimum + remaining);
            remaining -= fullWidth - minimum;
            int right = Width - side;
            lead.SetBounds(side, y, minimum, height);
            primary.SetBounds(lead.Right + gap, y, followWidth, height);
            auxiliary.SetBounds(right - fullWidth, y, fullWidth, height);
            if (extra.HasAction)
            {
                int pauseWidth = Math.Min(extra.IdealWidth, minimum + remaining);
                extra.SetBounds(auxiliary.Left - gap - pauseWidth, y, pauseWidth, height);
            }
            return;
        }

        lead.SetBounds(side, y, height, height);
        int start = lead.HasAction ? lead.Right + gap : side;
        int room = Math.Max(height, Width - 2 * side - (lead.HasAction ? height + gap : 0));
        int primaryWidth = primary.HasAction ? Math.Min(room - (auxiliary.HasAction ? height + gap : 0), primary.IdealWidth) : 0;
        int end = Width - side;
        if (primary.HasAction)
        {
            primary.SetBounds(end - primaryWidth, y, primaryWidth, height);
            end -= primaryWidth + gap;
        }
        if (auxiliary.HasAction)
        {
            int auxiliaryWidth = Math.Min(auxiliary.IdealWidth, end - start);
            auxiliary.SetBounds(end - auxiliaryWidth, y, auxiliaryWidth, height);
            end -= auxiliaryWidth + gap;
        }
        meter = Rectangle.FromLTRB(start, y, Math.Max(start, end), y + height);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        if (Width < 2 || Height < 2) return;
        Graphics graphics = e.Graphics;
        graphics.SmoothingMode = SmoothingMode.AntiAlias;
        graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
        using GraphicsPath silhouette = LunaTheme.Rounded(new Rectangle(0, 0, Width - 1, Height - 1), CornerRadius);
        using var fill = new LinearGradientBrush(ClientRectangle, DockTop, DockBottom, LinearGradientMode.Vertical);
        using var frame = new Pen(Border);
        graphics.FillPath(fill, silhouette);
        graphics.DrawPath(frame, silhouette);
        DrawGrip(graphics);

        if (State.Mode is LunaDockMode.Ready or LunaDockMode.Minimized) return;
        Rectangle area = BodyArea(lead.Top);
        if (HeadlineHeight > 0)
            DrawHeadline(graphics, State.Headline!);
        if (SourceHeight > 0)
            DrawMetadata(graphics, State.Source!, button, Muted, area.Bottom + ScalePixels(2), SourceHeight);
        if (!draftText.Visible && area.Width > 0 && area.Height >= body.Height && area.IntersectsWith(e.ClipRectangle))
        {
            using var color = new SolidBrush(Ink);
            using StringFormat format = TranscriptFormat();
            string text = State.Mode == LunaDockMode.Recording ? LatestLines(graphics, area.Size, format) : BodyText;
            graphics.DrawString(text, body, color, area, format);
        }
        if (State.Mode == LunaDockMode.Recording && meter.IntersectsWith(e.ClipRectangle)) PaintMeter(graphics);
        if (ShowsActivity)
            LunaTheme.Progress(graphics, ActivityBand(), Environment.TickCount64, AnimateActivity, Gold);
    }

    private void DrawGrip(Graphics graphics)
    {
        bool ready = State.Mode is LunaDockMode.Ready or LunaDockMode.Minimized;
        int x = ready ? ScalePixels(18) : Width / 2;
        int y = ready ? Height / 2 : ScalePixels(8);
        int step = ScalePixels(5);
        int dot = Math.Max(2, ScalePixels(2));
        using var fill = new SolidBrush(Muted);
        for (int row = 0; row < 2; row++)
            for (int column = -1; column < 2; column++)
                graphics.FillEllipse(fill, x + column * step - dot / 2, y + row * step - step, dot, dot);
    }

    private Rectangle BodyArea(int rowTop) => Rectangle.FromLTRB(TextInset, TopInset + HeadlineHeight,
        Width - TextInset, rowTop - ScalePixels(4) - SourceHeight - VoiceSetupHeight);

    private Rectangle ActivityBand() => new(meter.Left + ScalePixels(7), meter.Top + meter.Height / 2,
        Math.Max(0, meter.Width - ScalePixels(15)), ScalePixels(3));

    private void DrawHeadline(Graphics graphics, string value)
    {
        Font font = HeadlineFont;
        var bounds = new Rectangle(TextInset, TopInset, Width - 2 * TextInset, HeadlineHeight);
        int measured = Measure(value);
        if (State.Mode == LunaDockMode.Answer && measured > bounds.Width) font = button;
        const string separator = " · ";
        int split = State.Mode == LunaDockMode.Lesson ? value.LastIndexOf(separator, StringComparison.Ordinal) : -1;
        if (split < 0 || measured <= bounds.Width)
        {
            TextRenderer.DrawText(graphics, value, font, bounds, Gold, MetadataFlags);
            return;
        }

        // Keep the supplied step count intact even if the chapter name has to be shortened.
        string count = value[(split + separator.Length)..];
        int countWidth = Math.Min(bounds.Width, Measure(count));
        var countBounds = new Rectangle(bounds.Right - countWidth, bounds.Top, countWidth, bounds.Height);
        var nameBounds = Rectangle.FromLTRB(bounds.Left, bounds.Top, countBounds.Left - ScalePixels(6), bounds.Bottom);
        if (nameBounds.Width > 0) TextRenderer.DrawText(graphics, value[..split], font, nameBounds, Gold, MetadataFlags);
        TextRenderer.DrawText(graphics, count, font, countBounds, Gold, MetadataFlags | TextFormatFlags.Right);

        int Measure(string text) => TextRenderer.MeasureText(graphics, text, font, new Size(int.MaxValue, int.MaxValue),
            MetadataFlags & ~TextFormatFlags.EndEllipsis).Width;
    }

    private void DrawMetadata(Graphics graphics, string value, Font font, Color color, int y, int height)
    {
        var bounds = new Rectangle(TextInset, y, Width - 2 * TextInset, height);
        TextRenderer.DrawText(graphics, value, font, bounds, color, MetadataFlags);
    }

    private static StringFormat TranscriptFormat() => new()
    {
        Trimming = StringTrimming.EllipsisWord,
        FormatFlags = StringFormatFlags.LineLimit
    };

    private string LatestLines(Graphics graphics, Size bounds, StringFormat format)
    {
        string text = BodyText;
        graphics.MeasureString(text, body, bounds, format, out int fitted, out _);
        if (fitted == text.Length) return text;

        // The visible end follows the speaker once the transcript exceeds three lines.
        int first = Math.Max(0, text.Length - 300);
        int last = text.Length;
        while (first < last)
        {
            int middle = first + (last - first) / 2;
            string suffix = "… " + text[middle..].TrimStart();
            graphics.MeasureString(suffix, body, bounds, format, out fitted, out _);
            if (fitted < suffix.Length) first = middle + 1;
            else last = middle;
        }

        if (first > 0 && first < text.Length && !char.IsWhiteSpace(text[first - 1]))
        {
            int nextSpace = text.IndexOf(' ', first);
            if (nextSpace >= 0 && nextSpace < text.Length - 1) first = nextSpace + 1;
            else if (char.IsLowSurrogate(text[first])) first++;
        }
        return "… " + text[first..].TrimStart();
    }

    private void PaintMeter(Graphics graphics)
    {
        float step = Math.Min(ScalePixels(9), meter.Width / (float)(voiceHistory.Length + 1));
        float center = meter.Top + meter.Height / 2f;
        float left = meter.Left + (meter.Width - step * (voiceHistory.Length - 1)) / 2f;
        float thickness = Math.Clamp(step / 2f, 1, ScalePixels(2));
        using var pen = new Pen(Muted, thickness)
        {
            StartCap = LineCap.Round, EndCap = LineCap.Round
        };
        for (int index = 0; index < voiceHistory.Length; index++)
        {
            float x = left + step * index;
            float sample = index == voiceHistory.Length - 1 ? displayLevel :
                voiceHistory[(latestSample + 1 + index) % voiceHistory.Length];
            float half = ScalePixels(1) + ScalePixels(13) * MathF.Sqrt(sample);
            pen.Color = sample > .025f ? Gold : Color.FromArgb(97, 111, 130);
            graphics.DrawLine(pen, x, center - half, x, center + half);
        }
    }

    private static string ActionName(LunaDockAction action) => action switch
    {
        LunaDockAction.Record => "Nagraj pytanie",
        LunaDockAction.Stop => "Zatrzymaj i sprawdź pytanie",
        LunaDockAction.Send => "Wyślij pytanie",
        LunaDockAction.Cancel => "Anuluj pytanie",
        LunaDockAction.Collapse => "Zwiń pasek Luny",
        LunaDockAction.OpenText => "Otwórz rozmowę",
        LunaDockAction.EditText => "Popraw pytanie",
        LunaDockAction.Next => "Pokaż następny krok",
        LunaDockAction.Show => "Pokaż w grze",
        LunaDockAction.TakeOver => "Teraz ja",
        LunaDockAction.Resume => "Wróć do lekcji",
        LunaDockAction.Retry => "Spróbuj ponownie",
        LunaDockAction.VoiceSettings => "Połączenie z OpenAI",
        LunaDockAction.Write => "Napisz do Luny",
        LunaDockAction.FollowUp => "Dopytaj",
        LunaDockAction.ChooseSave => "Wybierz zapis",
        LunaDockAction.Minimize => "Minimalizuj nakładkę",
        LunaDockAction.Restore => "Rozwiń Lunę",
        _ => action.ToString()
    };

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            tips.Dispose();
            measureCanvas.Dispose();
            button.Dispose();
            headline.Dispose();
            body.Dispose();
        }
        base.Dispose(disposing);
    }

    private sealed class DockButton : Control
    {
        private readonly LunaDockView dock;
        private bool hover, pressed;

        internal DockButton(LunaDockView dock)
        {
            this.dock = dock;
            SetStyle(ControlStyles.Selectable | ControlStyles.StandardClick | ControlStyles.StandardDoubleClick, false);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
                ControlStyles.SupportsTransparentBackColor, true);
            AccessibleRole = AccessibleRole.PushButton;
            TabStop = false;
            Cursor = Cursors.Hand;
            BackColor = Color.Transparent;
        }

        internal LunaDockAction Action { get; set; }
        internal bool Emphasized { get; set; }
        internal bool HasAction { get; set; }

        internal int IdealWidth => ShowsText
            ? LabelWidth(AccessibleName ?? "") + dock.ScalePixels(ShowsIconAlongsideText ? 42 : 23)
            : dock.ScalePixels(38);

        private bool ShowsText => Action is LunaDockAction.Next or LunaDockAction.Show or LunaDockAction.TakeOver or
            LunaDockAction.Resume or LunaDockAction.Retry or LunaDockAction.VoiceSettings or LunaDockAction.Write or LunaDockAction.FollowUp or
            LunaDockAction.ChooseSave or LunaDockAction.Stop or LunaDockAction.Send or LunaDockAction.EditText or
            LunaDockAction.Restore or LunaDockAction.WriteReply ||
            dock.State.Mode == LunaDockMode.Ready && Action == LunaDockAction.Record ||
            Action == LunaDockAction.OpenText && dock.State.Mode != LunaDockMode.Ready ||
            Emphasized && Action == LunaDockAction.Collapse && dock.State.Mode == LunaDockMode.Lesson;

        private bool ShowsIconAlongsideText => Action is LunaDockAction.Write or LunaDockAction.FollowUp or LunaDockAction.Stop or LunaDockAction.Send ||
            Action == LunaDockAction.VoiceSettings || dock.State.Mode == LunaDockMode.Ready && Action == LunaDockAction.Record;

        internal void ClearPress() => pressed = false;
        protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hover = pressed = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left) { pressed = true; Invalidate(); }
            base.OnMouseDown(e);
        }
        protected override void OnMouseUp(MouseEventArgs e)
        {
            bool invoke = pressed && e.Button == MouseButtons.Left && ClientRectangle.Contains(e.Location);
            pressed = false;
            Invalidate();
            base.OnMouseUp(e);
            if (!invoke) return;
            // Opening an editable window inside WM_LBUTTONUP can race the native release of capture.
            if (Action is LunaDockAction.Write or LunaDockAction.WriteReply or LunaDockAction.EditText ||
                Action == LunaDockAction.FollowUp && !dock.State.CanUseVoice)
            {
                var requested = Action;
                BeginInvoke(() =>
                {
                    if (Visible && Action == requested) OnClick(EventArgs.Empty);
                });
            }
            else OnClick(EventArgs.Empty);
        }
        protected override void OnMouseCaptureChanged(EventArgs e)
        {
            pressed = false;
            Invalidate();
            base.OnMouseCaptureChanged(e);
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == 0x21)
            {
                message.Result = 3;
                return;
            }
            base.WndProc(ref message);
        }

        protected override AccessibleObject CreateAccessibilityInstance() => new DockButtonAccessibility(this);

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            if (Width < 2 || Height < 2) return;
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            bool ready = Emphasized && dock.State.Mode == LunaDockMode.Ready;
            bool send = Action == LunaDockAction.Send;
            bool stop = Action == LunaDockAction.Stop;
            bool light = send || Emphasized && ShowsText;
            Color canvas = light ? (pressed ? LunaTheme.Mix(Gold, DockBottom, .13) : Gold) :
                stop ? DockTop : LunaTheme.Mix(DockTop, Ink, pressed ? .18 : .08);

            if (hover || pressed || light || stop)
            {
                using var fill = new SolidBrush(canvas);
                using GraphicsPath surround = LunaTheme.Rounded(new Rectangle(0, 0, Width - 1, Height - 1), dock.ScalePixels(19));
                g.FillPath(fill, surround);
            }

            Color ink = light ? DockBottom : Action == LunaDockAction.OpenText && !Emphasized ? Muted : Ink;
            Color iconInk = ready && !light ? Gold : ink;
            if (ShowsText)
            {
                var unadorned = Rectangle.Inflate(ClientRectangle, -dock.ScalePixels(5), 0);
                var withIcon = Rectangle.FromLTRB(dock.ScalePixels(31), 0, Width - dock.ScalePixels(7), Height);
                (string text, bool icon) = FitLabel(unadorned.Width, withIcon.Width);
                if (text.Length > 0)
                {
                    if (icon) DrawIcon(g, dock.ScalePixels(17), Height / 2f, iconInk);
                    DrawText(g, icon ? withIcon : unadorned, ink, text,
                        icon ? TextFormatFlags.Left : TextFormatFlags.HorizontalCenter);
                }
                else
                    DrawIcon(g, Width / 2f, Height / 2f, iconInk);
            }
            else
            {
                DrawIcon(g, Width / 2f, Height / 2f, ink);
            }
        }

        private (string Text, bool Icon) FitLabel(int full, int withIcon)
        {
            string text = AccessibleName ?? "";
            int width = LabelWidth(text);
            if (ShowsIconAlongsideText && width <= withIcon) return (text, true);
            if (width <= full) return (text, false);

            text = Action switch
            {
                LunaDockAction.Next => "Dalej",
                LunaDockAction.Show => "Pokaż",
                LunaDockAction.Resume => "Wróć",
                LunaDockAction.Retry => "Ponów",
                LunaDockAction.VoiceSettings => "Głos",
                LunaDockAction.Write => "Napisz",
                LunaDockAction.OpenText => "Odpowiedź",
                LunaDockAction.ChooseSave => "Wybierz",
                LunaDockAction.Record => "Nagraj",
                LunaDockAction.Stop => "Stop",
                LunaDockAction.Send => "Wyślij",
                LunaDockAction.EditText => "Popraw",
                LunaDockAction.FollowUp => "Dopytaj",
                _ => ""
            };
            width = LabelWidth(text);
            if (ShowsIconAlongsideText && width <= withIcon) return (text, true);
            return width <= full ? (text, false) : ("", false);
        }

        private int LabelWidth(string text) => TextRenderer.MeasureText(text, dock.button, Size.Empty,
            TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine).Width;

        private void DrawText(Graphics g, Rectangle area, Color color, string text, TextFormatFlags alignment)
        {
            if (area.Width <= 0) return;
            TextRenderer.DrawText(g, text, dock.button, area, color, alignment | TextFormatFlags.VerticalCenter |
                TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis);
        }

        private void DrawIcon(Graphics graphics, float x, float y, Color color)
        {
            var state = graphics.Save();
            graphics.TranslateTransform(x, y);
            graphics.ScaleTransform(dock.dpi / 96f, dock.dpi / 96f);
            using var pen = new Pen(color, 1.65f) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round };
            switch (Action)
            {
                case LunaDockAction.Minimize:
                    graphics.DrawLine(pen, -6, 0, 6, 0);
                    break;
                case LunaDockAction.Record:
                case LunaDockAction.VoiceSettings:
                case LunaDockAction.FollowUp when dock.State.CanUseVoice:
                    using (GraphicsPath mic = LunaTheme.Rounded(new Rectangle(-3, -9, 6, 12), 3)) graphics.DrawPath(pen, mic);
                    graphics.DrawArc(pen, -6, -5, 12, 12, 0, 180);
                    graphics.DrawLine(pen, 0, 7, 0, 10);
                    graphics.DrawLine(pen, -3, 10, 3, 10);
                    break;
                case LunaDockAction.Cancel:
                case LunaDockAction.Collapse:
                    graphics.DrawLine(pen, -5, -5, 5, 5);
                    graphics.DrawLine(pen, -5, 5, 5, -5);
                    break;
                case LunaDockAction.Stop:
                    using (var fill = new SolidBrush(color)) graphics.FillRectangle(fill, -5, -5, 10, 10);
                    break;
                case LunaDockAction.Send:
                    graphics.DrawLines(pen, new[] { new Point(-5, -1), new Point(0, -6), new Point(5, -1) });
                    graphics.DrawLine(pen, 0, -6, 0, 6);
                    break;
                case LunaDockAction.OpenText:
                case LunaDockAction.ChooseSave:
                    graphics.DrawPolygon(pen, new[] { new Point(-6, -8), new Point(2, -8), new Point(6, -4),
                        new Point(6, 8), new Point(-6, 8) });
                    graphics.DrawLines(pen, new[] { new Point(2, -8), new Point(2, -4), new Point(6, -4) });
                    graphics.DrawLine(pen, -3, 0, 3, 0);
                    graphics.DrawLine(pen, -3, 4, 2, 4);
                    break;
                case LunaDockAction.Write:
                case LunaDockAction.FollowUp:
                    graphics.DrawRectangle(pen, -8, -5, 16, 10);
                    graphics.DrawLine(pen, -4, 1, 4, 1);
                    graphics.DrawLine(pen, -4, -2, -3, -2);
                    graphics.DrawLine(pen, 0, -2, 1, -2);
                    graphics.DrawLine(pen, 4, -2, 5, -2);
                    break;
                case LunaDockAction.EditText:
                    graphics.DrawPolygon(pen, new[] { new Point(-7, 7), new Point(-6, 2), new Point(4, -8),
                        new Point(8, -4), new Point(-2, 6) });
                    graphics.DrawLine(pen, 2, -5, 5, -2);
                    break;
                case LunaDockAction.TakeOver:
                    graphics.DrawLine(pen, -3, -6, -3, 6);
                    graphics.DrawLine(pen, 3, -6, 3, 6);
                    break;
                case LunaDockAction.Resume:
                    graphics.DrawPolygon(pen, new[] { new Point(-4, -6), new Point(5, 0), new Point(-4, 6) });
                    break;
                case LunaDockAction.Retry:
                    graphics.DrawArc(pen, -6, -6, 12, 12, 25, 295);
                    graphics.DrawLines(pen, new[] { new Point(1, -5), new Point(6, -5), new Point(6, -9) });
                    break;
                default:
                    graphics.DrawLine(pen, -6, 0, 6, 0);
                    graphics.DrawLines(pen, new[] { new Point(2, -4), new Point(6, 0), new Point(2, 4) });
                    break;
            }
            graphics.Restore(state);
        }

        private sealed class DockButtonAccessibility(DockButton owner) : ControlAccessibleObject(owner)
        {
            public override string DefaultAction => "Uruchom";
            public override void DoDefaultAction()
            {
                if (!owner.Visible || !owner.IsHandleCreated) return;
                LunaDockAction requested = owner.Action;
                owner.BeginInvoke(() =>
                {
                    if (owner.Visible && owner.Action == requested) owner.OnClick(EventArgs.Empty);
                });
            }
        }
    }
}
