using System.Buffers.Binary;
using System.Net;
using System.Net.Http;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading.Channels;
using Atlas2;

internal static class DictationChecks
{
    private const string TranscriptPrefix = "conversation.item.input_audio_transcription.";
    private static readonly TimeSpan WaitLimit = TimeSpan.FromSeconds(4);

    internal static async Task RunAsync()
    {
        TestPcm();
        await ReadAloudAsync();
        await LivePartialAndFinalAsync();
        await StopDuringConnectAsync();
        await CancelDuringConnectAsync();
        await EmptyRecordingAsync();
        await DigitalSilenceAsync();
        await ServerErrorAsync();
        await RejectedCredentialsAsync();
        await FinalTimeoutAsync();
        await RecordingLimitAsync();
        await QueueOverflowAsync();
        Console.WriteLine("OK: live Polish dictation, exact PCM and level, silence, pending and final frames, cancellation, limits, and errors.");
    }

    private static async Task ReadAloudAsync()
    {
        using var socket = new FakeSocket();
        const string text = "Masz 42 dukaty.";
        var reading = RealtimeSpeech.ReadAsync(socket, text, default);
        using var request = await socket.NextRequestAsync();
        var response = request.RootElement.GetProperty("response");
        Equal("none", response.GetProperty("conversation").GetString()!, "No shared conversation for speech");
        Equal(text, response.GetProperty("input")[0].GetProperty("content")[0].GetProperty("text").GetString()!,
            "Speech receives the answer text");
        Equal(24000, response.GetProperty("audio").GetProperty("output").GetProperty("format").GetProperty("rate").GetInt32(),
            "Playback sampling rate");
        socket.Reply("""{"type":"session.created"}""");
        socket.Reply("""{"type":"response.output_audio.delta","delta":"AQI="}""", fragmented: true);
        socket.Reply("""{"type":"response.output_audio.delta","delta":"AwQ="}""");
        socket.Reply("""{"type":"response.done","response":{"status":"completed"}}""");
        var wav = await reading.WaitAsync(WaitLimit);
        Equal(24000, BinaryPrimitives.ReadInt32LittleEndian(wav.AsSpan(24)), "24 kHz WAV header");
        Check(wav.AsSpan(44).SequenceEqual(new byte[] { 1, 2, 3, 4 }), "Every audio frame plays once in order");
        var incomplete = RealtimeSpeech.ReadAsync(socket, text, default);
        socket.Reply("""{"type":"response.done","response":{"status":"incomplete"}}""");
        try { await incomplete.WaitAsync(WaitLimit); throw new Exception("Incomplete audio accepted."); }
        catch (InvalidDataException) { }
        using var cancel = new CancellationTokenSource();
        var pending = RealtimeSpeech.ReadAsync(socket, text, cancel.Token);
        cancel.Cancel();
        await ExpectCancellationAsync(pending);
        Console.WriteLine("OK: OpenAI read-aloud request, audio frames, WAV, incomplete response and cancellation.");
    }

    private static void TestPcm()
    {
        byte[] pcm = [0, 0x80, 0, 0x80];
        Equal(1f, LiveDictation.MeasureLevel(pcm), "Full-scale capture");
        Equal(0.5f, LiveDictation.MeasureLevel([0, 0x40, 0, 0xc0]), "Signed, little-endian PCM");
        Equal(0f, LiveDictation.MeasureLevel([0, 0]), "Silence");

        byte[] wav = WaveInput.EncodeWav(pcm);
        Equal(16_000, BinaryPrimitives.ReadInt32LittleEndian(wav.AsSpan(24)), "Legacy WAV sample rate");
        Equal(16, (int)BinaryPrimitives.ReadUInt16LittleEndian(wav.AsSpan(34)), "Legacy WAV bits per sample");
        Check(wav.AsSpan(44).SequenceEqual(pcm), "Legacy WAV keeps the PCM bytes.");
    }

    private static async Task LivePartialAndFinalAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start();
        await rig.ConnectAsync();
        byte[] first = [0, 0x40, 0, 0xc0];
        rig.Microphone.Push(first);
        await rig.ExpectAudioAsync(first);
        Equal(0.5f, rig.LastLevel, "Level from the actual sent audio");
        rig.TranscriptEvent("delta", "recording", " Jak", fragmented: true);
        Equal("Jak", await rig.NextPreviewAsync(), "Preview before stopping");

        byte[] second = [10, 0, 40, 0];
        rig.Microphone.Push(second);
        await rig.ExpectAudioAsync(second);
        rig.Socket.Reply("""{"type":"conversation.item.input_audio_transcription.delta","item_id":"recording"}""");
        rig.Socket.Reply("""{"type":"conversation.item.input_audio_transcription.delta","item_id":"recording","delta":" zwiększyć"}""", fragmented: true);
        Equal("Jak zwiększyć", await rig.NextPreviewAsync(), "Cumulative preview");
        Check(!dictation.Completion.IsCompleted, "The dictation completed before Stop.");

        byte[] tail = [80, 0];
        rig.Microphone.LastFrame = tail;
        dictation.Stop();
        dictation.Stop();
        Check(rig.Microphone.Closed, "Stop returned with a live microphone.");
        await rig.ExpectAudioAsync(tail);
        await rig.ExpectCommitAsync();
        rig.TranscriptEvent("completed", "unrelated", "Niewłaściwy wynik.");
        rig.TranscriptEvent("completed", "recording", "  Jak podnieść dochód?  ", fragmented: true);
        rig.CommitAcknowledged("recording");
        Equal("Jak podnieść dochód?", await dictation.Completion.WaitAsync(WaitLimit), "Trimmed authoritative final");
        Equal(1, rig.ConnectionCount, "One live session");
        Check(!rig.Socket.HasOutbound, "Duplicate audio or commit after Stop.");
    }

    private static async Task StopDuringConnectAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start();
        byte[] first = [0, 0, 1, 0];
        byte[] tail = [0, 0];
        rig.Microphone.Push(first);
        rig.Microphone.LastFrame = tail;
        dictation.Stop();
        Check(rig.Microphone.Closed && !rig.Socket.HasOutbound, "Stop must close audio while the socket is still pending.");

        await rig.ConnectAsync();
        await rig.ExpectAudioAsync(first);
        await rig.ExpectAudioAsync(tail);
        await rig.ExpectCommitAsync();
        rig.CommitAcknowledged("recording");
        rig.TranscriptEvent("completed", "recording", "Tekst.");
        Equal("Tekst.", await dictation.Completion.WaitAsync(WaitLimit), "Finalize buffered clip after connecting");
        Check(!rig.Socket.HasOutbound, "Buffered clip sent more than once.");
    }

    private static async Task CancelDuringConnectAsync()
    {
        var old = new Rig();
        using var canceled = old.Start();
        old.Microphone.Push([1, 0]);
        canceled.Dispose();
        Check(old.Microphone.Closed, "Cancellation did not release its microphone synchronously.");

        var current = new Rig();
        using var active = current.Start();
        await ExpectCancellationAsync(canceled.Completion);
        Check(!old.Socket.HasOutbound && !current.Microphone.Closed, "The canceled session changed a new recording.");

        using var caller = new CancellationTokenSource();
        var external = new Rig();
        using var externallyCanceled = external.Start(caller.Token);
        caller.Cancel();
        await ExpectCancellationAsync(externallyCanceled.Completion);
        Check(external.Microphone.Closed && !external.Socket.HasOutbound, "Caller cancellation leaked the capture.");
    }

    private static async Task EmptyRecordingAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start();
        await rig.ConnectAsync();
        dictation.Stop();
        Equal(string.Empty, await dictation.Completion.WaitAsync(WaitLimit), "Empty capture result");
        Check(!rig.Socket.HasOutbound, "Empty capture committed an audio turn.");
    }

    private static async Task DigitalSilenceAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start();
        await rig.ConnectAsync();

        var silence = new byte[WaveInput.LiveFrameBytes];
        for (int i = 0; i < 3; i++)
        {
            rig.Microphone.Push(silence);
            await rig.ExpectAudioAsync(silence);
        }
        Equal(0f, rig.LastLevel, "Digital silence level");
        rig.TranscriptEvent("completed", "silence", "Nieprawdziwe pytanie.");
        rig.CommitAcknowledged("silence");
        dictation.Stop();

        Equal(string.Empty, await dictation.Completion.WaitAsync(WaitLimit), "Digital silence must produce no draft");
        Check(!rig.Socket.HasOutbound, "Digital silence committed an audio turn.");
    }

    private static async Task ServerErrorAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start();
        await rig.ConnectAsync();
        rig.Microphone.Push([12, 0]);
        await rig.ExpectAudioAsync([12, 0]);
        rig.Socket.Reply("""{"type":"error","error":{"code":"rate_limit_exceeded","message":"private info"}}""");
        await ExpectErrorAsync(dictation.Completion, "limit użycia");
        Check(rig.Microphone.Closed && !rig.Socket.HasOutbound, "A server error left the microphone open or committed audio.");
    }

    private static async Task RejectedCredentialsAsync()
    {
        foreach (var status in new[] { HttpStatusCode.Unauthorized, HttpStatusCode.Forbidden })
        {
            using var http = new HttpClient(new RejectedRequest(status));
            var luna = new LunaClient(http, "fake-key");
            await ExpectAuthenticationErrorAsync(luna.DiscussAsync("Jak działa handel?", null, null, null, default));
        }

        var rig = new Rig();
        using var dictation = rig.Start();
        await rig.ConnectAsync();
        rig.Socket.Reply("""{"type":"error","error":{"code":"invalid_api_key","message":"fake-key"}}""");
        await ExpectAuthenticationErrorAsync(dictation.Completion);
        Check(rig.Microphone.Closed, "An authentication error left the microphone open.");
    }

    private static async Task FinalTimeoutAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start(timeout: TimeSpan.FromSeconds(1));
        await rig.ConnectAsync();
        rig.Microphone.Push([7, 0]);
        dictation.Stop();
        await rig.ExpectAudioAsync([7, 0]);
        await rig.ExpectCommitAsync();
        await ExpectErrorAsync(dictation.Completion, "na czas");
        Check(!rig.Socket.HasOutbound, "Timed out dictation tried again.");
    }

    private static async Task RecordingLimitAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start();
        await rig.ConnectAsync();

        var frame = new byte[WaveInput.LiveFrameBytes];
        int maxBytes = Voice.MaxRecordingSeconds * WaveInput.LiveBytesPerSecond;
        int frames = maxBytes / frame.Length;
        for (int i = 0; i < frames - 1; i++)
        {
            rig.Microphone.Push(frame);
            await rig.ExpectAudioAsync(frame);
        }

        rig.Microphone.Push([0x28, 0x23]);
        await rig.ExpectAudioAsync([0x28, 0x23]);
        Equal(false, rig.Microphone.Push(frame), "Stop capture at precisely 20 seconds of PCM");
        await rig.ExpectAudioAsync(frame[..^2]);
        await rig.ExpectCommitAsync();
        rig.CommitAcknowledged("recording");
        rig.TranscriptEvent("completed", "recording", "Limit.");
        Equal("Limit.", await dictation.Completion.WaitAsync(WaitLimit), "Finalize at duration limit");
    }

    private static async Task QueueOverflowAsync()
    {
        var rig = new Rig();
        using var dictation = rig.Start();
        var frame = new byte[WaveInput.LiveFrameBytes];
        for (int i = 0; i < 200; i++)
            Check(rig.Microphone.Push(frame), "Audio queue rejected a frame too early.");

        Check(!rig.Microphone.Push(frame) && rig.Microphone.Closed, "Audio queue overflow did not close the microphone.");
        await ExpectErrorAsync(dictation.Completion, "nie nadąża");
        Check(!rig.Socket.HasOutbound, "An incomplete recording must not commit.");
    }

    private static async Task ExpectCancellationAsync(Task task)
    {
        try { await task.WaitAsync(WaitLimit); }
        catch (OperationCanceledException) { return; }
        throw new Exception("Expected dictation cancellation.");
    }

    private static async Task ExpectErrorAsync(Task<string> task, string text)
    {
        try { await task.WaitAsync(WaitLimit); }
        catch (InvalidOperationException error) when (error.Message.Contains(text, StringComparison.Ordinal)) { return; }
        throw new Exception($"Expected dictation error containing '{text}'.");
    }

    private static async Task ExpectAuthenticationErrorAsync(Task task)
    {
        try { await task.WaitAsync(WaitLimit); }
        catch (LunaAuthenticationException error) when (!error.Message.Contains("fake-key", StringComparison.Ordinal)) { return; }
        throw new Exception("Expected a typed authentication error with no credentials in the message.");
    }

    private static void Check(bool value, string message)
    {
        if (!value)
            throw new Exception(message);
    }

    private static void Equal<T>(T expected, T actual, string message) =>
        Check(EqualityComparer<T>.Default.Equals(expected, actual), $"{message}: expected '{expected}', got '{actual}'.");

    private sealed class Rig
    {
        internal readonly FakeSocket Socket = new();
        internal FakeMicrophone Microphone { get; private set; } = null!;
        internal int ConnectionCount { get; private set; }
        internal float LastLevel { get; private set; }
        private readonly TaskCompletionSource<WebSocket> connection = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private readonly Channel<string> previews = Channel.CreateUnbounded<string>();

        internal LiveDictation Start(CancellationToken cancellation = default, TimeSpan? timeout = null) => new(
            (frame, stopped) => Microphone = new FakeMicrophone(frame, stopped), token =>
            {
                ConnectionCount++;
                return connection.Task.WaitAsync(token);
            }, new ProgressSink<string>(value => previews.Writer.TryWrite(value)),
            new ProgressSink<float>(value => LastLevel = value), cancellation, timeout);

        internal async Task ConnectAsync()
        {
            connection.SetResult(Socket);
            Socket.Reply("""{"type":"session.created"}""");
            using var request = await Socket.NextRequestAsync();
            var root = request.RootElement;
            Equal("session.update", root.GetProperty("type").GetString(), "Initial event");
            var session = root.GetProperty("session");
            Equal("transcription", session.GetProperty("type").GetString(), "Session type");
            var input = session.GetProperty("audio").GetProperty("input");
            Equal("audio/pcm", input.GetProperty("format").GetProperty("type").GetString(), "Audio format");
            Equal(24_000, input.GetProperty("format").GetProperty("rate").GetInt32(), "Live sample rate");
            var transcription = input.GetProperty("transcription");
            Equal("gpt-live-transcribe", transcription.GetProperty("model").GetString(), "Live transcription model");
            Equal("pl", transcription.GetProperty("languages").EnumerateArray().Single().GetString(), "Polish language");
            Equal(JsonValueKind.Null, input.GetProperty("turn_detection").ValueKind, "Manual commit only");
            Check(!Socket.HasOutbound, "Audio must wait for the configured session.");
            Socket.Reply("""{"type":"session.updated"}""");
        }

        internal Task<string> NextPreviewAsync() => previews.Reader.ReadAsync().AsTask().WaitAsync(WaitLimit);

        internal async Task ExpectAudioAsync(byte[] expected)
        {
            using var message = await Socket.NextRequestAsync();
            var root = message.RootElement;
            Equal("input_audio_buffer.append", root.GetProperty("type").GetString(), "Audio message type");
            Check(root.GetProperty("audio").GetBytesFromBase64().SequenceEqual(expected), "PCM lost, reordered or modified.");
        }

        internal async Task ExpectCommitAsync()
        {
            using var message = await Socket.NextRequestAsync();
            Equal("input_audio_buffer.commit", message.RootElement.GetProperty("type").GetString(), "Commit message type");
        }

        internal void CommitAcknowledged(string id) => Socket.Reply(JsonSerializer.Serialize(new
        {
            type = "input_audio_buffer.committed",
            item_id = id
        }));

        internal void TranscriptEvent(string kind, string id, string text, bool fragmented = false) =>
            Socket.Reply(JsonSerializer.Serialize(new
            {
                type = TranscriptPrefix + kind,
                item_id = id,
                content_index = 0,
                delta = kind == "delta" ? text : null,
                transcript = kind == "completed" ? text : null
            }, new JsonSerializerOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping }), fragmented);
    }

    private sealed class FakeMicrophone(Func<byte[], bool> frame, Action<Exception?> stopped) : IDictationMicrophone
    {
        private readonly object gate = new();
        private bool closed;
        internal byte[]? LastFrame { get; set; }
        internal bool Closed { get { lock (gate) return closed; } }

        internal bool Push(byte[] pcm)
        {
            lock (gate)
            {
                Check(!closed, "The fake microphone is closed.");
                try
                {
                    if (frame(pcm))
                        return true;
                    Close();
                }
                catch (Exception error)
                {
                    Close(error);
                }
                return false;
            }
        }

        public void Stop()
        {
            lock (gate)
            {
                if (!closed && LastFrame is not null)
                    Push(LastFrame);
                Close();
            }
        }

        public void Dispose()
        {
            lock (gate)
                Close();
        }

        private void Close(Exception? error = null)
        {
            if (closed)
                return;
            closed = true;
            stopped(error);
        }
    }

    private sealed class ProgressSink<T>(Action<T> onReport) : IProgress<T>
    {
        public void Report(T value) => onReport(value);
    }

    private sealed class RejectedRequest(HttpStatusCode status) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token) =>
            Task.FromResult(new HttpResponseMessage(status));
    }

    private sealed class FakeSocket : WebSocket
    {
        private readonly Channel<(byte[] bytes, bool end)> inbound = Channel.CreateUnbounded<(byte[], bool)>();
        private readonly Channel<string> outbound = Channel.CreateUnbounded<string>();
        public override WebSocketCloseStatus? CloseStatus => null;
        public override string? CloseStatusDescription => null;
        public override WebSocketState State => WebSocketState.Open;
        public override string? SubProtocol => null;
        internal bool HasOutbound => outbound.Reader.TryPeek(out _);

        public override void Abort() => Dispose();
        public override void Dispose() => inbound.Writer.TryComplete();
        public override Task CloseAsync(WebSocketCloseStatus status, string? reason, CancellationToken token) => Task.CompletedTask;
        public override Task CloseOutputAsync(WebSocketCloseStatus status, string? reason, CancellationToken token) => Task.CompletedTask;

        public override async Task<WebSocketReceiveResult> ReceiveAsync(ArraySegment<byte> buffer, CancellationToken token)
        {
            var (bytes, end) = await inbound.Reader.ReadAsync(token);
            bytes.CopyTo(buffer.AsSpan());
            return new WebSocketReceiveResult(bytes.Length, WebSocketMessageType.Text, end);
        }

        public override Task SendAsync(ArraySegment<byte> buffer, WebSocketMessageType type, bool end, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            Check(type == WebSocketMessageType.Text && end, "Expected a complete outbound text event.");
            outbound.Writer.TryWrite(Encoding.UTF8.GetString(buffer));
            return Task.CompletedTask;
        }

        internal void Reply(string json, bool fragmented = false)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(json);
            if (fragmented)
            {
                int split = Array.FindIndex(bytes, value => value >= 0xc0) + 1;
                if (split == 0)
                    split = bytes.Length / 2;
                inbound.Writer.TryWrite((bytes[..split], false));
                bytes = bytes[split..];
            }
            inbound.Writer.TryWrite((bytes, true));
        }

        internal async Task<JsonDocument> NextRequestAsync() =>
            JsonDocument.Parse(await outbound.Reader.ReadAsync().AsTask().WaitAsync(WaitLimit));
    }
}
