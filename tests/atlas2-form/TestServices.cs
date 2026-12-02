namespace Atlas2;

internal sealed record GameFrame(byte[] Jpeg, nint Window, uint ProcessId, Rectangle ClientBounds,
    Size SceneSize = default, int[]? Scene = null)
{
    public Point? CursorClient { get; init; }
}
internal sealed record GameAnchor(nint Window, uint ProcessId, Rectangle ClientBounds, Point? CursorClient);

internal static class GameWindow
{
    internal static GameFrame? CurrentFrame;
    internal static GameAnchor? ForegroundGame;
    internal static GameAnchor? CapturedAnchor;
    internal static Action? OnCapture;
    internal static bool AtlasActive = true;
    internal static bool HasForeground(nint window) => AtlasActive;
    internal static bool IsForeground() => ForegroundGame is not null;
    internal static bool IsForeground(GameAnchor game) =>
        ForegroundGame?.Window == game.Window && ForegroundGame.ProcessId == game.ProcessId;
    internal static GameAnchor? FindRunningGame() => ForegroundGame;
    internal static GameAnchor? ReadForeground() => ForegroundGame;
    internal static bool TryActivate(GameAnchor game, nint form)
    {
        if (!AtlasActive && !IsForeground(game)) return false;
        ForegroundGame = game;
        AtlasActive = false;
        return true;
    }
    internal static GameFrame Capture() => Capture(ForegroundGame ?? throw new InvalidOperationException("No game"));
    internal static GameFrame Capture(GameAnchor game)
    {
        CapturedAnchor = game;
        OnCapture?.Invoke();
        if (CurrentFrame is null) throw new InvalidOperationException("No capture");
        return CurrentFrame with { CursorClient = game.CursorClient };
    }
    internal static bool TryMapTarget(GameFrame frame, RectangleF target, out Rectangle bounds)
    {
        bounds = new Rectangle(frame.ClientBounds.Location, new Size(60, 35));
        return true;
    }
}

internal sealed record LunaCampaignIdentity(ulong ProcessId, ulong Started, ulong Session);
internal sealed record LunaObservation(bool Handled, bool Available, string Message, string Source, string? GameDate, string? Save)
{
    internal string? Headline { get; init; }
    internal string? Summary { get; init; }
    internal string? UiTopic { get; init; }
    internal bool BeyondFog { get; init; }
    internal bool SaveMatchUnverified { get; init; }
    internal bool BackendUnavailable { get; init; }
    internal bool LimitedRead { get; init; }
    internal SaveChoicePrompt? SaveChoice { get; init; }
    internal LunaCampaignIdentity? Campaign { get; init; }
}

internal sealed class CampaignBridge : IDisposable
{
    internal int Questions { get; private set; }
    internal Exception? Failure;
    internal TaskCompletionSource<LunaObservation>? Pending;
    internal ulong? Session = 1;
    internal TaskCompletionSource<LunaCampaignIdentity?>? PendingIdentity;
    internal string? IdentifiedName;
    internal Func<string, uint?, IReadOnlyDictionary<string, SaveSelection>?, LunaObservation>? Answer;
    internal string? LastQuestion;
    internal uint? LastExpectedPid;
    internal bool LastArchiveOnly;
    internal IReadOnlyDictionary<string, SaveSelection>? LastSelections;
    internal int IdentityReads;
    internal LunaSituation? Situation { get; set; }
    internal Task<LunaSituation?> ReadSituationAsync(uint pid, CancellationToken token) => Task.FromResult(Situation);
    internal Task<string?> IdentifyAsync(uint pid, Point point, CancellationToken token) => Task.FromResult(IdentifiedName);
    internal Task<LunaCampaignIdentity?> ReadCampaignIdentityAsync(uint pid, CancellationToken token)
    {
        IdentityReads++;
        return PendingIdentity?.Task ?? Task.FromResult(Session is { } session ? new LunaCampaignIdentity(pid, 200, session) : null);
    }

    internal Task<LunaObservation> AnswerAsync(string question, uint? pid, string? save, CancellationToken token,
        IReadOnlyDictionary<string, SaveSelection>? selections = null, bool archiveOnly = false)
    {
        Questions++;
        LastQuestion = question;
        LastExpectedPid = pid;
        LastArchiveOnly = archiveOnly;
        LastSelections = selections;
        if (Failure is not null) return Task.FromException<LunaObservation>(Failure);
        if (Answer is not null) return Task.FromResult(Answer(question, pid, selections));
        var observation = question switch
        {
            "Jaka jest data?" => Observation,
            "Ile kosztuje utrzymanie armii?" or "Ile wydaję na utrzymanie armii?" => ArmyCost,
            "Jaki mam wynik spoza mgły?" => ArmyCost with { BeyondFog = true },
            _ => new LunaObservation(false, false, "", "", null, null)
        };
        return Pending?.Task ?? Task.FromResult(Session is { } session && pid is { } gamePid
            ? observation with { Campaign = new LunaCampaignIdentity(gamePid, 200, session) } : observation);
    }

    internal static readonly LunaObservation Observation = new(true, true, "11 listopada 1444 r.", "save", "1444.11.11", "trening.eu4");
    internal static readonly LunaObservation ArmyCost = new(true, true,
        "Utrzymanie armii kosztuje 3,25 dukata miesięcznie. Źródło odpowiada stanowi zapisanej kampanii.",
        "save", "1444.11.11", "Treningowa Kampania i bardzo długa nazwa wybranego zapisu.eu4")
        {
            Headline = "3,25 dukata/miesiąc", Summary = "Utrzymanie armii według zapisu.", UiTopic = "army_maintenance",
            SaveMatchUnverified = true
        };
    public void Dispose() { }
}

internal sealed record Guidance(string Message, RectangleF? Target, string? UiTopic = null);
internal sealed class LunaAuthenticationException(string message) : InvalidOperationException(message);

internal sealed class LunaClient
{
    internal LiveDictation? LastDictation;
    internal Exception? StartFailure;
    internal LunaPriorAnswer? LastPriorAnswer;
    internal string? LastQuestion;
    internal string? PageQuestion;
    internal byte[]? LastImage;
    internal uint? LastProcessId;
    internal string? LastContext;
    internal int Discussions;
    internal string? SpokenText;
    internal TaskCompletionSource<byte[]>? PendingAudio;
    internal CancellationToken SpeechToken;
    internal Task<byte[]> ReadAloudAsync(string text, CancellationToken token)
    {
        SpokenText = text;
        SpeechToken = token;
        return PendingAudio?.Task ?? Task.FromResult(Array.Empty<byte>());
    }
    internal LunaWebAnswer? WebAnswer;
    internal TaskCompletionSource<Guidance>? PendingGuidance;
    internal string Key { get; }
    internal LunaClient(System.Net.Http.HttpClient http, string key) => Key = key;
    internal LiveDictation StartDictation(Voice voice, IProgress<string> transcript, IProgress<float> level, CancellationToken token)
    {
        if (StartFailure is not null) throw StartFailure;
        return LastDictation = new LiveDictation(transcript, level);
    }
    internal Task<Guidance> DiscussAsync(string question, byte[]? jpeg, uint? pid, string? context, CancellationToken token,
        LunaPriorAnswer? priorAnswer = null)
    {
        if (question != PageQuestion) throw new Exception("Unexpected cloud");
        Discussions++;
        LastPriorAnswer = priorAnswer;
        LastQuestion = question;
        LastImage = jpeg;
        LastProcessId = pid;
        LastContext = context;
        return PendingGuidance?.Task ?? Task.FromResult(new Guidance("Odpowiedź kontrolna.", null));
    }
    internal Task<LunaWebAnswer> SearchAsync(string question, CancellationToken token)
    {
        LastQuestion = question;
        return Task.FromResult(WebAnswer ?? throw new Exception("Unexpected web search"));
    }
}

internal sealed class LiveDictation(IProgress<string> transcript, IProgress<float> level) : IDisposable
{
    private readonly TaskCompletionSource<string> completion = new(TaskCreationOptions.RunContinuationsAsynchronously);
    internal Task<string> Completion => completion.Task;
    internal int Stops { get; private set; }
    internal int Disposals { get; private set; }
    internal void Stop() => Stops++;
    internal void Publish(string value, float volume)
    {
        transcript.Report(value);
        level.Report(volume);
    }
    internal void Finish(string text) => completion.SetResult(text);
    internal void Fail(Exception error) => completion.SetException(error);
    public void Dispose() => Disposals++;
}

internal enum LunaDockMode { Ready, Recording, Transcribing, Draft, Waiting, Answer, Lesson, Error, Minimized }
internal enum LunaDockAction
{
    Record, Stop, Send, Cancel, Collapse, OpenText, EditText, Next, Show, TakeOver, Resume, Retry, VoiceSettings, Write, FollowUp,
    ChooseSave, Minimize, Restore, WriteReply
}
internal sealed record LunaDockState(LunaDockMode Mode, string Text = "", LunaDockAction? Primary = null,
    LunaDockAction? Secondary = null, bool CanUseVoice = true, string? Headline = null, string? Source = null,
    bool CanCollapse = true, string? VoiceSetup = null);
internal enum LunaDockEditMode { Draft, Question, FollowUp }
internal enum LunaDockEditReason { Preserve, Send, Escape, Pause, Discard }
internal sealed record LunaDockEditResult(LunaDockEditMode Mode, LunaDockEditReason Reason, string Text, nint GameWindow,
    bool GameIsForeground);

internal sealed class LunaDock : Form
{
    internal static bool UiAnimationEnabled() => false;
    internal event Action<LunaDockAction>? ActionRequested;
    internal event Action<nint>? GameFocusLost;
    internal event Action<LunaDockEditResult>? EditCompleted;
    internal LunaDockState State { get; private set; } = new(LunaDockMode.Ready);
    internal nint Game { get; private set; }
    internal nint WatchedGame { get; private set; }
    internal float Level { get; private set; }
    internal Rectangle? Avoids { get; private set; }
    internal bool IsEditorForeground => EditMode is not null && GameWindow.ForegroundGame is null && !GameWindow.AtlasActive;
    internal LunaDockEditMode? EditMode { get; private set; }
    internal string? InitialEditorText { get; private set; }
    internal GameAnchor? EditorGame { get; private set; }
    internal bool FailNextEdit;
    internal void UpdateGame(nint window, Rectangle bounds) => Game = window;
    internal void WatchGameFocus(nint window) => WatchedGame = window;
    internal void HideImmediately() => Game = 0;
    internal void AvoidTarget(Rectangle? target) => Avoids = target;
    internal void SetState(LunaDockState state) => State = state;
    internal void SetLevel(float value) => Level = value;
    internal void ClickOnDock(LunaDockAction action) => ActionRequested?.Invoke(action);
    internal void LoseFocus(nint window) => GameFocusLost?.Invoke(window);
    internal bool BeginEdit(LunaDockEditMode mode, string text)
    {
        if (FailNextEdit)
        {
            FailNextEdit = false;
            throw new InvalidOperationException("Synthetic editor activation failure");
        }
        if (GameWindow.ForegroundGame is not { } game) return false;
        EditorGame = game;
        EditMode = mode;
        InitialEditorText = text;
        GameWindow.ForegroundGame = null;
        return true;
    }
    internal LunaDockEditResult FinishEdit(LunaDockEditReason reason, string text, GameAnchor? focus)
    {
        var result = new LunaDockEditResult(EditMode!.Value, reason, text, EditorGame!.Window,
            focus?.Window == EditorGame.Window);
        GameWindow.ForegroundGame = focus;
        EditMode = null;
        EditorGame = null;
        EditCompleted?.Invoke(result);
        return result;
    }
    internal void Redeliver(LunaDockEditResult completion) => EditCompleted?.Invoke(completion);
}

internal sealed class Overlay : IDisposable
{
    internal event Action? TargetHidden;
    internal bool Visible { get; private set; }
    internal bool VerifyScene { get; private set; }
    private Func<CancellationToken, Task<bool>>? verifier;
    internal bool Show(GameFrame frame, RectangleF target, Func<bool> canShow,
        Func<CancellationToken, Task<bool>> verify, bool verifyScene)
    {
        verifier = verify;
        VerifyScene = verifyScene;
        return Visible = canShow();
    }
    internal async Task CheckTarget()
    {
        if (Visible && !await verifier!(CancellationToken.None)) Hide();
    }
    internal void Hide()
    {
        if (!Visible) return;
        Visible = false;
        TargetHidden?.Invoke();
    }
    public void Dispose() { }
}

internal sealed class Voice : IDisposable
{
    internal const int MaxRecordingSeconds = 20;
    internal int Plays;
    internal void PlayReply(byte[] wav) => Plays++;
    internal void StopSpeaking() { }
    public void Dispose() { }
}

internal sealed record NavigationResult(string Message, GameFrame? Frame, RectangleF? Target)
{
    internal bool CampaignChanged { get; init; }
    internal Func<CancellationToken, Task<bool>>? VerifyTarget { get; init; }
}

internal sealed class LunaNavigator(CampaignBridge bridge) : IDisposable
{
    internal bool Paused { get; private set; }
    internal long InputGeneration { get; private set; } = 1;
    internal int Navigations { get; private set; }
    internal string? LastSelector { get; private set; }
    internal LunaCampaignIdentity? ExpectedCampaign { get; private set; }
    internal ulong? ProbedSession;
    internal bool FailNavigation;
    internal bool TargetPresent = true;
    internal TaskCompletionSource? NavigationGate;
    internal nint EscapeFor { get; private set; }
    internal event Action? EscapeRequested;
    internal event Action? PauseRequested;
    internal void Attach(nint form) => GC.KeepAlive(bridge);
    internal void ObserveMessage(ref Message message) { }
    internal bool WatchEscape(nint game) { EscapeFor = game; return true; }
    internal void StopWatchingEscape() => EscapeFor = 0;
    internal void PressEscape(nint foreground) { if (EscapeFor != 0 && EscapeFor == foreground) EscapeRequested?.Invoke(); }
    internal void PressPause() => PauseRequested?.Invoke();
    internal void Pause() => Paused = true;
    internal void Resume() { Paused = false; }
    internal void PlayerInput()
    {
        ++InputGeneration;
    }
    internal bool CanRender(NavigationResult result) => !Paused;
    internal async Task<NavigationResult> ShowAsync(GameFrame frame, string tab, string? selector, CancellationToken token,
        LunaCampaignIdentity? expectedCampaign = null)
    {
        Navigations++;
        LastSelector = selector;
        ExpectedCampaign = expectedCampaign;
        if (NavigationGate is { } gate) await gate.Task.WaitAsync(token);
        if (expectedCampaign is not null && ProbedSession is { } probed && probed != expectedCampaign.Session)
            return new NavigationResult("Kampania zmieniła się podczas nawigacji.", null, null) { CampaignChanged = true };
        return FailNavigation ? new NavigationResult("Nie udało się odczytać widoku testowego.", null, null)
            : new NavigationResult("Pokazano miejsce w widoku testowym.", frame, new RectangleF(.1f, .1f, .2f, .2f))
                { VerifyTarget = _ => Task.FromResult(TargetPresent) };
    }
    public void Dispose() { }
}
