using Atlas2;

internal static class BackendChecks
{
    internal static async Task RunAsync()
    {
        const string PythonVariable = "ATLAS_EU4_PYTHON";
        const string ServerVariable = "ATLAS_EU4_ADVISOR_SERVER";
        string? initialPython = Environment.GetEnvironmentVariable(PythonVariable);
        string? initialServer = Environment.GetEnvironmentVariable(ServerVariable);
        var directory = Directory.CreateTempSubdirectory("atlas-backend-");
        string server = Path.Combine(directory.FullName, "server.py");

        try
        {
            Environment.SetEnvironmentVariable(PythonVariable, Path.Combine(directory.FullName, "missing-python.exe"));
            Environment.SetEnvironmentVariable(ServerVariable, server);
            await CheckUnavailable("skryptu", ServerVariable);

            File.WriteAllText(server, "import atlas_test_module_that_does_not_exist\n");
            await CheckUnavailable("lokalnego Pythona", PythonVariable);

            Environment.SetEnvironmentVariable(PythonVariable, initialPython ?? LocatePython());
            await CheckUnavailable("modułu Pythona", "Tongs MCP");

            File.WriteAllText(server, "import sys\nprint('atlas-secret-diagnostic-test', file=sys.stderr)\nsys.exit(1)\n");
            await CheckUnavailable("Połączenie", "Spróbuj ponownie");
        }
        finally
        {
            Environment.SetEnvironmentVariable(PythonVariable, initialPython);
            Environment.SetEnvironmentVariable(ServerVariable, initialServer);
            directory.Delete(recursive: true);
        }

        Console.WriteLine("OK: missing MCP script, missing Python, missing package, disconnected stdio, stderr privacy.");
    }

    private static async Task CheckUnavailable(string cause, string repair)
    {
        using var bridge = new CampaignBridge();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        var result = await bridge.AnswerAsync("Ile mam dukatów?", null, null, timeout.Token);
        if (!result.BackendUnavailable || result.Available ||
            !result.Message.Contains(cause, StringComparison.Ordinal) ||
            !result.Message.Contains(repair, StringComparison.Ordinal) ||
            result.Message.Contains("atlas-secret-diagnostic-test", StringComparison.Ordinal))
            throw new Exception($"Expected a safe, actionable campaign backend failure for {cause}.");
    }

    private static string LocatePython() =>
        (Environment.GetEnvironmentVariable("PATH") ?? string.Empty)
            .Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries)
            .Select(directory => Path.Combine(directory.Trim('"'), "python.exe"))
            .First(path => Path.IsPathFullyQualified(path) && File.Exists(path));
}
