using System.ComponentModel;
using System.Net.Http;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;

namespace Atlas2;

internal sealed partial class CoachForm : Form
{
    private const string SearchingWeb = "Szukam w internecie…";
    private const int TextHotkey = 0x41A1;
    private const int VoiceHotkey = 0x41A2;
    private const int PauseHotkey = 0x41A3;
    private const int WmHotkey = 0x0312;
    private const int TalkKey = (int)Keys.F8;
    private readonly System.Windows.Forms.Timer watch = new() { Interval = 80 };
    private readonly HttpClient http = new(new HttpClientHandler { AllowAutoRedirect = false }) { Timeout = TimeSpan.FromSeconds(45) };
    private readonly Voice voice = new();
    private readonly Overlay overlay = new();
    private readonly CampaignBridge bridge = new();
    private readonly LunaLesson lesson = new();
    private readonly LunaNavigator navigator;
    private readonly CancellationTokenSource lifetime = new();
    private readonly HashSet<int> registeredShortcuts = [];
    private readonly HashSet<int> unavailableShortcuts = [];
    private readonly ILunaCredentialStore credentialStore;
    private readonly string? environmentKey;
    private LunaCredential? savedCredential;
    private LunaClient? luna;
    private CancellationTokenSource? turn;
    private PointSelection? draftSelection;
    private GameAnchor? conversationGame;
    private GameAnchor? turnGame;
    private GameAnchor? lessonGame;
    private GameAnchor? answerGame;
    private GameAnchor? speakingGame;
    private CancellationTokenSource? speechRequest;
    private string? speechNotice;
    private LessonStep? answerStep;
    private PointerAdvice? pointerAdvice;
    private bool closed;
    private GameAnchor? guidanceGame;
    private CancellationTokenSource? guidanceSearch;
    private bool escapeCancelsGuidance;
    private (GameAnchor Game, string Text)? guidanceNotice;

    private sealed record PointSelection(GameAnchor Game, GameFrame? Frame, Task<string?> Identity,
        LunaCampaignIdentity? PinnedCampaign = null);
    private sealed record PointerAdvice(GameFrame Frame, RectangleF Target, GameAnchor Game, LunaCampaignIdentity Campaign);
    private sealed record CampaignSample(GameAnchor Game, long InputGeneration, LunaCampaignIdentity Identity);
    private CampaignSample? campaignBeforeCapture;

    internal CoachForm() : this(new LunaCredentialStore(), TakeEnvironmentKey()) { }

    private static string? TakeEnvironmentKey()
    {
        const string name = "OPENAI_API_KEY";
        string? key = Environment.GetEnvironmentVariable(name, EnvironmentVariableTarget.Process);
        Environment.SetEnvironmentVariable(name, null, EnvironmentVariableTarget.Process);
        return key?.Trim();
    }

    internal CoachForm(ILunaCredentialStore credentialStore, string? environmentKey)
    {
        this.credentialStore = credentialStore;
        this.environmentKey = LunaCredentialStore.IsValidKey(environmentKey) ? environmentKey : null;
        navigator = new LunaNavigator(bridge);
        navigator.PauseRequested += () => { if (!closed && !navigator.Paused) Pause(); };
        navigator.EscapeRequested += CancelGuidance;
        dock.ActionRequested += OnDockActionRequested;
        dock.GameFocusLost += OnDockGameFocusLost;
        dock.EditCompleted += OnDockEditCompleted;
        overlay.TargetHidden += OnTargetHidden;
        BuildView();
        LoadOnlineCredential();
        UpdateActions();
        watch.Tick += (_, _) => Poll();
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        LunaTheme.UseDarkCaption(Handle);
        navigator.Attach(Handle);
        watch.Start();
    }

    protected override void OnHandleDestroyed(EventArgs e)
    {
        if (!closed)
        {
            watch.Stop();
            ReleaseShortcuts();
            dock.HideImmediately();
            CancelTurn();
        }
        base.OnHandleDestroyed(e);
    }

    protected override void WndProc(ref Message message)
    {
        navigator?.ObserveMessage(ref message);
        if (message.Msg == WmHotkey && !closed)
        {
            switch (message.WParam.ToInt32())
            {
                case TextHotkey when GameWindow.ReadForeground() is { } textGame:
                    OpenQuestion(textGame);
                    return;
                case VoiceHotkey when luna is not null && IsVoiceKeyDown() && GameWindow.ReadForeground() is { } voiceGame:
                    StartDictation(ShortcutPoint(voiceGame), fromHotkey: true);
                    return;
                case PauseHotkey when GameWindow.IsForeground() || GameWindow.HasForeground(Handle):
                    if (navigator is { Paused: false }) Pause();
                    return;
            }
        }
        base.WndProc(ref message);
    }

    protected override bool ProcessCmdKey(ref Message message, Keys keyData)
    {
        if (keyData == Keys.F9)
        {
            Pause();
            return true;
        }
        if (keyData == Keys.Escape)
        {
            if (onlineSettingsOpen && editingOnlineKey)
            {
                CancelKeyChange();
                return true;
            }
            if (saveChoiceRequest is { } choice)
            {
                CancelSaveChoice(choice);
                return true;
            }
            bool interrupted = CancelTurn();
            if (conversationGame is { } game && GameWindow.TryActivate(game, Handle))
            {
                SetOnlineSettingsOpen(false);
                SaveEditedDockDraft();
                WindowState = FormWindowState.Minimized;
                Report("Wróciłeś do gry. F7 otwiera rozmowę.");
                return true;
            }
            if (interrupted)
            {
                Report("Pytanie przerwane. Możesz spróbować ponownie.");
                return true;
            }
            if (onlineSettingsOpen)
            {
                SetOnlineSettingsOpen(false);
                onlineSettings.Focus();
                return true;
            }
        }
        return base.ProcessCmdKey(ref message, keyData);
    }

    private void Poll()
    {
        GameAnchor? foreground = GameWindow.ReadForeground();
        if (foreground is not null)
        {
            RegisterShortcut(TextHotkey, Keys.F7);
            RegisterShortcut(PauseHotkey, Keys.F9);
            if (luna is not null) RegisterShortcut(VoiceHotkey, Keys.F8);
        }
        else
        {
            ReleaseShortcuts();
        }

        PollDock(foreground);
        PollDictation(dictation is { FromHotkey: true } && IsVoiceKeyDown(), Environment.TickCount64);

        if (turn is not null && !CanContinue(turnGame) &&
            !(guidanceNotice is { } notice && SameGame(notice.Game, turnGame)))
        {
            GameAnchor? game = turnGame;
            CancelTurn();
            ReportDockError(game, "Pytanie przerwane po zmianie okna.", LunaDockAction.OpenText);
        }
        if (speakingGame is { } speech && !GameWindow.IsForeground(speech))
        {
            StopSpeech();
        }
    }

    private bool CanContinue(GameAnchor? game) =>
        game is not null && GameWindow.IsForeground(game) || (!dockTurn && GameWindow.HasForeground(Handle));

    private void RegisterShortcut(int id, Keys keys)
    {
        if (registeredShortcuts.Contains(id) || unavailableShortcuts.Contains(id)) return;
        if (RegisterHotKey(Handle, id, 0x4000, (uint)keys))
            registeredShortcuts.Add(id);
        else
        {
            unavailableShortcuts.Add(id);
            Report($"Inny program zajmuje {keys}. Możesz pisać pytania w oknie Luny.");
        }
    }

    private void ReleaseShortcuts()
    {
        foreach (int id in registeredShortcuts)
            UnregisterHotKey(Handle, id);
        registeredShortcuts.Clear();
        unavailableShortcuts.Clear();
    }

    private void OpenQuestion(GameAnchor game)
    {
        OpenConversation(ShortcutPoint(game), rememberPointer: true);
    }

    private void OpenConversation(GameAnchor game, bool rememberPointer, bool voiceSettings = false)
    {
        if (!GameWindow.IsForeground(game) && !GameWindow.HasForeground(Handle)) return;
        RememberDockGame(game);
        if (dockTurn) CancelTurn();
        else DiscardDictation();
        StopGuidance();
        dock.HideImmediately();
        conversationGame = game;
        if (dockDraft is { } draft && SameGame(draft.Point.Game, game))
        {
            questionBox.Text = draft.Text;
            draftSelection = draft.Point;
            editingDockDraft = true;
        }
        else if (rememberPointer)
        {
            draftSelection = RememberPoint(game);
        }
        else if (!editingDockDraft)
        {
            draftSelection = null;
        }
        selection.Text = "Wskazanie z chwili pytania";
        anchorControls.Visible = draftSelection?.Game.CursorClient is not null;
        if (draftSelection is { } current) _ = RefreshSelectedName(current);
        SetOnlineSettingsOpen(voiceSettings);
        ShowConversationWindow();
        if (!voiceSettings && saveChoiceRequest is not null)
        {
            FocusSaveChoices();
        }
        else if (voiceSettings)
        {
            if (dockError is { Recovery: LunaDockAction.VoiceSettings } voiceError) ReportConnectionFeedback(voiceError.Details);
            FocusOnlineSettings();
        }
        else if (dockError is { } error && SameGame(error.Game, game))
        {
            Report(error.Details);
        }
        else if (turn is null && !dockAnswerVisible)
        {
            Report("Wpisz pytanie i naciśnij Enter. Esc wraca do gry.");
        }
    }

    private void ShowConversationWindow()
    {
        if (Visible || GameWindow.ReadForeground() is not null)
        {
            Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            questionBox.Focus();
        }
    }

    private PointSelection RememberPoint(GameAnchor game, long? inputGeneration = null)
    {
        long generation = inputGeneration ?? navigator.InputGeneration;
        _ = ObserveCampaignBeforeCapture(game, generation);
        Task<string?> identity = game.CursorClient is Point point
            ? IdentifyPoint(game, point, generation, lifetime.Token)
            : Task.FromResult<string?>(null);
        // Only use an observation already complete before the picture. A
        // pending probe can begin reading after a different save has loaded.
        var campaign = campaignBeforeCapture is { } sample && SameGame(sample.Game, game) &&
            sample.InputGeneration == generation ? sample.Identity : null;
        GameFrame? image = null;
        try { image = GameWindow.Capture(game); }
        catch (Exception error) when (error is InvalidOperationException or ExternalException)
        {
            // Local questions still work if Windows cannot supply the image.
        }
        if (navigator.InputGeneration != generation) image = null;
        return new PointSelection(game, image, identity, campaign);
    }

    private async Task ObserveCampaignBeforeCapture(GameAnchor game, long generation)
    {
        try
        {
            if (!GameWindow.IsForeground(game)) return;
            var campaign = await bridge.ReadCampaignIdentityAsync(game.ProcessId, lifetime.Token);
            if (!closed && navigator.InputGeneration == generation && campaign?.ProcessId == game.ProcessId)
                campaignBeforeCapture = new CampaignSample(game, generation, campaign);
        }
        catch (OperationCanceledException) { }
    }

    private async Task<string?> IdentifyPoint(GameAnchor game, Point point, long generation, CancellationToken token)
    {
        try
        {
            string? name = await bridge.IdentifyAsync(game.ProcessId, point, token);
            return !closed && navigator.InputGeneration == generation ? name : null;
        }
        catch (Exception error) when (error is IOException or TimeoutException or OperationCanceledException or InvalidOperationException)
        {
            return null;
        }
    }

    private async Task RefreshSelectedName(PointSelection current)
    {
        string? name = await current.Identity;
        if (!closed && ReferenceEquals(draftSelection, current) && !string.IsNullOrWhiteSpace(name))
            selection.Text = "Wskazanie z mapy · " + name;
    }

    private void LoadOnlineCredential()
    {
        try
        {
            savedCredential = credentialStore.Read();
            if (savedCredential is { StartEnabled: true } saved) luna = new LunaClient(http, saved.Key);
        }
        catch (Exception error) when (IsCredentialStoreError(error))
        {
            ReportConnectionFeedback("Windows nie udostępnił zapisanego klucza. Otwórz „Połączenie z OpenAI” i wpisz klucz.");
        }
        UpdateOnlineSettings();
    }

    private void SaveOnlineKey()
    {
        string apiKey = keyBox.Text.Trim();
        if (!LunaCredentialStore.IsValidKey(apiKey))
        {
            ReportConnectionFeedback("Sprawdź, czy w polu jest cały klucz OpenAI bez spacji i dodatkowych znaków.");
            keyBox.Focus();
            return;
        }
        if (SaveCredential(new LunaCredential(apiKey, startEnabled: true),
            "Windows nie zapisał klucza. Jest nadal w polu. Spróbuj zapisać go ponownie.")) EnableOnline(apiKey);
    }

    private void UseAvailableKey()
    {
        if (luna is not null) return;
        if (savedCredential is { } saved)
        {
            if (SaveCredential(new LunaCredential(saved.Key, startEnabled: true),
                "Windows nie zapisał ustawień OpenAI. Spróbuj ponownie.", saved.Revision)) EnableOnline(saved.Key);
        }
        else if (environmentKey is not null)
        {
            EnableOnline(environmentKey);
        }
    }

    private bool SaveCredential(LunaCredential credential, string failure, Guid? expectedRevision = null)
    {
        try
        {
            if (!credentialStore.Save(credential, expectedRevision))
            {
                savedCredential = credentialStore.Read();
                UpdateOnlineSettings();
                ReportConnectionFeedback("Klucz zmienił się w innym oknie Luny. Wybierz ponownie, którego chcesz użyć.");
                return false;
            }
            savedCredential = credential;
            return true;
        }
        catch (Exception error) when (IsCredentialStoreError(error))
        {
            ReportConnectionFeedback(failure);
            keyBox.Focus();
            return false;
        }
    }

    private void EnableOnline(string key)
    {
        CancelTurn();
        luna = new LunaClient(http, key);
        if (dockError is { Recovery: LunaDockAction.VoiceSettings }) dockError = null;
        ClearKeyInput();
        ClearConnectionFeedback();
        SetOnlineSettingsOpen(false);
        questionBox.Focus();
        Report(savedCredential is not null ? "Klucz zapisany. Możesz teraz pytać online i nagrywać pytania w grze."
            : "Klucz z Windows włączony na tę sesję. Możesz pytać online i nagrywać pytania w grze.");
        UpdateOnlineSettings();
        UpdateActions();
    }

    private void DisableOnline()
    {
        if (luna is null) return;
        CancelTurn();
        DisconnectOnline();
        if (dockError is { Recovery: LunaDockAction.VoiceSettings }) dockError = null;
        string message = "Rozmowa online i mikrofon są wyłączone.";
        try
        {
            if (savedCredential is { } saved)
            {
                var paused = new LunaCredential(saved.Key, startEnabled: false);
                if (credentialStore.Save(paused, saved.Revision))
                {
                    savedCredential = paused;
                    message = "Możesz ponownie włączyć obie funkcje bez wpisywania klucza.";
                }
                else
                {
                    savedCredential = credentialStore.Read();
                    message = "Wyłączono funkcje w tym oknie. Klucz został zmieniony w innym oknie Luny.";
                }
            }
            ReportConnectionFeedback(message, error: false);
        }
        catch (Exception error) when (IsCredentialStoreError(error))
        {
            ReportConnectionFeedback("Wyłączono funkcje w tym oknie. Windows nie zapisał zmiany na kolejne uruchomienie.");
        }
        UpdateOnlineSettings();
        UpdateActions();
    }

    private void ForgetSavedKey()
    {
        if (luna is not null || savedCredential is not { } saved) return;
        try
        {
            if (credentialStore.Delete(saved.Revision))
            {
                savedCredential = null;
                ReportConnectionFeedback("Usunięto zapisany klucz z Twojego konta Windows.", error: false);
            }
            else
            {
                savedCredential = credentialStore.Read();
                ReportConnectionFeedback("Klucz zmienił się w innym oknie Luny. Sprawdź aktualne ustawienia.");
            }
        }
        catch (Exception error) when (IsCredentialStoreError(error))
        {
            ReportConnectionFeedback("Windows nie usunął klucza. Spróbuj ponownie.");
        }
        UpdateOnlineSettings();
    }

    private void DisconnectOnline()
    {
        StopSpeech();
        luna = null;
        if (registeredShortcuts.Remove(VoiceHotkey)) UnregisterHotKey(Handle, VoiceHotkey);
        unavailableShortcuts.Remove(VoiceHotkey);
    }

    private string RejectOnlineKey(string details)
    {
        if (luna is null) return details;
        DisconnectOnline();
        if (savedCredential is { } saved)
        {
            var suspended = new LunaCredential(saved.Key, startEnabled: false, authenticationRejected: true);
            try { savedCredential = credentialStore.Save(suspended, saved.Revision) ? suspended : credentialStore.Read(); }
            catch (Exception error) when (IsCredentialStoreError(error))
            {
                details += " Windows nie zapisał zmiany. Usuń zapisany klucz, aby wyłączyć go po ponownym uruchomieniu.";
            }
        }
        else
        {
            details += " Luna używała klucza systemowego.";
        }
        UpdateOnlineSettings();
        ReportConnectionFeedback(details);
        return details;
    }

    private static bool IsCredentialStoreError(Exception error) => error is Win32Exception or InvalidDataException or
        UnauthorizedAccessException or WaitHandleCannotBeOpenedException or IOException or System.Security.SecurityException;

    private async Task SubmitText()
    {
        if (turn is not null || dictation is not null || !GameWindow.HasForeground(Handle)) return;
        string draft = questionBox.Text;
        if (string.IsNullOrWhiteSpace(draft))
        {
            Report("Wpisz pytanie do Luny.");
            questionBox.Focus();
            return;
        }
        PointSelection? point = draftSelection;
        GameAnchor? game = point?.Game ?? conversationGame ?? GameWindow.FindRunningGame();
        FollowUpContext? context = editingDockDraft ? dockDraft?.Context : null;
        dockError = null;
        await RunTurn(game, async token =>
        {
            if (await AnswerQuestion(draft.Trim(), game, point, speak: false, token, context: context) &&
                questionBox.Text == draft)
            {
                if (editingDockDraft) dockDraft = null;
                editingDockDraft = false;
                questionBox.Clear();
                if (GameWindow.HasForeground(Handle)) questionBox.Focus();
            }
        });
    }

    private async Task<bool> AnswerQuestion(string question, GameAnchor? game, PointSelection? point, bool speak,
        CancellationToken token, FollowUpContext? context = null)
    {
        if (saveChoiceRequest is { } pending)
        {
            if (SameQuestionGame(pending.Game, game) && MatchSaveChoice(pending.Prompt, question) is { } selected)
                return await ReadArchivedAnswer(pending.Question, game, speak || pending.Speak, token,
                    WithSaveSelection(pending, selected));
            ClearSaveChoice();
        }

        Report("Sprawdzam pytanie…");
        if (LunaLesson.IsArchiveRequest(question))
        {
            answerContext = null;
            return await ReadArchivedAnswer(question, game, speak, token);
        }
        if (LunaLesson.IsWebSearchRequest(question))
            return await AnswerWebSearch(question, game, speak, token);

        bool textOnly = LunaLesson.IsTextOnly(LunaLesson.Normalize(question));
        var previous = context ?? answerContext;
        bool continueConversation = previous is { Conversation: true } && SameQuestionGame(game, previous.Game) &&
            !LunaLesson.IsDirectLookup(question) && !ReferencesPoint(question);
        if (LunaFollowUp.UsesPriorAnswer(question))
        {
            if (context is null && answerContext is { } prior && SameQuestionGame(game, prior.Game))
                context = prior;
        }
        else
        {
            context = null;
            if (!continueConversation) answerContext = null;
        }
        FollowUpIntent intent = context is null ? FollowUpIntent.None : LunaFollowUp.Classify(question);
        if (context is not null && intent != FollowUpIntent.None)
            return await AnswerContextualIntent(question, game, speak, token, context, intent, textOnly);

        if (context?.Archive == true)
            return ReportReadFailure(question, game, "Podaj, co mam sprawdzić w tym zapisie.", speak, token, context);

        if (context is null && ReferencesPoint(question))
            return await AnswerPointQuestion(question, game, point, speak, token, textOnly);

        if (LunaLesson.IsResumeRequest(question))
        {
            ResumeLesson();
            return true;
        }
        if (lesson.Resolve(question) is { } step)
        {
            if (step.IsPaused)
            {
                Pause(cancelCurrentTurn: false);
                return true;
            }
            StepOrigin? origin = LunaLesson.IsReplayRequest(question) ? rememberedStepOrigin : null;
            SetLessonAnswer(step, game, question, origin);
            if (!textOnly && step.ShowInGame && CanShowOrigin(origin) && !navigator.Paused &&
                (!speak || game is not null && GameWindow.IsForeground(game)))
                await Navigate(step, game, token, origin);
            else
                Report(navigator.Paused && !step.TextOnly ? "Możesz wznowić prowadzenie przy odpowiedzi." : "Odpowiedź gotowa.");
            if (speak) SpeakWhenFocused(step.Explanation, game, token);
            return true;
        }

        EnsureCanContinue(token);
        LunaObservation? observation = context is null
            ? await bridge.AnswerAsync(question, game?.ProcessId, null, token) : null;
        EnsureCanContinue(token);
        if (observation?.BackendUnavailable == true)
        {
            if (luna is { } onlineRules && LunaLesson.IsGeneralRuleRequest(question))
                return await AnswerGeneralRuleOnline(onlineRules, question, game, speak, token);
            return ReportReadFailure(question, game, UnavailableReaderMessage(observation), speak, token);
        }
        if (observation?.SaveChoice is { } saveChoice)
            return PresentSaveChoice(question, game, speak, observation.Message, saveChoice, null, token);
        bool explainReadout = luna is not null && game is not null && !LunaLesson.IsDirectLookup(question) &&
            observation is { Handled: true, Available: true, Source: "live", BeyondFog: false } or { LimitedRead: true };
        if (observation is { Handled: true } && !explainReadout)
            return await PresentObservation(question, game, speak, observation, token);
        if (context is null && continueConversation) context = previous;
        if (luna is { } online)
        {
            string? name = point is not null ? await point.Identity.WaitAsync(token) : null;
            return await AnswerOnline(online, question, game, point, name, speak, token, context, textOnly,
                explainReadout ? observation : null);
        }

        if (context?.Evidence?.UiTopic is not null && LunaFollowUp.UsesPriorAnswer(question))
            return await AnswerContextualIntent(question, game, speak, token, context, FollowUpIntent.Locate, textOnly: true);
        if (game is not null && await bridge.ReadSituationAsync(game.ProcessId, token) is { } situation)
        {
            EnsureCanContinue(token);
            return PresentOrientation(question, game, speak, situation, token);
        }

        string hint = "Mogę sprawdzić datę kampanii, policzyć dukaty lub pokazać gospodarkę. Żeby zadać szersze pytanie o strategię, otwórz „Połączenie z OpenAI”.";
        if (context is not null)
            ReportDockError(game, hint, LunaDockAction.EditText, context: context);
        else
        {
            SetAnswer(question, hint, null);
            Report("");
        }
        return false;
    }

    private static string UnavailableReaderMessage(LunaObservation observation) => !string.IsNullOrWhiteSpace(observation.Message)
        ? observation.Message : "Luna nie może teraz odczytać gry ani zapisów. Spróbuj ponownie.";

    private bool PresentOrientation(string question, GameAnchor game, bool speak, LunaSituation situation,
        CancellationToken token)
    {
        string message = situation.Orientation();
        string source = $"Pomoc lokalna · Bieżąca gra · {situation.Date}";
        var evidence = new AnswerEvidence(source, source, "balance");
        var context = new FollowUpContext(game, situation.Campaign, new(question, message, source), evidence, Conversation: true);
        SetAnswer(question, message, source, context: context, headline: "Pierwszy krok w kampanii");
        Report("Odpowiedź gotowa.");
        if (speak) SpeakWhenFocused(message, game, token);
        return true;
    }

    private async Task<bool> ReadArchivedAnswer(string question, GameAnchor? game, bool speak, CancellationToken token,
        IReadOnlyDictionary<string, SaveSelection>? selections = null)
    {
        ClearSaveChoice();
        Report("Sprawdzam zapis…");
        EnsureCanContinue(token);
        LunaObservation observation = await bridge.AnswerAsync(question, null, null, token, selections, archiveOnly: true);
        EnsureCanContinue(token);
        if (observation.BackendUnavailable)
            return ReportReadFailure(question, game, UnavailableReaderMessage(observation), speak, token);
        if (observation.SaveChoice is { } choice)
            return PresentSaveChoice(question, game, speak, observation.Message, choice, selections, token);
        if (!observation.Handled || observation.Available && observation.Source != "save")
            return ReportReadFailure(question, game, "Luna nie może odczytać tej informacji z zapisu.", speak, token);
        return await PresentObservation(question, game, speak, observation, token, archive: true);
    }

    private async Task<bool> PresentObservation(string question, GameAnchor? game, bool speak, LunaObservation observation,
        CancellationToken token, bool archive = false)
    {
        if (!observation.Available)
            return ReportReadFailure(question, game, observation.Message, speak, token);
        var evidence = new AnswerEvidence(DisplaySource(observation.Source, observation.GameDate, observation.Save),
            CompactSource(observation.Source, observation.GameDate, observation.Save, observation.SaveMatchUnverified),
            observation.UiTopic);
        FollowUpContext? nextContext = !observation.BeyondFog
            ? await RememberAnswer(game, question, observation, evidence, token, archive)
            : null;
        SetAnswer(question, observation.Message, evidence.Source, context: nextContext, headline: observation.Headline,
            compactSource: evidence.CompactSource, summary: observation.Summary);
        Report("Odpowiedź gotowa.");
        if (speak) SpeakWhenFocused(observation.Message, game, token);
        return true;
    }

    private bool ReportReadFailure(string question, GameAnchor? game, string message, bool speak, CancellationToken token,
        FollowUpContext? context = null)
    {
        if (context is null) SetAnswer(question, message, null);
        ReportDockError(game, message, context is null ? LunaDockAction.OpenText : LunaDockAction.EditText, context: context);
        if (speak) SpeakWhenFocused(message, game, token);
        return false;
    }

    private async Task<bool> AnswerPointQuestion(string question, GameAnchor? game, PointSelection? point, bool speak,
        CancellationToken token, bool textOnly)
    {
        string? name = point is null ? null : await point.Identity.WaitAsync(token);
        EnsureCanContinue(token);
        if (name is not null && IsIdentificationRequest(question))
        {
            string message = "Wskazanie z chwili pytania — " + name + ".";
            const string evidence = "Ekran gry z chwili pytania";
            var campaign = await ConfirmCapturedCampaign(game, point?.PinnedCampaign, token);
            FollowUpContext? nextContext = RememberVerifiedAnswer(game, question, message, evidence, campaign);
            SetAnswer(question, message, evidence, CreatePointPreview(point?.Frame), nextContext);
            Report("Odpowiedź gotowa.");
            if (speak) SpeakWhenFocused(message, game, token);
            return true;
        }
        if (luna is { } online && point is { Game.CursorClient: not null } &&
            (point.Frame is not null || name is not null))
        {
            var observation = await bridge.AnswerAsync(question, game?.ProcessId, null, token);
            EnsureCanContinue(token);
            if (observation.BackendUnavailable)
                return ReportReadFailure(question, game, UnavailableReaderMessage(observation), speak, token);
            return await AnswerOnline(online, question, game, point, name, speak, token, textOnly: textOnly);
        }

        Bitmap? preview = CreatePointPreview(point?.Frame);
        string fallback = (name, preview) switch
        {
            (not null, _) => $"Wskazanie z chwili pytania — {name}. Podaj nazwę obiektu w pytaniu, żeby doprecyzować, co sprawdzić.",
            (_, not null) => "To miejsce wskazałeś w chwili pytania. Wpisz nazwę obiektu, jeśli chcesz dowiedzieć się o nim więcej.",
            _ => "Nie mam obrazu wskazanego miejsca. W grze najedź na obiekt, użyj F7 i wpisz jego nazwę."
        };
        SetAnswer(question, fallback, name is not null || preview is not null ? "Ekran gry z chwili pytania" : null, preview);
        Report(preview is not null ? "Pokazuję miejsce z chwili pytania." : "Możesz doprecyzować pytanie.");
        if (speak) SpeakWhenFocused(fallback, game, token);
        return false;
    }

    private async Task<bool> AnswerOnline(LunaClient online, string question, GameAnchor? game, PointSelection? point,
        string? name, bool speak, CancellationToken token, FollowUpContext? context = null, bool textOnly = false,
        LunaObservation? readout = null)
    {
        EnsureCanContinue(token);
        Report("Pytam OpenAI…");
        bool includesCapture = point?.Frame is not null || name is not null;
        var situation = game is not null && context?.FromSave != true
            ? await bridge.ReadSituationAsync(game.ProcessId, token) : null;
        if (context is null && includesCapture && point?.PinnedCampaign is null && situation is not null)
        {
            // The first F7 can precede the identity sample. Use one verifiable source for that turn.
            if (ReferencesPoint(question)) situation = null;
            else includesCapture = false;
        }
        var origin = context?.Campaign;
        if (context is null)
        {
            if (includesCapture)
                origin = point?.PinnedCampaign;
            else if (game is not null)
                origin = situation?.Campaign ?? await bridge.ReadCampaignIdentityAsync(game.ProcessId, token);
        }
        EnsureCanContinue(token);

        bool useCapture = includesCapture && (context is null ||
            context is { Conversation: true, FromSave: false } && point?.PinnedCampaign == context.Campaign);
        if (context is not null &&
            await ConfirmFollowUp(context, game, FollowUpIntent.None, token) != PriorCampaignCheck.Verified)
            return false;
        if (situation is not null && situation.Campaign != origin)
        {
            ForgetPriorCampaign(game);
            return false;
        }
        var details = new List<string>();
        if (situation is not null) details.Add("Stan widoczny dla gracza w tej chwili. Puste pole oznacza brak odczytu.\n" + situation.Facts);
        if (situation is not null && readout?.Campaign == situation.Campaign && readout.GameDate == situation.Date)
            details.Add(readout.Message.Length <= 550 ? readout.Message : readout.Message[..550] + "…");
        else if (readout?.LimitedRead == true) details.Add("Ograniczenie lokalnego odczytu. " + readout.Message);
        if (useCapture && PointContext(point, name) is { } location) details.Add(location);
        Guidance guidance;
        try
        {
            guidance = await online.DiscussAsync(question, useCapture ? point?.Frame?.Jpeg : null, game?.ProcessId,
                details.Count == 0 ? null : string.Join("\n", details), token, context?.Answer);
        }
        catch (LunaAuthenticationException error) when (situation is not null && game is not null)
        {
            EnsureCanContinue(token);
            if (readout is not null && readout.Campaign == situation.Campaign && readout.GameDate == situation.Date)
                await PresentObservation(question, game, false, readout, token);
            else
                PresentOrientation(question, game, false, situation, token);
            ReportDockException(game, "Pokazuję lokalny odczyt kampanii.", LunaDockAction.VoiceSettings, error);
            return false;
        }
        EnsureCanContinue(token);
        if (context is not null &&
            await ConfirmFollowUp(context, game, FollowUpIntent.None, token) != PriorCampaignCheck.Verified)
            return false;
        var campaign = context?.Campaign ?? await ConfirmCapturedCampaign(game, origin, token);
        if (situation is not null && campaign != situation.Campaign)
        {
            ForgetPriorCampaign(game);
            return false;
        }
        string evidence = situation is not null ? $"Bieżąca gra · {situation.Date} · Odpowiedź OpenAI" :
            useCapture ? "Ekran gry z chwili pytania · Odpowiedź OpenAI" : "Odpowiedź OpenAI";
        FollowUpContext? nextContext = context is null
            ? RememberVerifiedAnswer(game, question, guidance.Message, evidence, campaign)
            : context with { Answer = new LunaPriorAnswer(question, guidance.Message, evidence) };
        if (nextContext is not null && context?.FromSave != true)
            nextContext = nextContext with
            {
                Conversation = situation is not null,
                Evidence = guidance.UiTopic is not null ? new AnswerEvidence(evidence, evidence, guidance.UiTopic) : null
            };
        SetAnswer(question, guidance.Message, evidence,
            useCapture && ReferencesPoint(question) ? CreatePointPreview(point?.Frame) : null, nextContext);
        if (!textOnly && useCapture && campaign is not null && point is { Frame: { } original } &&
            guidance.Target is RectangleF target)
            pointerAdvice = new PointerAdvice(original, target, point.Game, campaign);
        Report("Odpowiedź gotowa.");
        UpdateActions();
        if (speak) SpeakWhenFocused(guidance.Message, game, token);
        return true;
    }

    private async Task<bool> AnswerGeneralRuleOnline(LunaClient online, string question, GameAnchor? game, bool speak,
        CancellationToken token)
    {
        Report("Pytam OpenAI…");
        var guidance = await online.DiscussAsync(question, null, null, null, token);
        EnsureCanContinue(token);
        SetAnswer(question, guidance.Message, "Odpowiedź OpenAI · zasady EU4");
        Report("Odpowiedź gotowa.");
        if (speak) SpeakWhenFocused(guidance.Message, game, token);
        return true;
    }

    private async Task<bool> AnswerWebSearch(string question, GameAnchor? game, bool speak, CancellationToken token)
    {
        if (luna is not { } online)
        {
            const string message = "Aby szukać w internecie, otwórz „Połączenie z OpenAI” i włącz usługi online.";
            SetAnswer(question, message, null);
            ReportDockError(game, message, LunaDockAction.VoiceSettings);
            if (speak) SpeakWhenFocused(message, game, token);
            return false;
        }

        Report(SearchingWeb);
        RefreshDock();
        var result = await online.SearchAsync(question, token);
        EnsureCanContinue(token);
        SetAnswer(question, result.LinkedMessage, "Internet", summary: result.Message, webLinks: result.Links);
        Report("Odpowiedź gotowa.");
        if (speak) SpeakWhenFocused(result.Message, game, token);
        return true;
    }
    private static bool IsIdentificationRequest(string question) => Regex.IsMatch(question,
        @"^\s*(?:luna[,\s]+)?(?:co\s+to(?:\s+jest|\s+za\s+(?:alert|przycisk|obiekt|ikona|miejsce|prowincja))?|co\s+tu\s+jest|co\s+jest\s+(?:tu|tutaj)|co\s+wskazuję|jaka\s+to\s+prowincja)\s*[?!.]*\s*$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static bool ReferencesPoint(string question) => IsIdentificationRequest(question) || Regex.IsMatch(question,
        @"\b(?:(?:tu|tutaj)\s+(?:zbudować|budować|rekrutować|stacjonuje|stoi|kliknąć)|(?:stoi|stacjonuje|kliknąć|wybudować|rządzi)\s+(?:tu|tutaj)|w tym miejscu|wskazan(?:y|a|ą|ego|ej|emu|ym|e)|(?:ten|ta|tę|tego|tej|tym|to)\s+(?:obiekt\w*|alert\w*|miejsce\w*|prowincj\w*|ikona|ikonę|przycisk\w*|okolica)|do\s+kogo\s+to\s+należy|kto\s+to\s+kontroluje)\b|\b(?:co\s+oznacza\s+to|czyje\s+to|pokaż\s+(?:mi\s+)?to)\s*[?!.]*$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static string? PointContext(PointSelection? point, string? name)
    {
        if (point is not { Game.CursorClient: { } cursor }) return null;
        if (point.Frame is null)
            return name is null ? "Nie udało się zidentyfikować wskazania z chwili pytania."
                : "W chwili pytania gra rozpoznała obiekt: " + name;
        Rectangle bounds = point.Game.ClientBounds;
        return FormattableString.Invariant(
            $"Punkt wskazany w chwili pytania ma pozycję ({(double)cursor.X / bounds.Width:0.000}, {(double)cursor.Y / bounds.Height:0.000}) w skali 0–1 tego obrazu.")
            + (name is null ? " Nazwa obiektu jest nieznana." : " Gra rozpoznała obiekt: " + name);
    }

    private static Bitmap? CreatePointPreview(GameFrame? frame)
    {
        if (frame?.CursorClient is not Point point || !new Rectangle(Point.Empty, frame.ClientBounds.Size).Contains(point))
            return null;
        try
        {
            using var jpegStream = new MemoryStream(frame.Jpeg, writable: false);
            using var jpeg = new Bitmap(jpegStream);
            int x = (int)((long)point.X * jpeg.Width / frame.ClientBounds.Width);
            int y = (int)((long)point.Y * jpeg.Height / frame.ClientBounds.Height);
            int width = Math.Min(400, jpeg.Width);
            int height = Math.Min(196, jpeg.Height);
            var crop = new Rectangle(Math.Clamp(x - width / 2, 0, jpeg.Width - width),
                Math.Clamp(y - height / 2, 0, jpeg.Height - height), width, height);
            Bitmap preview = jpeg.Clone(crop, System.Drawing.Imaging.PixelFormat.Format32bppPArgb);
            try
            {
                using var g = Graphics.FromImage(preview);
                g.SmoothingMode = SmoothingMode.AntiAlias;
                using var outline = new Pen(Color.FromArgb(18, 25, 32), 6);
                using var line = new Pen(Gold, 3);
                var circle = new Rectangle(x - crop.Left - 9, y - crop.Top - 9, 18, 18);
                g.DrawEllipse(outline, circle);
                g.DrawEllipse(line, circle);
                g.FillEllipse(Brushes.Gold, x - crop.Left - 2, y - crop.Top - 2, 4, 4);
                return preview;
            }
            catch
            {
                preview.Dispose();
                throw;
            }
        }
        catch (Exception error) when (error is ArgumentException or ExternalException)
        {
            return null;
        }
    }

    private static string DisplaySource(string sourceName, string? date, string? save)
    {
        if (!string.IsNullOrWhiteSpace(save))
            return string.IsNullOrWhiteSpace(date) ? $"Zapis {Path.GetFileName(save)}" : $"Zapis {Path.GetFileName(save)} · {date}";
        string name = sourceName switch
        {
            "live" or "game" or "tongs" => "Bieżąca gra",
            "rules" or "knowledge" or "mechanics_index" or "rag" or "wiki" => "Zasady EU4",
            "installed_game_files" => "Pliki EU4",
            "save" => "Zapis gry",
            "unavailable" or "none" or "" => "",
            _ => sourceName
        };
        return string.Join(" · ", new[] { name, date }.Where(value => !string.IsNullOrWhiteSpace(value)));
    }

    private void SetLessonAnswer(LessonStep step, GameAnchor? game, string? question = null, StepOrigin? origin = null,
        FollowUpContext? context = null)
    {
        lesson.Remember(step);
        if (navigator.Paused) lesson.Pause();
        if (step.Tab.Length > 0 || step.Selector is not null) rememberedStepOrigin = origin;
        if (step.IsTour || !lesson.HasTour)
        {
            lessonGame = game;
            lessonOrigin = origin;
        }
        SetAnswer(question ?? step.Title, step.Explanation, "Lekcja Luny", context: context);
        answerStep = step;
        answerStepOrigin = origin;
        answerGame = game;
        UpdateLessonProgress();
        UpdateActions();
    }

    private void SetAnswer(string question, string message, string? evidence, Bitmap? preview = null,
        FollowUpContext? context = null, string? headline = null, string? compactSource = null, string? summary = null,
        IReadOnlySet<string>? webLinks = null)
    {
        welcomeCard.Visible = false;
        replyCard.Visible = true;
        answerStep = null;
        answerStepOrigin = null;
        answerGame = turnGame;
        dockAnswerVisible = true;
        pointerAdvice = null;
        answerContext = context;
        answerHeadline = headline;
        answerSummary = summary;
        answerDockSource = compactSource ?? evidence;
        UpdateLessonProgress();
        topic.Text = question;
        resultHeadline.Text = headline == question ? "" : headline ?? "";
        resultHeadline.Visible = ClientSize.Height >= 510 * DeviceDpi / 96 && resultHeadline.Text.Length > 0;
        answerWebLinks = webLinks;
        answerBox.DetectUrls = webLinks is not null;
        answerBox.Text = message;
        if (webLinks is not null)
        {
            foreach (string link in webLinks)
            {
                int start = message.IndexOf(link, StringComparison.Ordinal);
                if (start < 0) continue;
                answerBox.Select(start, link.Length);
                answerBox.SelectionColor = Gold;
            }
            answerBox.Select(0, 0);
        }
        source.Text = evidence ?? "";
        source.Visible = !string.IsNullOrWhiteSpace(evidence);
        SetPointPreview(preview);
        UpdateActions();
    }

    private bool CanShowConversationTopic => answerContext is
        { Conversation: true, FromSave: false, Game: not null, Campaign: not null, Evidence.UiTopic: not null };

    private async Task ShowCurrentStep(GameAnchor? foreground = null)
    {
        if (turn is not null || dictation is not null || navigator.Paused ||
            (foreground is null ? !GameWindow.HasForeground(Handle) : !SameGame(answerGame, foreground)))
            return;
        if (answerStep is { } step)
        {
            if (step.TextOnly || !CanShowOrigin(answerStepOrigin)) return;
            GameAnchor? game = answerGame ?? GameWindow.FindRunningGame();
            dockError = null;
            await RunTurn(game, token => Navigate(step, game, token, answerStepOrigin));
        }
        else if (pointerAdvice is { } pointer)
        {
            await RunTurn(pointer.Game, async token =>
            {
                if (!GameWindow.TryActivate(pointer.Game, Handle))
                {
                    ReportDockError(pointer.Game, "Wróć do EU4 i pokaż miejsce ponownie.", LunaDockAction.Show);
                    return;
                }
                using var search = StartGuidance(pointer.Game, token);
                bool shown = false;
                try
                {
                    async Task<bool> SameCampaign(CancellationToken cancellation) =>
                        await bridge.ReadCampaignIdentityAsync(pointer.Game.ProcessId, cancellation) == pointer.Campaign;
                    if (await SameCampaign(search.Token))
                        shown = ShowTarget(pointer.Frame, pointer.Target,
                            () => !search.IsCancellationRequested && !navigator.Paused, SameCampaign, verifyScene: true);
                    search.Token.ThrowIfCancellationRequested();
                    if (shown) Report("Luna wskazuje miejsce w grze.");
                    else ReportDockError(pointer.Game, "Widok się zmienił. Zapytaj ponownie z gry.", LunaDockAction.OpenText);
                }
                catch (OperationCanceledException) when (search.IsCancellationRequested && !token.IsCancellationRequested) { }
                finally { FinishGuidanceSearch(search, shown); }
            });
        }
        else if (CanShowConversationTopic && answerContext is { Game: { } game } context)
        {
            dockError = null;
            await RunTurn(game, token => AnswerContextualIntent(context.Answer.Question, game, false, token,
                context, FollowUpIntent.Show, textOnly: false));
        }
    }

    private async Task<bool> Navigate(LessonStep step, GameAnchor? game, CancellationToken token,
        StepOrigin? origin = null)
    {
        if (step.TextOnly || !CanShowOrigin(origin)) return false;
        if (navigator.Paused)
        {
            Report("Wznów prowadzenie, aby pokazać miejsce w grze.");
            return false;
        }
        EnsureCanContinue(token);
        if (game is null || !GameWindow.TryActivate(game, Handle))
        {
            ReportDockError(game, game is null ? "Otwórz kampanię EU4 i spróbuj ponownie."
                : "Wróć na mapę EU4 i wybierz „Pokaż w grze” na pasku Luny.", LunaDockAction.Show);
            return false;
        }
        using var search = StartGuidance(game, token);
        bool shown = false;
        Report("Pokazuję w grze…");
        try
        {
            if (GameWindow.ReadForeground() is not { } foreground || !SameGame(foreground, game))
            {
                ReportDockError(game, "Okno gry się zmieniło. Wróć do kampanii.", LunaDockAction.Show);
                return false;
            }
            // The local probe supplies the widget geometry. A screenshot is only needed for image-based advice.
            var frame = new GameFrame([], foreground.Window, foreground.ProcessId, foreground.ClientBounds, Size.Empty, []);
            var result = await navigator.ShowAsync(frame, step.Tab, step.Selector, search.Token, origin?.Campaign);
            search.Token.ThrowIfCancellationRequested();
            if (result.CampaignChanged && origin is not null)
            {
                ForgetPriorCampaign(game);
                return false;
            }
            if (result.Frame is { } current && result.Target is RectangleF target && result.VerifyTarget is { } verifyTarget)
            {
                shown = ShowTarget(current, target, () => !search.IsCancellationRequested && navigator.CanRender(result),
                    verifyTarget, verifyScene: false);
                if (shown) Report(result.Message);
                else ReportDockError(game, "Widok się zmienił. Pokaż krok ponownie.", LunaDockAction.Show);
                return shown;
            }
            ReportDockError(game, "Nie udało się wskazać miejsca.", LunaDockAction.Show, result.Message);
            return false;
        }
        catch (OperationCanceledException) when (search.IsCancellationRequested && !token.IsCancellationRequested) { return false; }
        finally { FinishGuidanceSearch(search, shown); }
    }

    private bool ShowTarget(GameFrame frame, RectangleF target, Func<bool> canShow,
        Func<CancellationToken, Task<bool>> verifyTarget, bool verifyScene)
    {
        if (GameWindow.TryMapTarget(frame, target, out Rectangle bounds))
        {
            bounds.Inflate(72, 12);
            dock.AvoidTarget(bounds);
        }
        bool shown = overlay.Show(frame, target, canShow, verifyTarget, verifyScene);
        if (!shown) dock.AvoidTarget(null);
        return shown;
    }

    private CancellationTokenSource StartGuidance(GameAnchor game, CancellationToken token)
    {
        StopGuidance();
        guidanceNotice = null;
        guidanceGame = game;
        var search = CancellationTokenSource.CreateLinkedTokenSource(token);
        guidanceSearch = search;
        escapeCancelsGuidance = navigator.WatchEscape(game.Window);
        RefreshDock();
        return search;
    }

    private void FinishGuidanceSearch(CancellationTokenSource search, bool shown)
    {
        if (!ReferenceEquals(guidanceSearch, search)) return;
        guidanceSearch = null;
        if (!shown) StopGuidance();
        RefreshDock();
    }

    private void StopGuidance()
    {
        guidanceGame = null;
        escapeCancelsGuidance = false;
        navigator.StopWatchingEscape();
        var search = guidanceSearch;
        guidanceSearch = null;
        search?.Cancel();
        overlay.Hide();
    }

    private void CancelGuidance() => EndGuidance("Pokaz anulowany.");

    private void OnTargetHidden()
    {
        dock.AvoidTarget(null);
        EndGuidance("Widok gry się zmienił. Możesz pokazać miejsce ponownie.");
    }

    private void EndGuidance(string message)
    {
        if (closed || guidanceGame is not { } game) return;
        StopGuidance();
        guidanceNotice = (game, message);
        Report(message);
        UpdateActions();
    }

    private void Pause(bool ownTurn = false, bool cancelCurrentTurn = true)
    {
        if (cancelCurrentTurn) CancelTurn();
        else StopGuidance();
        guidanceNotice = null;
        dockError = null;
        dockAnswerVisible = false;
        dockPauseVisible = true;
        lesson.Pause();
        navigator.Pause();
        Report(ownTurn ? "Teraz grasz samodzielnie." : "Prowadzenie wstrzymane. Nadal możesz zadawać pytania.");
        if (ownTurn && (answerGame ?? lessonGame) is { } game) GameWindow.TryActivate(game, Handle);
        UpdateActions();
    }

    private void ResumeLesson()
    {
        navigator.Resume();
        StopGuidance();
        guidanceNotice = null;
        dockError = null;
        dockPauseVisible = false;
        if (lesson.Resume() is { } step)
            SetLessonAnswer(step, lessonGame, origin: lessonOrigin);
        Report("Prowadzenie wznowione.");
        UpdateActions();
    }

    private async Task MoveLesson(bool forward, GameAnchor? foreground = null)
    {
        if (turn is not null || dictation is not null || navigator.Paused ||
            (foreground is not null && !SameGame(lessonGame, foreground))) return;
        dockError = null;
        var step = forward ? lesson.Next() : lesson.Previous();
        if (step is null)
        {
            Report(forward ? "To ostatni krok tej lekcji." : "To pierwszy krok tej lekcji.");
            return;
        }
        SetLessonAnswer(step, lessonGame, origin: lessonOrigin);
        if (step.ShowInGame)
            await RunTurn(lessonGame, token => Navigate(step, lessonGame, token, answerStepOrigin));
        else Report("Odpowiedź gotowa.");
    }

    private async Task RunTurn(GameAnchor? game, Func<CancellationToken, Task> action, bool fromDock = false)
    {
        CancelTurn();
        using var request = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
        turn = request;
        turnGame = game;
        dockTurn = fromDock;
        UpdateActions();
        try
        {
            await action(request.Token);
        }
        catch (OperationCanceledException)
        {
            if (!closed && ReferenceEquals(turn, request) &&
                !(guidanceNotice is { } notice && SameGame(notice.Game, game)))
                ReportDockError(game, CanContinue(game) ? "Luna nie zdążyła odpowiedzieć."
                    : "Pytanie przerwane po zmianie okna.", LunaDockAction.OpenText);
        }
        catch (Exception error)
        {
            if (!closed && ReferenceEquals(turn, request) && !request.IsCancellationRequested)
                ReportDockException(game, "Luna nie odpowiedziała.", LunaDockAction.OpenText, error);
        }
        finally
        {
            if (ReferenceEquals(turn, request))
            {
                turn = null;
                turnGame = null;
                dockTurn = false;
                UpdateActions();
            }
        }
    }

    private bool CancelTurn()
    {
        bool interrupted = turn is not null || dictation is not null;
        ++dockActionEpoch;
        turn?.Cancel();
        turn = null;
        turnGame = null;
        dockTurn = false;
        DiscardDictation();
        StopGuidance();
        guidanceNotice = null;
        StopSpeech();
        if (!closed) UpdateActions();
        return interrupted;
    }

    private void EnsureCanContinue(CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        if (!CanContinue(turnGame)) throw new OperationCanceledException(token);
    }

    private void SpeakWhenFocused(string message, GameAnchor? game, CancellationToken token)
    {
        EnsureCanContinue(token);
        if (luna is not { } client || game is null || !GameWindow.IsForeground(game) || string.IsNullOrWhiteSpace(message)) return;
        StopSpeech();
        speakingGame = game;
        _ = PlaySpokenAnswer(client, message, game);
    }

    private async Task PlaySpokenAnswer(LunaClient client, string text, GameAnchor game)
    {
        using var request = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
        speechRequest = request;
        try
        {
            byte[] wav = await client.ReadAloudAsync(text, request.Token);
            if (!request.IsCancellationRequested && GameWindow.IsForeground(game))
                voice.PlayReply(wav);
        }
        catch (Exception error)
        {
            if (request.IsCancellationRequested || closed || !GameWindow.IsForeground(game)) return;
            speechNotice = "Głos niedostępny. Odpowiedź możesz przeczytać.";
            Report(error is LunaAuthenticationException ? speechNotice + " " + error.Message : speechNotice);
            RefreshDock();
        }
        finally
        {
            if (ReferenceEquals(speechRequest, request)) speechRequest = null;
        }
    }

    private void StopSpeech()
    {
        speechRequest?.Cancel();
        speechRequest = null;
        speakingGame = null;
        speechNotice = null;
        voice.StopSpeaking();
    }

    private void UpdateActions()
    {
        SetActivityAppearance();
        bool idle = turn is null && dictation is null;
        bool paused = navigator.Paused;
        ask.Enabled = idle && !string.IsNullOrWhiteSpace(questionBox.Text);
        examples.Enabled = idle;
        pauseStatus.Text = paused ? "Prowadzenie wstrzymane" : "";
        pauseStatus.Visible = paused;
        bool showAvailable = !paused && (answerStep is { TextOnly: false } step && CanShowOrigin(answerStepOrigin) &&
            (step.Tab.Length > 0 || step.Selector is not null) || pointerAdvice is not null || CanShowConversationTopic);
        bool canTakeOver = !paused && (guidanceGame is not null || showAvailable && answerStep is not null);
        bool canResume = paused || (answerStep is null && lesson.Current is not null) ||
            (lesson.HasTour && answerStep is { IsTour: false });
        bool tourActions = !paused && answerStep is { IsTour: true };
        showInGame.Visible = showAvailable;
        showInGame.Enabled = idle;
        takeOver.Visible = canTakeOver;
        resume.Visible = canResume;
        resume.Text = lesson.Current is null ? "Wznów" : "Wróć do lekcji";
        next.Visible = previous.Visible = tourActions;
        next.Enabled = idle && lesson.CanMoveNext;
        previous.Enabled = idle && lesson.CanMovePrevious;
        resume.Enabled = idle;
        lessonActions.Visible = saveChoiceRequest is null && (showAvailable || canTakeOver || canResume || tourActions);
        UpdateLessonActionStyles();
        RefreshDock();
    }

    private void Report(string text) => status.Text = text;

    private static string OperatorError(Exception error) => error switch
    {
        InvalidOperationException => error.Message,
        TimeoutException => "Luna nie zdążyła odpowiedzieć. Spróbuj ponownie.",
        HttpRequestException => "OpenAI jest niedostępne. Możesz wyłączyć usługi online i spróbować lokalnie.",
        _ => "Nie udało się przygotować odpowiedzi. Spróbuj ponownie."
    };

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        closed = true;
        watch.Stop();
        ReleaseShortcuts();
        CancelTurn();
        dock.ActionRequested -= OnDockActionRequested;
        dock.GameFocusLost -= OnDockGameFocusLost;
        dock.EditCompleted -= OnDockEditCompleted;
        dock.Dispose();
        lifetime.Cancel();
        lifetime.Dispose();
        watch.Dispose();
        navigator.Dispose();
        overlay.Dispose();
        voice.Dispose();
        bridge.Dispose();
        http.Dispose();
        base.OnFormClosed(e);
    }

    private static bool IsVoiceKeyDown() => (GetAsyncKeyState(TalkKey) & 0x8000) != 0;
    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(nint window, int id, uint modifiers, uint key);
    [DllImport("user32.dll")] private static extern bool UnregisterHotKey(nint window, int id);
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
}
