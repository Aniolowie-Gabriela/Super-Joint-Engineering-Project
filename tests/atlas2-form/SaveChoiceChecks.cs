namespace Atlas2;

internal sealed partial class CoachForm
{
    internal void VerifySaveChoices()
    {
        _ = Handle;
        watch.Stop();
        allowConversation = true;
        var game = new GameAnchor(91, 700, new Rectangle(120, 50, 2400, 1200), null);
        GameWindow.CurrentFrame = null;
        const string question = "Porównaj autosave.eu4 i autosave.eu4";
        var steam = new SaveChoiceOption(new("autosave.eu4", 0), "«autosave.eu4» (17 marca 1719) — POL, Steam");
        var documents = new SaveChoiceOption(new("autosave.eu4", 2), "«autosave.eu4» (10 sierpnia 1725) — POL, Dokumenty");
        var backup = new SaveChoiceOption(new("autosave.eu4", 4), "«autosave.eu4» (10 czerwca 1724) — POL, Kopie");
        var options = new[] { steam, documents };
        LunaObservation Prompt(string slot, IReadOnlyList<SaveChoiceOption> offered, string hint = "Wybierz zapis.") =>
            new(true, false, hint, "unavailable", null, null) { SaveChoice = new(slot, offered) };

        bool deleted = false;
        int calls = 0;
        bridge.Answer = (asked, _, decisions) =>
        {
            calls++;
            if (asked != question)
                return new(true, true, "Nowa odpowiedź Luny.", "save", "1444.11.11", "trening.eu4");
            if (decisions?.ContainsKey("first") != true)
                return Prompt("first", options);
            if (decisions?.GetValueOrDefault("second") == documents.Selection && deleted)
                return Prompt("second", [backup], "Wybranego pliku nie ma już w tym folderze. Wybierz zapis ponownie.");
            if (decisions?.ContainsKey("second") != true)
                return Prompt("second", options);
            return new(true, true, "Porównanie gotowe.", "save", null, null);
        };

        try
        {
            EnterGame(game);
            OpenConversation(game, rememberPointer: false);
            Submit(question);
            Check(calls == 1 && saveChoiceOptions.Controls.Count == 2 && topic.Text.Contains("pierwszy") &&
                Choice(0).Text == "1. " + steam.Label && Choice(1).Text == "2. " + documents.Label,
                "the original local response presents both autosave copies in the existing window");
            Check(Choice(0).TextAlign == ContentAlignment.MiddleLeft && Choice(1).AccessibleName is not "root_index",
                "save options are readable controls, with the source folder in the visible label");

            RaiseClick(Choice(0));
            Check(calls == 2 && bridge.LastQuestion == question && topic.Text.Contains("drugi") &&
                bridge.LastSelections is { Count: 1 } first && first.GetValueOrDefault("first") == steam.Selection,
                "one click repeats the original question with the first exact copy");

            deleted = true;
            RaiseClick(Choice(1));
            Check(calls == 3 && bridge.LastSelections?.GetValueOrDefault("second") == documents.Selection &&
                saveChoiceOptions.Controls.Count == 1 && status.Text.Contains("pliku nie ma"),
                "a deleted save updates the choice instead of silently reading another copy");
            RaiseClick(Choice(0));
            Check(calls == 4 && bridge.LastSelections is { Count: 2 } both &&
                both.GetValueOrDefault("first") == steam.Selection && both.GetValueOrDefault("second") == backup.Selection &&
                saveChoiceOptions.Controls.Count == 0 && answerBox.Text.Contains("Porównanie gotowe"),
                "choosing again replaces only the affected copy and returns to the answer");

            Submit(question);
            Check(calls == 5 && bridge.LastSelections is null or { Count: 0 } && saveChoiceOptions.Controls.Count == 2,
                "a new turn starts without choices from the previous answer");
            RaiseClick(saveChoicePanel.Controls.OfType<Button>().Single());
            Check(calls == 5 && saveChoiceOptions.Controls.Count == 0, "the cancel button ends the pending selection");

            Submit(question);
            Submit("Jaka jest data?");
            Check(calls == 7 && bridge.LastSelections is null or { Count: 0 } &&
                saveChoiceOptions.Controls.Count == 0 && answerBox.Text.Contains("Nowa odpowiedź"),
                "a new question dismisses the old options and does not reuse a copy");

            EnterGame(game);
            SendInline(game, LunaDockAction.Write, question);
            Check(calls == 8 && saveChoiceOptions.Controls.Count == 2 && dock.State.Primary == LunaDockAction.ChooseSave,
                "the in-game turn presents a route to the same save choices");
            int opened = conversationsOpened;
            dock.ClickOnDock(LunaDockAction.ChooseSave);
            Check(conversationsOpened == opened + 1 && calls == 8 && saveChoiceOptions.Controls.Count == 2,
                "the in-game action opens the existing choices without sending another request");
            Message key = Message.Create(Handle, 0, 0, 0);
            Check(ProcessCmdKey(ref key, Keys.F9) && navigator.Paused && saveChoiceOptions.Controls.Count == 2,
                "F9 pauses gameplay guidance while preserving the local choice");
            RaiseClick(Choice(0));
            Check(calls == 9 && navigator.Paused && saveChoiceOptions.Controls.Count == 2,
                "the conversation can complete the choice while the game remains paused");
            RaiseClick(saveChoicePanel.Controls.OfType<Button>().Single());

            Submit(question);
            Submit("wybieram 2");
            Check(calls == 11 && bridge.LastQuestion == question && bridge.LastSelections?.GetValueOrDefault("first") == documents.Selection,
                "typing an option number uses the same choice and resends the original question");
            RaiseClick(saveChoicePanel.Controls.OfType<Button>().Single());

            deleted = false;
            Submit(question);
            RaiseClick(Choice(0));
            RaiseClick(Choice(1));
            Check(calls == 14 && bridge.LastSelections is { Count: 2 } originals &&
                originals.GetValueOrDefault("first") == steam.Selection && originals.GetValueOrDefault("second") == documents.Selection &&
                saveChoiceOptions.Controls.Count == 0 && answerBox.Text.Contains("Porównanie gotowe"),
                "two clicks compare the chosen Steam and Documents copies");
            ResumeLesson();
            EnterGame(game);
        }
        finally
        {
            bridge.Answer = null;
        }

        Button Choice(int index) => (Button)saveChoiceOptions.Controls[index];
        void Submit(string text)
        {
            questionBox.Text = text;
            RaiseClick(ask);
        }
    }
}
