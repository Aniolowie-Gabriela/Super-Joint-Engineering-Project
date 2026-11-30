using System.Diagnostics;
using System.Text.Json;
using System.Runtime.InteropServices;

namespace Atlas2;

internal sealed record NavigationResult(bool Opened, RectangleF? Target, string Message)
{
    internal GameFrame? Frame { get; init; }
    internal bool CampaignChanged { get; init; }
    internal Func<CancellationToken, Task<bool>>? VerifyTarget { get; init; }
}

internal sealed class GuidanceEscape
{
    private nint game;
    private nint consumedIn;
    private bool ignoreHeld;

    internal bool Active => game != 0;
    internal bool AwaitingRelease => consumedIn != 0;
    internal void Watch(nint window, bool alreadyDown = false)
    {
        game = window;
        ignoreHeld = alreadyDown;
    }
    internal void Stop() => game = 0;

    internal bool Handle(nint foreground, bool down, bool modified, out bool cancel)
    {
        cancel = false;
        if (!down)
        {
            bool consume = consumedIn != 0 && consumedIn == foreground;
            consumedIn = 0;
            ignoreHeld = false;
            return consume;
        }
        if (foreground != 0 && foreground == consumedIn) return true;
        if (game == 0 || foreground != game || ignoreHeld || modified)
        {
            ignoreHeld = true;
            return false;
        }
        consumedIn = foreground;
        cancel = true;
        return true;
    }
}

// Used on the form thread, including the native input callbacks.
internal sealed class LunaNavigator(CampaignBridge bridge) : IDisposable
{
    private const int WmInput = 0x00ff;
    private const uint WmKeyDown = 0x0100;
    private const uint WmKeyUp = 0x0101;
    private const uint RawInput = 0x10000003;
    private const uint InputSink = 0x00000100;
    private const uint RemoveDevice = 0x00000001;
    private const int F9 = (int)Keys.F9;
    private const string Unknown = "Luna nie potwierdziła bieżącego widoku gry.";
    private const string ChangedCampaign = "Kampania zmieniła się podczas nawigacji.";
    private const string ViewChanged = "Widok gry zmienił się podczas nawigacji.";
    private const int WmGuidanceEscape = 0x8000 + 0x142;

    private nint inputWindow;
    private nint escapeHook;
    private KeyboardHook? keyboardHook;
    private readonly GuidanceEscape escape = new();
    private bool escapePending;
    private long generation;
    private bool inputAvailable, running, disposed;

    internal bool Paused { get; private set; }
    internal event Action? PauseRequested;
    internal event Action? EscapeRequested;

    internal long InputGeneration
    {
        get
        {
            DrainPendingInput();
            return generation;
        }
    }

    internal void Attach(nint formHandle)
    {
        if (disposed || formHandle == 0 || (inputAvailable && inputWindow == formHandle))
            return;
        inputWindow = formHandle;
        inputAvailable = RegisterInput(inputWindow, InputSink);
        ++generation;
    }

    internal bool WatchEscape(nint window)
    {
        if (inputWindow == 0 || disposed) return false;
        escape.Watch(window, Pressed((int)Keys.Escape));
        if (escapeHook != 0) return true;
        keyboardHook ??= HandleKeyboard;
        escapeHook = SetWindowsHookEx(13, keyboardHook, GetModuleHandle(null), 0);
        return escapeHook != 0;
    }

    internal void StopWatchingEscape()
    {
        escape.Stop();
        escapePending = false;
        if (!escape.AwaitingRelease) ReleaseEscapeHook();
    }

    internal void ObserveMessage(ref Message message)
    {
        if (message.Msg == WmGuidanceEscape && message.HWnd == inputWindow)
        {
            if (escapePending) EscapeRequested?.Invoke();
            if (!escape.Active && !escape.AwaitingRelease) ReleaseEscapeHook();
            return;
        }

        // RIM_INPUT (0) identifies input delivered to foreground Atlas.
        // RIM_INPUTSINK (1) is background delivery; only the active game matters.
        if (!inputAvailable || message.Msg != WmInput || message.HWnd != inputWindow ||
            ((ulong)message.WParam & 0xff) != 1)
            return;

        uint size = (uint)Marshal.SizeOf<InputPacket>();
        uint headerSize = (uint)Marshal.SizeOf<InputHeader>();
        uint read = GetRawInputData(message.LParam, RawInput, out InputPacket packet, ref size, headerSize);
        if (read == uint.MaxValue || read < headerSize)
        {
            inputAvailable = false;
            ++generation;
            return;
        }
        if (packet.Header.Type == 0 && read >= headerSize + 24)
        {
            // Buttons and wheels can change what was visible at a captured point.
            if ((packet.Data.MouseButtons & 0x0d55) != 0 && GameWindow.IsForeground())
                ++generation;
        }
        else if (packet.Header.Type == 1 && read >= headerSize + 16 && (packet.Data.KeyFlags & 0x01) == 0)
        {
            // F7/F8 start questions. F9 also has a WinForms hotkey for the visible UI state.
            switch (packet.Data.VirtualKey)
            {
                case (int)Keys.F7:
                case (int)Keys.F8:
                    break;
                case F9:
                    if (GameWindow.IsForeground())
                        PauseRequested?.Invoke();
                    break;
                default:
                    if (GameWindow.IsForeground())
                        ++generation;
                    break;
            }
        }
    }

    internal void Pause() => Paused = true;
    internal void Resume() => Paused = false;

    internal async Task<NavigationResult> ShowAsync(GameFrame frame, string tab, string? selector,
        CancellationToken token, LunaCampaignIdentity? expectedCampaign = null)
    {
        if (running)
            return Failure("Luna kończy poprzednią nawigację.");

        running = true;
        try
        {
            Guard(frame, token);
            long observedSince = InputGeneration;
            Observation view = await ObserveAsync(frame, tab, selector, token);
            Session campaign = view.Identity;
            Guard(frame, token);
            if (expectedCampaign is { } expected && (expected.ProcessId != frame.ProcessId ||
                expected.Started != (ulong)campaign.StartedMs || expected.Session != (ulong)campaign.Number))
                return Failure(ChangedCampaign) with { CampaignChanged = true };
            if (!MatchesProcess(frame.ProcessId, campaign.StartedMs))
                return Failure("Odczyt gry dotyczy innego uruchomienia EU4.");

            if (view.Stage is "shield" or "tab")
                (view, observedSince) = await AdvanceAsync(view, frame, tab, selector, observedSince, token);
            if (view.Stage == "tab")
                (view, _) = await AdvanceAsync(view, frame, tab, selector, observedSince, token);
            if (view.Stage != "opened")
                return Failure(Unknown);

            if (view.Rect is not RectangleF target)
                return Failure("Zakładka jest otwarta. Luna nie ma położenia wskazanego elementu.");
            Guard(frame, token);
            if (!GameWindow.TryMapTarget(frame, target, out _))
                return Failure(Unknown);
            Observation confirmed = await ObserveAsync(frame, tab, selector, token);
            Guard(frame, token);
            if (confirmed.Identity != campaign) return Failure(ChangedCampaign) with { CampaignChanged = true };
            if (confirmed != view || !CanVerify(frame, confirmed))
                return Failure("Widok gry zmienił się przed pokazaniem wskazówki.");
            return new NavigationResult(true, target, "Luna odnalazła wskazane miejsce w grze.")
            {
                Frame = frame,
                VerifyTarget = async verificationToken => CanVerify(frame, confirmed) &&
                    await ObserveAsync(frame, tab, selector, verificationToken) == confirmed && CanVerify(frame, confirmed)
            };
        }
        catch (Exception error) when (error is IOException or TimeoutException or InvalidOperationException)
        {
            if (token.IsCancellationRequested)
                token.ThrowIfCancellationRequested();
            if (disposed || !GameWindow.IsCurrent(frame))
                return Failure("Nawigacja została przerwana. Sprawdź widok gry.");
            if (Paused)
                return Failure("Nawigacja jest wstrzymana.");
            if (error is CampaignChangedException)
                return Failure(ChangedCampaign) with { CampaignChanged = true };
            return Failure(error is InvalidOperationException ? error.Message :
                "Luna nie mogła odczytać bieżącego widoku gry. Spróbuj ponownie.");
        }
        finally
        {
            running = false;
        }
    }

    internal bool CanRender(NavigationResult result) =>
        result.Opened && result.Frame is GameFrame frame && !disposed && !Paused &&
        !escapePending && GameWindow.IsCurrent(frame);

    private static NavigationResult Failure(string message) => new(false, null, message);

    public void Dispose()
    {
        if (disposed)
            return;
        disposed = true;
        if (inputWindow != 0)
            RegisterInput(0, RemoveDevice);
        StopWatchingEscape();
        ReleaseEscapeHook();
        inputAvailable = false;
        inputWindow = 0;
        ++generation;
    }

    private async Task<(Observation View, long ObservedSince)> AdvanceAsync(Observation before, GameFrame frame,
        string tab, string? selector, long observedSince, CancellationToken token)
    {
        long waitingSince = Environment.TickCount64;
        while (true)
        {
            Guard(frame, token);
            long latest = InputGeneration;
            int key = NavigationKey(frame, before, out nint down, out nint up);
            bool keyHeld = BlocksShortcut(key);
            if (!keyHeld && latest == observedSince)
            {
                SendNavigationKey(frame, before, key, down, up);
                break;
            }
            if (keyHeld)
            {
                if (Environment.TickCount64 - waitingSince >= 450)
                    throw new InvalidOperationException("Puść klawisz skrótu, Ctrl, Alt lub Shift i pokaż miejsce ponownie.");
                await Task.Delay(35, token);
                // The release itself need not generate a keyboard make event.
                observedSince = -1;
                continue;
            }
            Observation refreshed = await ObserveAsync(frame, tab, selector, token);
            Guard(frame, token);
            if (refreshed.Identity != before.Identity) throw new CampaignChangedException();
            if (refreshed.Thread != before.Thread) throw new InvalidOperationException(ViewChanged);
            if (refreshed.Stage == "opened") return (refreshed, latest);
            if (refreshed != before) throw new InvalidOperationException(ViewChanged);
            // A stable probe brackets the view. Continued mouse activity alone
            // need not force another read of the same verified context.
            observedSince = InputGeneration;
        }
        long sent = Environment.TickCount64;
        // EU4's country view animates for 300 ms. Never send a key twice
        // just because a postcondition is late or the read becomes uncertain.
        await Task.Delay(350, token);
        do
        {
            Guard(frame, token);
            long latest = InputGeneration;
            Observation after = await ObserveAsync(frame, tab, selector, token);
            Guard(frame, token);
            if (after.Identity != before.Identity)
                throw new CampaignChangedException();
            if (after.Thread != before.Thread)
                throw new InvalidOperationException("Okno gry zmieniło się podczas nawigacji.");
            if (HasAdvanced(before.Stage, after.Stage))
                return (after, latest);
            if (after.Stage != before.Stage || after.Key != before.Key)
                break;
            await Task.Delay(75, token);
        } while (Environment.TickCount64 - sent < 1400);

        throw new InvalidOperationException("EU4 nie potwierdziło zmiany zakładki. Sprawdź ekran gry.");
    }

    private async Task<Observation> ObserveAsync(GameFrame frame, string tab, string? selector, CancellationToken token)
    {
        object arguments = selector is null
            ? new { tab, expected_pid = frame.ProcessId }
            : new { tab, expected_pid = frame.ProcessId, selector };
        JsonElement reply = await bridge.CallAsync("eu4_luna_navigation_probe", arguments, token);
        if (StringAt(reply, "error_code") == "session_changed") throw new CampaignChangedException();
        if (StringAt(reply, "error") is string error && !string.IsNullOrWhiteSpace(error))
            throw new InvalidOperationException(error);
        string? stage = StringAt(reply, "stage");
        JsonElement window = At(reply, "window");
        JsonElement identity = At(reply, "identity");
        Rectangle bounds = frame.ClientBounds;
        if (stage is not ("shield" or "tab" or "opened") || StringAt(reply, "tab") != tab ||
            NumberAt(identity, "pid") != frame.ProcessId ||
            NumberAt(window, "screen_x") != bounds.X || NumberAt(window, "screen_y") != bounds.Y ||
            NumberAt(window, "width") != bounds.Width || NumberAt(window, "height") != bounds.Height ||
            NumberAt(window, "thread_id") is not long thread || thread <= 0 || thread > uint.MaxValue ||
            NumberAt(identity, "process_start_ms") is not long processStart || processStart <= 0 ||
            NumberAt(identity, "session") is not long session || session <= 0)
            throw new InvalidOperationException(Unknown);

        string? key = StringAt(reply, "key");
        string? panel = StringAt(reply, "panel");
        string? widget = StringAt(reply, "target_path");
        string? context = StringAt(reply, "source_context");
        RectangleF? rect = ReadRect(At(reply, "rect"), bounds.Size);
        if (rect is null || (stage == "opened" ? string.IsNullOrEmpty(panel) || string.IsNullOrEmpty(widget) :
            !IsSupportedKey(key) || string.IsNullOrEmpty(context)))
            throw new InvalidOperationException(Unknown);
        return new Observation(stage, key, panel, widget, context, rect, new Session(processStart, session), (uint)thread);
    }

    private bool CanVerify(GameFrame frame, Observation view) => !disposed && !Paused &&
        GameWindow.IsCurrent(frame) && GetWindowThreadProcessId(frame.Window, out _) == view.Thread;

    private void Guard(GameFrame frame, CancellationToken token)
    {
        DrainPendingInput();
        if (escapePending) EscapeRequested?.Invoke();
        token.ThrowIfCancellationRequested();
        if (Paused)
            throw new InvalidOperationException("Nawigacja jest wstrzymana.");
        if (!GameWindow.IsCurrent(frame))
            throw new InvalidOperationException("Wróć do okna EU4 i powtórz prośbę.");
    }

    private nint HandleKeyboard(int code, nint wParam, nint lParam)
    {
        if (code < 0 || Marshal.ReadInt32(lParam) != (int)Keys.Escape)
            return CallNextHookEx(0, code, wParam, lParam);

        bool waitingForRelease = escape.AwaitingRelease;
        bool modified = (Marshal.ReadInt32(lParam, 8) & 0x20) != 0 || HasKeyboardModifier(); // LLKHF_ALTDOWN
        bool consume = escape.Handle(GetForegroundWindow(), (int)wParam is 0x0100 or 0x0104, modified, out bool cancel);
        if (cancel) escapePending = true;
        if (cancel || (waitingForRelease && !escape.AwaitingRelease && !escape.Active))
            PostMessage(inputWindow, WmGuidanceEscape, 0, 0);
        return consume ? 1 : CallNextHookEx(0, code, wParam, lParam);
    }

    private void ReleaseEscapeHook()
    {
        if (escapeHook == 0) return;
        UnhookWindowsHookEx(escapeHook);
        escapeHook = 0;
    }

    private void DrainPendingInput()
    {
        if (inputWindow == 0 || !inputAvailable)
            return;
        // Consume already enqueued hardware input before a send or render. The
        // form's normal WndProc still handles WM_INPUT and its default cleanup.
        while (PeekMessage(out NativeMessage message, inputWindow, WmInput, WmInput, 1))
            DispatchMessage(ref message);
    }

    private int NavigationKey(GameFrame frame, Observation next, out nint down, out nint up)
    {
        if (!inputAvailable)
            throw new InvalidOperationException("Luna nie może sprawdzić klawiszy. Otwórz zakładkę ręcznie.");
        if (GetWindowThreadProcessId(frame.Window, out uint pid) != next.Thread || pid != frame.ProcessId ||
            !IsWindowEnabled(frame.Window))
            throw new InvalidOperationException(Unknown);

        var info = new GuiThreadInfo { Size = (uint)Marshal.SizeOf<GuiThreadInfo>() };
        if (!GetGUIThreadInfo(next.Thread, ref info) || info.Active != frame.Window ||
            info.Focus != frame.Window || info.Flags != 0)
            throw new InvalidOperationException("Oddaj fokus głównemu oknu EU4 i powtórz prośbę.");

        nint layout = GetKeyboardLayout(next.Thread);
        int key = next.Key == "f1" ? (int)Keys.F1 : VkKeyScanEx(next.Key![0], layout);
        uint scan = key is > 0 and <= 0xff ? MapVirtualKeyEx((uint)key, 4, layout) : 0;
        if (!TryKeyParameters(scan, out down, out up))
            throw new InvalidOperationException("Układ klawiatury nie udostępnia skrótu tej zakładki.");
        return key;
    }

    private static void SendNavigationKey(GameFrame frame, Observation next, int key, nint down, nint up)
    {
        if (!GameWindow.IsCurrent(frame) || BlocksShortcut(key)) throw new InvalidOperationException(ViewChanged);
        bool pressed = SendMessageTimeout(frame.Window, WmKeyDown, (nint)key, down, 0x23, 250, out _) != 0;
        // Balance the same key and same HWND even if the first message timed
        // out. A failed send is uncertain and must never be followed by a retry.
        bool released = GetWindowThreadProcessId(frame.Window, out uint currentPid) == next.Thread &&
            currentPid == frame.ProcessId &&
            SendMessageTimeout(frame.Window, WmKeyUp, (nint)key, up, 0x23, 250, out _) != 0;
        if (!pressed || !released)
            throw new InvalidOperationException("Windows nie potwierdził przekazania skrótu. Sprawdź ekran gry.");
    }

    internal static bool TryKeyParameters(uint scan, out nint down, out nint up)
    {
        down = up = 0;
        if ((scan & 0xff) == 0 || (scan & 0xffffff00) is not (0 or 0xe000))
            return false;
        uint flags = 1 | ((scan & 0xff) << 16) | ((scan & 0xe000) == 0 ? 0u : 1u << 24);
        down = (nint)flags;
        up = (nint)(flags | (3u << 30)); // Previous state and transition.
        return true;
    }

    internal static bool HasAdvanced(string sentStage, string currentStage) =>
        sentStage switch
        {
            "shield" => currentStage is "tab" or "opened",
            "tab" => currentStage == "opened",
            _ => false
        };

    private static bool MatchesProcess(uint pid, long startedMs)
    {
        try
        {
            using Process process = Process.GetProcessById(checked((int)pid));
            return new DateTimeOffset(process.StartTime).ToUnixTimeMilliseconds() == startedMs;
        }
        catch (Exception error) when (error is ArgumentException or InvalidOperationException or
            System.ComponentModel.Win32Exception or OverflowException)
        {
            return false;
        }
    }

    private static bool RegisterInput(nint handle, uint flags)
    {
        InputDevice[] devices = [new InputDevice(1, 2, flags, handle), new InputDevice(1, 6, flags, handle)];
        return RegisterRawInputDevices(devices, (uint)devices.Length, (uint)Marshal.SizeOf<InputDevice>());
    }

    private static bool IsSupportedKey(string? key) => key == "f1" ||
        key is { Length: 1 } && "0123456789,.'k".Contains(key[0]);

    private static bool Pressed(int key) => (GetAsyncKeyState(key) & 0x8000) != 0;
    private static bool BlocksShortcut(int key) => Pressed(key) || Pressed(F9) || HasKeyboardModifier();
    private static bool HasKeyboardModifier() => Pressed((int)Keys.ShiftKey) ||
        Pressed((int)Keys.ControlKey) || Pressed((int)Keys.Menu) ||
        Pressed((int)Keys.LWin) || Pressed((int)Keys.RWin);

    internal static RectangleF? ReadRect(JsonElement rect, Size size)
    {
        if (NumberAt(rect, "x") is not long x || NumberAt(rect, "y") is not long y ||
            NumberAt(rect, "w") is not long w || NumberAt(rect, "h") is not long h ||
            x < 0 || y < 0 || w < 4 || h < 4 || x > size.Width - w || y > size.Height - h)
            return null;
        return RectangleF.FromLTRB((float)x / size.Width, (float)y / size.Height,
            (float)(x + w) / size.Width, (float)(y + h) / size.Height);
    }

    private static JsonElement At(JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var value) ? value : default;
    private static string? StringAt(JsonElement element, string name) =>
        At(element, name) is { ValueKind: JsonValueKind.String } value ? value.GetString() : null;
    private static long? NumberAt(JsonElement element, string name) =>
        At(element, name) is { ValueKind: JsonValueKind.Number } value && value.TryGetInt64(out long number)
            ? number : null;

    private sealed record Session(long StartedMs, long Number);
    private sealed class CampaignChangedException : InvalidOperationException;
    private sealed record Observation(string Stage, string? Key, string? Panel, string? Widget, string? SourceContext,
        RectangleF? Rect, Session Identity, uint Thread);

    [StructLayout(LayoutKind.Sequential)]
    private readonly record struct InputDevice(ushort Page, ushort Usage, uint Flags, nint Target);
    [StructLayout(LayoutKind.Sequential)]
    private struct InputHeader { public uint Type, Size; public nint Device, WParam; }
    [StructLayout(LayoutKind.Explicit, Size = 24)]
    private struct InputData
    {
        [FieldOffset(4)] public ushort MouseButtons;
        [FieldOffset(2)] public ushort KeyFlags;
        [FieldOffset(6)] public ushort VirtualKey;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct InputPacket { public InputHeader Header; public InputData Data; }
    [StructLayout(LayoutKind.Sequential)]
    private struct NativeMessage
    {
        public nint Window;
        public uint Message;
        public nint WParam, LParam;
        public uint Time;
        public Point Point;
        public uint Private;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct GuiThreadInfo
    {
        public uint Size, Flags;
        public nint Active, Focus, Capture, MenuOwner, MoveSize, Caret;
        public int CaretLeft, CaretTop, CaretRight, CaretBottom;
    }

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterRawInputDevices(InputDevice[] devices, uint count, uint size);
    [DllImport("user32.dll")]
    private static extern uint GetRawInputData(nint input, uint command, out InputPacket data, ref uint size, uint header);
    [DllImport("user32.dll", EntryPoint = "PeekMessageW")]
    private static extern bool PeekMessage(out NativeMessage message, nint window, uint first, uint last, uint remove);
    [DllImport("user32.dll", EntryPoint = "DispatchMessageW")]
    private static extern nint DispatchMessage(ref NativeMessage message);
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
    private delegate nint KeyboardHook(int code, nint wParam, nint lParam);
    [DllImport("user32.dll", EntryPoint = "SetWindowsHookExW")]
    private static extern nint SetWindowsHookEx(int hookType, KeyboardHook callback, nint module, uint thread);
    [DllImport("user32.dll")] private static extern bool UnhookWindowsHookEx(nint hook);
    [DllImport("user32.dll")] private static extern nint CallNextHookEx(nint hook, int code, nint wParam, nint lParam);
    [DllImport("user32.dll")] private static extern nint GetForegroundWindow();
    [DllImport("user32.dll", EntryPoint = "PostMessageW")]
    private static extern bool PostMessage(nint window, int message, nint wParam, nint lParam);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] private static extern nint GetModuleHandle(string? name);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(nint window, out uint pid);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(nint window);
    [DllImport("user32.dll")] private static extern bool GetGUIThreadInfo(uint thread, ref GuiThreadInfo info);
    [DllImport("user32.dll")] private static extern nint GetKeyboardLayout(uint thread);
    [DllImport("user32.dll", EntryPoint = "VkKeyScanExW", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern short VkKeyScanEx(char character, nint keyboardLayout);
    [DllImport("user32.dll", EntryPoint = "MapVirtualKeyExW")]
    private static extern uint MapVirtualKeyEx(uint code, uint type, nint keyboardLayout);
    [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW", SetLastError = true)]
    private static extern nint SendMessageTimeout(nint window, uint message, nint key, nint parameters,
        uint flags, uint timeout, out nint result);
}
