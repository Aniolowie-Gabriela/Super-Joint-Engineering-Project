using System.Diagnostics;
using System.Drawing.Drawing2D;

namespace Atlas2;

internal sealed partial class CoachForm
{
    private static readonly Color Background = Color.FromArgb(24, 24, 27);
    private static readonly Color Surface = Color.FromArgb(35, 35, 39);
    private static readonly Color Outline = Color.FromArgb(78, 74, 75);
    private static readonly Color Ink = Color.FromArgb(249, 246, 240);
    private static readonly Color Muted = Color.FromArgb(203, 198, 192);
    private static readonly Color Gold = Color.FromArgb(230, 186, 118);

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
    private readonly System.Windows.Forms.Timer replyTransition = new() { Interval = 16 };
    private long replyChangedAt;

    private void BuildView()
    {
        Text = "Luna · Atlas EU4";
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96, 96);
        ClientSize = new Size(700, 514);
        MinimumSize = new Size(530, 495);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Background;
        ForeColor = Ink;

        var main = Stack(1);
        main.Dock = DockStyle.Fill;
        main.Padding = new Padding(24, 18, 24, 14);
        Controls.Add(main);

        var header = Stack(3);
        header.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        header.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        header.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        header.Margin = new Padding(0, 0, 0, 12);
        var mark = new Panel { Size = new Size(42, 42), Margin = new Padding(0, 0, 10, 0), Anchor = AnchorStyles.Left };
        mark.Paint += PaintMoon;
        header.Controls.Add(mark, 0, 0);
        header.Controls.Add(new Label
        {
            Text = "Luna", AutoSize = true, ForeColor = Ink, Font = new Font("Segoe UI Semibold", 24),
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
        conversation.Paint += DrawTabSelection;
        onlineSettings.Paint += DrawTabSelection;
        tabs.Controls.AddRange([conversation, onlineSettings]);
        AddRow(main, tabs);

        status.AccessibleRole = AccessibleRole.StatusBar;
        status.Visible = false;
        status.Margin = new Padding(0, 0, 0, 8);
        status.TextChanged += (_, _) => UpdateStatusVisibility();
        AddRow(main, status);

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
        questionBox.PlaceholderText = "np. Ile mam dukatów?";
        questionBox.MaxLength = 2000;
        var questionField = FieldFrame(questionBox);
        questionField.Margin = new Padding(0, 0, 8, 0);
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

        var card = replyCard;
        card.Dock = DockStyle.Fill;
        card.Margin = new Padding(0, 2, 0, 10);
        card.Padding = new Padding(15, 12, 15, 11);
        card.BackColor = Surface;
        card.Paint += PaintCardOutline;
        card.Paint += (_, e) =>
        {
            if (!replyTransition.Enabled) return;
            double remaining = Math.Clamp(1 - (Environment.TickCount64 - replyChangedAt) / 180.0, 0, 1);
            using var accent = new Pen(Color.FromArgb((int)(180 * remaining), Gold));
            e.Graphics.DrawLine(accent, 1, 1, Math.Min(card.ClientSize.Width - 2, card.Padding.Left + topic.Width), 1);
        };
        replyTransition.Tick += (_, _) =>
        {
            if (Environment.TickCount64 - replyChangedAt >= 180) replyTransition.Stop();
            card.Invalidate();
        };
        topic.ForeColor = Gold;
        topic.Font = new Font("Segoe UI Semibold", 12);
        topic.Margin = new Padding(0, 0, 0, 6);
        lessonProgressLabel.AccessibleName = "Postęp lekcji";
        lessonProgressLabel.Margin = new Padding(0, 0, 0, 3);
        lessonProgressLabel.Visible = false;
        AddRow(card, lessonProgressLabel);
        AddRow(card, topic);
        welcomeCard.Padding = new Padding(15, 13, 15, 14);
        welcomeCard.BackColor = Surface;
        welcomeCard.Paint += PaintCardOutline;
        var starterHeading = Caption("Przykładowe pytania");
        starterHeading.Font = new Font("Segoe UI Semibold", 12);
        starterHeading.ForeColor = Ink;
        starterHeading.Margin = new Padding(0, 0, 0, 4);
        AddRow(welcomeCard, starterHeading);
        var starterHint = Caption("Luna sprawdza dane z gry lub zapisu. Może też pokazać Ci miejsce na mapie.");
        starterHint.Margin = new Padding(0, 0, 0, 9);
        AddRow(welcomeCard, starterHint);
        examples.Margin = Padding.Empty;
        foreach (string prompt in new[] { "Od czego zacząć?", "Ile mam dukatów?", "Gdzie jest gospodarka?" })
        {
            var example = ActionButton(prompt);
            example.Click += async (_, _) =>
            {
                questionBox.Text = prompt;
                await SubmitText();
            };
            examples.Controls.Add(example);
        }
        AddRow(welcomeCard, examples);
        answerBox.Font = new Font("Segoe UI", 11);
        answerBox.TextChanged += (_, _) =>
        {
            if (!card.Visible || !LunaDock.UiAnimationEnabled()) return;
            replyChangedAt = Environment.TickCount64;
            replyTransition.Start();
            card.Invalidate();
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

        main.Layout += (_, _) =>
        {
            int width = Math.Max(160, main.ClientSize.Width - main.Padding.Horizontal);
            LimitWidth(status, width);
            LimitWidth(selection, width);
            LimitWidth(topic, width - card.Padding.Horizontal);
            LimitWidth(lessonProgressLabel, width - card.Padding.Horizontal);
            LimitWidth(source, width - card.Padding.Horizontal);
            LimitWidth(starterHint, width - welcomeCard.Padding.Horizontal);
            LimitWidth(shortcutHint, Math.Max(100, width - play.PreferredWidth - 22));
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
        StyleAction(resume, guidance == resume);
        StyleAction(next, guidance == next);
        StyleAction(showInGame, guidance == showInGame);
        StyleAction(takeOver, guidance == takeOver);
    }

    private static void PaintCardOutline(object? sender, PaintEventArgs e)
    {
        if (sender is not Control card || card.ClientSize.Width < 2 || card.ClientSize.Height < 2) return;
        using var stroke = new Pen(Outline);
        e.Graphics.DrawRectangle(stroke, 0, 0, card.ClientSize.Width - 1, card.ClientSize.Height - 1);
    }

    private static void PaintMoon(object? sender, PaintEventArgs e)
    {
        if (sender is not Control mark) return;
        float size = Math.Min(mark.Width, mark.Height);
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using var halo = new SolidBrush(Color.FromArgb(51, 42, 34));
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
        frame.Padding = new Padding(10, 8, 10, 8);
        frame.BackColor = Color.FromArgb(29, 29, 33);
        input.BackColor = frame.BackColor;
        input.Font = new Font("Segoe UI", 11);
        input.BorderStyle = BorderStyle.None;
        input.Dock = DockStyle.Fill;
        input.Margin = Padding.Empty;
        AddRow(frame, input);
        frame.Paint += (_, e) =>
        {
            using var pen = new Pen(input.Focused ? Gold : Outline);
            e.Graphics.DrawRectangle(pen, 0, 0, frame.Width - 1, frame.Height - 1);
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
        var button = new Button
        {
            Text = text, AutoSize = true, FlatStyle = FlatStyle.Flat,
            Padding = new Padding(9, 3, 9, 3),
            Margin = new Padding(0, 0, 7, 3), UseVisualStyleBackColor = false
        };
        StyleAction(button, primary);
        button.Paint += PaintDisabledAction;
        return button;
    }

    private static void PaintDisabledAction(object? sender, PaintEventArgs e)
    {
        if (sender is not Button { Enabled: false } button || SystemInformation.HighContrast) return;
        var bounds = Rectangle.Inflate(button.ClientRectangle, -2, -2);
        using var fill = new SolidBrush(Surface);
        e.Graphics.FillRectangle(fill, bounds);
        var alignment = button.TextAlign == ContentAlignment.MiddleLeft
            ? TextFormatFlags.Left | TextFormatFlags.WordBreak : TextFormatFlags.HorizontalCenter;
        if (button.TextAlign == ContentAlignment.MiddleLeft) bounds.Inflate(-button.Padding.Left, 0);
        TextRenderer.DrawText(e.Graphics, button.Text, button.Font, bounds, Color.FromArgb(166, 160, 155),
            alignment | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
    }

    private static void StyleAction(Button button, bool primary)
    {
        button.BackColor = primary ? Gold : Surface;
        button.ForeColor = primary ? Background : Ink;
        button.FlatAppearance.BorderColor = primary ? Gold : Outline;
        button.FlatAppearance.MouseOverBackColor = primary ? Color.FromArgb(248, 208, 146) : Outline;
    }

    private static void StyleTab(Button button, bool selected)
    {
        button.BackColor = selected ? Surface : Background;
        button.ForeColor = selected ? Ink : Muted;
        button.FlatAppearance.BorderSize = 0;
        button.FlatAppearance.MouseOverBackColor = Surface;
        button.AccessibleDescription = selected ? "Bieżąca karta" : null;
        button.Invalidate();
    }

    private void DrawTabSelection(object? sender, PaintEventArgs e)
    {
        if (sender is not Button button || (button == onlineSettings) != onlineSettingsOpen) return;
        using var brush = new SolidBrush(Gold);
        int height = Math.Max(2, button.DeviceDpi / 48);
        e.Graphics.FillRectangle(brush, 0, button.Height - height, button.Width, height);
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
            replyTransition.Dispose();
            var previousImage = pointPreview.Image;
            pointPreview.Image = null;
            previousImage?.Dispose();
        }
        base.Dispose(disposing);
    }
}
