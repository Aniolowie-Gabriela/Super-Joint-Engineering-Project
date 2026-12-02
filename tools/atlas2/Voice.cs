using System;
using System.Media;

namespace Atlas2;

internal sealed class Voice : IDisposable
{
    public const int MaxRecordingSeconds = 20;

    private readonly WaveInput microphone = new(MaxRecordingSeconds);
    private WaveInput.LiveCapture? liveMicrophone;
    private SoundPlayer? speaker;
    private bool disposed;

    public void StartRecording()
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        if (liveMicrophone?.IsOpen == true)
            throw new InvalidOperationException("Nagrywanie już trwa.");
        StopSpeaking();
        microphone.Start();
    }

    internal IDictationMicrophone StartLiveRecording(Func<byte[], bool> frame, Action<Exception?> stopped)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        if (microphone.IsRecording || liveMicrophone?.IsOpen == true)
            throw new InvalidOperationException("Nagrywanie już trwa.");

        StopSpeaking();
        liveMicrophone = new WaveInput.LiveCapture(MaxRecordingSeconds, frame, stopped);
        return liveMicrophone;
    }

    public byte[] StopRecording()
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        return microphone.Stop();
    }

    public void PlayReply(byte[] wav)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        StopSpeaking();
        speaker = new SoundPlayer(new MemoryStream(wav, writable: false));
        try
        {
            speaker.Load();
            speaker.Play();
        }
        catch
        {
            StopSpeaking();
            throw;
        }
    }

    public void StopSpeaking()
    {
        if (speaker is not { } current) return;
        speaker = null;
        current.Stop();
        current.Stream?.Dispose();
        current.Dispose();
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        liveMicrophone?.Dispose();
        microphone.Dispose();
        StopSpeaking();
    }
}
