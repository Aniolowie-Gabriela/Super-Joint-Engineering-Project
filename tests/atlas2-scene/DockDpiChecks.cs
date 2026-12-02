using System.Runtime.ExceptionServices;
using Atlas2;

internal static class DockDpiChecks
{
    internal static void Run()
    {
        VerifyPlacement();
        ExceptionDispatchInfo? failure = null;
        var thread = new Thread(() =>
        {
            try
            {
                VerifyRepeatedWriting();
                using var view = new LunaDockView { Size = new Size(464, 150) };
                view.SetState(new(LunaDockMode.Draft, "Czy stać mnie na armię?", LunaDockAction.Send,
                    LunaDockAction.EditText, Headline: "Sprawdź pytanie"));
                _ = view.Handle;
                var draft = view.Controls.OfType<RichTextBox>().Single();
                _ = draft.Handle;
                foreach (int dpi in new[] { 144, 192, 96 })
                {
                    if (!view.SetDpi(dpi) || view.DisplayDpi != dpi)
                        throw new Exception("The dock must adopt the new monitor scale.");
                    view.Size = view.MeasureDock(new Size(1000, 420));
                    view.PerformLayout();
                    if (!view.ClientRectangle.Contains(draft.Bounds) || draft.Text != "Czy stać mnie na armię?")
                        throw new Exception("A monitor change must preserve the draft and keep it inside the dock.");
                }
            }
            catch (Exception error) { failure = ExceptionDispatchInfo.Capture(error); }
        });
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        thread.Join();
        failure?.Throw();
        Console.WriteLine("OK: actual draft dock survives changing monitors at 100%, 150% and 200% scale.");
    }

    private static void VerifyRepeatedWriting()
    {
        using var view = new LunaDockView();
        using var editor = new LunaDockEditor();
        _ = editor.Handle;
        var field = editor.Controls.OfType<RichTextBox>().Single();
        _ = field.Handle;
        var send = editor.Controls.OfType<Button>().Single(button => button.Text == "Wyślij");
        var received = new List<string>();
        int opened = 0;
        editor.ActionRequested += reason =>
        {
            if (reason == LunaDockEditReason.Send) received.Add(editor.EditorText);
        };
        view.ActionRequested += action =>
        {
            if (action == LunaDockAction.Write)
            {
                opened++;
                editor.Configure(new Rectangle(0, 0, 464, 128), 96, LunaDockEditMode.Question, "", null);
            }
        };
        view.Size = view.MeasureDock(new Size(900, 600));
        var write = view.Controls.Cast<Control>().Single(c => c.AccessibleName == "Napisz");
        for (int i = 1; i <= 3; i++)
        {
            NativeClick(write);
            Application.DoEvents();
            if (opened != i || field.TextLength != 0 || send.Enabled)
                throw new Exception("Napisz must open a fresh editor every time.");
            field.Text = $"Pytanie {i}";
            // Route Enter through the real editor, without activating any desktop window.
            var enter = Message.Create(field.Handle, 0x0100, (nint)Keys.Enter, 0);
            if (!editor.PreProcessMessage(ref enter))
                throw new Exception("Enter must submit the current text.");
        }
        if (!received.SequenceEqual(new[] { "Pytanie 1", "Pytanie 2", "Pytanie 3" }))
            throw new Exception("Repeated dock clicks must send each current question exactly once.");
        view.SetState(new(LunaDockMode.Minimized));
        view.Size = view.MeasureDock(new Size(900, 600));
        var restore = view.Controls.Cast<Control>().Single(c => c.Visible && c.AccessibleName == "Luna");
        if (!view.ClientRectangle.Contains(restore.Bounds) || restore.Width < 30)
            throw new Exception("The minimized dock must keep its restore button accessible.");
    }

    private static void NativeClick(Control control)
    {
        var point = (nint)((control.Height / 2 << 16) | control.Width / 2);
        SendMessage(control.Handle, 0x0201, 1, point);
        SendMessage(control.Handle, 0x0202, 0, point);
    }

    [System.Runtime.InteropServices.DllImport("user32.dll", EntryPoint = "SendMessageW")]
    private static extern nint SendMessage(nint window, uint message, nuint wParam, nint lParam);

    private static void VerifyPlacement()
    {
        var area = new Rectangle(-900, 60, 800, 600);
        var saved = new Point(180, 95);
        var compact = new Size(260, 50);
        var answer = new Size(464, 150);
        var chosen = LunaDockPlacement.Position(area, compact, saved, null);
        if (chosen.Location != new Point(-720, 155) ||
            LunaDockPlacement.Position(area, answer, saved, null).Location != chosen.Location)
            throw new Exception("Changing dock states must preserve the chosen position.");
        var clamped = LunaDockPlacement.Clamp(area, answer, new Point(500, 1400));
        if (!area.Contains(new Rectangle(clamped, answer)))
            throw new Exception("An off-screen drag must stop within the game window.");
        var target = new Rectangle(-670, 190, 75, 35);
        if (!chosen.IntersectsWith(target) ||
            LunaDockPlacement.Position(area, answer, saved, target).IntersectsWith(target))
            throw new Exception("A moved dock must still make room for a game highlight.");
    }
}
