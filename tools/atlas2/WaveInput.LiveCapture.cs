using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;

namespace Atlas2;

internal sealed partial class WaveInput
{
    internal const int LiveSampleRate = 24_000;
    internal const int LiveBytesPerSecond = LiveSampleRate * BlockAlign;
    internal const int LiveFrameBytes = LiveBytesPerSecond / 20;

    internal sealed class LiveCapture : IDictationMicrophone
    {
        private const uint CallbackEvent = 0x00050000;
        private const uint HeaderDone = 0x00000001;
        private const int NativeBufferCount = 8;
        private const string StartFailure = "Nie udało się uruchomić mikrofonu";
        private const string StopFailure = "Nie udało się zakończyć nagrania";
        private readonly object gate = new();
        private readonly AutoResetEvent dataReady = new(false);
        private readonly List<Buffer> buffers = new(NativeBufferCount);
        private readonly Queue<Buffer> queued = new(NativeBufferCount);
        private Func<byte[], bool>? frame;
        private Action<Exception?>? stopped;
        private IntPtr handle;
        private Buffer? lastQueued;
        private bool running;

        internal LiveCapture(int maxSeconds, Func<byte[], bool> frame, Action<Exception?> stopped)
        {
            this.frame = frame;
            this.stopped = stopped;
            try
            {
                var format = PcmFormat(LiveSampleRate);
                Check(waveInOpen(out IntPtr input, uint.MaxValue, ref format,
                    dataReady.SafeWaitHandle.DangerousGetHandle(), IntPtr.Zero, CallbackEvent), StartFailure);
                handle = input;
                for (int i = 0; i < NativeBufferCount; i++)
                {
                    var buffer = new Buffer();
                    buffers.Add(buffer);
                    Check(waveInPrepareHeader(handle, buffer.Header, HeaderSize), StartFailure);
                    buffer.Prepared = true;
                    Enqueue(buffer);
                }

                Check(waveInStart(handle), StartFailure);
                running = true;
                long started = Stopwatch.GetTimestamp();
                // Only the reader waits on dataReady. Stop can release WinMM without waiting for it.
                _ = Task.Factory.StartNew(() => ReadFrames(started, TimeSpan.FromSeconds(maxSeconds)),
                    CancellationToken.None, TaskCreationOptions.LongRunning, TaskScheduler.Default);
            }
            catch
            {
                ReleaseDevice();
                ReleaseWakeEvent();
                throw;
            }
        }

        internal bool IsOpen
        {
            get { lock (gate) return handle != IntPtr.Zero; }
        }

        public void Stop()
        {
            lock (gate)
                Finish(keepLastFrame: true);
        }

        public void Dispose()
        {
            lock (gate)
                Finish(keepLastFrame: false);
        }

        private void ReadFrames(long started, TimeSpan duration)
        {
            try
            {
                while (true)
                {
                    var remaining = duration - Stopwatch.GetElapsedTime(started);
                    bool timedOut = remaining <= TimeSpan.Zero || !dataReady.WaitOne(remaining);
                    lock (gate)
                    {
                        if (!running)
                            return;

                        if (timedOut)
                        {
                            Finish(keepLastFrame: true);
                            return;
                        }
                        CheckForInputOverrun();
                        if (Drain(requeue: true))
                            continue;

                        Finish(keepLastFrame: false);
                        return;
                    }
                }
            }
            catch (Exception error)
            {
                lock (gate)
                    Finish(keepLastFrame: false, error);
            }
            finally
            {
                lock (gate)
                    ReleaseWakeEvent();
            }
        }

        private void Finish(bool keepLastFrame, Exception? error = null)
        {
            if (!running)
                return;
            running = false;
            try
            {
                if (keepLastFrame)
                {
                    CheckForInputOverrun();
                    // Stop returns the partially filled current header, leaving empty headers queued.
                    Check(waveInStop(handle), StopFailure);
                    Drain(requeue: false);
                }
            }
            catch (Exception failure)
            {
                error ??= failure;
            }
            finally
            {
                var releaseError = ReleaseDevice();
                dataReady.Set();
                var onStopped = stopped;
                frame = null;
                stopped = null;
                onStopped?.Invoke(error ?? releaseError);
            }
        }

        private bool Drain(bool requeue)
        {
            // The driver receives headers in FIFO order. Stop also drains them in that order.
            while (queued.TryPeek(out var buffer))
            {
                WaveHeader header = ReadHeader(buffer);
                if ((header.Flags & HeaderDone) == 0)
                    break;
                queued.Dequeue();

                int length = (int)Math.Min(header.BytesRecorded, LiveFrameBytes);
                length -= length % BlockAlign;
                if (length > 0)
                {
                    var pcm = new byte[length];
                    Marshal.Copy(buffer.Data, pcm, 0, length);
                    if (!frame!(pcm))
                        return false;
                }

                if (requeue)
                    Enqueue(buffer);
            }
            return true;
        }

        private void Enqueue(Buffer buffer)
        {
            Check(waveInAddBuffer(handle, buffer.Header, HeaderSize), "Nie udało się pobrać dźwięku z mikrofonu");
            queued.Enqueue(buffer);
            lastQueued = buffer;
        }

        private void CheckForInputOverrun()
        {
            // If the last queued header has returned, there is nowhere left for WinMM to record.
            if (lastQueued is not null && (ReadHeader(lastQueued).Flags & HeaderDone) != 0)
                throw new InvalidOperationException("Mikrofon nie nadążył z nagraniem. Spróbuj ponownie.");
        }

        private static WaveHeader ReadHeader(Buffer buffer) => Marshal.PtrToStructure<WaveHeader>(buffer.Header);

        private Exception? ReleaseDevice()
        {
            if (handle == IntPtr.Zero)
                return null;

            uint result = waveInReset(handle);
            foreach (var buffer in buffers)
                if (buffer.Prepared && waveInUnprepareHeader(handle, buffer.Header, HeaderSize) == 0)
                    buffer.Prepared = false;

            uint close = waveInClose(handle);
            if (close == 0)
                handle = IntPtr.Zero;

            foreach (var buffer in buffers)
                if (handle == IntPtr.Zero || !buffer.Prepared)
                    buffer.Free();

            try
            {
                Check(close != 0 ? close : result, "Nie udało się zwolnić mikrofonu");
                return null;
            }
            catch (InvalidOperationException error)
            {
                return error;
            }
        }

        private void ReleaseWakeEvent()
        {
            // Keep the native event valid if a broken driver still references it after a failed close.
            if (handle != IntPtr.Zero)
                dataReady.SafeWaitHandle.SetHandleAsInvalid();
            dataReady.Dispose();
        }

        private sealed class Buffer
        {
            internal readonly IntPtr Header;
            internal readonly IntPtr Data;
            internal bool Prepared;

            internal Buffer()
            {
                Data = Marshal.AllocHGlobal(LiveFrameBytes);
                try
                {
                    Header = Marshal.AllocHGlobal((int)HeaderSize);
                    Marshal.StructureToPtr(new WaveHeader { Data = Data, BufferLength = LiveFrameBytes }, Header, false);
                }
                catch
                {
                    Free();
                    throw;
                }
            }

            internal void Free()
            {
                Marshal.FreeHGlobal(Header);
                Marshal.FreeHGlobal(Data);
            }
        }
    }
}
