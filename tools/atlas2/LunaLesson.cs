using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace Atlas2;

internal sealed record LunaWebAnswer(string Message, string LinkedMessage, IReadOnlySet<string> Links)
{
    internal static bool TryLink(string value, [System.Diagnostics.CodeAnalysis.NotNullWhen(true)] out Uri? uri) =>
        Uri.TryCreate(value, UriKind.Absolute, out uri) && uri.Scheme is "http" or "https" &&
        uri.HostNameType == UriHostNameType.Dns && uri.Host.Contains('.') && !uri.IsLoopback && uri.UserInfo.Length == 0;
}

internal sealed record LessonStep(string Tab, string? Selector, string Title, string Explanation)
{
    public bool ShowInGame { get; init; }
    public bool IsTour { get; init; }
    public bool IsPaused { get; init; }
    internal bool TextOnly { get; init; }
    internal string? DockInstruction { get; init; }
}

internal sealed record LessonProgress(string Panel, int Current, int Total);

internal sealed record LunaPriorAnswer(string Question, string Message, string? Source);

internal sealed record LunaSituation(LunaCampaignIdentity Campaign, string Date, string Country, bool Paused,
    string? Capital, string? Treasury, string? Balance, string Facts)
{
    internal string Orientation()
    {
        var text = new StringBuilder($"Twoje państwo to {Country}.");
        if (Capital is not null) text.Append($" Twoja stolica to {Capital}.");
        if (Paused) text.Append(" Gra jest na pauzie. Masz czas się rozejrzeć.");
        text.Append(" Ty wybierasz cel kampanii. Na początek sprawdź, czy stać cię na utrzymanie kraju.");
        if (Treasury is not null) text.Append($" Masz teraz {Treasury} dukatów w skarbcu.");
        if (Balance is not null) text.Append($" W otwartym panelu gospodarki bilans wynosi {Balance} dukatów miesięcznie.");
        else text.Append(" W gospodarce odszukaj miesięczny bilans.");
        text.Append(" Dodatni oznacza, że pieniędzy przybywa, ujemny — że ich ubywa.");
        return text.ToString();
    }
}

internal enum FollowUpIntent { None, Show, Locate, Source }

internal static class LunaFollowUp
{
    private const string NamedReference = @"(?:te|ta|ten|tamta|poprzednia|poprzednie|poprzedni|tego|tej|tym) (?:pozycj[aeiy]|kwot[aeiy]|wartosc\w*|liczb[aeiy]|koszt\w*|sum[aeiy]|saldo(?: miesieczne)?|wynik\w*|odpowiedz\w*|dane|informacj[aeiy]|wydatek|wydatk\w*)";
    private const string Reference = $@"(?:to|ja|go|je|{NamedReference}|to miejsce)";
    private static readonly Regex Show = new($@"^(?:a )?(?:pokaz(?:esz)?|wskaz(?:esz)?) (?:mi )?{Reference}(?: (?:w grze|na ekranie|w panelu|prosze|jeszcze raz|ponownie))*$", RegexOptions.CultureInvariant);
    private static readonly Regex Locate = new($@"^(?:a )?(?:gdzie (?:mam |moge )?(?:(?:jest|sa|znajde|zobacze|sprawdze|znalezc|zobaczyc|sprawdzic) {Reference}|{Reference} (?:jest|sa|znajde|zobacze|sprawdze|znalezc|zobaczyc|sprawdzic))|w (?:ktorej|jakiej) zakladce(?: (?:jest|sa|znajde|zobacze|sprawdze) {Reference})?)(?: w grze)?$", RegexOptions.CultureInvariant);
    private static readonly Regex Source = new($@"^(?:a )?(?:skad(?: (?:wiesz|to wiesz|masz {Reference}|jest {Reference}|{Reference}|sie wziel[ao] {Reference}))?|(?:podaj|pokaz) (?:mi )?zrodlo|jakie jest zrodlo(?: {Reference})?|z jakiego zapisu(?: (?:jest )?{Reference})?|z kiedy (?:jest )?{Reference})$", RegexOptions.CultureInvariant);
    private static readonly Regex LocationLead = new(
        @"^(?:a )?(?:(?<show>pokaz(?:esz)?|wskaz(?:esz)?)|opisz|powiedz) (?:mi )?",
        RegexOptions.CultureInvariant);
    private static readonly Regex NamedQuestion = new($@"^(?:[ai] )?(?:co|jak|czy|dlaczego|skad|z czego|na co)\b.*\b(?:{NamedReference})\b", RegexOptions.CultureInvariant);
    private static readonly Regex BriefQuestion = new(
        @"^(?:a )?(?:dlaczego|czemu|jak to|co to oznacza|co oznacza to|na co to wplywa|(?:dlaczego|czemu) (?:place|wydaje|kosztuje) (?:az )?tyle|(?:jak|czy) (?:moge |mozna )?to (?:zmniejszyc|zwiekszyc|obnizyc|podniesc|sprawdzic)|(?:jak|czy) (?:moge |mozna )?(?:zmniejszyc|zwiekszyc|obnizyc|podniesc|sprawdzic) to)$",
        RegexOptions.CultureInvariant);

    internal static FollowUpIntent Classify(string question)
        => ClassifyText(LunaLesson.Normalize(question));

    internal static bool UsesPriorAnswer(string question)
    {
        string text = LunaLesson.Normalize(question);
        if (ClassifyText(text) != FollowUpIntent.None) return true;
        string subject = LunaLesson.WithoutTextOnlyConstraint(text);
        return NamedQuestion.IsMatch(subject) || BriefQuestion.IsMatch(subject);
    }

    private static FollowUpIntent ClassifyText(string text)
    {
        // Only a complete reference can request an action based on the prior topic.
        bool textOnly = LunaLesson.IsTextOnly(text);
        if (textOnly) text = LunaLesson.WithoutTextOnlyConstraint(text);
        if (Source.IsMatch(text))
            return FollowUpIntent.Source;
        if (Locate.IsMatch(text) || textOnly && text.Length == 0)
            return FollowUpIntent.Locate;
        if (Show.IsMatch(text))
            return textOnly ? FollowUpIntent.Locate : FollowUpIntent.Show;
        if (LocationLead.Match(text) is { Success: true } lead && Locate.IsMatch(text[lead.Length..]))
            return lead.Groups["show"].Success && !textOnly ? FollowUpIntent.Show : FollowUpIntent.Locate;
        return FollowUpIntent.None;
    }
}

internal sealed class LunaLesson
{
    private sealed record Topic(string Words, string? Widget, string Title, string Explanation, string? DockInstruction = null)
    {
        private readonly Regex match = new($@"\b(?:{Words})\b", RegexOptions.CultureInvariant);

        public bool Matches(string text) => match.IsMatch(text);
        public bool IsName(string text) => match.Match(text).Length == text.Length && text.Length > 0;

        public LessonStep Step(string tab, string panel) =>
            new(tab, Widget is null ? null : $"//{panel}/{Widget}", Title, Explanation) { DockInstruction = DockInstruction };
    }

    private sealed record TabLesson(string Tab, string Panel, Topic Overview, params Topic[] Sections)
    {
        public LessonStep TourStep(int index, bool textOnly) => (index == 0 ? Overview : Sections[index - 1]).Step(Tab, Panel)
            with { IsTour = true, ShowInGame = !textOnly, TextOnly = textOnly };
    }

    private static readonly Regex NonWords = new(@"[^\p{L}\p{Nd}]+", RegexOptions.CultureInvariant);
    private static readonly Regex Courtesy = new(@"^(?:(?:luna|prosze cie|prosze|czy moglabys|czy moglbys|czy mozesz|mozesz|moglabys|moglbys) )+", RegexOptions.CultureInvariant);
    private static readonly Regex Show = new(@"^(?:pokaz|pokazesz|wskaz|wskazesz|otworz|otworzysz|przelacz|przejdz|zaprowadz|zabierz)\b", RegexOptions.CultureInvariant);
    private static readonly Regex InterfaceQuestion = new(@"^(?:gdzie|w ktorej zakladce|na ktorej zakladce|jak (?:wziac|zaciagnac|sprawdzic|znalezc|wejsc|otworzyc)|jak sie (?:bierze|sprawdza))\b", RegexOptions.CultureInvariant);
    private static readonly Regex InterfaceSubject = new(@"^(?:(?:ten|ta|to|te) )?(?:zakladk\w*|panel\w*|przycisk\w*|menu|ikon\w*|sekcj\w*|wskaznik\w*|suwak\w*|dymek|lista)\b", RegexOptions.CultureInvariant);
    private static readonly Regex QuestionLead = new(@"^(?:(?:pokaz(?:esz)?|wskaz(?:esz)?|powiedz|opisz|sprawdz|wytlumacz|wyjasnij|opowiedz)\b(?: (?:mi|nam|prosze))* )?(?:krok po kroku )?", RegexOptions.CultureInvariant);
    private static readonly Regex CampaignValue = new(@"^(?:ile|ilu|czy|stan|(?:aktualn\w*|biezac\w*|obecn\w*) (?:stan\w*|wartos\w*|liczb\w*|poziom\w*))\b", RegexOptions.CultureInvariant);
    private static readonly Regex CampaignLocation = new(
        @"^(?:(?:gdzie|w (?:jakiej|ktorej) prowincji|w (?:jakich|ktorych) prowincjach)(?: na mapie)?(?: (?:sa|jest|stoj\w*|stacjonuj\w*|plyn\w*|znajduj\w*|znajde|mam)(?: sie)?)?|polozen\w*|lokalizacj\w*)" +
        @"(?: (?:moj\w*|moich|moi|nasz\w*|wlasn\w*|obc\w*|jej|jego|ich|te|teraz|aktualnie))*" +
        @" (?:armi\w*|wojsk\w*|flot\w*|jednostk\w*|pulk\w*|zolnierz\w*|okret\w*|statk\w*|marynark\w*|sojusznik\w*|kupc\w*|kupie\w*)\b",
        RegexOptions.CultureInvariant);
    private static readonly Regex RuleQuestion = new(@"^(?:jak (?:dziala\w*|unikn\w*|powstaj\w*)|co to(?: jest)?|czym jest|co znaczy|co oznacza|co daje|do czego sluzy|czym rozni\w*|jakie (?:sa )?(?:zasady|warunki)|na czym polega|kiedy pojawia sie|czy warto)\b", RegexOptions.CultureInvariant);
    private static readonly Regex Tour = new(@"^(?:oprowadz\w*|przeprowadz\w*|(?:zacznij|rozpocznij|zrobmy|chce) lekcj\w*|lekcja|pokaz\b.*\bkrok po kroku)\b", RegexOptions.CultureInvariant);
    private static readonly Regex ResumeIntent = new(@"^(?:wznow|wznawiamy|kontynuuj|kontynuujmy|wroc(?:my)?)(?: (?:mi|prosze|teraz))*(?: (?:lekcje|pokaz|oprowadzanie|sterowanie|prowadzenie|do lekcji|do pokazu|do oprowadzania|do prowadzenia|od poprzedniego kroku|tam gdzie skonczylismy))?(?: prosze)?$", RegexOptions.CultureInvariant);
    private static readonly Regex PauseIntent = new(@"^(?:pauza|przerwa|przerwij|wstrzymaj|zatrzymaj|zrobmy przerwe)(?: (?:lekcje|w lekcji|pokaz|oprowadzanie))?(?: (?:na chwile|prosze))?$", RegexOptions.CultureInvariant);
    private static readonly Regex NextIntent = new(@"^(?:dalej|nastepny|kolejny|nastepny krok|kolejny krok|idziemy dalej|przejdz dalej|pokaz (?:mi )?(?:nastepny|kolejny) krok)(?: prosze)?$", RegexOptions.CultureInvariant);
    private static readonly Regex PreviousIntent = new(@"^(?:wstecz|poprzedni|poprzedni krok|cofnij(?: o krok)?|wroc do poprzedniego kroku|pokaz (?:mi )?poprzedni krok)(?: prosze)?$", RegexOptions.CultureInvariant);
    private static readonly Regex ReplayIntent = new(@"^(?:(?:pokaz|wskaz) (?:mi )?(?:to )?(?:jeszcze raz|ponownie)|wroc do (?:tego|tematu|poprzedniego tematu))(?: prosze)?$", RegexOptions.CultureInvariant);
    private const string NavigationObject = @"(?:zakladk\w*|panel\w*|menu|ekran\w*|widok\w*|map\w*|gr[ayze]|kursora|myszk\w*|interfejs\w*)";
    private static readonly Regex NoNavigation = new(
        $@"\b(?:(?:ale |tylko )?(?:nic )?nie (?:\w+ ){{0,2}}(?:pokazuj(?:my)?|pokazywac|wskazuj|wskazywac|otwieraj|otwierac|przelaczaj|przelaczac|poruszaj|poruszac|ruszaj|ruszac|zmieniaj|steruj|klikaj)(?: {NavigationObject})?|" +
        $@"(?:ale )?bez (?:\w+ ){{0,2}}(?:otwierania|pokazywania|wskazywania|przelaczania|poruszania|ruszania|sterowania|klikania)(?: {NavigationObject})?|" +
        $@"(?:ale )?bez (?:zmiany|zmieniania) (?:\w+ ){{0,2}}{NavigationObject}|" +
        @"(?:ale )?(?:tylko|wylacznie|jedynie) (?:slownie|tekstowo|tekstem|opis(?:owo)?|sam opis|powiedz|opisz|wyjasnij|wytlumacz)|sam opis)\b",
        RegexOptions.CultureInvariant);
    private static readonly Regex InstructionTail = new(@"\b(?:ale nie|tylko nie|bez|zeby)\b", RegexOptions.CultureInvariant);
    private static readonly Regex SpokenOnly = new(@"\b(?:tylko|wylacznie|jedynie) (?:powiedz|opisz|wyjasnij|wytlumacz) ", RegexOptions.CultureInvariant);
    private static readonly Regex ArchiveRequest = new(
        @"\b(?:w|we|z|ze|od|do) (?:(?:wybran\w*|wskazan\w*|wczesniejsz\w*|poprzedni\w*|archiwaln\w*|ostatni\w*) )?(?:zapis(?:u|ie|em)?|plik(?:u|iem)?|punktu kontrolnego)\b|" +
        @"\bdat[aeuy] (?:ma )?(?:plik|zapis)u?\b|" +
        @"^(?:porownaj\b|(?:co (?:sie )?zmienilo(?: sie)?|jakie (?:sa )?zmiany) od\b|" +
        @"(?:(?:jakie|ktore) (?:mam |mamy |sa )?|(?:pokaz|wyswietl) (?:mi )?(?:liste )?|lista )(?:dostepn(?:e|ych) )?(?:lokaln(?:e|ych) )?(?:zapisy|zapisow|punkt(?:y|ow) (?:porownania|kontroln(?:e|ych)))\b)",
        RegexOptions.CultureInvariant);
    private static readonly Regex CampaignRuleReference = new(
        @"\b(?:moj\w*|nasz\w*|mam|mamy|place|wydaje|u mnie|swoj\w*|tutaj|tu|teraz|aktualn\w*|biezac\w*|obecn\w*|az tyle|wskazan\w*|pokazan\w*|konkretn\w*|co to za|(?:w|na|z) (?:tym|tej|tego)|(?:ta|to|te|ten|tej|tego|tych) (?:kampani\w*|zakladk\w*|panel\w*|pozycj\w*|kwot\w*|prowincj\w*|wartosc\w*|przycisk\w*|wydatek|wydatki))\b",
        RegexOptions.CultureInvariant);
    private static readonly Regex QualifiedTreasury = new(
        @"\b(?:skarbiec|skarbc\w*) (?!na (?:gornym pasku|ekranie)\b|w (?:interfejsie|grze|gospodarce)\b|(?:mi|prosze)$)\w",
        RegexOptions.CultureInvariant);

    private static readonly Topic Treasury = new(@"skarbc\w*|skarbiec|treasury|ikon\w* (?:monety|zlota)|dukat\w* na gornym pasku",
        "icon_gold", "Skarbiec", "Moneta na górnym pasku, obok herbu kraju, pokazuje dostępne dukaty. Dymek przy monecie pozwala porównać stan skarbca z bilansem miesięcznym.");

    private static readonly Topic[] Maintenance =
    [
        new(@"utrzymani\w* (?:armii|wojska)|army maintenance", "expenses_listbox/EXPENSEAM", "Utrzymanie armii",
            "W Gospodarce, pod nagłówkiem Wydatki, znajdź wiersz „Utrzymanie armii”. Kwota jest po prawej stronie wiersza.",
            "Odszukaj „Utrzymanie armii” w wydatkach Gospodarki."),
        new(@"utrzymani\w* floty|fleet maintenance", "expenses_listbox/EXPENSEFM", "Utrzymanie floty",
            "W Gospodarce, pod nagłówkiem Wydatki, znajdź wiersz „Utrzymanie floty”. Kwota jest po prawej stronie wiersza.",
            "Odszukaj „Utrzymanie floty” w wydatkach Gospodarki."),
        new(@"utrzymani\w* (?:fortow|fortu|umocnien)|fort maintenance", "expenses_listbox/EXPENSEFORTM", "Utrzymanie fortów",
            "W Gospodarce, pod nagłówkiem Wydatki, znajdź wiersz „Utrzymanie fortów”. Kwota jest po prawej stronie wiersza.",
            "Odszukaj „Utrzymanie fortów” w wydatkach Gospodarki.")
    ];

    private static readonly Dictionary<string, (string Tab, string? Widget)> ObservationTopics = new()
    {
        ["budget"] = ("economy", null),
        ["balance"] = ("economy", "balance"),
        ["incomes"] = ("economy", "incomes_total"),
        ["expenses"] = ("economy", "expenses_total"),
        ["debt"] = ("economy", "repay_loan"),
        ["technology"] = ("technology", null),
        ["diplomacy"] = ("diplomacy", "diplomatic_listbox"),
        ["rivals"] = ("diplomacy", "label_rivals"),
        ["subjects"] = ("subjects", "subjects_listbox")
    };

    // Statyczne kontrolki z lokalnych plików interface/*.gui w EU4 1.37.5.
    // Wiersze tworzone z danych kampanii omawiamy na poziomie listy lub zakładki.
    private static readonly TabLesson[] Catalog =
    [
        new("court", "countrycourtview",
            new("dwor\\w*|court", null, "Dwór", "Otwórz Dwór przy tarczy kraju. Tu sprawdzisz władcę, sukcesję i miejsca doradców."),
            new("wladc\\w*|monarch\\w*|krol\\w*", "monarch_title", "Władca", "W górnej części Dworu zobaczysz władcę lub regencję. Umiejętności administracyjne, dyplomatyczne i wojskowe władcy wpływają na przyrost punktów."),
            new("nastepc\\w*|dziedzic\\w*|sukcesj\\w*", "monarch_heir_name", "Następca", "Gdy kraj ma następcę, Dwór pokazuje jego imię, wiek, umiejętności i siłę roszczenia. Dostępne działania zależą od ustroju i dodatków."),
            new("doradc\\w*|doradz\\w*|advisors?", null, "Doradcy", "Na Dworze są miejsca dla doradców administracyjnego, dyplomatycznego i wojskowego. Doradca daje premię i punkty w swojej dziedzinie, a jego wynagrodzenie obciąża budżet.")),
        new("government", "countrygovernmentview",
            new("rzad\\w*|ustroj\\w*|government", null, "Rząd", "Zakładka Rząd pokazuje ustrój, reformy i kultury. Własne mechaniki ustroju pojawiają się zależnie od kraju, epoki i dodatków."),
            new("typ rzadu|forma rzadu|rodzaj ustroju", "government_name", "Forma rządu", "Nazwa u góry panelu określa bieżący ustrój. Od ustroju zależą między innymi zasady sukcesji i dostępne reformy."),
            new("reform\\w* (?:rzadu|ustroju|rzadow\\w*)|government reforms?", "government_upgrade", "Reformy rządowe", "W Rządzie znajdziesz dostęp do reform. W widoku reform można sprawdzić postęp, wymagania i skutki opcji przed podjęciem decyzji."),
            new("kultur\\w*|culture", "primary_culture", "Kultury", "Obok kultury głównej w Rządzie jest lista kultur. Sprawdź, które są uznawane i jakie skutki mają różnice kulturowe w prowincjach.")),
        new("diplomacy", "countrydiplomacyview",
            new("dyplomacj\\w*|diplomacy", null, "Dyplomacja", "Tu znajdziesz relacje i listę państw. Po wskazaniu innego kraju pojawiają się opcje dyplomatyczne wobec niego."),
            new("limit relacji|sloty dyplomatyczne|liczb\\w* relacji", "num_relations_icon", "Limit relacji", "W Dyplomacji wskaźnik relacji pokazuje zajęte miejsca wobec limitu twojego kraju. Przekroczenie limitu kosztuje punkty dyplomatyczne."),
            new("sojusz\\w*|relacj\\w*|opini\\w*|allies|relations", "diplomatic_listbox", "Relacje z państwami", "Własny panel Dyplomacji pokazuje relacje, takie jak sojusze. Dymki i widok konkretnego kraju pomagają sprawdzić opinię oraz nastawienie każdej strony."),
            new("rywal\\w*|rivals?", "label_rivals", "Rywale", "W Dyplomacji znajdziesz sekcję rywali. Możliwość wyboru państwa zależy między innymi od jego pozycji względem twojego kraju."),
            new("akcj\\w* dyplomatycz\\w*|dzialani\\w* dyplomatycz\\w*|poprawe stosunkow|wypowiedzenie wojny", null, "Działania dyplomatyczne", "Wybierz inne państwo na liście lub przez jego prowincję na mapie. Dopiero jego panel pokazuje konkretne działania, na przykład poprawę stosunków albo propozycję sojuszu.")),
        new("economy", "countryeconomyview",
            new("gospodar\\w*|ekonomi\\w*|economy|budzet\\w*|finans(?:e|ach|ow|ami)", null, "Gospodarka", "Gospodarka pokazuje dochody i wydatki za miesiąc. Od porównania tych liczb zacznij, gdy chcesz zrozumieć zmianę skarbca.",
                "Porównaj miesięczne dochody i wydatki w Gospodarce."),
            new("dochod\\w*|przychod\\w*|incomes?", "incomes_total", "Miesięczne dochody", "W lewej części Gospodarki znajdziesz sumę miesięcznych dochodów. Sprawdź rozbicie na pozycje, takie jak podatki, produkcja i handel.",
                "Sprawdź, ile co miesiąc dają podatki, produkcja i handel."),
            new("wydatk\\w*|wydatek|utrzymani\\w* (?:armii|wojska|floty|fortow)|expenses?", "expenses_total", "Miesięczne wydatki", "W Gospodarce sprawdź sumę wydatków i ich pozycje, na przykład utrzymanie wojska, fortów i doradców. Utrzymanie ustawione niżej może pogorszyć gotowość do walki.",
                "Sprawdź, ile kosztuje utrzymanie wojska, fortów i doradców."),
            new("bilans\\w*|deficyt\\w*|sald\\w*|balance", "balance", "Bilans miesięczny", "Bilans w Gospodarce to różnica między dochodami a wydatkami. Ujemny bilans oznacza, że przy obecnych warunkach skarbiec będzie malał z miesiąca na miesiąc.",
                "Spójrz na bilans. Gdy jest ujemny, co miesiąc ubywa pieniędzy."),
            new("pozycz\\w*|kredyt\\w*|take loans?|odsetk\\w*", "take_loan", "Zaciągnij pożyczkę", "Przycisk Zaciągnij pożyczkę jest w Gospodarce. Najedź na niego, żeby poznać oferowaną kwotę, odsetki i okres spłaty. Pożyczka zasila skarbiec od razu i zwiększa miesięczne koszty o odsetki.",
                "Najedź na „Zaciągnij pożyczkę”, żeby zobaczyć kwotę i odsetki."),
            new("splac\\w*|splat\\w*|(?:zaciagniet\\w*|aktywn\\w*|list\\w*) pozycz\\w*|repay loans?", "repay_loan", "Spłać pożyczkę", "Przycisk spłaty w Gospodarce pozwala sprawdzić zaciągnięte pożyczki i terminy. Opcja może być niedostępna, gdy nie masz długu lub brakuje środków.",
                "W Gospodarce sprawdzisz, jakie masz pożyczki i kiedy przypada spłata."),
            new("inflacj\\w*|inflation", "inflation_info", "Inflacja", "W Gospodarce sprawdzisz poziom inflacji. Podwyższa ona część kosztów płaconych w dukatach. Podpowiedź pokazuje czynniki zmieniające ją w twojej kampanii.",
                "Najedź na poziom inflacji, żeby sprawdzić, co go zmienia.")),
        new("trade", "countrytradeview",
            new("handel|handl\\w*|trade", null, "Handel", "Otwórz Handel, żeby zobaczyć dochody handlowe, modyfikatory i węzły. Na mapie handlu możesz śledzić kierunki przepływu wartości."),
            new("sil\\w* handl\\w*|trade power", "global_trade_power_icon", "Siła handlowa", "Siła handlowa daje udział w węźle, który wpływa na to, ile wartości możesz zebrać lub skierować dalej. W Handlu znajdziesz też modyfikatory ogólnej siły handlowej."),
            new("wezl\\w* handl\\w*|wezel\\w* handl\\w*|kupc\\w*|kupiec|merchants?|nodes?", "trade_node_label", "Węzły i kupcy", "W części Handlu z węzłami sprawdź, gdzie działają kupcy. Kupiec może zbierać dochód albo przekierowywać wartość zgodnie z przepływem handlu."),
            new("wydajnosc handlu|efektywnosc handlu|trade efficiency|dochod\\w* z handlu", "trade_efficiency_icon", "Efektywność handlu", "W Handlu znajdziesz efektywność handlu. To modyfikator dochodu od zebranej wartości handlowej.")),
        new("technology", "countrytechnologyview",
            new("technolog\\w*|technolog(y|ies)", null, "Technologia", "Technologia ma trzy dziedziny. Każda korzysta z własnej puli punktów i pokazuje odblokowania kolejnego poziomu."),
            new("poziom\\w* technolog\\w*|koszt\\w* technolog\\w*|technolog\\w* (?:wojskow\\w*|administracyjn\\w*|dyplomatycz\\w*)", null, "Poziomy i koszt technologii", "W kolumnach Technologii porównaj poziom, koszt i efekty następnego awansu. Dymek kosztu pozwala sprawdzić między innymi wpływ wyprzedzenia epoki."),
            new("instytucj\\w*|institutions?", "show_institutions", "Instytucje", "Przycisk Instytucje jest w Technologii. W jego widoku sprawdzisz, jak instytucje rozprzestrzeniają się w kraju, ile kosztuje ich przyjęcie i jakie wiążą się z nimi kary do kosztu technologii.")),
        new("ideas", "countryideasview",
            new("ide[aeiy]\\w*|pomysl\\w*|ideas", null, "Idee", "Zakładka Idee pokazuje idee narodowe i grupy idei. Nowe miejsca na grupy odblokowuje technologia administracyjna."),
            new("ide\\w* narod\\w*|national ideas", "unique_ideas_idea_title", "Idee narodowe", "Na górze Idei są premie twojego kraju. Zakup idei z grup robi postęp w odblokowywaniu kolejnych idei narodowych."),
            new("grup\\w* ide\\w*|idea groups?", null, "Grupy idei", "Niżej znajdziesz miejsca na grupy idei. Każda grupa korzysta z określonego rodzaju punktów i ma premię za ukończenie widoczną w podpowiedzi.")),
        new("missions", "countrymissionsview",
            new("misj\\w*|missions?", null, "Misje", "W Misjach zobaczysz drzewo zadań kraju. Dostępne gałęzie zależą od kraju, dodatków i wcześniejszych wyborów w kampanii."),
            new("drzew\\w* misj\\w*|mission tree", "countrymissionsview_missions_gridbox_listbox", "Drzewo misji", "W drzewie Misji strzałki pokazują zależności. Sprawdź, która wcześniejsza misja odblokowuje tę, która cię interesuje."),
            new("warunk\\w* misj\\w*|nagrod\\w* (?:z |za )?misj\\w*|odbior misj\\w*", null, "Warunki i nagrody misji", "Najedź na konkretną kartę misji, żeby sprawdzić warunki oraz nagrodę. Gracz sam wybiera moment odebrania nagrody po spełnieniu warunków.")),
        new("decisions", "countrydecisionsview",
            new("decyzj\\w*|decisions", null, "Decyzje i polityki", "W tej zakładce są decyzje krajowe i polityki. Które pozycje zobaczysz, zależy od twojego kraju i postępu kampanii."),
            new("decyzj\\w* krajow\\w*|national decisions", "decisions_window/decisions_label", "Decyzje krajowe", "Najedź na pozycję w części Decyzje krajowe. Podpowiedź pokazuje warunki oraz skutki przyjęcia decyzji."),
            new("polityk\\w*|policies", "policies_window/decisions_label", "Polityki", "Ukończone grupy idei mogą wspólnie odblokować polityki. Sprawdź premię polityki, pozostałe miejsca i ewentualny koszt punktów.")),
        new("stability", "countrystabilityview",
            new("stabilnos\\w*|bunty|buntu|buntow|stability", null, "Stabilność i bunty", "Tu możesz sprawdzić stabilność, nadmierną ekspansję, wyczerpanie wojną i możliwe bunty."),
            new("(?:poziom|podniesienie|popraw\\w*) stabilnosci|stability boost", "stability_icon", "Poziom stabilności", "W górze zakładki Stabilność i bunty jest poziom stabilności. Jej zwiększenie wymaga punktów administracyjnych, a podpowiedź pokazuje koszt i działanie."),
            new("nadmiern\\w* ekspansj\\w*|nadrozciagniec\\w*|overextension", "overex_icon", "Nadmierna ekspansja", "W zakładce Stabilność i bunty sprawdzisz nadmierną ekspansję. Zwykle rośnie po przejęciu prowincji bez rdzenia i zwiększa problemy wewnętrzne."),
            new("wyczerpani\\w* wojn\\w*|war exhaustion", "warex_icon", "Wyczerpanie wojną", "Wyczerpanie wojną można sprawdzić przy stabilności. Straty podczas wojny i okupacja mogą je zwiększać. Podpowiedź pokazuje skutki i bieżące zmiany."),
            new("buntownik\\w*|rebeli\\w*|rebel\\w*|postep bunt\\w*", "revolters_listbox", "Frakcje buntowników", "Lista buntowników w zakładce Stabilność i bunty pokazuje frakcje oraz postęp powstania, jeśli w kraju tworzą się bunty.")),
        new("religion", "countryreligionview",
            new("religi\\w*|wyznani\\w*|religion", null, "Religia", "Religia pokazuje wyznanie kraju, tolerancję i prowincje możliwe do nawrócenia. Mechaniki wyznania zależą od kampanii i dodatków."),
            new("jednos\\w* religij\\w*|religious unity", "religious_unity_icon_with_frame", "Jedność religijna", "W Religii sprawdź jedność religijną. Zależy ona od wyznań w prowincjach, ich znaczenia i tolerancji. Podpowiedź pokazuje wpływ tej wartości na kraj."),
            new("tolerancj\\w*|tolerance", "label_tolerance", "Tolerancja", "W Religii znajdziesz oddzielne wartości tolerancji własnej wiary, herezji i innych grup wyznaniowych. Tolerancja wpływa na niepokoje w odpowiednich prowincjach."),
            new("nawroc\\w*|misjonar\\w*|conversion|missionaries", "province_listbox", "Nawracanie prowincji", "W części Religii z prowincjami możesz sprawdzić przewidywany czas i możliwość nawrócenia. Dostępność zależy między innymi od siły i liczby misjonarzy.")),
        new("military", "countrymilitaryview",
            new("wojsk\\w*|armi\\w*|flot\\w*|military", null, "Wojsko", "W Wojsku zobaczysz rodzaje jednostek lądowych i morskich, limity oraz dowódców."),
            new("typ\\w* jednost\\w*|piechot\\w*|kawaleri\\w*|artyleri\\w*|unit types", "unit_types_label", "Jednostki lądowe", "U góry Wojska sprawdzisz dostępne typy piechoty, kawalerii i artylerii. Możliwość ich wyboru zależy od technologii i kraju."),
            new("limit\\w* (?:armii|wojska|ladow\\w*)|land force limit", "land_support_limit_icon", "Limit armii", "W Wojsku porównaj liczbę pułków z limitem armii. Można utrzymywać pułki ponad limit, ale koszt utrzymania rośnie."),
            new("limit\\w* (?:floty|morski\\w*)|okret\\w*|naval force limit", "naval_support_limit_icon", "Limit floty", "W Wojsku sprawdź, ile okrętów utrzymujesz w stosunku do limitu floty. Koszt utrzymania rośnie po jego przekroczeniu."),
            new("moral\\w*|morale", "land_morale_icon", "Morale armii", "W Wojsku znajdziesz wskaźnik morale lądowego. W walce jednostki tracą morale. Armia może wycofać się, zanim zabraknie jej żołnierzy."),
            new("dowodc\\w*|general\\w*|admiral\\w*|leaders?", "leaderlist_window", "Dowódcy", "W Wojsku znajduje się lista generałów i admirałów. Przy dowódcy zobaczysz jego cechy oraz przydział, jeśli dowodzi jednostką.")),
        new("subjects", "countrysubjectview",
            new("poddanych|poddani|poddan\\w*|wasal\\w*|unia personalna|unii personalnej|subjects", null, "Poddani", "Poddani pokazują zależne państwa, na przykład wasali i młodszych partnerów unii. Lista może być pusta."),
            new("lista poddan\\w*|typ poddan\\w*|subject types", "subjects_listbox", "Lista poddanych", "W Poddanych sprawdź rodzaj zależności, relacje i dochody od poszczególnych krajów. Kolumny mogą się różnić zależnie od typu poddanego."),
            new("dazeni\\w* (?:do )?niepodleglosci|pragnieni\\w* wolnosci|liberty desire", "sort_liberty_desire_button", "Dążenie do niepodległości", "W tabeli Poddani poszukaj kolumny dążenia do niepodległości. Podpowiedź przy wartości wyjaśnia, od czego zależy lojalność danego kraju."),
            new("interakcj\\w* z poddan\\w*|subject interactions", null, "Interakcje z poddanymi", "W Poddanych wybierz wiersz konkretnego kraju. Gra pokaże interakcje zgodnie z rodzajem zależności i posiadanymi dodatkami.")),
        new("estates", "countryestatesview",
            new("stan\\w* (?:spolecz\\w*|kraj\\w*)|stany|stanow|estate[s]?", null, "Stany", "W Stanach znajdziesz grupy takie jak szlachta i duchowieństwo, ich przywileje oraz grunty koronne. Skład stanów zależy od ustroju, kraju i dodatków."),
            new("ziemi\\w* koron\\w*|ziem\\w* korony|grunty koron\\w*|crown ?land", "crownland_title", "Ziemie koronne", "W Stanach sprawdź udział ziem pod kontrolą korony. Wielkość udziału wpływa na premie i kary, a działania stanowe mogą go zmieniać."),
            new("przywilej\\w*|lojalnos\\w*|wplyw\\w* stan\\w*|privileges?", null, "Lojalność, wpływy i przywileje", "Na karcie stanu znajdziesz jego lojalność, wpływy i przywileje. Przed zmianą przywileju sprawdź w podpowiedzi jego koszty, korzyści oraz warunki odwołania."))
    ];

    private TabLesson? activeTour;
    private int tourIndex;
    private bool textOnlyTour;

    public LessonStep? Current { get; private set; }
    public bool IsPaused { get; private set; }
    public bool HasTour => activeTour is not null;
    public bool CanMovePrevious => !IsPaused && activeTour is not null && tourIndex > 0;
    public bool CanMoveNext => !IsPaused && activeTour is { } lesson && tourIndex < lesson.Sections.Length;
    public LessonProgress? Progress => activeTour is { } lesson && Current is { IsTour: true } step &&
        step.Tab == lesson.Tab && step.Title == lesson.TourStep(tourIndex, textOnlyTour).Title
            ? new(lesson.Overview.Title, tourIndex + 1, lesson.Sections.Length + 1) : null;

    public static bool IsResumeRequest(string question) => ResumeIntent.IsMatch(Normalize(question));

    internal static bool IsReplayRequest(string question) => ReplayIntent.IsMatch(WithoutTextOnlyConstraint(Normalize(question)));

    internal static bool IsArchiveRequest(string question) =>
        question.Contains(".eu4", StringComparison.OrdinalIgnoreCase) ||
        Regex.IsMatch(question, @"\b(?:plik|zapis)\s*:", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant) ||
        ArchiveRequest.IsMatch(Normalize(question));

    internal static bool IsTextOnly(string normalizedQuestion) => NoNavigation.IsMatch(normalizedQuestion);

    // A standalone lookup can be answered exactly by the local reader. Interpreting a decision needs the whole question.
    internal static bool IsDirectLookup(string question) => Regex.IsMatch(Normalize(question),
        @"^(?:ile|ilu|jaki(?:e|ego)? (?:jest|sa|mam)|jaka (?:jest|mam)|ktory|kiedy jest|czy (?:mam|jest|sa)|gdzie (?:stoi|sa|jest))\b");

    internal static bool IsWebSearchRequest(string question) => Regex.IsMatch(Normalize(question),
        @"^(?:luna )?(?:prosze )?(?:(?:czy )?mozesz )?(?:(?:wyszukaj|wyszukac|wygoogluj)\b|(?:poszukaj|sprawdz(?:ic)?|znajdz|znalezc)\b.*\b(?:w (?:sieci|internecie)|online)\b)",
        RegexOptions.CultureInvariant);

    internal static string WithoutTextOnlyConstraint(string normalizedQuestion) =>
        Regex.Replace(NoNavigation.Replace(normalizedQuestion, " ").Trim(), " +", " ");

    internal static bool IsGeneralRuleRequest(string question)
    {
        string text = WithoutTextOnlyConstraint(Normalize(question));
        var lead = QuestionLead.Match(text);
        string subject = text[lead.Length..];
        var rule = RuleQuestion.Match(subject);
        return rule.Success && rule.Length < subject.Length && !rule.Value.StartsWith("czy warto", StringComparison.Ordinal) &&
            !CampaignRuleReference.IsMatch(subject);
    }

    internal static LessonStep? ResolveTopic(string? uiTopic, bool showInGame = true)
    {
        if (uiTopic == "treasury")
            return Treasury.Step("", "topbar") with { ShowInGame = showInGame };
        string? maintenance = uiTopic switch
        {
            "army_maintenance" => "expenses_listbox/EXPENSEAM",
            "navy_maintenance" => "expenses_listbox/EXPENSEFM",
            "fort_maintenance" => "expenses_listbox/EXPENSEFORTM",
            _ => null
        };
        if (maintenance is not null)
            return Maintenance.Single(topic => topic.Widget == maintenance).Step("economy", "countryeconomyview")
                with { ShowInGame = showInGame };
        if (uiTopic is null || !ObservationTopics.TryGetValue(uiTopic, out var route))
            return null;
        var lesson = Catalog.Single(item => item.Tab == route.Tab);
        Topic topic = route.Widget is null ? lesson.Overview : lesson.Sections.Single(item => item.Widget == route.Widget);
        return topic.Step(lesson.Tab, lesson.Panel) with { ShowInGame = showInGame };
    }

    public LessonStep? Resolve(string question)
    {
        string text = Normalize(question);
        bool noNavigation = IsTextOnly(text);
        if (IsArchiveRequest(question)) return null;
        string command = noNavigation ? WithoutTextOnlyConstraint(text) : text;
        if (PauseIntent.IsMatch(text))
        {
            Pause();
            return Notice("Przerwa", "Oprowadzanie jest wstrzymane. Możesz wrócić do niego poleceniem „wznów lekcję”.", paused: true);
        }
        if (ResumeIntent.IsMatch(text))
            return Resume() ?? Notice("Oprowadzanie", "Podaj nazwę zakładki, po której mam cię oprowadzić.");
        if (NextIntent.IsMatch(command))
            return Next() is { } next ? WithNavigationConstraint(next, noNavigation) : ProgressNotice("To był ostatni krok tej lekcji.");
        if (PreviousIntent.IsMatch(command))
            return Previous() is { } previous ? WithNavigationConstraint(previous, noNavigation) : ProgressNotice("To pierwszy krok tej lekcji.");
        if (ReplayIntent.IsMatch(command))
            return Current is { } remembered
                ? WithNavigationConstraint(remembered with { ShowInGame = !IsPaused && !remembered.TextOnly }, noNavigation) : null;
        bool show = Show.IsMatch(text) && !noNavigation;
        bool tour = Tour.IsMatch(text);
        // Pick the requested subject before constraints attached to the command.
        int tail = InstructionTail.Match(command).Index;
        string target = tail > 0 ? command[..tail].TrimEnd() : command;
        if (!tour && SpokenOnly.Match(text) is { Success: true } spoken)
            target = WithoutTextOnlyConstraint(text[(spoken.Index + spoken.Length)..]);

        int leadLength = QuestionLead.Match(target).Length;
        string subject = target[leadLength..];
        var rule = RuleQuestion.Match(subject);
        bool interfaceSubject = InterfaceSubject.IsMatch(subject[rule.Length..].TrimStart());
        if (CampaignValue.IsMatch(subject) || CampaignLocation.IsMatch(subject) ||
            QualifiedTreasury.IsMatch(subject) || (rule.Success && !interfaceSubject))
            return null;

        if (tour)
        {
            TabLesson? lesson = Catalog.FirstOrDefault(item => item.Overview.Matches(target))
                ?? Catalog.FirstOrDefault(item => item.Sections.Any(section => section.Matches(target)));
            return lesson is null
                ? Notice("Oprowadzanie", "Podaj nazwę zakładki, po której mam cię oprowadzić.")
                : lesson.TourStep(0, noNavigation);
        }

        bool explain = InterfaceQuestion.IsMatch(subject) || (interfaceSubject && (leadLength > 0 || rule.Success)) || noNavigation;
        if (show || explain ? Treasury.Matches(target) : Treasury.IsName(target))
            return Treasury.Step("", "topbar") with { ShowInGame = show, TextOnly = noNavigation };

        bool Matches(Topic topic) => show || explain ? topic.Matches(target) : topic.IsName(target);
        if (Maintenance.Where(Matches).Take(2).ToArray() is [var maintenance] && !Regex.IsMatch(subject, @"\bsuwak\w*\b"))
            return maintenance.Step("economy", "countryeconomyview") with { ShowInGame = show, TextOnly = noNavigation };
        foreach (var lesson in Catalog)
        {
            // A specific section takes priority over a tab when both are named. Spłata is more specific than pożyczka.
            var section = lesson.Sections.LastOrDefault(Matches);
            if (section is not null)
                return section.Step(lesson.Tab, lesson.Panel) with { ShowInGame = show, TextOnly = noNavigation };
        }
        foreach (var lesson in Catalog)
        {
            if (Matches(lesson.Overview))
                return lesson.Overview.Step(lesson.Tab, lesson.Panel) with { ShowInGame = show, TextOnly = noNavigation };
        }
        return null;
    }

    public void Remember(LessonStep step)
    {
        if (step.Tab.Length == 0 && step.Selector is null)
            return;
        Current = step;
        if (!step.IsTour)
            return;

        var lesson = Catalog.FirstOrDefault(item => item.Tab == step.Tab);
        if (lesson is null)
            return;
        int index = Array.FindIndex(lesson.Sections, section => section.Title == step.Title);
        activeTour = lesson;
        tourIndex = index + 1;
        textOnlyTour = step.TextOnly;
        IsPaused = false;
    }

    public void Pause() => IsPaused = true;

    public void End()
    {
        activeTour = null;
        Current = null;
        tourIndex = 0;
        textOnlyTour = false;
    }

    public LessonStep? Resume()
    {
        IsPaused = false;
        if (activeTour is not { } lesson)
            return Current is { } step ? step with { ShowInGame = !step.TextOnly } : null;
        Current = lesson.TourStep(tourIndex, textOnlyTour);
        return Current;
    }

    public LessonStep? Next() => Move(1);

    public LessonStep? Previous() => Move(-1);

    private LessonStep? Move(int offset)
    {
        int index = tourIndex + offset;
        if (activeTour is not { } lesson || IsPaused || index < 0 || index > lesson.Sections.Length)
            return null;
        tourIndex = index;
        Current = lesson.TourStep(index, textOnlyTour);
        return Current;
    }

    private LessonStep ProgressNotice(string description) => IsPaused
        ? Notice("Przerwa", "Powiedz „wznów lekcję”, żeby wrócić do tego miejsca.", paused: true)
        : activeTour is null
            ? Notice("Oprowadzanie", "Podaj nazwę zakładki, po której mam cię oprowadzić.")
            : Notice("Oprowadzanie", description);

    private static LessonStep WithNavigationConstraint(LessonStep step, bool textOnly) =>
        textOnly ? step with { ShowInGame = false, TextOnly = true } : step;

    private static LessonStep Notice(string title, string description, bool paused = false) =>
        new("", null, title, description) { IsPaused = paused };

    internal static string Normalize(string question)
    {
        string decomposed = question.ToLowerInvariant().Replace('ł', 'l').Normalize(NormalizationForm.FormD);
        var plain = new StringBuilder(decomposed.Length);
        foreach (char character in decomposed)
        {
            if (CharUnicodeInfo.GetUnicodeCategory(character) != UnicodeCategory.NonSpacingMark)
                plain.Append(character);
        }
        return Courtesy.Replace(NonWords.Replace(plain.ToString(), " ").Trim(), "");
    }
}
