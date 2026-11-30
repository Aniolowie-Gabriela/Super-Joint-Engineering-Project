using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;

namespace Atlas2;

internal sealed class LunaCredential(string key, bool startEnabled, Guid? revision = null, bool authenticationRejected = false)
{
    internal string Key { get; } = key;
    internal bool StartEnabled { get; } = startEnabled;
    internal Guid Revision { get; } = revision ?? Guid.NewGuid();
    internal bool AuthenticationRejected { get; } = authenticationRejected && !startEnabled;
}

internal interface ILunaCredentialStore
{
    LunaCredential? Read();
    bool Save(LunaCredential credential, Guid? expectedRevision = null);
    bool Delete(Guid expectedRevision);
}

internal sealed class LunaCredentialStore(string target = "AtlasEU4/Luna/OpenAI") : ILunaCredentialStore
{
    private const uint Generic = 1;
    private const uint LocalMachine = 2;
    private const int NotFound = 1168;
    private const int Timeout = 1460;
    private const int MaxBlobBytes = 5 * 512;

    internal static bool IsValidKey(string? key) => key is { Length: > 0 and <= MaxBlobBytes / sizeof(char) } &&
        key.All(character => character is > ' ' and < '\u007f');

    public LunaCredential? Read()
    {
        if (!CredRead(target, Generic, 0, out nint pointer))
        {
            int error = Marshal.GetLastWin32Error();
            if (error == NotFound) return null;
            throw new Win32Exception(error);
        }

        var entry = Marshal.PtrToStructure<NativeCredential>(pointer);
        try
        {
            if (entry.Blob == 0 || entry.BlobSize is 0 or > MaxBlobBytes || entry.BlobSize % sizeof(char) != 0 ||
                entry.Comment is not { Length: 33 } comment || comment[0] is not ('0' or '1' or '2') ||
                !Guid.TryParseExact(comment.AsSpan(1), "N", out Guid revision))
                throw new InvalidDataException();
            string key = Marshal.PtrToStringUni(entry.Blob, (int)entry.BlobSize / sizeof(char));
            if (!IsValidKey(key)) throw new InvalidDataException();
            return new LunaCredential(key, comment[0] == '1', revision, authenticationRejected: comment[0] == '2');
        }
        finally
        {
            if (entry.Blob != 0 && entry.BlobSize <= MaxBlobBytes)
                for (int offset = 0; offset < entry.BlobSize; offset++) Marshal.WriteByte(entry.Blob, offset, 0);
            CredFree(pointer);
        }
    }

    public bool Save(LunaCredential credential, Guid? expectedRevision = null) => WithMutationLock(() =>
    {
        if (expectedRevision is Guid expected && Read()?.Revision != expected) return false;
        Write(credential);
        return true;
    });

    private void Write(LunaCredential credential)
    {
        if (!IsValidKey(credential.Key)) throw new ArgumentException("Nieprawidłowy klucz OpenAI.");
        nint blob = Marshal.StringToCoTaskMemUni(credential.Key);
        try
        {
            var entry = new NativeCredential
            {
                Type = Generic,
                TargetName = target,
                Comment = $"{(credential.AuthenticationRejected ? 2 : credential.StartEnabled ? 1 : 0)}{credential.Revision:N}",
                Blob = blob,
                BlobSize = (uint)credential.Key.Length * sizeof(char),
                Persist = LocalMachine,
                UserName = "Luna"
            };
            if (!CredWrite(ref entry, 0)) throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        finally
        {
            Marshal.ZeroFreeCoTaskMemUnicode(blob);
        }
    }

    public bool Delete(Guid expectedRevision) => WithMutationLock(() =>
    {
        if (Read()?.Revision != expectedRevision) return false;
        if (CredDelete(target, Generic, 0)) return true;
        int error = Marshal.GetLastWin32Error();
        if (error != NotFound) throw new Win32Exception(error);
        return false;
    });

    private bool WithMutationLock(Func<bool> mutate)
    {
        using var identity = WindowsIdentity.GetCurrent();
        var user = identity.User ?? throw new Win32Exception(5);
        string targetHash = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(target.ToUpperInvariant())));
        var security = new MutexSecurity();
        security.AddAccessRule(new MutexAccessRule(user, MutexRights.FullControl, AccessControlType.Allow));
        using var gate = MutexAcl.Create(false, $@"Global\AtlasEU4-Luna-Credential-{user.Value}-{targetHash}", out _, security);
        try
        {
            if (!gate.WaitOne(TimeSpan.FromSeconds(2))) throw new Win32Exception(Timeout);
        }
        catch (AbandonedMutexException) { }
        try { return mutate(); }
        finally { gate.ReleaseMutex(); }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct NativeCredential
    {
        public uint Flags;
        public uint Type;
        public string TargetName;
        public string Comment;
        public FILETIME LastWritten;
        public uint BlobSize;
        public nint Blob;
        public uint Persist;
        public uint AttributeCount;
        public nint Attributes;
        public string? TargetAlias;
        public string UserName;
    }

    [DllImport("advapi32.dll", EntryPoint = "CredReadW", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredRead(string target, uint type, uint flags, out nint credential);

    [DllImport("advapi32.dll", EntryPoint = "CredWriteW", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredWrite(ref NativeCredential credential, uint flags);

    [DllImport("advapi32.dll", EntryPoint = "CredDeleteW", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredDelete(string target, uint type, uint flags);

    [DllImport("advapi32.dll", ExactSpelling = true)]
    private static extern void CredFree(nint credential);
}
