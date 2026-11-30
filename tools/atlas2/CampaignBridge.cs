using System.Diagnostics;
using System.Drawing;
using System.Text.Json;
using static Atlas2.McpJson;

namespace Atlas2;

internal sealed record LunaObservation(bool Handled, bool Available, string Message, string Source,
    string? GameDate, string? Save)
{
    internal string? Headline { get; init; }
    internal string? Summary { get; init; }
    internal string? UiTopic { get; init; }
    internal LunaCampaignIdentity? Campaign { get; init; }
    internal bool BeyondFog { get; init; }
    internal bool SaveMatchUnverified { get; init; }
    internal bool BackendUnavailable { get; init; }
    internal bool LimitedRead { get; init; }
    internal SaveChoicePrompt? SaveChoice { get; init; }
}

internal sealed record LunaCampaignIdentity(ulong ProcessId, ulong Started, ulong Session);

internal sealed class CampaignBridge : IDisposable
{
    private const string AnswerTool = "eu4_luna_answer";
    private const string SituationTool = "eu4_luna_situation";
    private const string NavigationTool = "eu4_luna_navigation_probe";
    private const string StateTool = "tongs_state";
    private const string CursorTool = "tongs_cursor";
    private static readonly string LocalAtlas = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AtlasEU4");
    private readonly McpStdioSession session;
    private readonly TimeSpan answerTimeout;

    // A comparison can decode two Ironman saves, each with its own 40-second limit.
    internal CampaignBridge() : this(new McpStdioSession(CreateStartInfo, TimeSpan.FromSeconds(15)), TimeSpan.FromSeconds(100)) { }

    internal CampaignBridge(McpStdioSession session, TimeSpan answerTimeout)
    {
        this.session = session;
        this.answerTimeout = answerTimeout;
    }

    internal async Task<JsonElement> CallAsync(string name, object arguments, CancellationToken token)
    {
        if (name is not (AnswerTool or SituationTool or NavigationTool or StateTool or CursorTool))
            throw new ArgumentException("Narzędzie nie jest dostępne dla Luny.", nameof(name));

        var result = await session.CallToolAsync(name, arguments, token, name == AnswerTool ? answerTimeout : null)
            .ConfigureAwait(false);
        var payload = GetProperty(result, "structuredContent");
        if (payload.ValueKind != JsonValueKind.Object || GetProperty(result, "isError").ValueKind == JsonValueKind.True)
            throw new IOException("Lokalny serwer kampanii nie zwrócił danych.");
        return payload;
    }

    internal async Task<LunaObservation> AnswerAsync(string question, uint? expectedPid, string? save,
        CancellationToken token, IReadOnlyDictionary<string, SaveSelection>? selections = null, bool archiveOnly = false)
    {
        var arguments = new Dictionary<string, object> { ["question"] = question };
        if (expectedPid is { } pid)
            arguments["expected_pid"] = pid;
        if (!string.IsNullOrWhiteSpace(save))
            arguments["save"] = save;
        if (archiveOnly)
            arguments["archive_only"] = true;
        if (selections is { Count: > 0 })
            arguments["selections"] = selections.ToDictionary(option => option.Key,
                option => new { save = option.Value.Save, root_index = option.Value.RootIndex });

        try
        {
            var answer = await CallAsync(AnswerTool, arguments, token).ConfigureAwait(false);
            var handled = GetProperty(answer, "handled");
            var available = GetProperty(answer, "available");
            if (handled.ValueKind is not (JsonValueKind.True or JsonValueKind.False) ||
                available.ValueKind is not (JsonValueKind.True or JsonValueKind.False) ||
                GetString(answer, "message") is not { } message || GetString(answer, "source") is not { } source)
                throw new IOException("Lokalny serwer kampanii zwrócił nieczytelną odpowiedź.");

            return new(handled.GetBoolean(), available.GetBoolean(), message, source,
                GetString(answer, "game_date"), GetString(answer, "save"))
            {
                Headline = GetString(answer, "headline"),
                Summary = GetString(answer, "summary"),
                UiTopic = GetString(answer, "ui_topic"),
                Campaign = ReadSession(GetProperty(answer, "identity")),
                BeyondFog = GetProperty(answer, "beyond_fog").ValueKind == JsonValueKind.True,
                LimitedRead = GetString(answer, "error_code") is "unit_region_unavailable" or "country_selection_required",
                SaveMatchUnverified = GetProperty(answer, "save_match_unverified").ValueKind == JsonValueKind.True,
                SaveChoice = ReadSaveChoice(GetProperty(answer, "save_choice"))
            };
        }
        catch (Exception error) when (error is IOException or TimeoutException)
        {
            token.ThrowIfCancellationRequested();
            return new(true, false, error.Message, "unavailable", null, null) { BackendUnavailable = true };
        }
    }

    private static SaveChoicePrompt? ReadSaveChoice(JsonElement choice)
    {
        if (choice.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null)
            return null;

        var slot = GetString(choice, "slot");
        var options = GetProperty(choice, "options");
        if (slot is not ("save" or "first" or "second") || options.ValueKind != JsonValueKind.Array || options.GetArrayLength() == 0)
            throw new IOException("Luna nie mogła odczytać listy zapisów. Spróbuj ponownie.");

        var choices = new List<SaveChoiceOption>();
        foreach (var option in options.EnumerateArray())
        {
            var save = GetString(option, "save");
            var label = GetString(option, "label");
            var rootIndex = ReadInt32(option, "root_index");
            if (string.IsNullOrWhiteSpace(save) || string.IsNullOrWhiteSpace(label) || rootIndex is null or < 0)
                throw new IOException("Luna nie mogła odczytać listy zapisów. Spróbuj ponownie.");
            var gameDate = GetString(option, "game_date");
            string prefix = $"«{save}» ({gameDate})";
            if (label.StartsWith(prefix, StringComparison.Ordinal) && TongsDateClient.ParseDate(gameDate) is { } date)
                label = $"«{save}» ({date.Text})" + label[prefix.Length..];
            choices.Add(new(new(save, rootIndex.Value), label));
        }
        return new(slot, choices);
    }

    internal async Task<LunaSituation?> ReadSituationAsync(uint pid, CancellationToken token)
    {
        try
        {
            var reply = await CallAsync(SituationTool, new { expected_pid = pid }, token).ConfigureAwait(false);
            var facts = GetProperty(reply, "facts");
            if (GetProperty(reply, "available").ValueKind != JsonValueKind.True || GetString(reply, "source") != "live" ||
                ReadSession(GetProperty(reply, "identity")) is not { } identity || identity.ProcessId != pid ||
                facts.ValueKind != JsonValueKind.Object || GetString(facts, "kraj") is not { Length: > 0 } country ||
                GetString(facts, "data") is not { Length: > 0 } date)
                return null;
            string json = facts.GetRawText();
            if (json.Length > 3000) return null;
            return new(identity, date, country, GetProperty(facts, "pauza").ValueKind == JsonValueKind.True,
                GetString(facts, "stolica"), GetString(facts, "skarbiec_na_pasku"),
                GetString(facts, "bilans_miesieczny_w_otwartym_panelu"), json);
        }
        catch (Exception error) when (error is IOException or TimeoutException)
        {
            token.ThrowIfCancellationRequested();
            return null;
        }
    }

    internal async Task<LunaCampaignIdentity?> ReadCampaignIdentityAsync(uint pid, CancellationToken token)
    {
        try
        {
            var state = await CallAsync(StateTool, new { }, token).ConfigureAwait(false);
            return IsLive(state) && GetProperty(state, "in_game").ValueKind == JsonValueKind.True &&
                ReadSession(state) is { } identity && identity.ProcessId == pid ? identity : null;
        }
        catch (Exception error) when (error is IOException or TimeoutException)
        {
            token.ThrowIfCancellationRequested();
            return null;
        }
    }

    internal async Task<string?> IdentifyAsync(uint pid, Point clientPoint, CancellationToken token)
    {
        try
        {
            var state = await CallAsync(StateTool, new { }, token).ConfigureAwait(false);
            if (!IsLive(state) || GetProperty(state, "in_game").ValueKind != JsonValueKind.True ||
                ReadSession(state) is not { } identity || identity.ProcessId != pid)
                return null;

            var cursor = await CallAsync(CursorTool, new { timeout = 1 }, token).ConfigureAwait(false);
            var point = GetProperty(cursor, "point");
            if (!IsLive(cursor) || ReadSession(cursor) != identity || GetString(cursor, "pointer") != "mouse" ||
                GetProperty(cursor, "inside").ValueKind != JsonValueKind.True ||
                ReadInt32(point, "x") != clientPoint.X || ReadInt32(point, "y") != clientPoint.Y)
                return null;

            var widget = GetProperty(cursor, "widget");
            if (widget.ValueKind == JsonValueKind.String)
                return widget.GetString() switch
                {
                    "topbar/text_gold" => "skarb państwa na górnym pasku",
                    "topbar/player_shield" => "herb twojego państwa",
                    "countryeconomyview/take_loan" => "przycisk zaciągnięcia pożyczki",
                    "countryeconomyview/repay_loan" => "przycisk spłaty pożyczki",
                    _ => null
                };

            if (widget.ValueKind != JsonValueKind.Null ||
                GetProperty(cursor, "over_map").ValueKind != JsonValueKind.True ||
                GetProperty(cursor, "unit").ValueKind != JsonValueKind.Null)
                return null;

            var province = GetProperty(cursor, "province");
            string? name = GetString(province, "name");
            return PositiveNumber(province, "id") is not null && name is { Length: > 0 and <= 80 } &&
                !string.IsNullOrWhiteSpace(name) && !name.Any(char.IsControl) ? $"prowincja {name.Trim()}" : null;
        }
        catch (Exception error) when (error is IOException or TimeoutException)
        {
            token.ThrowIfCancellationRequested();
            return null;
        }
    }

    private static bool IsLive(JsonElement state) =>
        GetProperty(state, "available").ValueKind == JsonValueKind.True &&
        GetProperty(state, "ok").ValueKind == JsonValueKind.True;

    private static LunaCampaignIdentity? ReadSession(JsonElement state) =>
        PositiveNumber(state, "pid") is { } pid && PositiveNumber(state, "process_start_ms") is { } start &&
        PositiveNumber(state, "session") is { } session ? new(pid, start, session) : null;

    private static ulong? PositiveNumber(JsonElement parent, string key) =>
        GetProperty(parent, key) is { ValueKind: JsonValueKind.Number } field && field.TryGetUInt64(out var value) &&
        value > 0 ? value : null;

    private static int? ReadInt32(JsonElement parent, string key) =>
        GetProperty(parent, key) is { ValueKind: JsonValueKind.Number } field && field.TryGetInt32(out var value) ? value : null;

    private static ProcessStartInfo CreateStartInfo()
    {
        string app = AppContext.BaseDirectory;
        string python = ConfiguredPath("ATLAS_EU4_PYTHON") ?? Path.Combine(LocalAtlas, "tongs-mcp", "Scripts", "python.exe");
        string bundledServer = Path.Combine(app, "sources", "eu4", "advisor", "server.py");
        string server = ConfiguredPath("ATLAS_EU4_ADVISOR_SERVER") ?? FindFile(bundledServer,
            Path.Combine(LocalAtlas, "sources", "eu4", "advisor", "server.py")) ?? bundledServer;
        var start = McpStdioSession.Python(python, Path.GetDirectoryName(server)!);
        McpStdioSession.AddAdvisorScript(start, server);

        string? db = ConfiguredPath("ATLAS_EU4_MECHANICS_DB") ?? FindFile(
            Path.Combine(app, "knowledge.sqlite3"), Path.Combine(LocalAtlas, "knowledge.sqlite3"),
            FindRepositoryFile(Path.Combine("outputs", "eu4-gameplay", "mechanics", "knowledge.sqlite3")));
        string? rakaly = ConfiguredPath("ATLAS_EU4_RAKALY") ?? FindFile(
            Path.Combine(app, "rakaly.exe"), Path.Combine(LocalAtlas, "tools", "rakaly", "rakaly.exe"),
            FindRepositoryFile(Path.Combine(".eu4", "tools", "rakaly", "rakaly.exe")));

        foreach (var (option, value) in new[] { ("--db", db), ("--rakaly", rakaly),
            ("--game-dir", ConfiguredPath("ATLAS_EU4_GAME_DIR")), ("--save-dir", ConfiguredPath("ATLAS_EU4_SAVE_DIR")) })
        {
            if (value is null)
                continue;
            start.ArgumentList.Add(option);
            start.ArgumentList.Add(value);
        }
        return start;
    }

    private static string? ConfiguredPath(string variable) =>
        Environment.GetEnvironmentVariable(variable) is { Length: > 0 } path
            ? Path.GetFullPath(Environment.ExpandEnvironmentVariables(path), AppContext.BaseDirectory) : null;

    private static string? FindFile(params string?[] paths) => paths.FirstOrDefault(File.Exists);

    private static string? FindRepositoryFile(string relativePath)
    {
        for (var root = new DirectoryInfo(AppContext.BaseDirectory); root is not null; root = root.Parent)
        {
            string nestedCheckout = Path.Combine(root.FullName, "atlas-eu4");
            bool direct = IsCheckout(root.FullName);
            bool nested = IsCheckout(nestedCheckout);
            if (!direct && !nested)
                continue;

            if (FindFile(Path.Combine(root.FullName, relativePath), nested ? Path.Combine(nestedCheckout, relativePath) : null)
                is { } candidate)
                return candidate;
        }
        return null;
    }

    private static bool IsCheckout(string root) => File.Exists(Path.Combine(root, "tools", "atlas2", "Atlas2.csproj"));

    public void Dispose() => session.Dispose();
}
