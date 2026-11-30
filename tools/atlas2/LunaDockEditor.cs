using System.Drawing.Drawing2D;
using System.Globalization;
using System.Text;

namespace Atlas2;

internal enum LunaDockEditMode { Draft, Question, FollowUp }

internal enum LunaDockEditReason { Preserve, Send, Escape, Pause, Discard }

internal sealed record LunaDockEditResult(LunaDockEditMode Mode, LunaDockEditReason Reason, string Text,
    nint GameWindow, bool GameIsForeground);

internal sealed class LunaDockEditor : Form
{
    private static readonly Color Surface = Color.FromArgb(35, 35, 38);
    private static readonly Color Ink = Color.FromArgb(248, 247, 244);
    private readonly LunaDockTextBox input = new(passive: false);
    private readonly Button discard = Action("×", "Porzuć pytanie");
    private readonly Button send = Action("Wyślij", "Wyślij pytanie");
    private readonly Label keepHint = new() { Text = "Esc zachowuje szkic", ForeColor = Color.FromArgb(198, 195, 189),
        BackColor = Surface, TextAlign = ContentAlignment.MiddleLeft, AutoEllipsis = true };
    private readonly Label hint = new()
    {
        ForeColor = Color.FromArgb(190, 185, 178), BackColor = Surface, Cursor = Cursors.IBeam,
        AutoEllipsis = true, UseMnemonic = false
    };
    private readonly ToolTip tips = new();
    private Font? iconFont, inputFont;
    private int dpi = 96;

    internal LunaDockEditor()
    {
        SuspendLayout();
        AutoScaleMode = AutoScaleMode.None;
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = false;
        TopMost = true;
        BackColor = Surface;
        Text = AccessibleName = "Edytuj pytanie do Luny";
        DoubleBuffered = true;
        discard.BackColor = Surface;
        discard.ForeColor = Ink;
        discard.FlatAppearance.MouseOverBackColor = Color.FromArgb(64, 59, 55);
        send.BackColor = Ink;
        send.ForeColor = Surface;
        send.FlatAppearance.MouseOverBackColor = Color.FromArgb(231, 203, 163);
        tips.SetToolTip(discard, discard.AccessibleName);
        tips.SetToolTip(send, "Wyślij pytanie (Enter)");
        Controls.AddRange([hint, input, discard, send, keepHint]);
        hint.Click += (_, _) => FocusInput();
        discard.Click += (_, _) => ActionRequested?.Invoke(LunaDockEditReason.Discard);
        send.Click += (_, _) => RequestSend();
        input.TextChanged += (_, _) => UpdateSend();
        ResumeLayout(false);
    }

    internal event Action<LunaDockEditReason>? ActionRequested;
    internal string EditorText => input.Text;

    internal void Configure(Rectangle bounds, int targetDpi, LunaDockEditMode mode, string value, DockTextSelection? selection)
    {
        dpi = targetDpi;
        Font? oldInputFont = inputFont;
        Font? oldIconFont = iconFont;
        input.Font = inputFont = new Font("Segoe UI", ScalePixels(15), FontStyle.Regular, GraphicsUnit.Pixel);
        hint.Font = keepHint.Font = send.Font = inputFont;
        discard.Font = iconFont = new Font("Segoe UI", ScalePixels(22), FontStyle.Regular, GraphicsUnit.Pixel);
        oldInputFont?.Dispose();
        oldIconFont?.Dispose();
        input.AccessibleName = mode == LunaDockEditMode.FollowUp ? "Dopytaj Lunę" : "Pytanie do Luny";
        hint.Text = mode == LunaDockEditMode.FollowUp ? "Napisz kolejne pytanie" : "Napisz pytanie do Luny";
        input.Text = value;
        Bounds = bounds;
        PerformLayout();
        int start = Math.Clamp(selection?.Start ?? input.TextLength, 0, input.TextLength);
        input.Select(start, Math.Clamp(selection?.Length ?? 0, 0, input.TextLength - start));
        UpdateSend();
    }

    internal void FocusInput()
    {
        input.Focus();
        input.ScrollToCaret();
    }

    protected override void OnDeactivate(EventArgs e)
    {
        base.OnDeactivate(e);
        ActionRequested?.Invoke(LunaDockEditReason.Preserve);
    }

    protected override bool ProcessCmdKey(ref Message message, Keys keyData)
    {
        switch (keyData)
        {
            case Keys.Enter:
                RequestSend();
                return true;
            case Keys.Escape:
                ActionRequested?.Invoke(LunaDockEditReason.Escape);
                return true;
            case Keys.F9:
                ActionRequested?.Invoke(LunaDockEditReason.Pause);
                return true;
            default:
                return base.ProcessCmdKey(ref message, keyData);
        }
    }

    private void RequestSend()
    {
        if (!string.IsNullOrWhiteSpace(input.Text)) ActionRequested?.Invoke(LunaDockEditReason.Send);
    }

    private void UpdateSend()
    {
        send.Enabled = !string.IsNullOrWhiteSpace(input.Text);
        send.BackColor = send.Enabled ? Ink : Color.FromArgb(71, 68, 67);
        hint.Visible = input.TextLength == 0;
    }

    protected override void OnLayout(LayoutEventArgs e)
    {
        base.OnLayout(e);
        if (input is null || discard is null || send is null) return;
        int row = ScalePixels(38);
        int y = Height - row - ScalePixels(9);
        int side = ScalePixels(10);
        int inset = ScalePixels(19);
        int top = ScalePixels(11);
        input.SetBounds(inset, top, Math.Max(1, Width - 2 * inset), Math.Max(1, y - ScalePixels(4) - top));
        int hintOffset = ScalePixels(5);
        hint.SetBounds(input.Left + hintOffset, input.Top, Math.Max(1, input.Width - hintOffset), input.Font.Height);
        discard.SetBounds(side, y, row, row);
        int sendWidth = Math.Min(ScalePixels(82), Math.Max(row, Width - 2 * side - row - ScalePixels(6)));
        send.SetBounds(Width - side - sendWidth, y, sendWidth, row);
        int hintLeft = discard.Right + ScalePixels(9);
        int hintWidth = Math.Max(0, send.Left - hintLeft - ScalePixels(6));
        keepHint.SetBounds(hintLeft, y, hintWidth, row);
        keepHint.Visible = hintWidth >= TextRenderer.MeasureText(keepHint.Text, keepHint.Font).Width;
        ApplyRegion(discard, row / 2);
        ApplyRegion(send, row / 2);
        ApplyRegion(this, ScalePixels(24));
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        if (Width < 2 || Height < 2) return;
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using var border = new Pen(Color.FromArgb(103, 89, 73));
        using GraphicsPath outline = LunaDockView.Capsule(new Rectangle(0, 0, Width - 1, Height - 1), ScalePixels(24));
        e.Graphics.DrawPath(border, outline);
    }

    private int ScalePixels(int value) => (int)Math.Round(value * dpi / 96d);

    private static void ApplyRegion(Control control, int radius)
    {
        if (control.Width < 2 || control.Height < 2) return;
        using GraphicsPath path = LunaDockView.Capsule(control.ClientRectangle, radius);
        control.Region = new Region(path);
    }

    private static Button Action(string symbol, string label)
    {
        var button = new Button
        {
            Text = symbol, AccessibleName = label, FlatStyle = FlatStyle.Flat,
            UseVisualStyleBackColor = false, Cursor = Cursors.Hand
        };
        button.FlatAppearance.BorderSize = 0;
        return button;
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            tips.Dispose();
            inputFont?.Dispose();
            iconFont?.Dispose();
        }
        base.Dispose(disposing);
    }
}

internal readonly record struct DockTextSelection(int Start, int Length);

internal sealed class LunaDockTextBox : RichTextBox
{
    private readonly bool passive;
    private bool pressed;

    internal LunaDockTextBox(bool passive)
    {
        this.passive = passive;
        ReadOnly = passive;
        TabStop = !passive;
        Cursor = passive ? Cursors.Hand : Cursors.IBeam;
        BorderStyle = BorderStyle.None;
        WordWrap = true;
        DetectUrls = false;
        ScrollBars = RichTextBoxScrollBars.None;
        BackColor = Color.FromArgb(35, 35, 38);
        ForeColor = Color.FromArgb(248, 247, 244);
        MaxLength = 2000;
        AccessibleName = passive ? "Szkic pytania. Kliknij tekst, aby go poprawić." : "Pytanie do Luny";
        if (passive) SetStyle(ControlStyles.Selectable, false);
    }

    internal event Action<DockTextSelection>? EditWord;

    protected override void OnVisibleChanged(EventArgs e)
    {
        if (!Visible) pressed = false;
        base.OnVisibleChanged(e);
    }

    protected override void WndProc(ref Message message)
    {
        if (passive)
        {
            switch (message.Msg)
            {
                case 0x0021: // WM_MOUSEACTIVATE
                    message.Result = 3;
                    return;
                case 0x0201: // WM_LBUTTONDOWN
                    pressed = true;
                    return;
                case 0x0202: // WM_LBUTTONUP
                    bool click = pressed;
                    pressed = false;
                    int coordinates = unchecked((int)message.LParam);
                    var point = new Point((short)coordinates, (short)(coordinates >> 16));
                    if (click && ClientRectangle.Contains(point))
                        EditWord?.Invoke(WordAt(Text, GetCharIndexFromPosition(point)));
                    return;
                case 0x02A3: // WM_MOUSELEAVE
                    pressed = false;
                    break;
            }
        }
        base.WndProc(ref message);
    }

    internal static DockTextSelection WordAt(string text, int index)
    {
        if (index < 0 || index >= text.Length) return new DockTextSelection(Math.Clamp(index, 0, text.Length), 0);
        int[] elements = StringInfo.ParseCombiningCharacters(text);
        int element = Array.BinarySearch(elements, index);
        if (element < 0) element = ~element - 1;
        if (char.IsWhiteSpace(text, elements[element])) return new DockTextSelection(elements[element], 0);

        int first = element;
        int last = element + 1;
        if (IsWord(text, elements[element]))
        {
            while (first > 0 && IsWord(text, elements[first - 1])) first--;
            while (last < elements.Length && IsWord(text, elements[last])) last++;
        }
        int end = last == elements.Length ? text.Length : elements[last];
        return new DockTextSelection(elements[first], end - elements[first]);
    }

    private static bool IsWord(string text, int index) => Rune.TryGetRuneAt(text, index, out Rune rune) &&
        (Rune.IsLetterOrDigit(rune) || rune.Value is '\'' or '\u2019');
}
