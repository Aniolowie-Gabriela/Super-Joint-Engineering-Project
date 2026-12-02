using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Channels;
using System.Threading.Tasks;

namespace Atlas2;

internal interface IDictationMicrophone : IDisposable
{
    void Stop();
}

internal sealed class LiveDictation : IDisposable
{
    private const int MaxAudioBytes = Voice.MaxRecordingSeconds * WaveInput.LiveBytesPerSecond;
    private const int MaxEventBytes = 64 * 1024;
    private const int MaxTranscriptChars = 2_000;
    private const string TranscriptEventPrefix = "conversation.item.input_audio_transcription.";
    private static readonly TimeSpan ConnectionTimeout = TimeSpan.FromSeconds(8);
    private static readonly TimeSpan SendTimeout = TimeSpan.FromSeconds(8);
    private static readonly TimeSpan FinalizationTimeout = TimeSpan.FromSeconds(15);
    private static readonly byte[] SessionUpdate = JsonSerializer.SerializeToUtf8Bytes(new
    {
        type = "session.update",
        session = new
        {
            type = "transcription",
            audio = new
            {
                input = new
                {
                    format = new { type = "audio/pcm", rate = WaveInput.LiveSampleRate },
                    transcription = new { model = "gpt-live-transcribe", languages = new[] { "pl" }, delay = "low" },
                    turn_detection = (object?)null
                }
            }
        }
    });
    private static readonly byte[] Commit = """{"type":"input_audio_buffer.commit"}"""u8.ToArray();

    // Ten seconds of 50 ms audio frames, including audio captured while connecting.
    private readonly Channel<byte[]> audio = Channel.CreateBounded<byte[]>(new BoundedChannelOptions(200)
    {
        SingleReader = true,
        SingleWriter = true,
        FullMode = BoundedChannelFullMode.Wait
    });
    private readonly IDictationMicrophone microphone;
    private readonly IProgress<float> level;
    private readonly IProgress<string> transcript;
    private readonly CancellationToken token;
    private readonly TimeSpan finalizationTimeout;
    private readonly CancellationTokenSource microphoneDeadline = new();
    private CancellationTokenSource? lifetime;
    private Exception? captureError;
    private int capturedBytes;

    internal LiveDictation(Func<Func<byte[], bool>, Action<Exception?>, IDictationMicrophone> openMicrophone,
        Func<CancellationToken, Task<WebSocket>> connect, IProgress<string> transcript, IProgress<float> level,
        CancellationToken cancellation, TimeSpan? testTimeout = null)
    {
        cancellation.ThrowIfCancellationRequested();
        this.transcript = transcript;
        this.level = level;
        finalizationTimeout = testTimeout ?? FinalizationTimeout;
        lifetime = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        token = lifetime.Token;

        try
        {
            microphone = openMicrophone(AcceptFrame, OnMicrophoneStopped);
        }
        catch
        {
            lifetime.Dispose();
            microphoneDeadline.Dispose();
            throw;
        }

        Completion = RunAsync(connect, testTimeout);
    }

    public Task<string> Completion { get; }

    public void Stop() => microphone.Stop();

    public void Dispose()
    {
        using var cancellation = Interlocked.Exchange(ref lifetime, null);
        try { cancellation?.Cancel(); }
        finally { microphone.Dispose(); }
    }

    private bool AcceptFrame(byte[] frame)
    {
        token.ThrowIfCancellationRequested();
        if (frame.Length == 0)
            return true;
        if (frame.Length % sizeof(short) != 0 || frame.Length > WaveInput.LiveFrameBytes)
            throw new InvalidOperationException("Mikrofon zwrócił nieczytelny dźwięk. Spróbuj ponownie.");

        int remaining = MaxAudioBytes - capturedBytes;
        if (remaining == 0)
            return false;
        if (frame.Length > remaining)
            frame = frame[..remaining];

        if (!audio.Writer.TryWrite(frame))
            throw new InvalidOperationException("Połączenie nie nadąża z przesyłaniem nagrania. Spróbuj ponownie.");

        capturedBytes += frame.Length;
        level.Report(MeasureLevel(frame));
        return capturedBytes < MaxAudioBytes;
    }

    private void OnMicrophoneStopped(Exception? error)
    {
        Volatile.Write(ref captureError, error);
        // Bound the entire wait after Stop, including sending any frames queued before the commit.
        // A capture error also interrupts the socket handshake or a blocked audio send.
        microphoneDeadline.CancelAfter(error is null ? finalizationTimeout : TimeSpan.Zero);
        audio.Writer.TryComplete(error);
    }

    internal static float MeasureLevel(ReadOnlySpan<byte> pcm)
    {
        int samples = pcm.Length / sizeof(short);
        if (samples == 0)
            return 0;

        double sumSquares = 0;
        for (int i = 0; i < samples; i++)
        {
            short sample = BinaryPrimitives.ReadInt16LittleEndian(pcm[(i * sizeof(short))..]);
            double normalized = sample / 32768d;
            sumSquares += normalized * normalized;
        }
        return (float)Math.Sqrt(sumSquares / samples);
    }

    private async Task<string> RunAsync(Func<CancellationToken, Task<WebSocket>> connect, TimeSpan? testTimeout)
    {
        try
        {
            using var session = CancellationTokenSource.CreateLinkedTokenSource(token, microphoneDeadline.Token);
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(session.Token);
            deadline.CancelAfter(testTimeout ?? ConnectionTimeout);
            using WebSocket socket = await connect(deadline.Token).ConfigureAwait(false);
            await WaitForEventAsync(socket, "session.created", deadline.Token).ConfigureAwait(false);
            await SendAsync(socket, SessionUpdate, deadline.Token).ConfigureAwait(false);
            await WaitForEventAsync(socket, "session.updated", deadline.Token).ConfigureAwait(false);
            deadline.CancelAfter(Timeout.InfiniteTimeSpan);
            session.Token.ThrowIfCancellationRequested();

            string final = await TranscribeAsync(socket, testTimeout ?? SendTimeout, session.Token).ConfigureAwait(false);
            session.Token.ThrowIfCancellationRequested();
            return final;
        }
        catch (Exception failure) when (failure is not LunaAuthenticationException &&
            !token.IsCancellationRequested && Volatile.Read(ref captureError) is { } error)
        {
            throw new InvalidOperationException(error.Message, error);
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            throw new InvalidOperationException("OpenAI nie odpowiedziało na czas. Spróbuj ponownie.");
        }
        catch (WebSocketException) when (token.IsCancellationRequested)
        {
            throw new OperationCanceledException(token);
        }
        catch (WebSocketException)
        {
            throw new InvalidOperationException("Połączenie z OpenAI zostało przerwane. Sprawdź internet i spróbuj ponownie.");
        }
        catch (JsonException)
        {
            throw UnreadableEvent();
        }
        finally
        {
            microphone.Dispose();
            microphoneDeadline.Dispose();
            Interlocked.Exchange(ref lifetime, null)?.Dispose();
        }
    }

    private async Task<string> TranscribeAsync(WebSocket socket, TimeSpan sendTimeout, CancellationToken cancellation)
    {
        using var exchange = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        var receive = ReceiveTranscriptAsync(socket, exchange.Token);
        var send = SendAudioAsync(socket, sendTimeout, exchange.Token);
        try
        {
            if (await Task.WhenAny(send, receive).ConfigureAwait(false) == receive)
                await receive.ConfigureAwait(false);
            if (!await send.ConfigureAwait(false))
                return string.Empty;

            return await receive.ConfigureAwait(false);
        }
        finally
        {
            // An error or cancellation in either direction releases the other operation as well.
            exchange.Cancel();
            try { await Task.WhenAll(send, receive).ConfigureAwait(false); }
            catch (Exception) { } // Preserve the result or exception returned by the exchange above.
        }
    }

    private async Task<bool> SendAudioAsync(WebSocket socket, TimeSpan timeout, CancellationToken cancellation)
    {
        bool hasSignal = false;
        await foreach (byte[] frame in audio.Reader.ReadAllAsync(cancellation).ConfigureAwait(false))
        {
            cancellation.ThrowIfCancellationRequested();
            hasSignal = hasSignal || frame.AsSpan().IndexOfAnyExcept((byte)0) >= 0;
            byte[] message = JsonSerializer.SerializeToUtf8Bytes(new
            {
                type = "input_audio_buffer.append",
                audio = Convert.ToBase64String(frame)
            });
            await SendWithTimeoutAsync(socket, message, timeout, cancellation).ConfigureAwait(false);
        }

        // Preserve the timing of every frame, but never ask for a final transcript of digital silence.
        if (hasSignal)
            await SendWithTimeoutAsync(socket, Commit, timeout, cancellation).ConfigureAwait(false);
        return hasSignal;
    }

    private async Task<string> ReceiveTranscriptAsync(WebSocket socket, CancellationToken cancellation)
    {
        // The first delta can arrive while the microphone is still open. The commit
        // later identifies the one item whose final transcript can finish this session.
        var items = new Dictionary<string, TranscriptItem>(StringComparer.Ordinal);
        string? previewId = null;
        string? committedId = null;
        string lastPreview = string.Empty;
        while (true)
        {
            using var message = await ReadMessageAsync(socket, cancellation).ConfigureAwait(false);
            JsonElement data = message.RootElement;
            string eventType = ReadEventType(data);
            if (eventType == "input_audio_buffer.committed")
            {
                if (committedId is not null || ReadString(data, "item_id") is not { Length: > 0 } itemId)
                    throw UnreadableEvent();
                committedId = itemId;
                previewId = itemId;
            }
            else if (eventType is TranscriptEventPrefix + "delta" or TranscriptEventPrefix + "completed" or TranscriptEventPrefix + "failed")
            {
                if (ReadString(data, "item_id") is not { Length: > 0 } itemId)
                    throw UnreadableEvent();
                if (data.TryGetProperty("content_index", out var index)
                    ? index.ValueKind != JsonValueKind.Number || !index.TryGetInt32(out int part) || part != 0
                    : eventType != TranscriptEventPrefix + "delta")
                    throw UnreadableEvent();
                if (committedId is not null && itemId != committedId)
                    continue;

                if (!items.TryGetValue(itemId, out var item))
                    items.Add(itemId, item = new TranscriptItem());
                switch (eventType)
                {
                    case TranscriptEventPrefix + "delta":
                        if (ReadString(data, "delta") is not { Length: > 0 } delta)
                            continue;
                        item.Partial.Append(delta);
                        CheckTextLength(item.Partial.Length);
                        previewId ??= itemId;
                        break;
                    case TranscriptEventPrefix + "completed":
                        item.Final = (ReadString(data, "transcript") ?? throw UnreadableEvent()).Trim();
                        CheckTextLength(item.Final.Length);
                        break;
                    case TranscriptEventPrefix + "failed":
                        item.Failed = true;
                        break;
                }
            }

            if (committedId is not null && items.TryGetValue(committedId, out var result))
            {
                if (result.Failed)
                    throw new InvalidOperationException("OpenAI nie rozpoznało nagrania. Spróbuj ponownie.");
                if (result.Final is not null)
                    return result.Final;
            }

            string preview = previewId is not null && items.TryGetValue(previewId, out var visible)
                ? visible.Partial.ToString().Trim() : string.Empty;
            if (preview != lastPreview)
            {
                cancellation.ThrowIfCancellationRequested();
                transcript.Report(preview);
                lastPreview = preview;
            }
        }
    }

    private static void CheckTextLength(int length)
    {
        if (length > MaxTranscriptChars)
            throw new InvalidOperationException("Pytanie jest za długie. Zapytaj krócej.");
    }

    private static async Task WaitForEventAsync(WebSocket socket, string expected, CancellationToken cancellation)
    {
        while (true)
        {
            using var message = await ReadMessageAsync(socket, cancellation).ConfigureAwait(false);
            if (ReadEventType(message.RootElement) == expected)
                return;
        }
    }

    internal static async Task<JsonDocument> ReadMessageAsync(WebSocket socket, CancellationToken cancellation,
        int sizeLimit = MaxEventBytes)
    {
        using var message = new MemoryStream();
        byte[] chunk = new byte[4096];
        WebSocketReceiveResult result;
        do
        {
            result = await socket.ReceiveAsync(new ArraySegment<byte>(chunk), cancellation).ConfigureAwait(false);
            if (result.MessageType == WebSocketMessageType.Close)
                throw new WebSocketException(WebSocketError.ConnectionClosedPrematurely);
            if (result.MessageType != WebSocketMessageType.Text || message.Length + result.Count > sizeLimit)
                throw new InvalidDataException("OpenAI zwróciło nieczytelne dane głosowe.");

            message.Write(chunk, 0, result.Count);
        } while (!result.EndOfMessage);

        return JsonDocument.Parse(message.GetBuffer().AsMemory(0, (int)message.Length));
    }

    private static string ReadEventType(JsonElement data)
    {
        string type = ReadString(data, "type") ?? throw UnreadableEvent();
        if (type != "error")
            return type;

        data.TryGetProperty("error", out var error);
        string? code = ReadString(error, "code");
        string? errorType = ReadString(error, "type");
        if (errorType == "authentication_error" || code is "invalid_api_key" or "missing_api_key" or "invalid_authentication")
            throw new LunaAuthenticationException(LunaAuthenticationException.InvalidKeyMessage);
        if (errorType == "permission_error" || code is "insufficient_permissions" or "permission_denied")
            throw new LunaAuthenticationException(LunaAuthenticationException.PermissionMessage);

        throw new InvalidOperationException(code switch
        {
            "input_audio_buffer_commit_empty" => "Nagranie jest za krótkie. Spróbuj ponownie.",
            "rate_limit_exceeded" or "insufficient_quota" => "OpenAI zgłosiło limit użycia. Sprawdź rozliczenia projektu.",
            _ => "OpenAI odrzuciło transkrypcję. Spróbuj ponownie."
        });
    }

    private static string? ReadString(JsonElement data, string name) =>
        data.ValueKind == JsonValueKind.Object && data.TryGetProperty(name, out var value) &&
        value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private static InvalidOperationException UnreadableEvent() =>
        new("OpenAI zwróciło nieczytelną transkrypcję. Spróbuj ponownie.");

    private static Task SendAsync(WebSocket socket, byte[] message, CancellationToken cancellation) =>
        socket.SendAsync(new ArraySegment<byte>(message), WebSocketMessageType.Text, true, cancellation);

    private static async Task SendWithTimeoutAsync(WebSocket socket, byte[] message, TimeSpan timeout,
        CancellationToken cancellation)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        deadline.CancelAfter(timeout);
        deadline.Token.ThrowIfCancellationRequested();
        await SendAsync(socket, message, deadline.Token).ConfigureAwait(false);
    }

    private sealed class TranscriptItem
    {
        internal readonly StringBuilder Partial = new();
        internal string? Final;
        internal bool Failed;
    }
}
