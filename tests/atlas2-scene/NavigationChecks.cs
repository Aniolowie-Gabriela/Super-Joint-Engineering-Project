using System.Drawing;
using System.Text.Json;
using Atlas2;

internal static class NavigationChecks
{
    internal static void Run()
    {
        Require(LunaNavigator.TryKeyParameters(0x3b, out nint down, out nint up), "Expected F1 parameters.");
        Require((uint)down == 0x003b0001 && (uint)up == 0xc03b0001, "Expected F1 scancode and transition bits.");
        Require(LunaNavigator.TryKeyParameters(0xe04d, out down, out up), "Expected extended-key parameters.");
        Require((uint)down == 0x014d0001 && (uint)up == 0xc14d0001, "Expected the extended scancode bit.");
        Require(!LunaNavigator.TryKeyParameters(0xe11d, out _, out _), "Unsupported E1 key must be refused.");
        Require(!LunaNavigator.TryKeyParameters(0, out _, out _), "Missing scancode must be refused.");

        using var geometry = JsonDocument.Parse("""{"x":50,"y":20,"w":50,"h":80}""");
        Require(LunaNavigator.ReadRect(geometry.RootElement, new Size(200, 100)) ==
            RectangleF.FromLTRB(0.25f, 0.2f, 0.50f, 1f), "Expected a normalized client rectangle.");
        Require(LunaNavigator.ReadRect(geometry.RootElement, new Size(200, 99)) is null,
            "Clipped rectangle must be refused.");

        Require(LunaNavigator.HasAdvanced("shield", "tab") &&
            LunaNavigator.HasAdvanced("shield", "opened") && LunaNavigator.HasAdvanced("tab", "opened"),
            "Expected progress from the country shield or the country tab.");
        Require(!LunaNavigator.HasAdvanced("tab", "shield") && !LunaNavigator.HasAdvanced("tab", "tab"),
            "A missing tab or the same tab stage must not advance navigation.");

        CheckEscape();
    }

    private static void CheckEscape()
    {
        var escape = new GuidanceEscape();
        const int game = 91, editor = 92;
        Require(!escape.Handle(game, down: true, modified: false, out _), "Escape must pass through while idle.");
        escape.Watch(game);
        Require(!escape.Handle(editor, down: true, modified: false, out _), "Escape in the editor stays with the editor.");
        Require(!escape.Handle(editor, down: false, modified: false, out _), "The editor receives the full key press.");
        Require(!escape.Handle(game, down: true, modified: true, out _) &&
            !escape.Handle(game, down: true, modified: false, out _) &&
            !escape.Handle(game, down: false, modified: true, out _), "Alt/Ctrl Escape must pass through.");
        Require(escape.Handle(game, down: true, modified: false, out bool cancel) && cancel, "Escape cancels once.");
        escape.Stop();
        Require(escape.Handle(game, down: true, modified: false, out cancel) && !cancel, "Held Escape never cancels twice.");
        Require(escape.Handle(game, down: false, modified: true, out cancel) && !cancel, "The consumed key-up remains paired.");
        Require(!escape.Handle(game, down: true, modified: false, out _), "A later Escape must reach EU4 again.");
        escape.Watch(game, alreadyDown: true);
        Require(!escape.Handle(game, down: true, modified: false, out _), "An earlier held Escape never cancels a new show.");
        Require(!escape.Handle(game, down: false, modified: false, out _), "A release without a captured key-down passes through.");
        Require(escape.Handle(game, down: true, modified: false, out cancel) && cancel, "Only a fresh press cancels the new show.");
        escape.Stop();
        Require(!escape.Handle(editor, down: false, modified: false, out _), "A focus change never consumes Escape in another app.");
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
