using System.Net;
using System.Text.Json;
using Atlas2;

internal static class WebSearchChecks
{
    private const string Question = "Wyszukaj w internecie zasady agresywnej ekspansji.";
    private const string Source = "https://eu4.paradoxwikis.com/Aggressive_expansion";

    internal static async Task RunAsync()
    {
        using var http = new HttpClient(new SearchService());
        var client = new LunaClient(http, "test-key");
        var answer = await client.SearchAsync(Question, default);
        if (answer.Message != "Zasada EU4. Sprawdź wersję." ||
            !answer.LinkedMessage.Contains($"Zasada EU4. {Source}  Sprawdź wersję.") ||
            !answer.Links.SetEquals([Source]))
            throw new Exception("Only a valid web annotation should turn into a source link at the cited text.");

        try
        {
            await client.SearchAsync("Wyszukaj brak źródeł.", default);
            throw new Exception("An answer without cited web sources must not be presented as a verified search.");
        }
        catch (InvalidOperationException error) when (error.Message.Contains("nie zwróciło źródeł")) { }
        if (!LunaLesson.IsWebSearchRequest(Question) ||
            !LunaLesson.IsWebSearchRequest("Luna, czy możesz sprawdzić w sieci tę regułę?") ||
            LunaLesson.IsWebSearchRequest("Sprawdź, ile mam w skarbcu."))
            throw new Exception("Only an explicit request to search should take the web path.");
        Console.WriteLine("OK: opt-in web search sends only the question and returns validated inline sources.");
    }

    private sealed class SearchService : HttpMessageHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            using var document = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(token));
            var input = document.RootElement;
            if (request.RequestUri?.AbsoluteUri != "https://api.openai.com/v1/responses" ||
                input.GetProperty("store").GetBoolean() ||
                input.GetProperty("tools")[0].GetProperty("type").GetString() != "web_search" ||
                input.GetProperty("tool_choice").GetString() != "required")
                throw new Exception("Web search must use the dedicated stateless tool request.");
            const string text = "Zasada EU4. Sprawdź wersję.";
            var annotations = input.GetProperty("input").GetString() == Question ? new[]
            {
                new { type = "url_citation", url = Source, end_index = "Zasada EU4.".Length },
                new { type = "url_citation", url = Source, end_index = text.Length },
                new { type = "url_citation", url = "file:///C:/test.txt", end_index = text.Length }
            } : [];
            var response = new
            {
                status = "completed",
                output = new object[]
                {
                    new { type = "web_search_call", status = "completed" },
                    new { type = "message", role = "assistant", content = new[] { new { type = "output_text", text, annotations } } }
                }
            };
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(JsonSerializer.Serialize(response)) };
        }
    }
}
