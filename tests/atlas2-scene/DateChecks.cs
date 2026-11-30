using System.Net;
using System.Net.Http;
using System.Text.Json;
using Atlas2;

internal static class DateChecks
{
    private const string Active = """
        {"structuredContent":{"ok":true,"in_game":true,"date":"1719.3.17","pid":42},"isError":false}
        """;
    private const string Menu = """
        {"structuredContent":{"ok":true,"in_game":false,"date":"1719.3.17","pid":42},"isError":false}
        """;
    private const string DateCall = """
        {
          "status":"completed",
          "output":[
            {"type":"reasoning","id":"rs_test","encrypted_content":"encrypted-test","summary":[]},
            {"type":"function_call","id":"fc_test","name":"read_eu4_campaign_date","call_id":"call_test","arguments":"{}"}
          ]
        }
        """;
    private const string DateAnswer = "W grze jest 17 marca 1719 roku.";

    internal static async Task RunAsync()
    {
        using var active = JsonDocument.Parse(Active);
        using var menu = JsonDocument.Parse(Menu);
        using var toolError = JsonDocument.Parse(Active.Replace("\"isError\":false", "\"isError\":true"));
        using var badDate = JsonDocument.Parse(Active.Replace("1719.3.17", "1720.2.29"));
        const string menuAnswer = "Otwórz kampanię, a potem zapytaj o datę.";
        if (TongsDateClient.ReadResult(active.RootElement, 42) != new CampaignDateResult("1719.3.17", DateAnswer) ||
            TongsDateClient.ReadResult(menu.RootElement, 42) != new CampaignDateResult(null, menuAnswer) ||
            TongsDateClient.ReadResult(active.RootElement, 43).Date is not null ||
            TongsDateClient.ReadResult(toolError.RootElement, 42).Date is not null ||
            TongsDateClient.ReadResult(badDate.RootElement, 42).Date is not null)
            throw new Exception("The MCP date must come from a successful read of the matching active campaign.");

        var handler = new StubResponses(DateCall);
        using var http = new HttpClient(handler);
        int reads = 0;
        var state = active.RootElement;
        var luna = new LunaClient(http, "test", (pid, _) =>
        {
            reads++;
            return Task.FromResult(TongsDateClient.ReadResult(state, pid));
        });
        var guidance = await luna.GuideAsync("Jaka jest data w grze?", [1], 42, default);
        if (guidance.Message != DateAnswer || guidance.Target is not null || reads != 1 || handler.Requests != 2)
            throw new Exception("The date must be read once, confirmed by Luna, and displayed without a target.");

        state = menu.RootElement;
        handler.ExpectedDate = handler.ReplyDate = null;
        guidance = await luna.GuideAsync("Jaka jest data w grze?", [1], 42, default);
        if (guidance.Message != menuAnswer || guidance.Target is not null || reads != 2 || handler.Requests != 4)
            throw new Exception("A date should not be available from the main menu.");

        handler.ReplyDate = "1719.3.17";
        try
        {
            await luna.GuideAsync("Jaka jest data w grze?", [1], 42, default);
            throw new Exception("A date not returned by Tongs was accepted.");
        }
        catch (InvalidOperationException) when (reads == 3 && handler.Requests == 6) { }

        handler.Response = """
            {"status":"completed","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"{\"message\":\"Najedź na monetę.\",\"target\":{\"x\":0.1,\"y\":0.1,\"width\":0.1,\"height\":0.1}}"}]}]}
            """;
        guidance = await luna.GuideAsync("Co teraz?", [1], 42, default);
        if (guidance.Target is null || reads != 3 || handler.Requests != 7)
            throw new Exception("Treasury guidance should still work without a local tool call.");

        handler.Response = DateCall.Replace("read_eu4_campaign_date", "tongs_key");
        try
        {
            await luna.GuideAsync("Naciśnij spację.", [1], 42, default);
            throw new Exception("An undeclared tool was accepted.");
        }
        catch (InvalidOperationException) when (reads == 3 && handler.Requests == 8) { }

        using var discussionHttp = new HttpClient(new StubDiscussion());
        var discussion = new LunaClient(discussionHttp, "test", (_, _) => throw new Exception("Discussion called Tongs."));
        guidance = await discussion.DiscussAsync("Jak działa handel w Anglii?", null, null,
            "Pytanie dotyczy węzła Kanał La Manche.", default);
        if (guidance.Message != "Sprawdź udział w sile handlowej w Kanale La Manche." || guidance.Target is not null)
            throw new Exception("Text-only discussion must return general guidance without a screen target.");

        _ = await discussion.DiscussAsync("Co składa się na tę kwotę?", [1], 42, "Bieżące wskazanie.", default,
            new LunaPriorAnswer("Ile wydaję na utrzymanie armii?", "3,75 dukatów / mies. " + new string('x', 2_000),
                "Zapis Moja kampania.eu4 · 1492.2.6"));

        Console.WriteLine("OK: date tool, current game, main menu, mismatched process, bad date, and tool-free text discussion.");
    }

    private sealed class StubResponses(string response) : HttpMessageHandler
    {
        public string Response { get; set; } = response;
        public string? ExpectedDate { get; set; } = "1719.3.17";
        public string? ReplyDate { get; set; } = "1719.3.17";
        public int Requests { get; private set; }

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            Requests++;
            using var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(token));
            var root = body.RootElement;
            if (request.RequestUri?.AbsolutePath != "/v1/responses" || root.GetProperty("model").GetString() != "gpt-6-luna" ||
                root.GetProperty("store").GetBoolean() || root.TryGetProperty("previous_response_id", out _))
                throw new Exception("Both requests must reach Luna without relying on a stored response.");

            if (root.TryGetProperty("tools", out var tools))
            {
                if (tools.GetArrayLength() != 1 || tools[0].GetProperty("name").GetString() != "read_eu4_campaign_date" ||
                    tools[0].GetProperty("parameters").GetProperty("properties").EnumerateObject().Any() ||
                    !root.GetProperty("include").EnumerateArray().Any(item => item.GetString() == "reasoning.encrypted_content"))
                    throw new Exception("The request must expose only the no-argument date tool.");
                return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(Response) };
            }

            var input = root.GetProperty("input");
            if (input.GetArrayLength() != 4 || input[0].GetProperty("content").GetString() != "Jaka jest data w grze?" ||
                input[1].GetProperty("type").GetString() != "reasoning" ||
                input[1].GetProperty("encrypted_content").GetString() != "encrypted-test" ||
                input[2].GetProperty("type").GetString() != "function_call" || input[2].GetProperty("id").GetString() != "fc_test" ||
                input[3].GetProperty("type").GetString() != "function_call_output" ||
                input[2].GetProperty("call_id").GetString() != "call_test" || input[3].GetProperty("call_id").GetString() != "call_test")
                throw new Exception("The follow-up must contain the question text and its matched call and result.");

            using var toolResult = JsonDocument.Parse(input[3].GetProperty("output").GetString()!);
            if (toolResult.RootElement.EnumerateObject().Count() != 1 ||
                toolResult.RootElement.GetProperty("date").GetString() != ExpectedDate)
                throw new Exception("Only the verified campaign date or null may be sent from Tongs.");

            var dateText = JsonSerializer.Serialize(new { date = ReplyDate });
            var output = new { type = "output_text", text = dateText };
            var message = new { type = "message", role = "assistant", content = new[] { output } };
            var responseBody = JsonSerializer.Serialize(new { status = "completed", output = new[] { message } });
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(responseBody) };
        }
    }

    private sealed class StubDiscussion : HttpMessageHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            using var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(token));
            var root = body.RootElement;
            var parts = root.GetProperty("input")[0].GetProperty("content");
            if (root.TryGetProperty("tools", out _) || root.GetProperty("store").GetBoolean() ||
                root.TryGetProperty("previous_response_id", out _) || root.GetProperty("input").GetArrayLength() != 1)
                throw new Exception("Discussion must be stateless and provide no tool calls.");
            string Text(int index) => parts[index].GetProperty("text").GetString()!;
            if (Text(0) == "Co składa się na tę kwotę?")
            {
                if (parts.GetArrayLength() != 4 || !Text(1).EndsWith("Bieżące wskazanie.") ||
                    parts[3].GetProperty("type").GetString() != "input_image")
                    throw new Exception("Current question and point must remain separate from the previous answer.");
                string context = Text(2);
                using var prior = JsonDocument.Parse(context[(context.IndexOf('\n') + 1)..]);
                var previous = prior.RootElement;
                if (previous.GetProperty("pytanie").GetString() != "Ile wydaję na utrzymanie armii?" ||
                    previous.GetProperty("odpowiedz").GetString() is not { Length: 1_201 } answer ||
                    !answer.StartsWith("3,75 dukatów / mies.") ||
                    previous.GetProperty("zrodlo").GetString() != "Zapis Moja kampania.eu4 · 1492.2.6")
                    throw new Exception("Follow-up must send only the bounded text and source of the prior answer.");
            }
            else if (parts.GetArrayLength() != 2 ||
                parts.EnumerateArray().Any(part => part.GetProperty("type").GetString() != "input_text") ||
                Text(0) != "Jak działa handel w Anglii?" || !Text(1).EndsWith("Pytanie dotyczy węzła Kanał La Manche."))
            {
                throw new Exception("Discussion must send only the question and the optional supplied context when no image is provided.");
            }

            const string response = """
                {"status":"completed","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"{\"message\":\"Sprawdź udział w sile handlowej w Kanale La Manche.\",\"target\":{\"x\":0.1,\"y\":0.1,\"width\":0.1,\"height\":0.1}}"}]}]}
                """;
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(response) };
        }
    }
}
