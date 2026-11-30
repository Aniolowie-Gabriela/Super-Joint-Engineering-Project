namespace Atlas2;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "--capture-eu4")
            return Eu4Capture.CaptureCommand.Run(args.AsSpan(1));

        ApplicationConfiguration.Initialize();
        Application.Run(new CoachForm());
        return 0;
    }
}
