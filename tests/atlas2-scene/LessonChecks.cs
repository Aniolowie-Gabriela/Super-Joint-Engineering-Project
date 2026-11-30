using Atlas2;

internal static class LessonChecks
{
    public static void Run()
    {
        var lesson = new LunaLesson();
        var tabs = new (string Name, string Id)[]
        {
            ("dwór", "court"), ("rząd", "government"), ("dyplomację", "diplomacy"),
            ("gospodarkę", "economy"), ("handel", "trade"), ("technologię", "technology"),
            ("idee", "ideas"), ("misje", "missions"), ("decyzje", "decisions"),
            ("stabilność i bunty", "stability"), ("religię", "religion"), ("wojsko", "military"),
            ("poddanych", "subjects"), ("stany", "estates")
        };

        foreach (var (name, id) in tabs)
        {
            var tab = Demand(lesson.Resolve($"Otwórz proszę {name}."), $"Missing tab: {name}");
            Check(tab.Tab == id && tab.ShowInGame && tab.Selector is null && !tab.IsTour, $"Wrong tab: {name}");
            var intro = Demand(lesson.Resolve($"Oprowadź mnie po zakładce {name}."), $"Missing lesson: {name}");
            Check(intro.Tab == id && intro.IsTour && intro.ShowInGame, $"Wrong lesson: {name}");
            lesson.Remember(intro);
            Check(lesson.Previous() is null, $"Lesson starts before its introduction: {name}");
            var sections = new List<LessonStep>();
            while (lesson.Next() is { } section)
                sections.Add(section);
            Check(sections.Count >= 2 && sections.Any(section => section.Selector is not null) &&
                sections.All(section => section.Tab == id && section.IsTour && !string.IsNullOrWhiteSpace(section.Explanation)),
                $"Incomplete lesson: {name}");
        }

        var loan = Demand(lesson.Resolve("Luna, pokaż mi, gdzie wziąć kredyt, bez brania pożyczki."), "Missing loan button");
        Check(lesson.Resolve("Otwórz mi finanse") is { Tab: "economy", ShowInGame: true }, "Everyday name for the economy panel");
        Check(loan.Selector == "//countryeconomyview/take_loan" && loan.ShowInGame && !loan.IsTour, "Loan must only be indicated");
        Check(lesson.Resolve("Gdzie zaciąga się pożyczkę?") is { ShowInGame: false, Selector: "//countryeconomyview/take_loan" }, "Location question must not navigate");
        Check(lesson.Resolve("Gdzie jest przycisk pożyczki?") is { ShowInGame: false, Selector: "//countryeconomyview/take_loan" }, "Button location belongs to the lesson");
        Check(lesson.Resolve("Pokaż, gdzie jest spłata pożyczki") is { ShowInGame: true, Selector: "//countryeconomyview/repay_loan" }, "Loan repayment has a separate button");
        Check(lesson.Resolve("Otwórz gospodarkę, ale nie bierz pożyczki") is { ShowInGame: true, Tab: "economy", Selector: null }, "Do not mistake caveat for target");
        Check(lesson.Resolve("Nie otwieraj gospodarki, tylko powiedz, gdzie wziąć pożyczkę") is { ShowInGame: false, Selector: "//countryeconomyview/take_loan" }, "Negative navigation request must still explain the requested subject");
        Check(lesson.Resolve("Pokaż handel bez przełączania zakładki") is { ShowInGame: false }, "No-navigation constraint");
        Check(lesson.Resolve("Pokaż mi wydatki bez zmiany zakładki") is { ShowInGame: false, TextOnly: true } &&
            lesson.Resolve("Bez ruszania menu pokaż mi wydatki") is { ShowInGame: false, TextOnly: true } &&
            lesson.Resolve("Pokaż mi wydatki, tylko opis") is { ShowInGame: false, TextOnly: true },
            "No-navigation constraints apply before or after the subject.");
        Check(lesson.Resolve("Pokaż mi dochody z zapisu «Polska.eu4»") is null &&
            lesson.Resolve("Pokaż skarbiec z pliku") is null &&
            lesson.Resolve("Pokaż mi skarbiec Litwy") is null,
            "Historical and qualified campaign facts belong to the reader.");
        Check(lesson.Resolve("Wskaż skarbiec") is { ShowInGame: true, Tab: "", Selector: "//topbar/icon_gold" }, "Treasury is on the top bar");
        Check(lesson.Resolve("Wskaż limit floty") is { Selector: "//countrymilitaryview/naval_support_limit_icon" }, "Fleet limit belongs to military");
        Check(lesson.Resolve("Pokaż kupców") is { Selector: "//countrytradeview/trade_node_label" }, "Merchants belong to trade");
        Check(lesson.Resolve("Gdzie sprawdzę rywali?") is { ShowInGame: false, Selector: "//countrydiplomacyview/label_rivals" }, "Rivals belong to diplomacy");
        Check(lesson.Resolve("Gdzie sprawdzę limit floty?") is { ShowInGame: false, Selector: "//countrymilitaryview/naval_support_limit_icon" }, "Fleet limit is an interface question");
        Check(lesson.Resolve("Gdzie jest lista moich armii?") is { ShowInGame: false, Tab: "military" }, "Unit list is an interface question");
        Check(lesson.Resolve("Do czego służy przycisk pożyczki?") is { ShowInGame: false, Selector: "//countryeconomyview/take_loan" }, "Named button gets an explanation");

        string[] observationQuestions =
        [
            "Gdzie stoją moje armie?", "Gdzie są moje floty?", "Pokaż mi, gdzie są moje armie?",
            "Pokaż mi gdzie są moje armie?", "Pokaż położenie moich flot", "W jakich prowincjach stoją moje armie?",
            "Pokaż mi bieżący stan skarbca", "Pokaż mi, ile mam dukatów w skarbcu"
        ];
        foreach (string question in observationQuestions)
            Check(lesson.Resolve(question) is null, $"Campaign observation belongs to the campaign reader: {question}");

        string[] ruleQuestions =
        [
            "Jak działa handel?", "Na czym polega inflacja?", "Jak działa pożyczka?",
            "Jak działa limit armii?", "Pokaż mi, jak działają pożyczki", "Jak działa handel pokazany w tym panelu?"
        ];
        foreach (string question in ruleQuestions)
            Check(lesson.Resolve(question) is null, $"Game rule belongs to mechanics: {question}");

        Check(lesson.Resolve("Co to?") is null && lesson.Resolve("Ile mam dukatów w skarbcu?") is null &&
            lesson.Resolve("Ile zostało do spłaty pożyczki?") is null && lesson.Resolve("Weź pożyczkę.") is null &&
            lesson.Resolve("Jaka jest aktualna data kampanii?") is null, "Unmatched questions must remain available to conversation");

        var newLesson = new LunaLesson();
        newLesson.Remember(Demand(newLesson.Resolve("Oprowadź mnie po gospodarce"), "Missing economy intro"));
        Check(newLesson.Progress is { Panel: "Gospodarka", Current: 1, Total: 7 },
            "The counter must include the introduction and every section in this lesson.");
        var first = Demand(newLesson.Resolve("Następny krok"), "Missing first step");
        Check(first.Selector == "//countryeconomyview/incomes_total", "Lesson must begin with income");
        Check(newLesson.Progress is { Panel: "Gospodarka", Current: 2, Total: 7 }, "Progress must count the active step.");
        var second = Demand(newLesson.Next(), "Missing second step");
        Check(newLesson.Current == second && newLesson.Previous() == first, "Lesson must move in both directions");
        Check(newLesson.Resolve("Zróbmy przerwę") is { IsPaused: true, ShowInGame: false } && newLesson.IsPaused, "Text pause required");
        Check(newLesson.Next() is null && newLesson.Previous() is null && newLesson.Current == first, "Pause must preserve the exact step");
        newLesson.Remember(Demand(newLesson.Resolve("Gdzie jest przycisk pożyczki?"), "Missing side question"));
        Check(newLesson.HasTour && newLesson.IsPaused && newLesson.Current?.Selector == "//countryeconomyview/take_loan", "A side question must preserve the paused lesson");
        Check(newLesson.Progress is null, "A side question must not display the inactive lesson's progress.");
        Check(LunaLesson.IsResumeRequest("Luna, wznów lekcję proszę") && LunaLesson.IsResumeRequest("Wznów sterowanie") &&
            LunaLesson.IsResumeRequest("Wznów prowadzenie") && !LunaLesson.IsResumeRequest("Nie wznawiaj lekcji") &&
            !LunaLesson.IsResumeRequest("Jak wznowić sterowanie?"), "Only an explicit request may resume the lesson");
        Check(newLesson.Resolve("Wróć do lekcji") == first && !newLesson.IsPaused && newLesson.Current == first,
            "Resume must return to the exact step of the tour");
        Check(newLesson.Progress is { Panel: "Gospodarka", Current: 2, Total: 7 }, "Resume must restore progress.");
        var textOnly = Demand(newLesson.Resolve("Oprowadź mnie po handlu bez przełączania zakładki"), "Missing text-only lesson");
        newLesson.Remember(textOnly);
        Check(!textOnly.ShowInGame && newLesson.Next() is { ShowInGame: false } && newLesson.Resume() is { ShowInGame: false },
            "A text-only tour must preserve the restriction through steps and resumes");
        Check(new LunaLesson().Current is null, "A new lesson must start without history");
        Check(LunaFollowUp.Classify("Pokaż mi tę pozycję") == FollowUpIntent.Show &&
            LunaFollowUp.Classify("Luna, pokaż to jeszcze raz") == FollowUpIntent.Show &&
            LunaFollowUp.Classify("Gdzie to znajdę?") == FollowUpIntent.Locate &&
            LunaFollowUp.Classify("Pokaż mi to, ale nie otwieraj zakładki") == FollowUpIntent.Locate &&
            LunaFollowUp.Classify("Bez zmiany zakładki pokaż mi, gdzie to jest") == FollowUpIntent.Locate &&
            LunaFollowUp.Classify("Pokaż mi tę kwotę, tylko opis") == FollowUpIntent.Locate &&
            LunaFollowUp.Classify("A skąd ta liczba?") == FollowUpIntent.Source &&
            LunaFollowUp.Classify("Pokaż mi mój skarbiec") == FollowUpIntent.None &&
            LunaFollowUp.Classify("Pokaż mi ten przycisk") == FollowUpIntent.None &&
            LunaFollowUp.Classify("Pokaż to i przełącz na handel") == FollowUpIntent.None,
            "Only explicit references to a previous textual answer may inherit its topic.");
        Check(LunaFollowUp.UsesPriorAnswer("Dlaczego płacę tyle?") && LunaFollowUp.UsesPriorAnswer("Dlaczego?") &&
            LunaFollowUp.UsesPriorAnswer("I co składa się na tę kwotę?") &&
            LunaFollowUp.UsesPriorAnswer("Czy ta liczba obejmuje najemników?") &&
            LunaFollowUp.UsesPriorAnswer("Jak mogę to obniżyć?") &&
            !LunaFollowUp.UsesPriorAnswer("Co to jest inflacja?") && !LunaFollowUp.UsesPriorAnswer("Jak działa inflacja?") &&
            !LunaFollowUp.UsesPriorAnswer("Co to?"),
            "An independent question or new screen identification must not transmit the previous answer.");
        Check(LunaLesson.ResolveTopic("army_maintenance") is
            { Tab: "economy", Selector: "//countryeconomyview/expenses_listbox/EXPENSEAM", ShowInGame: true } &&
            LunaLesson.ResolveTopic("navy_maintenance", showInGame: false) is
            { Tab: "economy", Selector: "//countryeconomyview/expenses_listbox/EXPENSEFM", ShowInGame: false } &&
            LunaLesson.ResolveTopic("diplomacy") is { Tab: "diplomacy", Selector: "//countrydiplomacyview/diplomatic_listbox" } &&
            LunaLesson.ResolveTopic("//countryeconomyview/take_loan") is null,
            "An answer may refer only to a known destination appropriate to its topic.");
        Console.WriteLine("OK: Luna's 14 tab tours, local topic routing, pause and resume.");
    }

    private static LessonStep Demand(LessonStep? value, string message) => value ?? throw new Exception(message);

    private static void Check(bool expectation, string message)
    {
        if (!expectation)
            throw new Exception(message);
    }
}
