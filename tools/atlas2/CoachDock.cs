namespace Atlas2;

internal sealed partial class CoachForm
{
    private readonly LunaDock dock = new();
    private GameAnchor? dockGame;
    private DockQuestion? dockDraft;
    private DictationActivity? dictation;
    private DockError? dockError;
    private bool dockAnswerVisible;
    private bool dockPauseVisible;
    private bool dockMinimized;
    private bool editingDockDraft;
    private bool dockTurn;
    private int dockActionEpoch;

    private sealed record DockQuestion(string Text, PointSelection Point, bool FromVoice, FollowUpContext? Context = null);
    private sealed record DockError(GameAnchor Game, string Text, string Details, LunaDockAction Recovery,
        FollowUpContext? Context = null);

    private sealed class DictationActivity(LiveDictation live, PointSelection point, bool fromHotkey, FollowUpContext? context)
    {
        internal LiveDictation Live { get; } = live;
        internal PointSelection Point { get; set; } = point;
        internal bool FromHotkey { get; } = fromHotkey;
        internal FollowUpContext? Context { get; } = context;
        internal long StartedAt { get; } = Environment.TickCount64;
        internal string Transcript { get; set; } = "";
        internal bool Finalizing { get; set; }
        internal bool Send { get; set; } = fromHotkey;
    }

    private static bool SameGame(GameAnchor? first, GameAnchor? second) =>
        first is not null && second is not null && first.Window == second.Window && first.ProcessId == second.ProcessId;

    private GameAnchor ShortcutPoint(GameAnchor game)
    {
        if (!dock.Visible || game.CursorClient is not Point point) return game;
        point.Offset(game.ClientBounds.Location);
        return dock.Bounds.Contains(point) ? game with { CursorClient = null } : game;
    }

    private void PollDock(GameAnchor? game)
    {
        if (dock.IsEditorForeground) return;
        if (game is null)
        {
            dock.HideImmediately();
            campaignBeforeCapture = null;
            EndGuidance("Wróć do EU4, aby ponownie pokazać miejsce.");
            return;
        }
        RememberDockGame(game);
        if (editingDockDraft && SameGame(conversationGame, game)) SaveEditedDockDraft();
        RefreshDock();
        dock.UpdateGame(game.Window, game.ClientBounds);
    }

    private void RememberDockGame(GameAnchor game)
    {
        if (SameGame(dockGame, game)) return;
        dockGame = game;
        dockMinimized = false;
        campaignBeforeCapture = null;
        EndGuidance("Okno gry się zmieniło. Pokaż miejsce ponownie.");
        guidanceNotice = null;
        if (saveChoiceRequest is { } choice && !SameGame(choice.Game, game)) ClearSaveChoice();
        if (turnGame is not null && !SameGame(turnGame, game)) CancelTurn();
        if (dictation is { } active && !SameGame(active.Point.Game, game)) DiscardDictation();
        if (dockDraft is { } draft && !SameGame(draft.Point.Game, game)) dockDraft = null;
        if (dockEdit is { } edit && !SameGame(edit.Question.Point.Game, game)) dockEdit = null;
        if (dockError is { } error && !SameGame(error.Game, game)) dockError = null;
        if (conversationGame is not null && !SameGame(conversationGame, game))
        {
            conversationGame = null;
            draftSelection = null;
            anchorControls.Visible = false;
            if (editingDockDraft) questionBox.Clear();
            editingDockDraft = false;
        }
        if (lessonGame is not null && !SameGame(lessonGame, game))
        {
            lesson.End();
            lessonGame = null;
            rememberedStepOrigin = lessonOrigin = null;
        }
        if (answerGame is not null && !SameGame(answerGame, game))
        {
            SetAnswer("Luna", "Zadaj pytanie o tę kampanię.", null);
            dockAnswerVisible = false;
            Report("Możesz zapytać o tę kampanię.");
        }
        UpdateActions();
    }

    private async void OnDockActionRequested(LunaDockAction action)
    {
        if (closed || GameWindow.ReadForeground() is not { } game) return;
        try { await ApplyDockAction(action, game); }
        catch (Exception error)
        {
            if (!closed && SameGame(dockGame, game))
                ReportDockError(game, "Nie udało się wykonać polecenia.", LunaDockAction.OpenText, OperatorError(error));
        }
    }

    private void OnDockGameFocusLost(nint window)
    {
        if (closed) return;
        if (dictation is { } active && active.Point.Game.Window == window)
        {
            DiscardDictation();
            ReportDockError(active.Point.Game, "Nagranie przerwane po zmianie okna.", LunaDockAction.Retry, context: active.Context);
        }
        if (guidanceGame?.Window == window)
            EndGuidance("Wróć do EU4, aby ponownie pokazać miejsce.");
        else if (dockTurn && turnGame is { } game && game.Window == window)
        {
            CancelTurn();
            ReportDockError(game, "Pytanie przerwane po zmianie okna.", LunaDockAction.OpenText);
        }
        if (speakingGame?.Window == window)
        {
            StopSpeech();
        }
    }

    private async Task ApplyDockAction(LunaDockAction action, GameAnchor game)
    {
        if (closed || !GameWindow.IsForeground(game)) return;
        RememberDockGame(game);
        if (action is LunaDockAction.Minimize or LunaDockAction.Restore)
        {
            dockMinimized = action == LunaDockAction.Minimize;
            RefreshDock();
            return;
        }
        guidanceNotice = null;
        game = game with { CursorClient = null };
        switch (action)
        {
            case LunaDockAction.Record when turn is null:
                StartDictation(game, fromHotkey: false);
                break;
            case LunaDockAction.Write:
                BeginDockEdit(game, LunaDockEditMode.Question);
                break;
            case LunaDockAction.WriteReply:
                if (answerContext is { } prior && SameGame(prior.Game, game))
                    BeginDockEdit(game, LunaDockEditMode.FollowUp, context: prior);
                else BeginDockEdit(game, LunaDockEditMode.Question);
                break;
            case LunaDockAction.FollowUp when answerContext is { } context && SameGame(context.Game, game):
                if (luna is not null) StartDictation(game, fromHotkey: false, context);
                else BeginDockEdit(game, LunaDockEditMode.FollowUp, context: context);
                break;
            case LunaDockAction.Stop when dictation is { Finalizing: false } active:
                StopDictation(active, send: false);
                break;
            case LunaDockAction.Send when dictation is { Finalizing: false } active:
                StopDictation(active, send: true);
                break;
            case LunaDockAction.Send when dictation is null && turn is null && dockDraft is { } draft:
                await SendDockQuestion(draft);
                break;
            case LunaDockAction.Cancel:
                CancelTurn();
                if (saveChoiceRequest is { } pending) CancelSaveChoice(pending);
                ClearDockDraft();
                dockError = null;
                Report("Pytanie porzucone.");
                break;
            case LunaDockAction.Collapse:
                if (saveChoiceRequest is { } choice)
                {
                    CancelSaveChoice(choice);
                    break;
                }
                if (dockError is null && dockAnswerVisible && !navigator.Paused &&
                    answerStep is { IsTour: true } && !lesson.CanMoveNext)
                {
                    lesson.End();
                    lessonGame = null;
                    answerStep = null;
                    answerStepOrigin = rememberedStepOrigin = lessonOrigin = null;
                    UpdateLessonProgress();
                }
                bool restoreAnswer = dockError is not null &&
                    (dockDraft?.Context is not null || dockError.Context is not null);
                if (restoreAnswer) ClearDockDraft();
                else dockAnswerVisible = false;
                dockError = null;
                dockPauseVisible = false;
                StopGuidance();
                break;
            case LunaDockAction.EditText when dockDraft is { } toEdit:
                BeginDockEdit(game, LunaDockEditMode.Draft, toEdit);
                break;
            case LunaDockAction.OpenText:
                OpenConversation(game, rememberPointer: false);
                break;
            case LunaDockAction.ChooseSave when saveChoiceRequest is { } request && SameGame(request.Game, game):
                OpenConversation(game, rememberPointer: false);
                break;
            case LunaDockAction.VoiceSettings:
                OpenConversation(game, rememberPointer: false, voiceSettings: true);
                break;
            case LunaDockAction.Next:
                await MoveLesson(forward: true, game);
                break;
            case LunaDockAction.Show:
                await ShowCurrentStep(game);
                break;
            case LunaDockAction.TakeOver:
                Pause(ownTurn: true);
                break;
            case LunaDockAction.Resume:
                ResumeLesson();
                break;
            case LunaDockAction.Retry when dockDraft is { } retryDraft && turn is null:
                await SendDockQuestion(retryDraft);
                break;
            case LunaDockAction.Retry when turn is null:
                StartDictation(game, fromHotkey: false, dockError?.Context);
                break;
        }
        if (!closed) UpdateActions();
    }

    private void StartDictation(GameAnchor game, bool fromHotkey, FollowUpContext? context = null)
    {
        if (dictation is not null || !GameWindow.IsForeground(game)) return;
        if (luna is not { } client)
        {
            OpenConversation(game, rememberPointer: fromHotkey, voiceSettings: true);
            return;
        }

        RememberDockGame(game);
        CancelTurn();
        ClearDockDraft();
        dockError = null;
        int epoch = dockActionEpoch;
        long generation = navigator.InputGeneration;
        if (closed || epoch != dockActionEpoch || !GameWindow.IsForeground(game)) return;

        DictationActivity? activity = null;
        var transcript = new Progress<string>(text =>
        {
            if (closed || activity is null || !ReferenceEquals(dictation, activity) || activity.Finalizing) return;
            activity.Transcript = text;
            RefreshDock();
        });
        var level = new Progress<float>(value =>
        {
            if (!closed && activity is not null && ReferenceEquals(dictation, activity) && !activity.Finalizing)
                dock.SetLevel(value);
        });
        try
        {
            dock.WatchGameFocus(game.Window);
            var live = client.StartDictation(voice, transcript, level, lifetime.Token);
            var initialPoint = new PointSelection(game, null, Task.FromResult<string?>(null));
            activity = new DictationActivity(live, initialPoint, fromHotkey, context);
            dictation = activity;
            dock.SetLevel(0);
            Report(fromHotkey ? "Słucham. Puść F8, aby wysłać pytanie." : "Słucham. Zatrzymaj, aby sprawdzić pytanie.");
            UpdateActions();
            // Start the microphone before Windows captures the game frame so
            // it can hear the first words spoken after the click or shortcut.
            activity.Point = RememberPoint(game, generation);
            _ = ReadDictation(activity);
        }
        catch (Exception error)
        {
            if (activity is not null)
            {
                DiscardDictation();
                _ = ReadDictation(activity);
            }
            ReportDockException(game, "Sprawdź mikrofon i spróbuj ponownie.", LunaDockAction.Retry, error, context);
        }
    }

    private void PollDictation(bool hotkeyDown, long now)
    {
        if (dictation is not { } activity) return;
        if (!GameWindow.IsForeground(activity.Point.Game))
        {
            DiscardDictation();
            ReportDockError(activity.Point.Game, "Nagranie przerwane po zmianie okna.", LunaDockAction.Retry, context: activity.Context);
        }
        else if (!activity.Finalizing &&
            (activity.FromHotkey && !hotkeyDown ||
                now - activity.StartedAt >= Voice.MaxRecordingSeconds * 1000))
        {
            StopDictation(activity, send: activity.FromHotkey);
        }
    }

    private void StopDictation(DictationActivity activity, bool send)
    {
        activity.Finalizing = true;
        activity.Send = send;
        Report("Rozpoznaję pytanie…");
        UpdateActions();
        try { activity.Live.Stop(); }
        catch (Exception error)
        {
            PreserveRejectedDictation(activity, error);
            DiscardDictation();
            ReportDockException(activity.Point.Game, "Nie udało się zatrzymać nagrania.", LunaDockAction.Retry, error, activity.Context);
        }
    }

    private async Task ReadDictation(DictationActivity activity)
    {
        string text;
        try
        {
            text = (await activity.Live.Completion).Trim();
        }
        catch (Exception error)
        {
            if (!ReferenceEquals(dictation, activity)) return;
            PreserveRejectedDictation(activity, error);
            DiscardDictation();
            ReportDockException(activity.Point.Game, "Nie udało się rozpoznać pytania.", LunaDockAction.Retry, error, activity.Context);
            return;
        }

        if (closed || !ReferenceEquals(dictation, activity)) return;
        DiscardDictation(refresh: false);
        if (!GameWindow.IsForeground(activity.Point.Game))
        {
            ReportDockError(activity.Point.Game, "Nagranie przerwane po zmianie okna.", LunaDockAction.Retry, context: activity.Context);
            return;
        }
        if (text.Length == 0)
        {
            ReportDockError(activity.Point.Game, "Nie słychać pytania. Nagraj jeszcze raz.", LunaDockAction.Retry, context: activity.Context);
            return;
        }
        var draft = new DockQuestion(text, activity.Point, FromVoice: true, activity.Context);
        dockDraft = draft;
        if (activity.Send) await SendDockQuestion(draft, continuedRecording: true);
        else
        {
            Report("Sprawdź pytanie przed wysłaniem.");
            UpdateActions();
        }
    }

    private void PreserveRejectedDictation(DictationActivity activity, Exception error)
    {
        if (error is LunaAuthenticationException && activity.Transcript.Trim() is { Length: > 0 } text)
            dockDraft = new DockQuestion(text, activity.Point, FromVoice: true, activity.Context);
    }

    private async Task SendDockQuestion(DockQuestion draft, bool continuedRecording = false)
    {
        if (turn is not null || !GameWindow.IsForeground(draft.Point.Game)) return;
        dockError = null;
        if (!continuedRecording) dock.WatchGameFocus(draft.Point.Game.Window);
        await RunTurn(draft.Point.Game, async token =>
        {
            bool answered = await AnswerQuestion(draft.Text, draft.Point.Game, draft.Point, draft.FromVoice, token,
                draft.Context);
            EnsureCanContinue(token);
            if (ReferenceEquals(dockDraft, draft) &&
                (answered || draft.Context is null && dockError is null && dockAnswerVisible))
                ClearDockDraft();
        }, fromDock: true);
        if (ReferenceEquals(dockDraft, draft) && dockError is { Recovery: LunaDockAction.OpenText } error)
            dockError = error with { Recovery = draft.Context is null ? LunaDockAction.Retry : LunaDockAction.EditText };
        if (!closed) UpdateActions();
    }

    private void DiscardDictation(bool refresh = true)
    {
        if (dictation is not { } activity) return;
        dictation = null;
        activity.Live.Dispose();
        if (refresh && !closed) UpdateActions();
    }

    private void SaveEditedDockDraft()
    {
        if (!editingDockDraft || dockDraft is not { } draft) return;
        string edited = questionBox.Text.Trim();
        PointSelection savedPoint = draftSelection ?? draft.Point with
        {
            Game = draft.Point.Game with { CursorClient = null },
            Frame = draft.Point.Frame is { } frame ? frame with { CursorClient = null } : null,
            Identity = Task.FromResult<string?>(null)
        };
        dockDraft = edited.Length == 0 ? null : draft with { Text = edited, Point = savedPoint };
        editingDockDraft = false;
        questionBox.Clear();
    }

    private void ClearDockDraft()
    {
        if (editingDockDraft)
            questionBox.Clear();
        dockDraft = null;
        editingDockDraft = false;
    }

    private void ReportDockError(GameAnchor? game, string text, LunaDockAction recovery, string? details = null,
        FollowUpContext? context = null)
    {
        if (closed) return;
        string full = details is null ? text : text + " " + details;
        dockError = game is not null ? new DockError(game, details ?? text, full, recovery, context) : null;
        Report(full);
        RefreshDock();
    }

    private void ReportDockException(GameAnchor? game, string text, LunaDockAction recovery, Exception error,
        FollowUpContext? context = null)
    {
        string details = OperatorError(error);
        if (error is LunaAuthenticationException)
        {
            recovery = LunaDockAction.VoiceSettings;
            details = RejectOnlineKey(details);
        }
        ReportDockError(game, text, recovery, details, context);
    }

    private void RefreshDock()
    {
        bool canUseVoice = luna is not null;
        bool guiding = SameGame(guidanceGame, dockGame);
        string? cancelHint = guiding && escapeCancelsGuidance ? "Esc anuluje pokaz" : null;
        LunaDockState state;
        if (dictation is { } active)
        {
            state = active.Finalizing
                ? new(LunaDockMode.Transcribing, active.Transcript.Length == 0 ? "Rozpoznaję pytanie…"
                    : active.Transcript + "\nKończę rozpoznawanie…")
                : new(LunaDockMode.Recording, active.Transcript.Length == 0 ? "Mów teraz. Tu pojawi się tekst." : active.Transcript,
                    LunaDockAction.Send, LunaDockAction.Stop,
                    Headline: "Nagrywam",
                    Source: active.FromHotkey ? "Puść F8, aby wysłać pytanie." : "Zatrzymaj nagranie, aby sprawdzić tekst.");
        }
        else if (guiding && guidanceSearch is not null)
        {
            state = new(LunaDockMode.Lesson, "Szukam miejsca w grze…", LunaDockAction.TakeOver);
        }
        else if (turn is not null && !guiding && guidanceNotice is null && SameGame(turnGame, dockGame))
        {
            state = new(LunaDockMode.Waiting, status.Text == SearchingWeb ? SearchingWeb : "Szukam odpowiedzi…");
        }
        else if (saveChoiceRequest is { } request && SameGame(request.Game, dockGame))
        {
            state = new(LunaDockMode.Answer, topic.Text, LunaDockAction.ChooseSave);
        }
        else if (dockError is { } error && SameGame(error.Game, dockGame))
        {
            state = new(LunaDockMode.Error, error.Text, error.Recovery,
                error.Recovery == LunaDockAction.OpenText ? null : LunaDockAction.OpenText);
        }
        else if (dockDraft is { } draft && SameGame(draft.Point.Game, dockGame))
        {
            state = new(LunaDockMode.Draft, draft.Text, LunaDockAction.Send, LunaDockAction.EditText,
                Headline: draft.Context is null ? "Sprawdź pytanie" : "Sprawdź dopytanie");
        }
        else if (dockAnswerVisible && SameGame(answerGame, dockGame))
        {
            if (!navigator.Paused && answerStep is { } step)
            {
                LunaDockAction primary = LunaDockAction.OpenText;
                if (step.IsTour)
                    primary = lesson.CanMoveNext ? LunaDockAction.Next : LunaDockAction.Collapse;
                else if (!step.TextOnly && CanShowOrigin(answerStepOrigin) && (step.Tab.Length > 0 || step.Selector is not null))
                    primary = LunaDockAction.Show;
                LunaDockAction? secondary = primary == LunaDockAction.OpenText ? null
                    : step.TextOnly ? LunaDockAction.OpenText : LunaDockAction.TakeOver;
                state = new(LunaDockMode.Lesson, step.DockInstruction ?? FirstLine(step.Explanation), primary, secondary,
                    Headline: lessonProgress);
            }
            else if (!navigator.Paused && (pointerAdvice is not null || CanShowConversationTopic))
            {
                state = guiding
                    ? new(LunaDockMode.Lesson, "Luna wskazuje miejsce w grze.", LunaDockAction.TakeOver)
                    : new(LunaDockMode.Answer, answerSummary ?? answerBox.Text,
                        answerContext is null ? LunaDockAction.Show : LunaDockAction.FollowUp,
                        answerContext is null ? LunaDockAction.OpenText : LunaDockAction.Show,
                        Headline: answerHeadline, Source: answerDockSource);
            }
            else
            {
                state = new(LunaDockMode.Answer, answerSummary ?? answerBox.Text,
                    answerContext is null ? LunaDockAction.OpenText : LunaDockAction.FollowUp,
                    navigator.Paused ? LunaDockAction.Resume : answerContext is null ? null : LunaDockAction.OpenText,
                    Headline: lessonProgress ?? answerHeadline, Source: answerDockSource);
            }
        }
        else if (navigator.Paused && dockPauseVisible)
        {
            state = new(LunaDockMode.Lesson, "Prowadzenie wstrzymane.", LunaDockAction.Resume, LunaDockAction.OpenText);
        }
        else
        {
            state = new(LunaDockMode.Ready, Primary: canUseVoice ? LunaDockAction.Record : LunaDockAction.Write,
                Secondary: canUseVoice ? LunaDockAction.Write : LunaDockAction.VoiceSettings);
        }
        if (guidanceNotice is { } notice && SameGame(notice.Game, dockGame) && state.Mode is LunaDockMode.Lesson or LunaDockMode.Answer)
            state = state with { Source = notice.Text };
        string? voiceSetup = null;
        if (!canUseVoice && state.Mode is LunaDockMode.Answer or LunaDockMode.Lesson)
            voiceSetup = savedCredential?.AuthenticationRejected == true
                ? "Brak dostępu do OpenAI · Ustaw głos" : "Głos wyłączony · Włącz mikrofon";
        if (guiding || state.Mode is LunaDockMode.Recording or LunaDockMode.Transcribing or LunaDockMode.Waiting)
            dockMinimized = false;
        dock.SetState(dockMinimized ? new(LunaDockMode.Minimized) : state with
        {
            CanUseVoice = canUseVoice, CanCollapse = !guiding,
            Source = cancelHint ?? speechNotice ?? state.Source, VoiceSetup = voiceSetup
        });
    }

    private static string FirstLine(string text)
    {
        int end = text.IndexOf(". ", StringComparison.Ordinal);
        return end < 0 ? text : text[..(end + 1)];
    }
}
