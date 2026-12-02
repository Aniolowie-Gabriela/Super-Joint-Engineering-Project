using System.ComponentModel;
using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace Atlas2;

internal sealed class CampaignBackendStartException(string message) : IOException(message);
internal sealed class CampaignRequestException() : IOException("Serwer kampanii odrzucił odczyt. Jeśli problem wraca, zaktualizuj Lunę.");

// One outstanding request at a time. Discard the stream after an interrupted request.
internal sealed class McpStdioSession(Func<ProcessStartInfo> configure, TimeSpan requestTimeout) : IDisposable
{
    private const string ProtocolVersion = "2025-11-25";
    private const string MissingScript = "Brakuje skryptu lokalnego serwera kampanii. Rozpakuj pełną paczkę Atlasu lub popraw ścieżkę ATLAS_EU4_ADVISOR_SERVER.";
    private const string PythonSetup = "Przygotuj środowisko Tongs MCP według instrukcji Atlasu lub wskaż właściwy interpreter przez ATLAS_EU4_PYTHON.";
    private const string AdvisorBootstrap = """
        import pathlib, runpy, sys
        script = pathlib.Path(sys.argv.pop(1))
        if not script.is_file():
            sys.exit('atlas-advisor:missing-script')
        sys.path.insert(0, str(script.parent))
        try:
            runpy.run_path(str(script), run_name='__main__')
        except ModuleNotFoundError:
            sys.exit('atlas-advisor:missing-dependency')
        """;
    private readonly SemaphoreSlim requests = new(1);
    private readonly object lifecycle = new();
    private Process? process;
    private bool disposed;
    private int requestId;

    internal static ProcessStartInfo Python(string interpreter, string directory) => new(interpreter)
    {
        WorkingDirectory = directory,
        UseShellExecute = false,
        CreateNoWindow = true,
        RedirectStandardInput = true,
        RedirectStandardOutput = true,
        RedirectStandardError = true,
        StandardInputEncoding = new UTF8Encoding(false),
        StandardOutputEncoding = Encoding.UTF8
    };

    internal static void AddAdvisorScript(ProcessStartInfo start, string script)
    {
        if (!File.Exists(script))
            throw new CampaignBackendStartException(MissingScript);

        foreach (string argument in new[] { "-I", "-X", "utf8", "-B", "-c", AdvisorBootstrap, script })
            start.ArgumentList.Add(argument);
    }

    internal async Task<JsonElement> CallToolAsync(string name, object arguments, CancellationToken token,
        TimeSpan? toolTimeout = null)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(toolTimeout ?? requestTimeout);
        try
        {
            await requests.WaitAsync(timeout.Token).ConfigureAwait(false);
            try
            {
                timeout.Token.ThrowIfCancellationRequested();
                var (server, startupError) = GetProcess();
                if (startupError is not null)
                    await InitializeAsync(server, startupError, timeout.Token).ConfigureAwait(false);
                var result = await RequestAsync(server, "tools/call", new { name, arguments }, timeout.Token)
                    .ConfigureAwait(false);
                timeout.Token.ThrowIfCancellationRequested();
                return result;
            }
            catch (Exception error) when (error is not CampaignRequestException)
            {
                lock (lifecycle)
                    StopProcess();
                throw;
            }
            finally
            {
                requests.Release();
            }
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            throw new TimeoutException("Lokalny serwer kampanii nie odpowiedział na czas. Spróbuj ponownie.");
        }
        catch (CampaignBackendStartException)
        {
            token.ThrowIfCancellationRequested();
            throw;
        }
        catch (CampaignRequestException)
        {
            token.ThrowIfCancellationRequested();
            throw;
        }
        catch (Exception error) when (error is IOException or Win32Exception or JsonException)
        {
            token.ThrowIfCancellationRequested();
            throw new IOException("Połączenie z lokalnym serwerem kampanii zostało przerwane. Spróbuj ponownie. Jeśli problem wraca, uruchom Atlas ponownie.", error);
        }
    }

    private (Process Server, Task<string?>? StartupError) GetProcess()
    {
        lock (lifecycle)
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            if (process is { HasExited: false })
                return (process, null);

            StopProcess();
            var start = configure();
            start.Environment.Remove("OPENAI_API_KEY");
            var startupError = new TaskCompletionSource<string?>(TaskCreationOptions.RunContinuationsAsynchronously);
            try
            {
                process = Process.Start(start) ?? throw new CampaignBackendStartException(
                    $"Nie można uruchomić lokalnego Pythona. {PythonSetup}");
            }
            catch (Win32Exception error) when (error.NativeErrorCode is 2 or 3)
            {
                throw new CampaignBackendStartException($"Brakuje lokalnego Pythona. {PythonSetup}");
            }
            catch (Win32Exception)
            {
                throw new CampaignBackendStartException($"Nie można uruchomić lokalnego Pythona. {PythonSetup}");
            }

            // Keep only the bootstrap's fixed status codes. Never retain or display the child's stderr.
            process.ErrorDataReceived += (_, eventArgs) =>
            {
                switch (eventArgs.Data)
                {
                    case "atlas-advisor:missing-script":
                        startupError.TrySetResult(MissingScript);
                        break;
                    case "atlas-advisor:missing-dependency":
                        startupError.TrySetResult($"Brakuje modułu Pythona potrzebnego serwerowi kampanii. {PythonSetup}");
                        break;
                    case null:
                        startupError.TrySetResult(null);
                        break;
                }
            };
            process.BeginErrorReadLine();
            process.StandardInput.AutoFlush = true;
            process.StandardInput.NewLine = "\n";
            requestId = 0;
            return (process, startupError.Task);
        }
    }

    private async Task InitializeAsync(Process server, Task<string?> startupError, CancellationToken token)
    {
        JsonElement initialized;
        try
        {
            initialized = await RequestAsync(server, "initialize", new
            {
                protocolVersion = ProtocolVersion,
                capabilities = new { },
                clientInfo = new { name = "Atlas EU4", version = "2.0.0" }
            }, token).ConfigureAwait(false);
        }
        catch (IOException)
        {
            // The stdout EOF and its stderr diagnostic travel through separate pipes.
            // Bound the wait if the process produced a bad response but kept stderr open.
            string? message;
            try { message = await startupError.WaitAsync(TimeSpan.FromMilliseconds(500), token).ConfigureAwait(false); }
            catch (TimeoutException) { message = null; }
            if (message is not null)
                throw new CampaignBackendStartException(message);
            throw;
        }
        if (McpJson.GetString(initialized, "protocolVersion") is not (ProtocolVersion or "2025-06-18") ||
            McpJson.GetProperty(McpJson.GetProperty(initialized, "capabilities"), "tools").ValueKind != JsonValueKind.Object)
            throw new IOException("Serwer nie potwierdził obsługi narzędzi MCP.");

        await SendAsync(server, new { jsonrpc = "2.0", method = "notifications/initialized" }, token)
            .ConfigureAwait(false);
    }

    private async Task<JsonElement> RequestAsync(Process server, string method, object parameters, CancellationToken token)
    {
        int id = ++requestId;
        await SendAsync(server, new { jsonrpc = "2.0", id, method, @params = parameters }, token).ConfigureAwait(false);
        while (await server.StandardOutput.ReadLineAsync(token).ConfigureAwait(false) is { } line)
        {
            using var response = JsonDocument.Parse(line);
            var root = response.RootElement;
            var responseId = McpJson.GetProperty(root, "id");
            if (responseId.ValueKind != JsonValueKind.Number || !responseId.TryGetInt32(out int value) || value != id)
                continue;

            var result = McpJson.GetProperty(root, "result");
            if (McpJson.GetString(root, "jsonrpc") != "2.0")
                throw new IOException("Nieprawidłowa odpowiedź MCP.");
            var error = McpJson.GetProperty(root, "error");
            if (method == "tools/call" && result.ValueKind == JsonValueKind.Undefined &&
                McpJson.GetProperty(error, "code") is { ValueKind: JsonValueKind.Number } code &&
                code.TryGetInt32(out _) && McpJson.GetString(error, "message") is not null)
                throw new CampaignRequestException();
            if (result.ValueKind != JsonValueKind.Object || error.ValueKind != JsonValueKind.Undefined)
                throw new IOException("Nieprawidłowa odpowiedź MCP.");
            return result.Clone();
        }
        throw new IOException("Serwer zamknął połączenie MCP bez odpowiedzi.");
    }

    private static Task SendAsync(Process server, object message, CancellationToken token) =>
        server.StandardInput.WriteLineAsync(JsonSerializer.Serialize(message).AsMemory(), token).WaitAsync(token);

    private void StopProcess()
    {
        if (process is not { } server)
            return;

        process = null;
        try
        {
            if (!server.HasExited)
                server.Kill(entireProcessTree: true);
        }
        catch (InvalidOperationException) { }
        catch (Win32Exception) { Trace.TraceWarning("Nie można zakończyć procesu MCP."); }
        finally { server.Dispose(); }
    }

    public void Dispose()
    {
        lock (lifecycle)
        {
            disposed = true;
            StopProcess();
        }
    }
}

internal static class McpJson
{
    internal static JsonElement GetProperty(JsonElement parent, string name) =>
        parent.ValueKind == JsonValueKind.Object && parent.TryGetProperty(name, out var value) ? value : default;

    internal static string? GetString(JsonElement parent, string name) =>
        GetProperty(parent, name) is { ValueKind: JsonValueKind.String } value ? value.GetString() : null;
}
