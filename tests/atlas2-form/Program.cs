using System.Diagnostics;
using System.Drawing.Imaging;
using System.Reflection;

namespace Atlas2;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        if (args is ["--credential-manager"])
        {
            CoachForm.VerifyCredentialStoreRoundtrip();
            Console.WriteLine("OK: Windows Credential Manager, conditional updates and cleanup of a synthetic entry.");
            return;
        }
        ApplicationConfiguration.Initialize();
        CoachForm.VerifyCredentials();
        using var form = new CoachForm(new TestCredentialStore(), null);
        form.Verify();
        using var choiceForm = new CoachForm(new TestCredentialStore(), null);
        choiceForm.VerifySaveChoices();
        using var noviceForm = new CoachForm(new TestCredentialStore(), null);
        noviceForm.VerifyNoviceConversation();
        Console.WriteLine("OK: hidden WinForms, dock editing/focus, voice and shortcuts, contextual follow-ups, routing, save choices and lesson progress.");
    }
}

internal sealed partial class CoachForm
{
    private bool allowConversation;
    private int conversationsOpened;

    internal void VerifyNoviceConversation()
    {
        _ = Handle;
        watch.Stop();
        var game = new GameAnchor(123, 800, new Rectangle(0, 0, 1600, 900), null);
        var facts = new LunaSituation(new(game.ProcessId, 200, 1), "1501.2.3", "Litwa", true, "Wilno", "92", null,
            """{"kraj":"Litwa","stolica":"Wilno","skarbiec_na_pasku":"92"}""");
        bridge.Situation = facts;
        GameWindow.ForegroundGame = game;
        GameWindow.AtlasActive = true;
        void Ask(string text)
        {
            questionBox.Text = text;
            SubmitText().GetAwaiter().GetResult();
        }
        Ask("Patrzę na mapę. Co ja tu właściwie robię?");
        Check(answerBox.Text.Contains("Wilno") && answerBox.Text.Contains("92") && answerContext?.Evidence?.UiTopic == "balance" &&
            source.Text.Contains("Pomoc lokalna") && CanShowConversationTopic,
            "novice receives live orientation with an inspectable next step");

        keyBox.Text = "test-opt-in";
        RaiseClick(saveOpenAiKey);
        var client = luna!;
        client.PageQuestion = "Wszyscy dookoła wyglądają podobnie. Z kim w ogóle mam rozmawiać?";
        client.PendingGuidance = new();
        client.PendingGuidance.SetResult(new Guidance("Sprawdź, z kim masz sojusz.", null, "diplomacy"));
        Ask(client.PageQuestion);
        Check(client.LastContext?.Contains(facts.Facts) == true && source.Text.Contains("1501.2.3") &&
            answerContext?.Evidence?.UiTopic == "diplomacy", "general advice receives current facts and can name a showable place");
        var first = client.PageQuestion;
        client.PageQuestion = "Wolałbym w takim razie zacząć od przyjaciół.";
        Ask(client.PageQuestion);
        Check(client.LastPriorAnswer?.Question == first, "a freely worded reply continues the same campaign conversation");
        const string webQuestion = "Wyszukaj w sieci zmiany w EU4.";
        const string citation = "https://eu4.paradoxwikis.com/Patch_1.37";
        client.WebAnswer = new("Zmiany opisano w informacjach o wydaniu.", $"Zmiany opisano w informacjach o wydaniu. {citation}",
            new HashSet<string> { citation });
        Ask(webQuestion);
        Check(client.LastQuestion == webQuestion && answerBox.DetectUrls && answerBox.Text.Contains(citation) &&
            source.Text == "Internet" && answerSummary == client.WebAnswer.Message,
            "explicit web search renders sources in the full reply and uses plain text in the dock");
        client.PageQuestion = "Przeraża mnie to wszystko.";
        client.PendingGuidance = new();
        client.PendingGuidance.SetException(new LunaAuthenticationException("Klucz został odrzucony."));
        Ask(client.PageQuestion);
        Check(luna is null && topic.Text == client.PageQuestion && answerBox.Text.Contains("Litwa") &&
            source.Text.Contains("Pomoc lokalna"), "key rejection presents current local evidence for the current question");
        Ask(webQuestion);
        Check(!answerBox.DetectUrls && answerBox.Text.Contains("Połączenie z OpenAI") && questionBox.Text == webQuestion,
            "web search with online services disabled keeps the question and shows how to enable it");
        GameWindow.ForegroundGame = null;
    }

    internal void Verify()
    {
        _ = Handle;
        watch.Stop();
        Check(!Visible && Form.ActiveForm is null, "form must stay hidden");
        Check(!ReferencesPoint("Gram Polską pierwszy raz. Co ja tu robię?") &&
            ReferencesPoint("Co tu jest?") && ReferencesPoint("Czy mogę tutaj budować?"),
            "general orientation and references to a point on the map take different routes");
        RaiseClick(ask);
        Check(status.Text == "Wpisz pytanie do Luny.", "empty question feedback");

        var game = new GameAnchor(91, 700, new Rectangle(120, 50, 2400, 1200), new Point(1800, 450));
        var frameA = FakeFrame(game, Color.DarkRed);
        var frameB = FakeFrame(game with { CursorClient = new Point(200, 1100) }, Color.DarkBlue);
        GameWindow.CurrentFrame = frameA;
        OpenQuestion(game);
        GameWindow.CurrentFrame = frameB;
        questionBox.Text = "Co to?";
        RaiseClick(ask);
        var previewA = pointPreview.Image as Bitmap;
        Check(previewA is not null && previewA.Size == new Size(400, 196) && previewA.GetPixel(10, 10).R > 100 &&
            previewA.GetPixel(10, 10).B < 32, "stores A from before B, without identity");
        Check(previewA!.GetPixel(200, 98).R > 220 && previewA.GetPixel(200, 98).G > 160, "marks exact scaled client point");
        Check(pointPreview.SizeMode == PictureBoxSizeMode.Zoom && answerBox.Text.Contains("To miejsce wskazałeś") &&
            source.Text == "Ekran gry z chwili pytania" && questionBox.Text == "Co to?", "source, preserved draft, and no guess");
        VerifyControlBounds();

        GameWindow.CurrentFrame = null;
        OpenQuestion(game);
        RaiseClick(ask);
        Check(pointPreview.Image is null && answerBox.Text.Contains("Nie mam obrazu"), "unavailable capture feedback");
        try
        {
            _ = previewA.GetPixel(0, 0);
            throw new Exception("replaced preview has not been disposed");
        }
        catch (ArgumentException) { }

        questionBox.Text = "Gdzie jest gospodarka?";
        RaiseClick(ask);
        Message key = Message.Create(Handle, 0, 0, 0);
        Check(ProcessCmdKey(ref key, Keys.F9) && navigator.Paused && pauseStatus.Text.Contains("wstrzymane"),
            "F9 pauses guidance");
        questionBox.Text = "Jaka jest data?";
        RaiseClick(ask);
        Check(navigator.Paused && questionBox.Text == "" && answerBox.Text.Contains("1444") &&
            source.Text == "Zapis trening.eu4 · 1444.11.11", "offline reply and source during persistent pause");
        RaiseClick(resume);
        Check(!navigator.Paused && answerStep?.Tab == "economy" && answerBox.Text.Contains("dochody"),
            "resume restores previous lesson");

        Check(luna is null, "online has not been enabled");
        VerifyDock(game, frameA);
        VerifyDockLessons(game);
        VerifyInlineQuestions(game);
        VerifyFollowUps(game);
        VerifyCapturedCampaign(game, frameA);
        VerifyQuestionRouting(game);
        Close();
    }

    private void VerifyDock(GameAnchor game, GameFrame frame)
    {
        allowConversation = true;
        GameWindow.CurrentFrame = frame;
        EnterGame(game);
        dock.ClickOnDock(LunaDockAction.Collapse);
        Check(dock.State.Primary == LunaDockAction.Write && dock.State.Secondary == LunaDockAction.VoiceSettings &&
            !dock.State.CanUseVoice, "offline launcher defaults to writing and offers opt-in separately");
        dock.ClickOnDock(LunaDockAction.VoiceSettings);
        Check(conversationsOpened == 1 && luna is null && dictation is null &&
            !saveOpenAiKey.Enabled, "no mic before opting in");
        keyBox.Text = "test-opt-in";
        RaiseClick(saveOpenAiKey);
        var client = luna!;

        EnterGame(game);
        GameWindow.OnCapture = () => Check(client.LastDictation is not null, "microphone starts before viewport capture");
        dock.ClickOnDock(LunaDockAction.Record);
        GameWindow.OnCapture = null;
        var first = client.LastDictation!;
        Check(dock.State.Mode == LunaDockMode.Recording && dock.WatchedGame == game.Window &&
            GameWindow.CapturedAnchor is { CursorClient: null }, "dock records without a fake object under the button");
        first.Publish("Jaka jest", .58f);
        PumpUntil(() => dock.State.Text == "Jaka jest" && dock.Level == .58f, "partial text and level");
        dock.ClickOnDock(LunaDockAction.Stop);
        Check(first.Stops == 1 && dock.State.Mode == LunaDockMode.Transcribing &&
            dock.State.Text.Contains("Jaka jest"), "Stop retains partial text and waits for the final transcript");
        int before = bridge.Questions;
        first.Finish("Jaka jest data kampanii?");
        PumpUntil(() => dock.State.Mode == LunaDockMode.Draft, "final transcript remains editable");
        Check(first.Disposals == 1 && bridge.Questions == before, "Stop releases recording without sending a question");
        dock.ClickOnDock(LunaDockAction.EditText);
        Check(dock.InitialEditorText == "Jaka jest data kampanii?" && dock.IsEditorForeground &&
            conversationsOpened == 1, "edit opens the inline editor with the final transcript");
        dock.FinishEdit(LunaDockEditReason.Escape, "Jaka jest data?", game);
        EnterGame(game);
        Check(dock.State.Mode == LunaDockMode.Draft && dock.State.Text == "Jaka jest data?", "Escape saves edited draft");
        dock.ClickOnDock(LunaDockAction.Send);
        Check(bridge.Questions == before + 1 && dock.State.Mode == LunaDockMode.Answer &&
            dock.State.Source == "Zapis · 11.11.1444 · trening.eu4", "Send asks once and gives the date and source separately");
        dock.ClickOnDock(LunaDockAction.Collapse);
        Check(dock.State.Mode == LunaDockMode.Ready, "answer collapses to the launcher");

        dock.ClickOnDock(LunaDockAction.Record);
        var aborted = client.LastDictation!;
        dock.ClickOnDock(LunaDockAction.Cancel);
        Check(aborted.Disposals == 1 && dock.State.Mode == LunaDockMode.Ready, "X abandons the recording");
        dock.ClickOnDock(LunaDockAction.Record);
        var current = client.LastDictation!;
        aborted.Publish("Stare pytanie", .97f);
        aborted.Finish("Jaka jest data?");
        current.Publish("Bieżące pytanie", .25f);
        PumpUntil(() => dock.State.Text == "Bieżące pytanie" && dock.Level == .25f, "stale callback cannot change the new session");
        dock.ClickOnDock(LunaDockAction.Send);
        Check(current.Stops == 1 && bridge.Questions == before + 1, "Send during recording waits for final text");
        current.Finish("Jaka jest data?");
        PumpUntil(() => dock.State.Mode == LunaDockMode.Answer, "send after finalization");
        Check(bridge.Questions == before + 2 && current.Disposals == 1, "send once and dispose once");

        dock.ClickOnDock(LunaDockAction.Record);
        var limited = client.LastDictation!;
        PollDictation(hotkeyDown: false, dictation!.StartedAt + Voice.MaxRecordingSeconds * 1000);
        limited.Finish("Jaka jest data?");
        PumpUntil(() => dock.State.Mode == LunaDockMode.Draft, "20 seconds yields a draft");
        Check(bridge.Questions == before + 2 && limited.Stops == 1, "timeout leaves Send up to the player");

        StartDictation(game, fromHotkey: true);
        var hotkey = client.LastDictation!;
        Check(GameWindow.CapturedAnchor?.CursorClient == game.CursorClient, "F8 preserves the deliberate point");
        PollDictation(hotkeyDown: false, dictation!.StartedAt);
        hotkey.Finish("Jaka jest data?");
        PumpUntil(() => dock.State.Mode == LunaDockMode.Answer && bridge.Questions == before + 3 && turn is null,
            "F8 release completes and sends");
        Check(bridge.Questions == before + 3 && hotkey.Disposals == 1, "F8 sends once");

        StartDictation(game, fromHotkey: true);
        var lost = client.LastDictation!;
        dock.LoseFocus(game.Window); // WinEvent still arrives even if EU4 has already regained focus.
        lost.Finish("Jaka jest data?");
        Application.DoEvents();
        Check(dock.State.Mode == LunaDockMode.Error && dictation is null &&
            lost.Disposals == 1 && bridge.Questions == before + 3, "brief switch aborts recording and rejects late final text");

        dock.ClickOnDock(LunaDockAction.Retry);
        bridge.Pending = new(TaskCreationOptions.RunContinuationsAsynchronously);
        dock.ClickOnDock(LunaDockAction.Send);
        client.LastDictation!.Finish("Jaka jest data?");
        PumpUntil(() => dock.State.Mode == LunaDockMode.Waiting, "voice answer in progress");
        dock.LoseFocus(game.Window);
        bridge.Pending.SetResult(CampaignBridge.Observation);
        bridge.Pending = null;
        Application.DoEvents();
        Check(dock.State.Mode == LunaDockMode.Error && turn is null, "brief switch aborts an in-flight voice answer");

        dock.ClickOnDock(LunaDockAction.Record);
        dock.ClickOnDock(LunaDockAction.Send);
        bridge.Pending = new(TaskCreationOptions.RunContinuationsAsynchronously);
        client.LastDictation!.Finish("Jaka jest data?");
        PumpUntil(() => dock.State.Mode == LunaDockMode.Waiting, "voice answer before switching to the composer");
        GameWindow.ForegroundGame = null;
        GameWindow.AtlasActive = true;
        bridge.Pending.SetResult(CampaignBridge.Observation with { Message = "Odpowiedź poza oknem gry" });
        bridge.Pending = null;
        PumpUntil(() => turn is null, "reply arriving before the focus event");
        Check(dock.State.Mode == LunaDockMode.Error && !answerBox.Text.Contains("poza oknem gry"),
            "foreground composer does not keep a voice turn alive");

        EnterGame(game);
        client.StartFailure = new InvalidOperationException("Windows nie daje dostępu do mikrofonu.");
        dock.ClickOnDock(LunaDockAction.Record);
        Check(dock.State.Mode == LunaDockMode.Error && dock.State.Primary == LunaDockAction.Retry &&
            dock.State.Text.Contains("mikrofon"), "microphone failure offers retry");
        OpenQuestion(game);
        Check(status.Text.Contains("Windows nie daje dostępu do mikrofonu"), "F7 gives the error detail");
        client.StartFailure = null;

        EnterGame(game);
        bridge.Failure = new LunaAuthenticationException("OpenAI odrzuciło klucz. Sprawdź ustawienia.");
        dock.ClickOnDock(LunaDockAction.Record);
        dock.ClickOnDock(LunaDockAction.Send);
        client.LastDictation!.Finish("Jaka jest data?");
        PumpUntil(() => dock.State.Primary == LunaDockAction.VoiceSettings, "invalid key offers settings");
        Check(dock.State.Text.Contains("odrzuciło klucz"), "dock gives useful authentication feedback");
        dock.ClickOnDock(LunaDockAction.VoiceSettings);
        Check(luna is null && keyBox.Enabled && questionBox.Text == "Jaka jest data?",
            "authentication settings permit correcting the key and preserve the question");
        bridge.Failure = null;
        keyBox.Text = "test-opt-in";
        RaiseClick(saveOpenAiKey);

        GameWindow.ForegroundGame = null;
        PollDock(null);
        Check(dock.Game == 0 && !overlay.Visible, "dock and pointer hide on loss of foreground game");
        EnterGame(game with { Window = game.Window + 1, ProcessId = game.ProcessId + 1 });
        Check(dock.State.Mode == LunaDockMode.Ready && pointPreview.Image is null &&
            !answerBox.Text.Contains("1444") && draftSelection is null, "a different game inherits no old answer, error or point");
        EnterGame(game);
    }

    private void VerifyDockLessons(GameAnchor game)
    {
        int navigations = navigator.Navigations;
        dock.ClickOnDock(LunaDockAction.Record);
        dock.ClickOnDock(LunaDockAction.Send);
        luna!.LastDictation!.Finish("Oprowadź po gospodarce bez otwierania zakładek");
        PumpUntil(() => dock.State.Mode == LunaDockMode.Lesson, "text-only lesson");
        Check(navigator.Navigations == navigations && !previous.Enabled && next.Enabled &&
            dock.State.Text.StartsWith("Porównaj") && dock.State.Headline == "Gospodarka · krok 1 z 7",
            "text-only lesson gives a concrete instruction, disables Back and shows name and total");
        dock.ClickOnDock(LunaDockAction.Next);
        Check(navigator.Navigations == navigations && dock.State.Text.Contains("podatki") && previous.Enabled,
            "next changes text without steering in a text-only lesson");

        dock.ClickOnDock(LunaDockAction.Collapse);
        dock.ClickOnDock(LunaDockAction.Record);
        navigator.PlayerInput(); // The dock's own mouse-down happened before Send.
        dock.ClickOnDock(LunaDockAction.Send);
        luna.LastDictation!.Finish("Oprowadź po gospodarce");
        PumpUntil(() => overlay.Visible && turn is null, "guided lesson");
        Check(navigator.Navigations == navigations + 1 && overlay.Visible && !overlay.VerifyScene && dock.Avoids is not null &&
            dock.State.Source == "Esc anuluje pokaz", "persistent semantic target, dock avoids it and advertises Escape");
        navigator.PlayerInput();
        navigator.PressEscape(92);
        Check(overlay.Visible && dock.Avoids is not null, "ordinary input and Escape in another window leave the target visible");
        navigator.PressEscape(game.Window);
        Check(!overlay.Visible && dock.Avoids is null && !navigator.Paused && navigator.EscapeFor == 0 &&
            dock.State.Source == "Pokaz anulowany.", "Escape ends the current show without pausing the lesson");
        dock.ClickOnDock(LunaDockAction.Next);
        Check(navigator.Navigations == navigations + 2 &&
            dock.State.Text.Contains("podatki") && overlay.Visible, "one click updates the lesson and shows its next target");

        Message pauseKey = Message.Create(Handle, 0, 0, 0);
        Check(ProcessCmdKey(ref pauseKey, Keys.F9) && dock.State.Primary == LunaDockAction.Resume &&
            !overlay.Visible, "F9 pauses both lesson and highlight");
        dock.ClickOnDock(LunaDockAction.Collapse);
        Check(dock.State.Mode == LunaDockMode.Ready && navigator.Paused, "X folds pause while leaving control with the player");
        dock.ClickOnDock(LunaDockAction.Next);
        Check(navigator.Navigations == navigations + 2, "paused state cannot execute Next");
        OpenQuestion(game);
        RaiseClick(resume);
        EnterGame(game);
        Check(!navigator.Paused && dock.State.Text.Contains("podatki") &&
            dock.State.Headline == "Gospodarka · krok 2 z 7", "resume restores the same step and progress");

        navigator.FailNavigation = true;
        dock.ClickOnDock(LunaDockAction.Next);
        Check(dock.State.Mode == LunaDockMode.Error && dock.State.Primary == LunaDockAction.Show &&
            dock.State.Text.Contains("Nie udało się odczytać widoku"), "navigation failure explains how to recover");
        navigator.FailNavigation = false;
        dock.ClickOnDock(LunaDockAction.Show);
        Check(dock.State.Mode == LunaDockMode.Lesson && overlay.Visible, "retry restores the current lesson target");
        while (lesson.CanMoveNext) dock.ClickOnDock(LunaDockAction.Next);
        Check(!next.Enabled && previous.Enabled && dock.State.Primary == LunaDockAction.Collapse,
            "last step disables Next and offers Finish");
        dock.ClickOnDock(LunaDockAction.Collapse);
        Check(!lesson.HasTour && dock.State.Mode == LunaDockMode.Ready && !overlay.Visible, "Finish clears the active lesson and pointer");

        int completedNavigations = navigator.Navigations;
        dock.ClickOnDock(LunaDockAction.Record);
        dock.ClickOnDock(LunaDockAction.Send);
        navigator.PlayerInput();
        luna.LastDictation!.Finish("Pokaż gospodarkę");
        PumpUntil(() => overlay.Visible && turn is null, "single target survives an input event during the question");
        Check(navigator.Navigations == completedNavigations + 1 && dock.State.Source == "Esc anuluje pokaz",
            "quick Show keeps the target and the cancellation hint");

        navigator.TargetPresent = false;
        overlay.CheckTarget().GetAwaiter().GetResult();
        Check(!overlay.Visible && navigator.EscapeFor == 0 && status.Text.Contains("Widok gry się zmienił") &&
            !navigator.Paused, "confirmed loss of the target is reported as a view change");
        navigator.TargetPresent = true;

        navigator.NavigationGate = new(TaskCreationOptions.RunContinuationsAsynchronously);
        dock.ClickOnDock(LunaDockAction.Show);
        Check(guidanceSearch is not null && dock.State.Primary == LunaDockAction.TakeOver &&
            dock.State.Source == "Esc anuluje pokaz" && !dock.State.CanCollapse, "search offers an explicit cancellation");
        navigator.PressEscape(game.Window);
        PumpUntil(() => turn is null, "Escape cancels pending read");
        Check(!overlay.Visible && status.Text == "Pokaz anulowany." && !navigator.Paused,
            "pending Escape never reports a timeout or pauses the lesson");
        navigator.NavigationGate = null;

        dock.ClickOnDock(LunaDockAction.Show);
        Check(overlay.Visible, "show works again after Escape");
        GameWindow.ForegroundGame = null;
        dock.LoseFocus(game.Window);
        Check(!overlay.Visible && navigator.EscapeFor == 0 && status.Text.Contains("Wróć do EU4") && !navigator.Paused,
            "loss of focus unhooks Escape and ends the show without claiming a takeover");
        EnterGame(game);
        dock.ClickOnDock(LunaDockAction.Show);
        dock.ClickOnDock(LunaDockAction.TakeOver);
        Check(!overlay.Visible && navigator.Paused && dock.State.Primary == LunaDockAction.Resume,
            "Take Over removes the target and offers Resume");
        dock.ClickOnDock(LunaDockAction.Resume);
        Check(!navigator.Paused && !overlay.Visible, "Resume leaves the restored instruction available without automatic input");
    }

    private void VerifyInlineQuestions(GameAnchor game)
    {
        RaiseClick(turnOffOpenAi);
        dock.ClickOnDock(LunaDockAction.Collapse);
        int before = bridge.Questions;
        int openCount = conversationsOpened;
        dock.ClickOnDock(LunaDockAction.Write);
        Check(dock.EditMode == LunaDockEditMode.Question && dock.IsEditorForeground && conversationsOpened == openCount,
            "typing uses the explicit inline field without opening settings");
        PollDock(null);
        Check(dock.IsEditorForeground && dock.Game == game.Window, "polling does not treat the inline editor as an unrelated app");
        var send = dock.FinishEdit(LunaDockEditReason.Send, "Jaka jest data?", game);
        dock.Redeliver(send);
        Check(bridge.Questions == before + 1 && dock.State.Mode == LunaDockMode.Answer &&
            dock.State.Headline is null, "only one send occurs and the previous lesson caption is gone");

        var answer = dock.State;
        dock.ClickOnDock(LunaDockAction.Minimize);
        PollDock(game);
        Check(dock.State.Mode == LunaDockMode.Minimized, "polling keeps the dock minimized");
        dock.ClickOnDock(LunaDockAction.Restore);
        Check(dock.State == answer, "restoring the dock brings back the same answer");

        dock.ClickOnDock(LunaDockAction.Collapse);
        dock.ClickOnDock(LunaDockAction.Write);
        dock.FinishEdit(LunaDockEditReason.Preserve, "Pytanie po Alt+Tab", focus: null);
        PollDock(null);
        Check(dock.Game == 0 && bridge.Questions == before + 1 && GameWindow.ReadForeground() is null,
            "passive focus loss retains a draft without sending or reactivating a window");
        EnterGame(game);
        Check(dock.State.Text == "Pytanie po Alt+Tab", "returning to the same game shows the saved draft");
        dock.ClickOnDock(LunaDockAction.Minimize);
        dock.ClickOnDock(LunaDockAction.Restore);
        Check(dock.State.Mode == LunaDockMode.Draft && dock.State.Text == "Pytanie po Alt+Tab",
            "minimizing and restoring preserves the unsent draft");
        dock.ClickOnDock(LunaDockAction.EditText);
        dock.FinishEdit(LunaDockEditReason.Preserve, "Pytanie po kliknięciu mapy", game);
        Check(dock.State.Text == "Pytanie po kliknięciu mapy", "clicking the game leaves the draft unsent");
        dock.ClickOnDock(LunaDockAction.EditText);
        dock.FinishEdit(LunaDockEditReason.Pause, "Zapisz przy F9", game);
        Check(navigator.Paused && dockDraft?.Text == "Zapisz przy F9", "F9 in the editor stops guidance and keeps the draft");
        dock.ClickOnDock(LunaDockAction.EditText);
        dock.FinishEdit(LunaDockEditReason.Discard, "Nie wysyłaj", game);
        Check(dockDraft is null && bridge.Questions == before + 1, "discard drops the edited draft");
        ResumeLesson();
        dock.ClickOnDock(LunaDockAction.Write);
        var otherGame = game with { Window = game.Window + 1, ProcessId = game.ProcessId + 1 };
        dock.FinishEdit(LunaDockEditReason.Send, "Jaka jest data?", otherGame);
        EnterGame(otherGame);
        Check(bridge.Questions == before + 1 && dockDraft is null, "Send cannot steal focus back or address a replaced game");
        EnterGame(game);
        dock.FailNextEdit = true;
        int opened = conversationsOpened;
        dock.ClickOnDock(LunaDockAction.Write);
        Check(dockEdit is null && conversationsOpened == opened + 1 && GameWindow.AtlasActive,
            "a failed inline editor falls back to the main conversation without locking Napisz");
        EnterGame(game);
        dock.ClickOnDock(LunaDockAction.Write);
        Check(dock.IsEditorForeground, "Napisz works again after editor activation fails");
        dock.FinishEdit(LunaDockEditReason.Discard, "", game);
    }

    private void VerifyFollowUps(GameAnchor game)
    {
        const string army = "Ile wydaję na utrzymanie armii?";
        int navigations = navigator.Navigations;
        bridge.Session = null;
        SendInline(game, LunaDockAction.Write, army);
        Check(dock.State.Primary == LunaDockAction.FollowUp && dock.State.Headline == "3,25 dukata/miesiąc" &&
            dock.State.Text == "Utrzymanie armii według zapisu." && answerBox.Text.Contains("3,25 dukata miesięcznie") &&
            dock.State.Source?.StartsWith("Zapis · 11.11.1444 · Powiązanie niepotwierdzone · Treningowa") == true &&
            source.Text.EndsWith("wybranego zapisu.eu4 · 1444.11.11"), "pinned amount and date with the whole filename in the full answer");
        dock.ClickOnDock(LunaDockAction.FollowUp);
        Check(dock.EditMode == LunaDockEditMode.FollowUp && !dock.State.CanUseVoice, "offline follow-up opens the inline editor");
        dock.FinishEdit(LunaDockEditReason.Send, "Skąd wiesz?", game);
        Check(answerBox.Text.Contains("Źródło poprzedniej odpowiedzi") &&
            answerBox.Text.Contains("wybranego zapisu.eu4") && navigator.Navigations == navigations,
            "saved source is explainable offline without a verified live session");
        SendInline(game, LunaDockAction.FollowUp, "Pokaż mi tę pozycję");
        Check(dock.State.Mode == LunaDockMode.Error && answerBox.Text.Contains("Źródło poprzedniej odpowiedzi") &&
            navigator.Navigations == navigations, "missing campaign identity cannot authorize steering or destroy the material");
        dock.ClickOnDock(LunaDockAction.Collapse);
        Check(dock.State.Mode == LunaDockMode.Answer && dockDraft is null, "closing failed follow-up returns to its answer");
        SendInline(game, LunaDockAction.FollowUp, "Gdzie to znajdę?");
        Check(navigator.Navigations == navigations && dock.State.Primary == LunaDockAction.OpenText &&
            answerBox.Text.Contains("Gospodarc"), "saved Locate gives a text description without offering a show");
        dock.ClickOnDock(LunaDockAction.Show);
        Check(navigator.Navigations == navigations, "an unverified saved step cannot be shown as navigation");
        SendInline(game, LunaDockAction.Write, "Pokaż jeszcze raz");
        Check(navigator.Navigations == navigations && dock.State.Primary == LunaDockAction.OpenText,
            "voice/text replay cannot drop the requirement for a verified session");

        bridge.Session = 1;
        SendInline(game, LunaDockAction.Write, army);
        SendInline(game, LunaDockAction.FollowUp, "Pokaż mi tę pozycję");
        Check(navigator.Navigations == navigations + 1 && overlay.Visible &&
            navigator.ExpectedCampaign?.Session == 1 && navigator.LastSelector?.EndsWith("expenses_listbox/EXPENSEAM") == true,
            "explicit contextual show binds checked campaign identity and the army expense");

        Pause();
        SendInline(game, LunaDockAction.Write, army);
        SendInline(game, LunaDockAction.FollowUp, "Pokaż mi tę pozycję");
        Check(navigator.Paused && navigator.Navigations == navigations + 1 && !overlay.Visible,
            "F9 cannot be bypassed with a follow-up");
        ResumeLesson();
        navigator.ProbedSession = 2;
        dock.ClickOnDock(LunaDockAction.Show);
        Check(navigator.ExpectedCampaign?.Session == 1 && navigator.Navigations == navigations + 2 &&
            !overlay.Visible && lesson.Current is null, "resuming and showing cannot erase a step's campaign provenance");
        navigator.ProbedSession = null;
        navigations = navigator.Navigations;

        SendInline(game, LunaDockAction.Write, army);
        bridge.Session = 2;
        SendInline(game, LunaDockAction.FollowUp, "Pokaż mi tę pozycję");
        Check(navigator.Navigations == navigations && !answerBox.Text.Contains("3,25") && answerContext is null,
            "a new campaign in the same HWND rejects the previous answer");

        SendInline(game, LunaDockAction.Write, army);
        navigator.ProbedSession = 3;
        SendInline(game, LunaDockAction.FollowUp, "Pokaż mi tę pozycję");
        Check(navigator.ExpectedCampaign?.Session == 2 && navigator.Navigations == navigations + 1 && !overlay.Visible &&
            answerContext is null, "a campaign change between identity check and navigation probe rejects the step");
        navigator.ProbedSession = null;

        SendInline(game, LunaDockAction.Write, "Jaki mam wynik spoza mgły?");
        Check(dock.State.Primary == LunaDockAction.OpenText && answerContext is null, "one-time beyond-fog approval cannot become context");

        keyBox.Text = "test-opt-in";
        RaiseClick(saveOpenAiKey);
        SendInline(game, LunaDockAction.Write, army);
        var client = luna!;
        Check(client.SpokenText is null, "typed answers do not request paid audio");
        dock.ClickOnDock(LunaDockAction.WriteReply);
        Check(dock.EditMode == LunaDockEditMode.FollowUp && dictation is null && dockEdit?.Question.Context == answerContext,
            "Napisz after an online-enabled answer opens the keyboard and keeps the answer's context");
        dock.FinishEdit(LunaDockEditReason.Discard, "", game);
        dock.ClickOnDock(LunaDockAction.FollowUp);
        Check(dictation is not null && !dock.IsEditorForeground, "online follow-up starts the microphone immediately");
        client.PageQuestion = "Dlaczego płacę tyle?";
        dock.ClickOnDock(LunaDockAction.Send);
        client.LastDictation!.Finish(client.PageQuestion);
        PumpUntil(() => client.LastQuestion is not null && turn is null || dock.State.Mode == LunaDockMode.Error,
            "contextual online response");
        Check(client.LastPriorAnswer?.Question == army && client.LastPriorAnswer.Source?.Contains("Zapis") == true,
            "online follow-up passes only the successful question, answer, and source");
        Check(answerContext?.Evidence?.UiTopic == "army_maintenance" && source.Text == "Odpowiedź OpenAI",
            "the cloud's authorship does not replace the campaign evidence or the interface topic");
        Check(client.SpokenText == answerBox.Text && voice.Plays > 0, "the connected client reads the spoken answer");
        client.PendingAudio = new();
        int plays = voice.Plays;
        RunTurn(game, token =>
        {
            SpeakWhenFocused("Stara odpowiedź", game, token);
            return Task.CompletedTask;
        }).GetAwaiter().GetResult();
        OnDockGameFocusLost(game.Window);
        Check(client.SpeechToken.IsCancellationRequested, "losing focus cancels pending speech");
        client.PendingAudio.SetResult([0]);
        Application.DoEvents();
        Check(voice.Plays == plays, "delayed audio cannot play after focus was lost");
        string retainedAnswer = answerBox.Text;
        client.PendingAudio = new();
        client.PendingAudio.SetException(new InvalidOperationException("Synthetic unavailable speech service"));
        RunTurn(game, token =>
        {
            SpeakWhenFocused(retainedAnswer, game, token);
            return Task.CompletedTask;
        }).GetAwaiter().GetResult();
        Check(answerBox.Text == retainedAnswer && dock.State.Source?.Contains("Głos niedostępny") == true &&
            luna == client, "a speech outage preserves the answer and the online conversation");
        client.PendingAudio = null;
        dock.ClickOnDock(LunaDockAction.Record);
        dock.ClickOnDock(LunaDockAction.Send);
        client.LastDictation!.Finish("Pokaż mi tę pozycję");
        PumpUntil(() => turn is null && overlay.Visible, "ordinary voice can refer to the verified topic after online explanation");
        Check(navigator.LastSelector?.EndsWith("expenses_listbox/EXPENSEAM") == true &&
            navigator.ExpectedCampaign?.Session == bridge.Session, "the retained topic steers to the exact maintenance row");
        SendInline(game, LunaDockAction.Write, "Skąd wiesz?");
        Check(answerBox.Text.Contains("wybranego zapisu.eu4") && answerBox.Text.Contains("Wyjaśnienie przygotowało OpenAI") &&
            source.Text.StartsWith("Zapis"), "source reports both the original save and the author of the explanation");
        client.PageQuestion = "Jaki jest wynik testu kontekstu?";
        dock.ClickOnDock(LunaDockAction.FollowUp);
        dock.ClickOnDock(LunaDockAction.Send);
        client.LastDictation!.Finish(client.PageQuestion);
        PumpUntil(() => client.LastQuestion == client.PageQuestion && turn is null, "self-contained question through Dopytaj");
        Check(client.LastPriorAnswer is null, "self-contained question through Dopytaj starts a fresh context");
        client.PageQuestion = "Jaki jest wynik testu?";
        SendInline(game, LunaDockAction.Write, client.PageQuestion);
        Check(client.LastQuestion == client.PageQuestion && client.LastPriorAnswer is null,
            "fresh independent writing never inherits the previous context");
    }

    private void SendInline(GameAnchor game, LunaDockAction action, string text)
    {
        dock.ClickOnDock(action);
        Check(dock.IsEditorForeground, "explicit inline composer for " + action);
        dock.FinishEdit(LunaDockEditReason.Send, text, game);
    }

    private void VerifyCapturedCampaign(GameAnchor game, GameFrame frame)
    {
        var client = luna!;
        GameWindow.CurrentFrame = frame;
        bridge.Session = 1;
        client.PageQuestion = "Wyjaśnij dane z obrazu.";
        client.PendingGuidance = new(TaskCreationOptions.RunContinuationsAsynchronously);
        StartDictation(game, fromHotkey: true);
        PollDictation(hotkeyDown: false, dictation!.StartedAt);
        client.LastDictation!.Finish(client.PageQuestion);
        PumpUntil(() => client.LastQuestion == client.PageQuestion && client.LastImage is not null,
            "cloud request includes image pinned in campaign A");
        bridge.Session = 2;
        client.PendingGuidance.SetResult(new Guidance("Dawna wartość z obrazu 71,43.", new RectangleF(.1f, .1f, .2f, .2f)));
        client.PendingGuidance = null;
        PumpUntil(() => turn is null && answerBox.Text.Contains("71,43"), "older image still gets a historical response");
        Check(answerContext is null && pointerAdvice is null && dock.State.Primary == LunaDockAction.OpenText &&
            source.Text.Contains("chwili pytania"), "old screenshot never becomes memory or a pointer in the replacement campaign");

        bridge.Session = 1;
        bridge.IdentifiedName = "prowincja z poprzedniego wskazania";
        OpenQuestion(game);
        bridge.Session = 2;
        questionBox.Text = "Co to?";
        RaiseClick(ask);
        Check(answerBox.Text.Contains("poprzedniego wskazania") && answerContext is null &&
            source.Text == "Ekran gry z chwili pytania", "F7 cannot associate a pinned object with the later campaign");
        bridge.IdentifiedName = null;

        EnterGame(game);
        bridge.Session = 1;
        client.PageQuestion = "Pytanie o wskazanie testowe.";
        client.PendingGuidance = new(TaskCreationOptions.RunContinuationsAsynchronously);
        StartDictation(game, fromHotkey: true);
        PollDictation(hotkeyDown: false, dictation!.StartedAt);
        client.LastDictation!.Finish(client.PageQuestion);
        PumpUntil(() => client.LastQuestion == client.PageQuestion, "point reply request");
        client.PendingGuidance.SetResult(new Guidance("Wskazanie z A.", new RectangleF(.1f, .1f, .2f, .2f)));
        client.PendingGuidance = null;
        PumpUntil(() => turn is null && pointerAdvice?.Campaign.Session == 1, "point advice is bound to A");
        OpenQuestion(game);
        bridge.Session = 2;
        RaiseClick(showInGame);
        Check(!overlay.Visible && status.Text.Contains("Widok się zmienił"),
            "later Show does not use an old pointer in a visually identical campaign");

        EnterGame(game);
        navigator.PlayerInput();
        bridge.Session = 1;
        bridge.PendingIdentity = new(TaskCreationOptions.RunContinuationsAsynchronously);
        client.PageQuestion = "Wyjaśnij obraz zapisany przed odczytem.";
        client.PendingGuidance = new(TaskCreationOptions.RunContinuationsAsynchronously);
        StartDictation(game, fromHotkey: true);
        Check(dictation?.Point.Frame is not null && dictation.Point.PinnedCampaign is null,
            "a started but incomplete campaign probe does not prove an already captured screenshot");
        bridge.Session = 2;
        bridge.PendingIdentity.SetResult(new LunaCampaignIdentity(game.ProcessId, 200, 2));
        bridge.PendingIdentity = null;
        PollDictation(hotkeyDown: false, dictation!.StartedAt);
        client.LastDictation!.Finish(client.PageQuestion);
        PumpUntil(() => client.LastQuestion == client.PageQuestion, "late-probe request retains the historical image");
        client.PendingGuidance.SetResult(new Guidance("Historyczna wartość 11,23.", new RectangleF(.1f, .1f, .2f, .2f)));
        client.PendingGuidance = null;
        PumpUntil(() => turn is null && answerBox.Text.Contains("11,23"), "late-probe image gets a historical answer");
        Check(answerContext is null && pointerAdvice is null,
            "first known campaign B arriving after capture never claims the screenshot of A");

        navigator.PlayerInput();
        bridge.Session = null;
        client.PageQuestion = "Wyjaśnij inny obraz.";
        StartDictation(game, fromHotkey: true);
        PollDictation(hotkeyDown: false, dictation!.StartedAt);
        client.LastDictation!.Finish(client.PageQuestion);
        PumpUntil(() => client.LastQuestion == client.PageQuestion && turn is null, "image-only question without Tongs");
        Check(client.LastImage is not null && answerContext is null && answerBox.Text.Contains("Odpowiedź kontrolna"),
            "Tongs is optional for an image-only question and required to attach campaign context");
    }

    private void EnterGame(GameAnchor game)
    {
        GameWindow.AtlasActive = false;
        GameWindow.ForegroundGame = game;
        PollDock(game);
        Check(dock.Game == game.Window, "dock follows the foreground game");
    }

    private void VerifyQuestionRouting(GameAnchor game)
    {
        var client = luna!;
        bridge.Session = 1;
        EnterGame(game);
        OpenQuestion(game);
        int navigations = navigator.Navigations;
        int identityReads = bridge.IdentityReads;
        int discussions = client.Discussions;

        try
        {
            bridge.Answer = (_, _, _) => new(true, true, "Odczyt dochodów zapisanej kampanii.", "save", "1600.1.1", "Polska.eu4")
                { UiTopic = "incomes" };
            string[] archivedQuestions =
            [
                "Pokaż mi dochody z zapisu «Polska.eu4»",
                "Pokaż, gdzie stoją moje armie w pliku",
                "Jaki był mój skarbiec? (kampania: «tu pokaż gospodarkę.eu4»)"
            ];
            foreach (string question in archivedQuestions)
            {
                Submit(question);
                Check(bridge.LastQuestion == question && bridge.LastArchiveOnly && bridge.LastExpectedPid is null &&
                    identityReads == bridge.IdentityReads && client.Discussions == discussions &&
                    navigator.Navigations == navigations && pointPreview.Image is null &&
                    source.Text == "Zapis Polska.eu4 · 1600.1.1",
                    "archived questions preserve the original input and use the save before points, lessons and cloud");
            }
            Submit("Pokaż mi tę pozycję");
            Check(navigator.Navigations == navigations && !overlay.Visible && answerStep?.TextOnly == true,
                "the archived topic can be described without steering the current game");

            const string invalid = "Pokaż mi, co jest tutaj w zapisie «Polska.eu4";
            bridge.Answer = (_, _, _) => new(false, false, "", "", null, null);
            client.PageQuestion = invalid;
            Submit(invalid);
            Check(bridge.LastQuestion == invalid && answerBox.Text.Contains("odczytać tej informacji z zapisu") &&
                client.Discussions == discussions && navigator.Navigations == navigations,
                "an unsupported or malformed archived question cannot fall through to image, lesson or cloud");

            const string foreign = "Pokaż mi skarbiec Litwy";
            bridge.Answer = (_, _, _) => new(true, false, "Brak danych o cudzym skarbcu.", "unavailable", null, null);
            Submit(foreign);
            Check(bridge.LastQuestion == foreign && answerBox.Text.Contains("cudzym skarbcu") && navigator.Navigations == navigations,
                "a qualified treasury question goes to the campaign reader instead of guiding to the player's treasury");
            bridge.Answer = null;

            EnterGame(game);
            dock.ClickOnDock(LunaDockAction.Record);
            dock.ClickOnDock(LunaDockAction.Send);
            client.LastDictation!.Finish("Pokaż mi wydatki bez zmiany zakładki");
            PumpUntil(() => turn is null && answerStep?.TextOnly == true, "regular voice text-only answer");
            Check(navigator.Navigations == navigations && !overlay.Visible && dock.State.Primary == LunaDockAction.OpenText,
                "regular voice describes the expenses without offering to steer");

            SendInline(game, LunaDockAction.Write, "Ile kosztuje utrzymanie armii?");
            SendInline(game, LunaDockAction.Write, "Bez ruszania menu pokaż mi, gdzie to jest");
            Check(answerStep?.TextOnly == true && navigator.Navigations == navigations && !overlay.Visible,
                "a text-only qualification at the start also applies to a normal contextual question");

            EnterGame(game);
            OpenQuestion(game);
            identityReads = bridge.IdentityReads;
            const string outage = "Brakuje lokalnego Pythona. Uruchom Przygotuj-EU4.cmd.";
            bridge.Answer = (_, _, _) => new(true, false, outage, "unavailable", null, null) { BackendUnavailable = true };
            client.PageQuestion = "Jak działa handel?";
            Submit(client.PageQuestion);
            Check(client.Discussions == discussions + 1 && client.LastImage is null && client.LastProcessId is null &&
                client.LastContext is null && client.LastPriorAnswer is null && bridge.IdentityReads == identityReads &&
                answerContext is null && pointerAdvice is null && source.Text.Contains("zasady EU4"),
                "a general rule can use only the question online when local reading fails");

            foreach (string question in new[] { "Jak działa inflacja w mojej kampanii?", invalid, "Co tu jest?" })
            {
                client.PageQuestion = question;
                Submit(question);
                Check(client.Discussions == discussions + 1 && status.Text.Contains("Brakuje lokalnego Pythona") &&
                    answerBox.Text.Contains("Przygotuj-EU4.cmd"), "campaign requests show the outage reason without calling online");
            }

            DisableOnline();
            Submit("Jak działa handel?");
            Check(answerBox.Text == outage && client.Discussions == discussions + 1,
                "a typed rule question also shows the local outage while online is disabled");
        }
        finally
        {
            bridge.Answer = null;
        }

        void Submit(string question)
        {
            questionBox.Text = question;
            RaiseClick(ask);
        }
    }

    private static void PumpUntil(Func<bool> condition, string message)
    {
        var elapsed = Stopwatch.StartNew();
        while (!condition() && elapsed.Elapsed < TimeSpan.FromSeconds(3))
        {
            Application.DoEvents();
            Thread.Sleep(1);
        }
        Check(condition(), message);
    }

    protected override void SetVisibleCore(bool value)
    {
        if (value)
        {
            if (!allowConversation) throw new InvalidOperationException("The test form must stay hidden.");
            conversationsOpened++;
            GameWindow.AtlasActive = true;
            GameWindow.ForegroundGame = null;
        }
        base.SetVisibleCore(false);
    }

    private static void Check(bool condition, string message)
    {
        if (!condition) throw new Exception("Check failed: " + message);
    }

    private static void RaiseClick(Button button)
    {
        // PerformClick skips buttons on a hidden form. Raise the normal Click event in this test process.
        typeof(Button).GetMethod("OnClick", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(button, [EventArgs.Empty]);
    }

    private void VerifyControlBounds()
    {
        foreach (Size size in new[] { Size, MinimumSize })
        {
            Size = size;
            PerformLayout();
            foreach (Control area in new Control[] { questionBox, ask, answerBox, pointPreview })
            {
                Control parent = area.Parent!;
                parent.PerformLayout();
                Check(area.Width > 0 && area.Height > 0 && parent.ClientRectangle.Contains(area.Bounds),
                    $"positive bounds for {area.AccessibleName ?? area.Text} in {size.Width}×{size.Height}: {area.Bounds} within {parent.ClientRectangle}");
            }
        }
    }

    private static GameFrame FakeFrame(GameAnchor game, Color color)
    {
        using var bitmap = new Bitmap(1200, 600);
        using (Graphics graphics = Graphics.FromImage(bitmap))
            graphics.Clear(color);
        using var stream = new MemoryStream();
        bitmap.Save(stream, ImageFormat.Jpeg);
        return new GameFrame(stream.ToArray(), game.Window, game.ProcessId, game.ClientBounds)
        {
            CursorClient = game.CursorClient
        };
    }
}
