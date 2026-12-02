using System.Globalization;

namespace Atlas2;

internal sealed partial class CoachForm
{
    private sealed record FollowUpContext(GameAnchor? Game, LunaCampaignIdentity? Campaign, LunaPriorAnswer Answer,
        AnswerEvidence? Evidence = null, bool FromSave = false, bool Archive = false, bool Conversation = false);
    private sealed record AnswerEvidence(string Source, string CompactSource, string? UiTopic);
    private sealed record StepOrigin(LunaCampaignIdentity? Campaign);
    private enum PriorCampaignCheck { Rejected, Verified, SavedMaterial }

    private sealed record DockEdit(LunaDockEditMode Mode, DockQuestion Question);
    private DockEdit? dockEdit;
    private FollowUpContext? answerContext;
    private StepOrigin? answerStepOrigin;
    private StepOrigin? rememberedStepOrigin;
    private StepOrigin? lessonOrigin;
    private string? answerHeadline;
    private string? answerSummary;
    private string? answerDockSource;
    private string? lessonProgress;
    private sealed record SaveChoiceRequest(string Question, GameAnchor? Game, bool Speak,
        IReadOnlyDictionary<string, SaveSelection>? Selections, SaveChoicePrompt Prompt);
    private SaveChoiceRequest? saveChoiceRequest;

    private static bool SameQuestionGame(GameAnchor? first, GameAnchor? second) =>
        first is null && second is null || SameGame(first, second);

    private bool PresentSaveChoice(string question, GameAnchor? game, bool speak, string message, SaveChoicePrompt prompt,
        IReadOnlyDictionary<string, SaveSelection>? selections, CancellationToken token)
    {
        var request = new SaveChoiceRequest(question, game, speak, selections, prompt);
        saveChoiceRequest = request;
        string heading = prompt.Slot switch
        {
            "first" => "Wybierz pierwszy zapis",
            "second" => "Wybierz drugi zapis",
            _ => "Wybierz zapis"
        };
        SetAnswer(heading, message, null);
        ShowSaveChoices(prompt, selected => _ = SubmitSaveChoice(request, selected), () => CancelSaveChoice(request));
        string instruction = message.Split('\n', 2)[0].TrimEnd('\r');
        Report(instruction.StartsWith("Wybierz ", StringComparison.OrdinalIgnoreCase) ? "" : instruction);
        if (speak) SpeakWhenFocused(instruction, game, token);
        return false;
    }

    private async Task SubmitSaveChoice(SaveChoiceRequest request, SaveSelection selected)
    {
        if (!ReferenceEquals(saveChoiceRequest, request) || turn is not null || dictation is not null ||
            !CanContinue(request.Game)) return;
        dockError = null;
        await RunTurn(request.Game, async token =>
        {
            if (await ReadArchivedAnswer(request.Question, request.Game, request.Speak, token, WithSaveSelection(request, selected)) &&
                questionBox.Text.Trim() == request.Question)
                questionBox.Clear();
        });
    }

    private void CancelSaveChoice(SaveChoiceRequest request)
    {
        if (!ReferenceEquals(saveChoiceRequest, request)) return;
        ClearSaveChoice();
        SetAnswer(request.Question, "Wybór zapisu przerwany.", null);
        dockAnswerVisible = false;
        Report("Wybór zapisu przerwany.");
        UpdateActions();
    }

    private void ClearSaveChoice()
    {
        if (saveChoiceRequest is null) return;
        saveChoiceRequest = null;
        HideSaveChoices();
    }

    private static IReadOnlyDictionary<string, SaveSelection> WithSaveSelection(SaveChoiceRequest request, SaveSelection selected) =>
        new Dictionary<string, SaveSelection>(request.Selections ?? new Dictionary<string, SaveSelection>())
        { [request.Prompt.Slot] = selected };

    private static SaveSelection? MatchSaveChoice(SaveChoicePrompt prompt, string text)
    {
        const string pick = "wybieram ";
        if (text.StartsWith(pick, StringComparison.CurrentCultureIgnoreCase))
            text = text[pick.Length..].TrimStart();
        if (int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out int number) &&
            number > 0 && number <= prompt.Options.Count)
            return prompt.Options[number - 1].Selection;
        var matches = prompt.Options.Where(option => option.Label.Equals(text, StringComparison.OrdinalIgnoreCase) ||
            option.Selection.Save.Equals(text, StringComparison.OrdinalIgnoreCase)).Take(2).ToArray();
        return matches.Length == 1 ? matches[0].Selection : null;
    }

    private void BeginDockEdit(GameAnchor game, LunaDockEditMode mode, DockQuestion? question = null,
        FollowUpContext? context = null)
    {
        if (dockEdit is not null || turn is not null || dictation is not null || !GameWindow.IsForeground(game)) return;
        if (question is null)
        {
            var point = new PointSelection(game with { CursorClient = null }, null,
                Task.FromResult<string?>(null));
            question = new DockQuestion("", point, FromVoice: false, context);
        }
        dockError = null;
        StopSpeech();
        StopGuidance();
        var edit = new DockEdit(mode, question);
        dockEdit = edit;
        bool opened = false;
        try
        {
            opened = dock.BeginEdit(mode, question.Text);
            if (opened) ReleaseShortcuts();
        }
        catch (Exception error) when (error is InvalidOperationException or System.Runtime.InteropServices.ExternalException)
        {
            // The main conversation can accept the same draft if Windows refuses the inline editor.
        }
        finally
        {
            if (!opened && ReferenceEquals(dockEdit, edit)) dockEdit = null;
        }
        if (!opened && GameWindow.IsForeground(game))
        {
            dockDraft = question;
            OpenConversation(game, rememberPointer: false);
        }
    }

    private async void OnDockEditCompleted(LunaDockEditResult result)
    {
        if (closed || dockEdit is not { } edit || result.Mode != edit.Mode ||
            result.GameWindow != edit.Question.Point.Game.Window) return;
        dockEdit = null;
        GameAnchor game = edit.Question.Point.Game;
        if (!SameGame(dockGame, game)) return;

        string text = result.Text.Trim();
        if (result.Reason == LunaDockEditReason.Discard || text.Length == 0)
            ClearDockDraft();
        else
            dockDraft = edit.Question with { Text = text };

        if (result.Reason == LunaDockEditReason.Pause)
        {
            Pause();
            return;
        }
        if (result.Reason == LunaDockEditReason.Send && result.GameIsForeground && GameWindow.IsForeground(game) &&
            dockDraft is { } draft)
        {
            await SendDockQuestion(draft);
            return;
        }
        UpdateActions();
    }

    private async Task<FollowUpContext?> RememberAnswer(GameAnchor? game, string question, LunaObservation observation,
        AnswerEvidence evidence, CancellationToken token, bool archive)
    {
        var answer = new LunaPriorAnswer(question, observation.Message, evidence.Source);
        if (archive) return new FollowUpContext(game, null, answer, evidence, FromSave: true, Archive: true);
        if (game is null) return null;
        bool fromSave = !string.IsNullOrWhiteSpace(observation.Save);
        LunaCampaignIdentity? campaign = observation.Campaign;
        if (!fromSave) campaign ??= await bridge.ReadCampaignIdentityAsync(game.ProcessId, token);
        EnsureCanContinue(token);
        if (campaign?.ProcessId != game.ProcessId) campaign = null;
        return new FollowUpContext(game, campaign, answer, evidence, fromSave);
    }

    private async Task<LunaCampaignIdentity?> ConfirmCapturedCampaign(GameAnchor? game, LunaCampaignIdentity? original,
        CancellationToken token)
    {
        EnsureCanContinue(token);
        if (game is null || original is null || original.ProcessId != game.ProcessId) return null;
        var current = await bridge.ReadCampaignIdentityAsync(game.ProcessId, token);
        EnsureCanContinue(token);
        return current == original ? original : null;
    }

    private static FollowUpContext? RememberVerifiedAnswer(GameAnchor? game, string question, string message,
        string? evidence, LunaCampaignIdentity? campaign) =>
        game is not null && campaign is not null
            ? new FollowUpContext(game, campaign, new LunaPriorAnswer(question, message, evidence))
            : null;

    private async Task<bool> AnswerContextualIntent(string question, GameAnchor? game, bool speak,
        CancellationToken token, FollowUpContext context, FollowUpIntent intent, bool textOnly)
    {
        PriorCampaignCheck check = await ConfirmFollowUp(context, game, intent, token);
        if (check == PriorCampaignCheck.Rejected) return false;
        if (intent == FollowUpIntent.Source)
        {
            string? evidence = context.Evidence?.Source ?? context.Answer.Source;
            if (string.IsNullOrWhiteSpace(evidence))
            {
                ReportDockError(game, "Do tej odpowiedzi Luna nie ma źródła.", LunaDockAction.EditText, context: context);
                return false;
            }
            string message = "Źródło poprzedniej odpowiedzi: " + evidence + ".";
            if (context.Evidence is not null && context.Answer.Source == "Odpowiedź OpenAI")
                message += " Wyjaśnienie przygotowało OpenAI.";
            SetAnswer(question, message, evidence, context: context, compactSource: context.Evidence?.CompactSource);
            Report("Odpowiedź gotowa.");
            if (speak) SpeakWhenFocused(message, game, token);
            return true;
        }

        bool show = intent == FollowUpIntent.Show && !textOnly && !context.Archive;
        if (LunaLesson.ResolveTopic(context.Evidence?.UiTopic, showInGame: show) is not { } step)
        {
            ReportDockError(game, "Podaj nazwę zakładki lub elementu, który chcesz zobaczyć.", LunaDockAction.EditText,
                context: context);
            return false;
        }

        step = step with { TextOnly = textOnly || context.Archive };
        var origin = new StepOrigin(check == PriorCampaignCheck.Verified ? context.Campaign : null);
        if (step.ShowInGame && !navigator.Paused &&
            !await Navigate(step, game, token, origin))
        {
            if (ReferenceEquals(answerContext, context) && dockError is { } error)
                dockError = error with { Recovery = LunaDockAction.Retry, Context = context };
            return false;
        }

        EnsureCanContinue(token);
        SetLessonAnswer(step, game, question, origin, context);
        if (navigator.Paused && !step.TextOnly) Report("Możesz wznowić prowadzenie przy odpowiedzi.");
        else if (!step.ShowInGame) Report("Odpowiedź gotowa.");
        if (speak) SpeakWhenFocused(step.Explanation, game, token);
        return true;
    }

    private async Task<PriorCampaignCheck> ConfirmFollowUp(FollowUpContext context, GameAnchor? game, FollowUpIntent intent,
        CancellationToken token)
    {
        if (!SameQuestionGame(game, context.Game) || !ReferenceEquals(context, answerContext))
        {
            ReportDockError(game, "Ta odpowiedź dotyczyła innego pytania. Zadaj nowe pytanie.", LunaDockAction.OpenText);
            return PriorCampaignCheck.Rejected;
        }
        if (context.Archive && intent != FollowUpIntent.None)
            return PriorCampaignCheck.SavedMaterial;

        LunaCampaignIdentity? current = context.Game is { } origin
            ? await bridge.ReadCampaignIdentityAsync(origin.ProcessId, token) : null;
        EnsureCanContinue(token);
        if (current is not null && context.Campaign is not null)
        {
            if (current == context.Campaign) return PriorCampaignCheck.Verified;
            ForgetPriorCampaign(game);
            return PriorCampaignCheck.Rejected;
        }
        if (context.FromSave && intent is (FollowUpIntent.Source or FollowUpIntent.Locate))
            return PriorCampaignCheck.SavedMaterial;

        ReportDockError(game, "Nie mogę potwierdzić tej kampanii. Zadaj nowe pytanie z gry.", LunaDockAction.OpenText);
        return PriorCampaignCheck.Rejected;
    }

    private void ForgetPriorCampaign(GameAnchor? game)
    {
        lesson.End();
        lessonGame = null;
        rememberedStepOrigin = lessonOrigin = null;
        ClearSaveChoice();
        SetAnswer("Luna", "Zadaj pytanie o tę kampanię.", null);
        dockAnswerVisible = false;
        ClearDockDraft();
        ReportDockError(game, "Kampania się zmieniła. Zadaj nowe pytanie.", LunaDockAction.Write);
    }

    private static bool CanShowOrigin(StepOrigin? origin) => origin is null || origin.Campaign is not null;

    private static string CompactSource(string sourceName, string? date, string? save, bool saveMatchUnverified)
    {
        if (DateOnly.TryParseExact(date, ["yyyy.M.d", "yyyy.M.dd", "yyyy.MM.d", "yyyy.MM.dd"],
            CultureInfo.InvariantCulture, DateTimeStyles.None, out DateOnly parsed))
            date = parsed.ToString("dd.MM.yyyy", CultureInfo.InvariantCulture);
        string name = sourceName is "live" or "game" or "tongs" ? "Na żywo" : DisplaySource(sourceName, null, null);
        if (string.IsNullOrWhiteSpace(save))
            return string.Join(" · ", new[] { name, date }.Where(part => !string.IsNullOrWhiteSpace(part)));

        string? match = saveMatchUnverified ? "Powiązanie niepotwierdzone" : null;
        return string.Join(" · ", new[] { "Zapis", date, match, Path.GetFileName(save) }
            .Where(part => !string.IsNullOrWhiteSpace(part)));
    }

    private void UpdateLessonProgress()
    {
        lessonProgress = answerStep is { IsTour: true } && lesson.Progress is { } progress
            ? $"{progress.Panel} · krok {progress.Current} z {progress.Total}"
            : null;
        SetLessonProgress(lessonProgress);
    }
}
