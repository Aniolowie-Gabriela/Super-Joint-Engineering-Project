using System.Diagnostics;
using System.Drawing.Drawing2D;

namespace Atlas2;

internal sealed partial class CoachForm
{
    private static readonly Color Background = LunaTheme.Canvas;
    private static readonly Color Surface = LunaTheme.Surface;
    private static readonly Color Ink = LunaTheme.Ink;
    private static readonly Color Muted = LunaTheme.Muted;
    private static readonly Color Gold = LunaTheme.Gold;

    private readonly TextBox questionBox = Input("Pytanie do Luny");
    private readonly RichTextBox answerBox = new()
    {
        ReadOnly = true, BorderStyle = BorderStyle.None, Dock = DockStyle.Fill,
        DetectUrls = false, BackColor = Surface, ForeColor = Ink, ScrollBars = RichTextBoxScrollBars.Vertical,
        AccessibleName = "Odpowiedź Luny"
    };
    private readonly TableLayoutPanel answerReading = Stack(2);
    private readonly RowStyle answerSourceRow = new(SizeType.AutoSize);
    private readonly RowStyle lessonActionsRow = new(SizeType.AutoSize);
    private readonly PictureBox pointPreview = new()
    {
        Dock = DockStyle.Fill, SizeMode = PictureBoxSizeMode.Zoom,
        BorderStyle = BorderStyle.FixedSingle, Margin = new Padding(12, 0, 0, 4),
        AccessibleName = "Wycinek gry z zaznaczonym miejscem z chwili pytania", Visible = false
    };
    private readonly ColumnStyle pointColumn = new(SizeType.Absolute, 0);
    private readonly Label status = Caption("");
    private readonly Label topic = Caption("Odpowiedź Luny");
    private readonly Label resultHeadline = Caption("");
    private readonly TableLayoutPanel welcomeCard = Stack(1);
    private readonly TableLayoutPanel replyCard = Stack(1);
    private readonly FlowLayoutPanel examples = Inline();
    private readonly Label connectionMode = Caption("");
    private readonly Label shortcutHint = Caption("");
    private readonly TableLayoutPanel gameFooter = Stack(2);
    private readonly Label lessonProgressLabel = Caption("");
    private readonly Label source = Caption("");
    private readonly Label selection = Caption("");
    private readonly FlowLayoutPanel anchorControls = Inline();
    private readonly Label pauseStatus = Caption("");
    private readonly Button ask = ActionButton("Zapytaj Lunę", primary: true);
    private readonly Button showInGame = ActionButton("Pokaż w grze");
    private readonly Button takeOver = ActionButton("Teraz ja");
    private readonly Button resume = ActionButton("Wróć do lekcji");
    private readonly Button next = ActionButton("Pokaż następny krok");
    private readonly Button previous = ActionButton("Wstecz");
    private readonly Button conversation = ActionButton("Rozmowa");
    private readonly TableLayoutPanel conversationPanel = Stack(1);
    private readonly FlowLayoutPanel lessonActions = Inline();
    private Button? firstSuggestion;
    private readonly System.Windows.Forms.Timer visualTimer = new() { Interval = 16 };
    private Control? animatedCard;
    private Control? activityField;
    private Icon? windowIcon;
    private IReadOnlySet<string>? answerWebLinks;
    private long cardChangedAt;
    private bool activityVisible;
    private const int CardMotionMs = 320;

    private void BuildView()
    {
        Text = "Luna · Atlas EU4";
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96, 96);
        MinimumSize = new Size(530, 495);
        ClientSize = new Size(750, 540);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Background;
        ForeColor = Ink;
        DoubleBuffered = true;
        using (var logo = typeof(CoachForm).Assembly.GetManifestResourceStream("Atlas2.Luna.ico"))
        {
            if (logo is not null) Icon = windowIcon = new Icon(logo);
        }

        var main = Stack(1);
        main.Dock = DockStyle.Fill;
        main.Padding = new Padding(24, 18, 24, 14);
        Controls.Add(main);

        var header = Stack(3);
        header.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        header.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        header.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        header.Margin = new Padding(0, 0, 0, 15);
        var mark = new Panel { Size = new Size(48, 48), Margin = new Padding(0, 0, 13, 0), Anchor = AnchorStyles.Left };
        mark.Paint += PaintMoon;
        header.Controls.Add(mark, 0, 0);
        header.Controls.Add(new Label
        {
            Text = "Luna", AutoSize = true, ForeColor = Ink, Font = new Font("Segoe UI Semibold", 27),
            Margin = Padding.Empty, AccessibleName = "Luna, rozmowa o kampanii EU4", Anchor = AnchorStyles.Left
        }, 1, 0);
        connectionMode.Anchor = AnchorStyles.Right;
        connectionMode.Margin = Padding.Empty;
        connectionMode.AccessibleRole = AccessibleRole.StatusBar;
        var headerState = Stack(1);
        headerState.Dock = DockStyle.None;
        headerState.Anchor = AnchorStyles.Right;
        AddRow(headerState, connectionMode);
        pauseStatus.Anchor = AnchorStyles.Right;
        pauseStatus.ForeColor = Gold;
        pauseStatus.Margin = Padding.Empty;
        AddRow(headerState, pauseStatus);
        header.Controls.Add(headerState, 2, 0);
        AddRow(main, header);

        var tabs = Inline();
        tabs.Margin = new Padding(0, 0, 0, 14);
        conversation.AccessibleRole = onlineSettings.AccessibleRole = AccessibleRole.PageTab;
        StyleTab(conversation, selected: true);
        StyleTab(onlineSettings, selected: false);
        tabs.Controls.AddRange([conversation, onlineSettings]);
        AddRow(main, tabs);

        status.AccessibleRole = AccessibleRole.StatusBar;
        status.Visible = false;
        status.Margin = new Padding(0, 0, 0, 10);
        status.TextChanged += (_, _) => UpdateStatusVisibility();

        conversationPanel.Dock = DockStyle.Fill;
        var content = new Panel { Dock = DockStyle.Fill, Margin = Padding.Empty };
        content.Controls.Add(conversationPanel);
        AddRow(main, content, new RowStyle(SizeType.Percent, 100));

        var questionLabel = Caption("Twoje pytanie");
        questionLabel.ForeColor = Ink;
        questionLabel.Margin = new Padding(0, 0, 0, 5);
        AddRow(conversationPanel, questionLabel);
        var composer = Stack(2);
        composer.RowCount = 1;
        composer.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        composer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        composer.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        composer.Margin = new Padding(0, 0, 0, 12);
        questionBox.PlaceholderText = "np. Co mogę teraz zrobić?";
        questionBox.MaxLength = 2000;
        var questionField = FieldFrame(questionBox);
        activityField = questionField;
        questionField.Paint += PaintActivity;
        questionField.Margin = new Padding(0, 0, 8, 0);
        ask.MinimumSize = new Size(130, 42);
        ask.Margin = Padding.Empty;
        ask.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        composer.Controls.Add(questionField, 0, 0);
        composer.Controls.Add(ask, 1, 0);
        AddRow(conversationPanel, composer);

        selection.ForeColor = Gold;
        selection.Margin = new Padding(0, 0, 13, 2);
        var removeAnchor = NavigationLink("Usuń wskazanie");
        removeAnchor.Margin = Padding.Empty;
        removeAnchor.LinkClicked += (_, _) =>
        {
            draftSelection = null;
            anchorControls.Visible = false;
            questionBox.Focus();
        };
        anchorControls.Margin = new Padding(0, 0, 0, 8);
        anchorControls.Controls.AddRange([selection, removeAnchor]);
        anchorControls.Visible = false;
        AddRow(conversationPanel, anchorControls);
        AddRow(conversationPanel, status);

        var card = replyCard;
        card.Dock = DockStyle.Fill;
        card.Margin = new Padding(0, 2, 0, 10);
        card.Padding = new Padding(23, 18, 23, 15);
        card.BackColor = Surface;
        card.Paint += PaintCardOutline;
        topic.ForeColor = Gold;
        topic.Font = new Font("Segoe UI Semibold", 12);
        topic.Margin = new Padding(0, 0, 0, 6);
        lessonProgressLabel.AccessibleName = "Postęp lekcji";
        lessonProgressLabel.Margin = new Padding(0, 0, 0, 3);
        lessonProgressLabel.Visible = false;
        AddRow(card, lessonProgressLabel);
        AddRow(card, topic);
        resultHeadline.Font = new Font("Segoe UI Semibold", 18);
        resultHeadline.ForeColor = Ink;
        resultHeadline.Margin = new Padding(0, 0, 0, 8);
        resultHeadline.Visible = false;
        AddRow(card, resultHeadline);
        welcomeCard.Dock = DockStyle.Fill;
        welcomeCard.Padding = new Padding(23, 26, 23, 14);
        welcomeCard.BackColor = Surface;
        welcomeCard.Paint += PaintWelcome;
        welcomeCard.Paint += PaintCardOutline;
        var starterHeading = Caption("Twoje pierwsze kroki w EU4");
        starterHeading.Font = new Font("Segoe UI Semibold", 21);
        starterHeading.ForeColor = Ink;
        starterHeading.BackColor = Color.Transparent;
        starterHeading.Margin = new Padding(0, 0, 0, 8);
        AddRow(welcomeCard, starterHeading);
        var starterHint = Caption("Zapytaj, co zrobić dalej albo gdzie znaleźć coś w grze.");
        starterHint.BackColor = Color.Transparent;
        starterHint.Margin = new Padding(0, 0, 0, 16);
        AddRow(welcomeCard, starterHint);
        examples.Margin = Padding.Empty;
        examples.BackColor = Color.Transparent;
        foreach (string prompt in new[] { "Od czego zacząć?", "Ile mam dukatów?", "Gdzie jest gospodarka?" })
        {
            var example = ActionButton(prompt);
            firstSuggestion ??= example;
            example.Click += async (_, _) =>
            {
                questionBox.Text = prompt;
                await SubmitText();
            };
            examples.Controls.Add(example);
        }
        AddRow(welcomeCard, examples);
        welcomeCard.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        welcomeCard.RowCount++;
        answerBox.Font = new Font("Segoe UI", 11);
        answerBox.TextChanged += (_, _) => AnimateCard(card);
        answerBox.LinkClicked += (_, e) =>
        {
            if (!LunaWebAnswer.TryLink(e.LinkText ?? "", out var url) || answerWebLinks?.Contains(url.AbsoluteUri) != true) return;
            try { Process.Start(new ProcessStartInfo(url.AbsoluteUri) { UseShellExecute = true }); }
            catch (System.ComponentModel.Win32Exception) { Report("Nie udało się otworzyć linku w przeglądarce."); }
        };
        answerBox.Margin = new Padding(0, 0, 0, 4);
        answerReading.Dock = DockStyle.Fill;
        answerReading.AutoSize = false;
        answerReading.RowCount = 1;
        answerReading.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        answerReading.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        answerReading.ColumnStyles.Add(pointColumn);
        answerReading.Controls.Add(answerBox, 0, 0);
        answerReading.Controls.Add(pointPreview, 1, 0);
        var readingArea = new Panel { Dock = DockStyle.Fill, Margin = Padding.Empty };
        readingArea.Controls.Add(answerReading);
        BuildSaveChoices(readingArea);
        AddRow(card, readingArea, new RowStyle(SizeType.Percent, 100));
        source.Visible = false;
        source.Margin = new Padding(0, 7, 0, 0);
        AddRow(card, source, answerSourceRow);
        lessonActions.Visible = false;
        lessonActions.Margin = new Padding(0, 6, 0, 0);
        next.Padding = new Padding(7, 2, 7, 2);
        previous.AccessibleName = "Poprzedni krok";
        foreach (Button button in new[] { showInGame, takeOver, previous })
            button.Padding = new Padding(4, 2, 4, 2);
        foreach (Button button in new[] { next, showInGame, takeOver, previous })
            button.Margin = new Padding(0, 0, 5, 3);
        lessonActions.Controls.AddRange([resume, next, showInGame, takeOver, previous]);
        AddRow(card, lessonActions, lessonActionsRow);
        var results = new Panel { Dock = DockStyle.Fill, Margin = new Padding(0, 0, 0, 8) };
        results.Controls.Add(card);
        results.Controls.Add(welcomeCard);
        card.Visible = false;
        AddRow(conversationPanel, results, new RowStyle(SizeType.Percent, 100));

        gameFooter.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        gameFooter.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        gameFooter.Controls.Add(shortcutHint, 0, 0);
        var play = NavigationLink("Otwórz EU4");
        play.LinkClicked += (_, _) =>
        {
            try { Process.Start(new ProcessStartInfo("steam://rungameid/236850") { UseShellExecute = true }); }
            catch (System.ComponentModel.Win32Exception) { Report("Otwórz EU4 z biblioteki Steam."); }
        };
        play.Margin = new Padding(0, 6, 0, 1);
        gameFooter.Controls.Add(play, 1, 0);
        AddRow(main, gameFooter);

        BuildConnectionPage(content);
        visualTimer.Tick += (_, _) => AdvanceVisuals();
        VisibleChanged += (_, _) => AdvanceVisuals();

        main.Layout += (_, _) =>
        {
            int width = Math.Max(160, main.ClientSize.Width - main.Padding.Horizontal);
            LimitWidth(status, width);
            LimitWidth(selection, width);
            LimitWidth(topic, width - card.Padding.Horizontal);
            LimitWidth(resultHeadline, width - card.Padding.Horizontal);
            LimitWidth(lessonProgressLabel, width - card.Padding.Horizontal);
            LimitWidth(source, width - card.Padding.Horizontal);
            LimitWidth(starterHint, width - welcomeCard.Padding.Horizontal);
            LimitWidth(shortcutHint, Math.Max(100, width - play.PreferredWidth - 22));
        };
        main.SizeChanged += (_, _) =>
        {
            bool compact = main.ClientSize.Height < 510 * DeviceDpi / 96;
            main.Padding = compact ? ScaledPadding(19, 12, 19, 10) : ScaledPadding(24, 18, 24, 14);
            header.Margin = ScaledPadding(0, 0, 0, compact ? 9 : 15);
            tabs.Margin = ScaledPadding(0, 0, 0, compact ? 8 : 14);
            composer.Margin = ScaledPadding(0, 0, 0, compact ? 8 : 12);
            card.Padding = compact ? ScaledPadding(17, 12, 17, 10) : ScaledPadding(23, 18, 23, 15);
            resultHeadline.Visible = !compact && resultHeadline.Text.Length > 0;
        };
        conversation.Click += (_, _) =>
        {
            SetOnlineSettingsOpen(false);
            questionBox.Focus();
        };
        onlineSettings.Click += (_, _) =>
        {
            SetOnlineSettingsOpen(true);
            FocusOnlineSettings();
        };
        ask.Click += async (_, _) => await SubmitText();
        questionBox.TextChanged += (_, _) => UpdateActions();
        showInGame.Click += async (_, _) => await ShowCurrentStep();
        takeOver.Click += (_, _) => Pause(ownTurn: true);
        resume.Click += (_, _) => ResumeLesson();
        next.Click += async (_, _) => await MoveLesson(forward: true);
        previous.Click += async (_, _) => await MoveLesson(forward: false);
        lessonActions.VisibleChanged += (_, _) => UpdateLessonActionStyles();
        AcceptButton = ask;
        ActiveControl = questionBox;
    }

    private Padding ScaledPadding(int left, int top, int right, int bottom) =>
        new(Scale(left), Scale(top), Scale(right), Scale(bottom));

    private int Scale(int pixels) => (int)Math.Round(pixels * DeviceDpi / 96d);

    private void SetLessonProgress(string? caption)
    {
        lessonProgressLabel.Text = caption ?? "";
        lessonProgressLabel.Visible = !string.IsNullOrWhiteSpace(caption);
        if (caption is not null && source.Text == "Lekcja Luny") source.Visible = false;
    }

    private void UpdateStatusVisibility() =>
        status.Visible = !onlineSettingsOpen && status.Text.Length > 0 && status.Text != "Odpowiedź gotowa.";

    private void UpdateLessonActionStyles()
    {
        Button? guidance = resume.Visible && resume.Enabled ? resume :
            next.Visible && next.Enabled ? next :
            showInGame.Visible && showInGame.Enabled ? showInGame :
            takeOver.Visible && takeOver.Enabled ? takeOver : null;
        StyleAction(ask, guidance is null && ask.Enabled && cancelSaveChoice is null);
        if (firstSuggestion is { } starter) StyleAction(starter, !ask.Enabled && turn is null);
        StyleAction(resume, guidance == resume);
        StyleAction(next, guidance == next);
        StyleAction(showInGame, guidance == showInGame);
        StyleAction(takeOver, guidance == takeOver);
    }

    private void PaintCardOutline(object? sender, PaintEventArgs e)
    {
        if (sender is not Control card || card.ClientSize.Width < 2 || card.ClientSize.Height < 2) return;
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using var shape = LunaTheme.Rounded(Rectangle.Inflate(card.ClientRectangle, -1, -1), 15 * DeviceDpi / 96);
        double glow = ReferenceEquals(card, animatedCard)
            ? 1 - LunaMotion.EaseOut(Environment.TickCount64 - cardChangedAt, CardMotionMs) : 0;
        Color border = SystemInformation.HighContrast ? SystemColors.WindowText : LunaTheme.Mix(LunaTheme.Border, Gold, .54 * glow);
        using var stroke = new Pen(border);
        e.Graphics.DrawPath(stroke, shape);
    }

    private static void PaintWelcome(object? sender, PaintEventArgs e)
    {
        if (SystemInformation.HighContrast || sender is not Control card || card.Width < 300 || card.Height < 75) return;
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        using var frame = LunaTheme.Rounded(Rectangle.Inflate(card.ClientRectangle, -1, -1), 15 * card.DeviceDpi / 96);
        var state = g.Save();
        g.SetClip(frame, CombineMode.Intersect);
        int size = Math.Min(card.Height, card.Width / 2);
        var moon = new Rectangle(card.Width - size - size / 13, card.Height - size + size / 7, size, size);
        using var halo = new GraphicsPath();
        halo.AddEllipse(Rectangle.Inflate(moon, size / 3, size / 3));
        using var light = new PathGradientBrush(halo)
        {
            CenterColor = Color.FromArgb(52, 179, 132, 83), SurroundColors = [Color.Transparent]
        };
        g.FillPath(light, halo);
        using var orbit = new Pen(Color.FromArgb(42, Gold));
        for (int ring = 1; ring <= 3; ring++)
            g.DrawEllipse(orbit, Rectangle.Inflate(moon, size * ring / 13, size * ring / 13));
        float shiftX = size * .24f, shiftY = size * .10f;
        float axis = (float)(Math.Atan2(shiftY, shiftX) * 180 / Math.PI);
        float angle = (float)(Math.Acos(Math.Sqrt(.24 * .24 + .10 * .10)) * 180 / Math.PI);
        using var crescent = new GraphicsPath();
        crescent.AddArc(moon, axis + 180 + angle, 360 - 2 * angle);
        crescent.AddArc(new RectangleF(moon.X - shiftX, moon.Y - shiftY, size, size), axis + angle, -2 * angle);
        crescent.CloseFigure();
        using var rim = new LinearGradientBrush(moon, Color.FromArgb(5, Gold), Color.FromArgb(78, Gold), 38f);
        g.FillPath(rim, crescent);
        g.Restore(state);
    }

    private void AnimateCard(Control card)
    {
        if (!card.Visible || !LunaMotion.Enabled) return;
        animatedCard?.Invalidate();
        cardChangedAt = Environment.TickCount64;
        animatedCard = card;
        visualTimer.Start();
        card.Invalidate();
    }

    private void SetActivityAppearance()
    {
        bool busy = turn is not null;
        if (activityVisible == busy) return;
        activityVisible = busy;
        activityField?.Invalidate();
        if (busy && Visible && !onlineSettingsOpen && LunaMotion.Enabled) visualTimer.Start();
    }

    private void PaintActivity(object? sender, PaintEventArgs e)
    {
        if (!activityVisible || sender is not Control field) return;
        LunaTheme.Progress(e.Graphics, ActivityBand(field), Environment.TickCount64, visualTimer.Enabled, Gold);
    }

    private static Rectangle ActivityBand(Control field) => new(8, field.Height - 4, Math.Max(0, field.Width - 16), 2);

    private void AdvanceVisuals()
    {
        if (Disposing || IsDisposed) return;
        if (animatedCard is { } card)
        {
            if (!Visible || !card.Visible || Environment.TickCount64 - cardChangedAt >= CardMotionMs)
                animatedCard = null;
            card.Invalidate();
        }
        bool busy = Visible && !onlineSettingsOpen && activityVisible;
        if (busy && activityField is { } field) field.Invalidate(ActivityBand(field));
        if (!busy && animatedCard is null) visualTimer.Stop();
    }

    private static void PaintMoon(object? sender, PaintEventArgs e)
    {
        if (sender is not Control mark) return;
        float size = Math.Min(mark.Width, mark.Height);
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using var halo = new SolidBrush(Color.FromArgb(49, 42, 39));
        using var ink = new SolidBrush(Gold);
        e.Graphics.FillEllipse(halo, 0, 0, size - 1, size - 1);
        e.Graphics.FillEllipse(ink, size * .24f, size * .24f, size * .49f, size * .49f);
        e.Graphics.FillEllipse(halo, size * .40f, size * .17f, size * .42f, size * .42f);
    }

    private static TextBox Input(string name) => new()
    {
        BackColor = Surface, ForeColor = Ink, BorderStyle = BorderStyle.FixedSingle,
        AccessibleName = name
    };

    private static TableLayoutPanel FieldFrame(TextBox input)
    {
        var frame = Stack(1);
        frame.Padding = new Padding(13, 11, 13, 11);
        frame.BackColor = LunaTheme.Field;
        input.BackColor = frame.BackColor;
        input.Font = new Font("Segoe UI", 11);
        input.BorderStyle = BorderStyle.None;
        input.Dock = DockStyle.Fill;
        input.Margin = Padding.Empty;
        AddRow(frame, input);
        frame.Paint += (_, e) =>
        {
            if (frame.Width < 4 || frame.Height < 4) return;
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using var pen = new Pen(input.Focused ? Gold : LunaTheme.Border);
            using var shape = LunaTheme.Rounded(Rectangle.Inflate(frame.ClientRectangle, -1, -1), 10 * frame.DeviceDpi / 96);
            e.Graphics.DrawPath(pen, shape);
        };
        frame.Click += (_, _) => input.Focus();
        input.GotFocus += (_, _) => frame.Invalidate();
        input.LostFocus += (_, _) => frame.Invalidate();
        return frame;
    }

    private static Label Caption(string text) => new()
    {
        Text = text, AutoSize = true, ForeColor = Muted, Margin = new Padding(0, 6, 13, 1)
    };

    private static LinkLabel NavigationLink(string text) => new()
    {
        Text = text, AutoSize = true, LinkColor = Gold, ActiveLinkColor = Ink,
        VisitedLinkColor = Gold, Margin = new Padding(0, 6, 13, 1)
    };

    private static Button ActionButton(string text, bool primary = false)
    {
        var button = new LunaButton
        {
            Text = text, AutoSize = true, MinimumSize = new Size(40, 35),
            Padding = new Padding(13, 5, 13, 5),
            Margin = new Padding(0, 0, 8, 4)
        };
        StyleAction(button, primary);
        return button;
    }

    private static void StyleAction(Button button, bool primary)
    {
        if (button is LunaButton styled) styled.Appearance = primary ? LunaButtonStyle.Primary : LunaButtonStyle.Quiet;
    }

    private static void StyleTab(Button button, bool selected)
    {
        if (button is LunaButton styled) styled.Appearance = selected ? LunaButtonStyle.SelectedTab : LunaButtonStyle.Tab;
        button.AccessibleDescription = selected ? "Bieżąca karta" : null;
        button.Invalidate();
    }

    private static TableLayoutPanel Stack(int columns) => new()
    {
        ColumnCount = columns, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
        Dock = DockStyle.Top, Margin = Padding.Empty
    };

    private static FlowLayoutPanel Inline() => new()
    {
        AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, Dock = DockStyle.Fill,
        WrapContents = true, Margin = Padding.Empty
    };

    private static void AddRow(TableLayoutPanel layout, Control control, RowStyle? style = null)
    {
        layout.RowStyles.Add(style ?? new RowStyle(SizeType.AutoSize));
        layout.Controls.Add(control, 0, layout.RowCount++);
    }

    private static void LimitWidth(Label label, int width)
    {
        if (label.MaximumSize.Width != width)
            label.MaximumSize = new Size(width, 0);
    }

    private void SetPointPreview(Bitmap? preview)
    {
        var previousImage = pointPreview.Image;
        pointPreview.Image = preview;
        pointPreview.Visible = preview is not null;
        pointColumn.Width = preview is null ? 0 : 186 * DeviceDpi / 96f;
        previousImage?.Dispose();
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            visualTimer.Dispose();
            windowIcon?.Dispose();
            var previousImage = pointPreview.Image;
            pointPreview.Image = null;
            previousImage?.Dispose();
        }
        base.Dispose(disposing);
    }
}
