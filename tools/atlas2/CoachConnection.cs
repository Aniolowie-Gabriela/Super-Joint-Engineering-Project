namespace Atlas2;

internal sealed partial class CoachForm
{
    private readonly Button onlineSettings = ActionButton("Połączenie z OpenAI");
    private readonly Panel connectionPage = new() { Dock = DockStyle.Fill, AutoScroll = true, Visible = false };
    private readonly TableLayoutPanel onlinePanel = Stack(1);
    private readonly Label onlineSource = Caption("");
    private readonly TableLayoutPanel keyEditor = Stack(1);
    private readonly Label keyCaption = Caption("Twój klucz API OpenAI");
    private readonly TextBox keyBox = Input("Twój klucz API OpenAI");
    private readonly Label keyHint = Caption("");
    private readonly Label connectionFeedback = Caption("");
    private readonly Button saveOpenAiKey = ActionButton("Zapisz i włącz", primary: true);
    private readonly Button useAvailableKey = ActionButton("Włącz ponownie", primary: true);
    private readonly Button changeOpenAiKey = ActionButton("Zmień klucz");
    private readonly Button cancelKeyEdit = ActionButton("Anuluj zmianę");
    private readonly Button turnOffOpenAi = ActionButton("Wyłącz OpenAI");
    private bool onlineSettingsOpen, editingOnlineKey;

    private void BuildConnectionPage(Control content)
    {
        onlinePanel.Padding = new Padding(18, 15, 18, 16);
        onlinePanel.BackColor = Surface;
        onlinePanel.Paint += PaintCardOutline;
        var heading = Caption("Rozmowa i głos Luny");
        heading.Font = new Font("Segoe UI Semibold", 15);
        heading.ForeColor = Ink;
        heading.Margin = new Padding(0, 0, 0, 4);
        AddRow(onlinePanel, heading);
        var scope = Caption("Ten sam klucz włącza rozmowę online, mikrofon i głos Luny. Gdy zapytasz głosem, Luna przeczyta odpowiedź po polsku.");
        scope.Margin = new Padding(0, 0, 0, 14);
        AddRow(onlinePanel, scope);
        onlineSource.AccessibleRole = AccessibleRole.StatusBar;
        onlineSource.ForeColor = Gold;
        onlineSource.Margin = new Padding(0, 0, 0, 10);
        AddRow(onlinePanel, onlineSource);

        keyCaption.ForeColor = Ink;
        keyCaption.Margin = new Padding(0, 0, 0, 5);
        AddRow(keyEditor, keyCaption);
        keyBox.PlaceholderText = "Wklej klucz";
        keyBox.UseSystemPasswordChar = true;
        AddRow(keyEditor, FieldFrame(keyBox));
        keyHint.Margin = new Padding(0, 5, 0, 10);
        AddRow(keyEditor, keyHint);
        AddRow(onlinePanel, keyEditor);
        connectionFeedback.ForeColor = LunaTheme.Red;
        connectionFeedback.Margin = new Padding(0, 0, 0, 8);
        connectionFeedback.AccessibleRole = AccessibleRole.Alert;
        connectionFeedback.Visible = false;
        AddRow(onlinePanel, connectionFeedback);

        var actions = Inline();
        actions.Controls.AddRange([saveOpenAiKey, useAvailableKey, changeOpenAiKey, cancelKeyEdit, turnOffOpenAi]);
        AddRow(onlinePanel, actions);
        var privacy = Caption("OpenAI otrzymuje nagranie przy dyktowaniu i tekst odpowiedzi przy czytaniu na głos. Rozlicza obie usługi na Twoim koncie API. Przy odpowiedzi online może otrzymać pytanie, widoczne dane gry, wskazany obraz i ostatnią wymianę zdań. Do wyszukiwania trafia samo pytanie.");
        privacy.Margin = new Padding(0, 13, 0, 0);
        AddRow(onlinePanel, privacy);
        onlinePanel.SizeChanged += (_, _) =>
        {
            int width = Math.Max(120, onlinePanel.ClientSize.Width - onlinePanel.Padding.Horizontal);
            foreach (Label label in new[] { scope, onlineSource, keyHint, connectionFeedback, privacy })
                LimitWidth(label, width);
        };
        connectionPage.Controls.Add(onlinePanel);
        content.Controls.Add(connectionPage);
        changeOpenAiKey.Click += (_, _) =>
        {
            editingOnlineKey = true;
            ClearConnectionFeedback();
            UpdateOnlineSettings();
            keyBox.Focus();
        };
        cancelKeyEdit.Click += (_, _) => CancelKeyChange();
        keyBox.TextChanged += (_, _) =>
        {
            ClearConnectionFeedback();
            UpdateKeyHint();
        };
        saveOpenAiKey.Click += (_, _) => SaveOnlineKey();
        useAvailableKey.Click += (_, _) => UseAvailableKey();
        turnOffOpenAi.Click += (_, _) =>
        {
            if (luna is not null) DisableOnline();
            else ForgetSavedKey();
        };
    }

    private void UpdateOnlineSettings()
    {
        bool active = luna is not null;
        bool saved = savedCredential is not null;
        bool hasKey = saved || environmentKey is not null;
        bool enterKey = editingOnlineKey || !active && !hasKey;
        connectionMode.Text = active ? "Mikrofon i odpowiedzi online włączone" : "Mikrofon i odpowiedzi online wyłączone";
        connectionMode.Visible = !onlineSettingsOpen;
        shortcutHint.Text = active ? "W grze   F7 pisz   ·   F8 przytrzymaj i mów   ·   F9 wstrzymaj pokaz"
            : "W grze   F7 pisz   ·   F9 wstrzymaj pokaz";
        onlineSource.Text = (active, saved) switch
        {
            (true, true) => "Włączone · klucz zapisany na Twoim koncie Windows",
            (true, false) => "Włączone na tę sesję · klucz z ustawień Windows",
            (false, true) when savedCredential?.AuthenticationRejected == true =>
                "OpenAI odrzuciło połączenie. Sprawdź klucz API i jego uprawnienia albo wybierz „Zmień klucz”.",
            (false, true) when savedCredential?.StartEnabled == true => "Wyłączone w tym oknie · włączą się po ponownym otwarciu Luny",
            (false, true) => "Wyłączone · klucz jest zapisany na tym komputerze",
            _ => environmentKey is null ? "" : "Klucz z ustawień Windows jest dostępny."
        };
        onlineSource.Visible = onlineSource.Text.Length > 0;
        keyEditor.Visible = saveOpenAiKey.Visible = enterKey;
        keyCaption.Text = keyBox.AccessibleName = hasKey ? "Nowy klucz API OpenAI" : "Twój klucz API OpenAI";
        changeOpenAiKey.Text = saved || active ? "Zmień klucz" : "Wpisz inny klucz";
        changeOpenAiKey.Visible = !enterKey && hasKey;
        cancelKeyEdit.Visible = enterKey && hasKey;
        saveOpenAiKey.Text = active ? "Zapisz nowy klucz" : "Zapisz i włącz";
        useAvailableKey.Visible = !enterKey && !active && hasKey;
        useAvailableKey.Text = saved ? "Włącz ponownie" : "Użyj klucza z Windows";
        turnOffOpenAi.Visible = !enterKey && (active || saved);
        turnOffOpenAi.Text = active ? "Wyłącz funkcje online" : "Usuń zapisany klucz";
        AcceptButton = (onlineSettingsOpen, enterKey, active) switch
        {
            (false, _, _) => ask,
            (true, true, _) => saveOpenAiKey,
            (true, false, false) => useAvailableKey,
            _ => null
        };
        UpdateKeyHint();
    }

    private void UpdateKeyHint()
    {
        int count = keyBox.TextLength;
        string unit = count == 1 ? "znak" : count % 10 is >= 2 and <= 4 && count % 100 is not (>= 12 and <= 14) ? "znaki" : "znaków";
        keyHint.Text = count == 0 ? "Wklej cały klucz. Kropki ukrywają jego treść." : $"Wpisano {count} {unit}. Kropki ukrywają klucz.";
        saveOpenAiKey.Enabled = count > 0 && !string.IsNullOrWhiteSpace(keyBox.Text);
        StyleAction(saveOpenAiKey, saveOpenAiKey.Enabled);
    }

    private void CancelKeyChange()
    {
        editingOnlineKey = false;
        ClearKeyInput();
        ClearConnectionFeedback();
        UpdateOnlineSettings();
        FocusOnlineSettings();
    }

    private void ReportConnectionFeedback(string message, bool error = true)
    {
        connectionFeedback.ForeColor = error ? LunaTheme.Red : Gold;
        connectionFeedback.Text = message;
        connectionFeedback.Visible = true;
        Report(message);
    }

    private void ClearConnectionFeedback()
    {
        if (connectionFeedback.Text.Length == 0) return;
        if (status.Text == connectionFeedback.Text) Report("");
        connectionFeedback.Text = "";
        connectionFeedback.Visible = false;
    }

    private void SetOnlineSettingsOpen(bool open)
    {
        if (onlineSettingsOpen == open) return;
        onlineSettingsOpen = open;
        if (!open)
        {
            editingOnlineKey = false;
            ClearKeyInput();
            ClearConnectionFeedback();
        }
        conversationPanel.Visible = !open;
        gameFooter.Visible = !open;
        connectionPage.Visible = open;
        StyleTab(conversation, !open);
        StyleTab(onlineSettings, open);
        UpdateOnlineSettings();
        UpdateStatusVisibility();
        AnimateCard(open ? onlinePanel : replyCard.Visible ? replyCard : welcomeCard);
    }

    private void FocusOnlineSettings()
    {
        if (keyEditor.Visible) keyBox.Focus();
        else if (useAvailableKey.Visible) useAvailableKey.Focus();
        else changeOpenAiKey.Focus();
    }

    private void ClearKeyInput()
    {
        keyBox.Clear();
        if (keyBox.IsHandleCreated) keyBox.ClearUndo();
    }
}
