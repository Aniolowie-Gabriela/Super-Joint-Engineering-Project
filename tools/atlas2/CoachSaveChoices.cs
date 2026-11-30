namespace Atlas2;

internal sealed partial class CoachForm
{
    private readonly TableLayoutPanel saveChoicePanel = Stack(1);
    private readonly Panel saveChoiceScroll = new() { Dock = DockStyle.Fill, AutoScroll = true, Margin = Padding.Empty };
    private readonly TableLayoutPanel saveChoiceOptions = Stack(1);
    private Action? cancelSaveChoice;

    private void BuildSaveChoices(Control container)
    {
        saveChoicePanel.Dock = DockStyle.Fill;
        saveChoicePanel.AutoSize = false;
        saveChoicePanel.Visible = false;
        saveChoicePanel.AccessibleName = "Wybór zapisu kampanii";
        saveChoiceOptions.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        saveChoiceScroll.Controls.Add(saveChoiceOptions);
        saveChoiceScroll.ClientSizeChanged += (_, _) => LayoutSaveOptions();
        AddRow(saveChoicePanel, saveChoiceScroll, new RowStyle(SizeType.Percent, 100));

        var cancel = ActionButton("Anuluj wybór");
        cancel.Margin = new Padding(0, 4, 0, 0);
        cancel.Anchor = AnchorStyles.Left;
        cancel.Click += (_, _) => cancelSaveChoice?.Invoke();
        AddRow(saveChoicePanel, cancel);
        container.Controls.Add(saveChoicePanel);
    }

    private void ShowSaveChoices(SaveChoicePrompt prompt, Action<SaveSelection> onPick, Action onCancel)
    {
        ClearSaveChoiceOptions();
        cancelSaveChoice = onCancel;
        saveChoiceOptions.SuspendLayout();
        for (int index = 0; index < prompt.Options.Count; index++)
        {
            var option = prompt.Options[index];
            var choice = ActionButton($"{index + 1}. {option.Label}");
            choice.UseMnemonic = false;
            choice.AutoSize = false;
            choice.TextAlign = ContentAlignment.MiddleLeft;
            choice.Dock = DockStyle.Top;
            choice.Margin = new Padding(0, 0, 4, 4);
            choice.Click += (_, _) => onPick(option.Selection);
            AddRow(saveChoiceOptions, choice);
        }
        saveChoiceOptions.ResumeLayout(performLayout: false);

        answerReading.Visible = false;
        answerSourceRow.SizeType = lessonActionsRow.SizeType = SizeType.Absolute;
        saveChoicePanel.Visible = true;
        LayoutSaveOptions();
        saveChoiceScroll.AutoScrollPosition = Point.Empty;
        UpdateLessonActionStyles();
        FocusSaveChoices();
    }

    private void FocusSaveChoices()
    {
        SetOnlineSettingsOpen(false);
        if (saveChoiceOptions.Controls.Count > 0)
            saveChoiceOptions.Controls[0].Focus();
    }

    private void HideSaveChoices()
    {
        if (cancelSaveChoice is null)
            return;
        cancelSaveChoice = null;
        saveChoicePanel.Visible = false;
        answerSourceRow.SizeType = lessonActionsRow.SizeType = SizeType.AutoSize;
        answerReading.Visible = true;
        ClearSaveChoiceOptions();
        UpdateLessonActionStyles();
    }

    private void ClearSaveChoiceOptions()
    {
        saveChoiceOptions.SuspendLayout();
        while (saveChoiceOptions.Controls.Count > 0)
            saveChoiceOptions.Controls[0].Dispose();
        saveChoiceOptions.RowStyles.Clear();
        saveChoiceOptions.RowCount = 0;
        saveChoiceOptions.ResumeLayout();
    }

    private void LayoutSaveOptions()
    {
        int dpi = DeviceDpi;
        int gap = SystemInformation.VerticalScrollBarWidth;
        int width = Math.Max(1, saveChoiceScroll.ClientSize.Width - gap);
        saveChoiceOptions.SuspendLayout();
        foreach (Button option in saveChoiceOptions.Controls)
        {
            int padding = option.Padding.Horizontal + option.Margin.Horizontal + 4;
            var measured = TextRenderer.MeasureText(option.Text, option.Font, new Size(Math.Max(1, width - padding), int.MaxValue),
                TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
            option.Height = Math.Max(35 * dpi / 96, measured.Height + option.Padding.Vertical + 6);
        }
        saveChoiceOptions.ResumeLayout();
    }
}
