using System.ComponentModel;
using System.Diagnostics;

namespace Atlas2;

internal sealed class TestCredentialStore : ILunaCredentialStore
{
    internal LunaCredential? Credential;
    internal int Writes;
    internal bool FailReads, FailWrites, FailDeletes;

    public LunaCredential? Read() => FailReads ? throw new Win32Exception(5) : Credential;

    public bool Save(LunaCredential credential, Guid? expectedRevision = null)
    {
        if (FailWrites) throw new Win32Exception(5);
        if (expectedRevision is Guid expected && Credential?.Revision != expected) return false;
        Writes++;
        Credential = credential;
        return true;
    }

    public bool Delete(Guid expectedRevision)
    {
        if (FailDeletes) throw new Win32Exception(5);
        if (Credential?.Revision != expectedRevision) return false;
        Credential = null;
        return true;
    }
}

internal sealed partial class CoachForm
{
    internal static void VerifyCredentials()
    {
        VerifyConcurrentCredentialChanges();

        const string systemKey = "test-system-key";
        const string manualKey = "test-manual-key";
        const string newKey = "test-replacement-key";
        Environment.SetEnvironmentVariable("OPENAI_API_KEY", systemKey, EnvironmentVariableTarget.Process);
        string? consumedKey = TakeEnvironmentKey();
        var child = new ProcessStartInfo { UseShellExecute = false };
        Check(consumedKey == systemKey && !child.Environment.ContainsKey("OPENAI_API_KEY"),
            "the process consumes its system key before starting child processes");
        var store = new TestCredentialStore();
        using (var first = new CoachForm(store, systemKey))
        {
            Check(first.luna is null && first.keyBox.UseSystemPasswordChar && first.keyBox.TextLength == 0,
                "system key requires approval and is never filled in");
            RaiseClick(first.useAvailableKey);
            Check(first.luna?.Key == systemKey && store.Writes == 0 && first.keyBox.TextLength == 0,
                "explicit system opt-in does not persist its key");
            RaiseClick(first.onlineSettings);
            RaiseClick(first.changeOpenAiKey);
            first.keyBox.Text = manualKey;
            RaiseClick(first.saveOpenAiKey);
            Check(first.luna?.Key == manualKey && store.Credential is { StartEnabled: true, Key: manualKey } &&
                first.keyBox.TextLength == 0 && !first.onlineSettingsOpen && first.AcceptButton == first.ask,
                "manual replacement takes priority, clears the password field and returns to the conversation");
        }

        var game = new GameAnchor(91, 700, new Rectangle(0, 0, 1280, 720), null);
        using (var restarted = new CoachForm(store, systemKey))
        {
            Check(restarted.luna is { Key: manualKey, Discussions: 0, LastDictation: null } &&
                restarted.keyBox.TextLength == 0 &&
                restarted.keyBox.AccessibilityObject.Value?.Contains(manualKey) != true,
                "approved key restores without network, microphone or exposing the key in the password field");
            var client = restarted.luna!;
            restarted.allowConversation = true;
            restarted.EnterGame(game);
            restarted.questionBox.Text = "Szkic do zachowania";
            restarted.OpenConversation(game, rememberPointer: false, voiceSettings: true);
            Check(ReferenceEquals(restarted.luna, client) && restarted.onlineSettingsOpen && !restarted.editingOnlineKey,
                "opening voice settings keeps the connection ready and key editing closed");
            restarted.OpenQuestion(game);
            Check(!restarted.onlineSettingsOpen && restarted.questionBox.Text == "Szkic do zachowania",
                "F7 returns directly to the conversation and its draft");

            restarted.EnterGame(game);
            Check(restarted.dock.State.CanUseVoice && restarted.dock.State.Primary == LunaDockAction.Record,
                "restored client offers the microphone");
            restarted.StartDictation(game, fromHotkey: false);
            client.LastDictation!.Publish("Mam szkic pytania", 0.5f);
            PumpUntil(() => restarted.dictation?.Transcript == "Mam szkic pytania", "partial transcription");
            client.LastDictation.Fail(new LunaAuthenticationException("Klucz nie ma dostępu do tej usługi."));
            PumpUntil(() => restarted.dock.State.Primary == LunaDockAction.VoiceSettings, "authentication recovery");
            Check(restarted.luna is null && restarted.dockDraft?.Text == "Mam szkic pytania" &&
                store.Credential is { StartEnabled: false, Key: manualKey }, "403 pauses autostart and retains recognized speech");
        }
        GameWindow.AtlasActive = true;
        GameWindow.ForegroundGame = null;

        using (var rejected = new CoachForm(store, systemKey))
        {
            Check(rejected.luna is null && rejected.useAvailableKey.Text == "Włącz zapisanym kluczem",
                "rejected stored key is inactive and system key does not take over");
            rejected.keyBox.Text = newKey;
            RaiseClick(rejected.saveOpenAiKey);
            Check(rejected.luna?.Key == newKey && store.Credential is { StartEnabled: true, Key: newKey },
                "new key replaces the rejected one");
            Check(rejected.turnOffOpenAi.Text == "Wyłącz OpenAI i usuń klucz", "disable action describes deleting the saved key");
            store.FailDeletes = true;
            RaiseClick(rejected.turnOffOpenAi);
            Check(rejected.luna is null && rejected.status.Text.Contains("Windows nie usunął klucza"),
                "failed removal disconnects for this run and reports the remaining saved key");
            store.FailDeletes = false;
            RaiseClick(rejected.turnOffOpenAi);
            Check(store.Credential is null, "retry removes the saved key");
        }

        using (var disabled = new CoachForm(store, systemKey))
        {
            Check(disabled.luna is null && disabled.useAvailableKey.Text == "Włącz z kluczem systemowym",
                "restarting after removal requires opt-in for the system key");
        }

        store.FailReads = true;
        store.FailWrites = true;
        using (var unavailable = new CoachForm(store, null))
        {
            Check(unavailable.luna is null && unavailable.status.Text.Contains("Windows nie udostępnił"),
                "store read error is visible and starts offline");
            unavailable.keyBox.Text = manualKey;
            RaiseClick(unavailable.saveOpenAiKey);
            Check(unavailable.luna is null && unavailable.keyBox.TextLength == 0 &&
                unavailable.status.Text.Contains("Windows nie zapisał"), "store write error leaves no unconfirmed activation");
            unavailable.questionBox.Text = "Jaka jest data?";
            RaiseClick(unavailable.ask);
            Check(unavailable.answerBox.Text.Contains("1444"), "local questions survive store failures");
        }
    }

    private static void VerifyConcurrentCredentialChanges()
    {
        const string oldKey = "test-previous-key";
        const string newKey = "test-newer-key";
        var store = new TestCredentialStore { Credential = new LunaCredential(oldKey, startEnabled: true) };
        using var lateError = new CoachForm(store, null);
        using var lateDisable = new CoachForm(store, null);
        using var change = new CoachForm(store, null);
        change.keyBox.Text = newKey;
        RaiseClick(change.saveOpenAiKey);
        var replacement = store.Credential;
        Check(replacement is { Key: newKey, StartEnabled: true }, "the other window saved a replacement key");
        lateError.RejectOnlineKey("OpenAI odrzuciło klucz.");
        Check(lateError.luna is null && ReferenceEquals(store.Credential, replacement),
            "late 401 cannot overwrite the replacement key");
        RaiseClick(lateDisable.turnOffOpenAi);
        Check(lateDisable.luna is null && ReferenceEquals(store.Credential, replacement),
            "disabling in the stale window cannot delete the replacement key");

        using var lateAfterRemoval = new CoachForm(store, null);
        RaiseClick(change.turnOffOpenAi);
        Check(store.Credential is null, "the window with the current key removes it");
        lateAfterRemoval.RejectOnlineKey("OpenAI odrzuciło klucz.");
        Check(lateAfterRemoval.luna is null && store.Credential is null, "late 401 cannot restore a deleted key");
    }

    internal static void VerifyCredentialStoreRoundtrip()
    {
        string target = $"AtlasEU4.Tests/Luna/OpenAI/{Guid.NewGuid():N}";
        var store = new LunaCredentialStore(target);
        var otherStore = new LunaCredentialStore(target);
        const string syntheticKey = "test-credential-roundtrip";
        var saved = new LunaCredential(syntheticKey, startEnabled: true);
        var suspended = new LunaCredential(syntheticKey, startEnabled: false);
        try
        {
            Check(store.Read() is null, "unique synthetic credential starts absent");
            Check(store.Save(saved) && otherStore.Read() is { StartEnabled: true, Key: syntheticKey } stored &&
                stored.Revision == saved.Revision, "Credential Manager returns saved credential and revision");
            Check(otherStore.Save(suspended, saved.Revision) && store.Read() is { StartEnabled: false, Key: syntheticKey },
                "Credential Manager returns paused credential");
            Check(!store.Save(saved, saved.Revision) && !otherStore.Delete(saved.Revision),
                "Credential Manager rejects a stale revision for save and deletion");
            Check(store.Delete(suspended.Revision) && !otherStore.Save(saved, suspended.Revision),
                "Credential Manager does not restore a deleted credential from a stale update");
        }
        finally
        {
            if (store.Read() is { } leftover) store.Delete(leftover.Revision);
        }
        Check(store.Read() is null, "synthetic test credential was removed");
    }
}
