using Atlas2;

internal static class BridgeChecks
{
    internal static async Task RunAsync()
    {
        using var bridge = new CampaignBridge(new McpStdioSession(StartFixture, TimeSpan.FromSeconds(3)), TimeSpan.FromSeconds(3));
        var response = await bridge.AnswerAsync("Jaka jest data?", 42, "Ładny zapis.eu4", default);
        if (response != new LunaObservation(true, true, "Jest 17 marca 1719 roku.", "save", "1719.3.17", "Ładny zapis.eu4"))
            throw new Exception("Luna must preserve the local source, original arguments, game date and save name.");

        if (await CallCount() != 2)
            throw new Exception("MCP must reuse its process across requests.");

        if (await bridge.ReadSituationAsync(42, default) is not null || await CallCount() != 4)
            throw new Exception("A well-formed MCP error for an optional read must keep the same backend running.");

        const string comparison = "Porównaj autosave.eu4 i autosave.eu4";
        var first = await bridge.AnswerAsync(comparison, null, null, default, archiveOnly: true);
        if (first is not { Handled: true, Available: false, BackendUnavailable: false, SaveChoice: { Slot: "first" } firstChoice } ||
            firstChoice.Options.Count != 2 || firstChoice.Options[0] != new SaveChoiceOption(new("autosave.eu4", 0), "«autosave.eu4» (17 marca 1719) — Steam"))
            throw new Exception("Duplicate save names must retain their exact option and display label across MCP.");

        var selections = new Dictionary<string, SaveSelection> { ["first"] = firstChoice.Options[0].Selection };
        var second = await bridge.AnswerAsync(comparison, null, null, default, selections, archiveOnly: true);
        if (second.SaveChoice is not { Slot: "second" } secondChoice ||
            secondChoice.Options.Count != 2 || secondChoice.Options[1].Selection != new SaveSelection("autosave.eu4", 2))
            throw new Exception("The second copy must be selectable independently of the first.");

        selections["second"] = secondChoice.Options[1].Selection;
        var compared = await bridge.AnswerAsync(comparison, null, null, default, selections, archiveOnly: true);
        if (compared is not { Available: true, SaveChoice: null, BackendUnavailable: false, Message: "Porównanie 1719.3.17 i 1725.8.10." })
            throw new Exception("Both selections for the original comparison must be sent as compound arguments.");

        await CheckLocalFailure("Nieczytelny wybór");

        var cost = await bridge.AnswerAsync("Ile wydaję na utrzymanie armii?", 42, null, default);
        var current = await bridge.ReadCampaignIdentityAsync(42, default);
        if (cost is not { Headline: "3,75 duk. / mies.", Summary: "Utrzymanie armii w bieżącym miesiącu.",
                UiTopic: "army_maintenance", BeyondFog: false, SaveMatchUnverified: false } ||
            cost.Campaign != current || current != new LunaCampaignIdentity(42, 100, 7))
            throw new Exception("Luna must retain typed answer details and verify the current campaign identity.");
        if (await bridge.ReadCampaignIdentityAsync(99, default) is not null)
            throw new Exception("Another process must not supply this campaign identity.");

        var point = new Point(15, 63);
        if (await bridge.IdentifyAsync(42, point, default) != "prowincja Żmudź" ||
            await bridge.IdentifyAsync(77, point, default) is not null ||
            await bridge.IdentifyAsync(42, new Point(15, 62), default) is not null)
            throw new Exception("Cursor context must expose only a province name at the saved point in the matching process.");

        await SetCursor(new { pointer = "tongs" });
        if (await bridge.IdentifyAsync(42, point, default) is not null)
            throw new Exception("A Tongs cursor must not be confused with the player's pointer.");

        await SetCursor(new { pointer = "mouse", session = 23, widget = "topbar/player_shield" });
        if (await bridge.IdentifyAsync(42, point, default) is not null)
            throw new Exception("A changed game session must invalidate the cursor reading.");

        await SetCursor(new { session = 7 });
        if (await bridge.IdentifyAsync(42, point, default) != "herb twojego państwa")
            throw new Exception("A recognized widget must take precedence over the map behind it.");

        await SetCursor(new { widget = (string?)null, unit = new { name = "HIDDEN" } });
        if (await bridge.IdentifyAsync(42, point, default) is not null)
            throw new Exception("Unverified units must not be exposed or mistaken for a province.");

        await bridge.CallAsync("eu4_luna_navigation_probe", new { session = 8 }, default);
        if (await bridge.ReadCampaignIdentityAsync(42, default) is not { Session: 8 } changed || changed == current)
            throw new Exception("Loading a campaign in the same process must change the read identity.");

        try
        {
            await bridge.CallAsync("tongs_key", new { }, default);
            throw new Exception("An input tool was allowed by the bridge.");
        }
        catch (ArgumentException) { }

        await CheckLocalFailure("Przerwany odczyt");
        if (await CallCount() != 1)
            throw new Exception("The local MCP must restart on the next call after an interrupted response.");

        using (var cancel = new CancellationTokenSource(TimeSpan.FromMilliseconds(200)))
        {
            try
            {
                await bridge.CallAsync("eu4_luna_navigation_probe", new { hang = true }, cancel.Token);
                throw new Exception("Cancellation must interrupt a pending MCP read.");
            }
            catch (OperationCanceledException) when (cancel.IsCancellationRequested) { }
        }
        if (await CallCount() != 1)
            throw new Exception("MCP must recover from a cancelled request.");

        await CheckLocalFailure("Brak odpowiedzi");
        if (await CallCount() != 1)
            throw new Exception("MCP must recover from a request timeout.");

        Console.WriteLine("OK: offline MCP stdio, read allowlist, cursor checks, cancellation, timeout and restart.");
        async Task<int> CallCount() => (await bridge.CallAsync("eu4_luna_navigation_probe", new { }, default))
            .GetProperty("calls").GetInt32();
        Task SetCursor(object cursor) => bridge.CallAsync("eu4_luna_navigation_probe", new { cursor }, default);
        async Task CheckLocalFailure(string question)
        {
            var failure = await bridge.AnswerAsync(question, null, null, default);
            if (!failure.Handled || failure.Available || !failure.BackendUnavailable || failure.Source != "unavailable" || failure.Message.Length == 0)
                throw new Exception("Local transport failures must be distinguishable from unavailable campaign data.");
        }
    }

    private static System.Diagnostics.ProcessStartInfo StartFixture()
    {
        var interpreter = Environment.GetEnvironmentVariable("ATLAS_EU4_PYTHON") ?? "python.exe";
        var start = McpStdioSession.Python(interpreter, AppContext.BaseDirectory);
        foreach (string argument in new[] { "-I", "-X", "utf8", "-u", "bridge_fixture.py" })
            start.ArgumentList.Add(argument);
        start.Environment["OPENAI_API_KEY"] = "test-must-not-reach-peer";
        return start;
    }
}
