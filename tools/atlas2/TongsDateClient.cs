using System.Globalization;
using System.Text.Json;
using static Atlas2.McpJson;

namespace Atlas2;

internal sealed record CampaignDateResult(string? Date, string Message);

internal static class TongsDateClient
{
    private static readonly CampaignDateResult Unavailable = new(null,
        "Nie udało się odczytać daty gry. Uruchom EU4 z dodatkiem Tongs i spróbuj ponownie.");
    internal static async Task<CampaignDateResult> ReadAsync(uint gameProcessId, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "AtlasEU4", "tongs-mcp");
        string interpreter = Path.Combine(folder, "Scripts", "python.exe");
        if (!File.Exists(interpreter))
            return new(null, "Aby odczytać datę gry, skonfiguruj Tongs według instrukcji Atlasu.");

        var start = McpStdioSession.Python(interpreter, folder);
        foreach (string argument in new[] { "-I", "-X", "utf8", "-m", "tongs_mcp" })
            start.ArgumentList.Add(argument);

        using var mcp = new McpStdioSession(() => start, TimeSpan.FromSeconds(10));
        try
        {
            var result = await mcp.CallToolAsync("tongs_state", new { }, token).ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            return ReadResult(result, gameProcessId);
        }
        catch (TimeoutException)
        {
            return new(null, "Odczyt daty gry trwał za długo. Spróbuj ponownie.");
        }
        catch (IOException)
        {
            token.ThrowIfCancellationRequested();
            return Unavailable;
        }
    }

    internal static CampaignDateResult ReadResult(JsonElement result, uint gameProcessId)
    {
        var state = GetProperty(result, "structuredContent");
        var pid = GetProperty(state, "pid");
        if (GetProperty(result, "isError").ValueKind == JsonValueKind.True ||
            GetProperty(state, "ok").ValueKind != JsonValueKind.True ||
            pid.ValueKind != JsonValueKind.Number || !pid.TryGetUInt32(out uint actualPid) || actualPid != gameProcessId)
            return Unavailable;

        var inGame = GetProperty(state, "in_game").ValueKind;
        if (inGame == JsonValueKind.False)
            return new(null, "Otwórz kampanię, a potem zapytaj o datę.");

        return inGame == JsonValueKind.True && ParseDate(GetString(state, "date")) is { } date
            ? new(date.Normalized, $"W grze jest {date.Text} roku.") : Unavailable;
    }

    internal static (string Normalized, string Text)? ParseDate(string? value)
    {
        string[]? parts = value?.Split('.');
        if (parts is not { Length: 3 } ||
            !int.TryParse(parts[0], NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out int year) ||
            !int.TryParse(parts[1], NumberStyles.None, CultureInfo.InvariantCulture, out int month) || month is < 1 or > 12 ||
            !int.TryParse(parts[2], NumberStyles.None, CultureInfo.InvariantCulture, out int day) ||
            day < 1 || day > DateTime.DaysInMonth(2001, month))
            return null;

        // EU4 uses a 365-day calendar and can represent years outside DateOnly's range.
        string monthName = CultureInfo.GetCultureInfo("pl-PL").DateTimeFormat.MonthGenitiveNames[month - 1];
        return (FormattableString.Invariant($"{year}.{month}.{day}"), $"{day} {monthName} {year}");
    }
}
