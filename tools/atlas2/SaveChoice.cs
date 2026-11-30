namespace Atlas2;

internal sealed record SaveSelection(string Save, int RootIndex);

internal sealed record SaveChoiceOption(SaveSelection Selection, string Label);

internal sealed record SaveChoicePrompt(string Slot, IReadOnlyList<SaveChoiceOption> Options);
