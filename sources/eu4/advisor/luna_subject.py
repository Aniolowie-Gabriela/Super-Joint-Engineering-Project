"""Identify the country in questions about a player's private readouts."""

from dataclasses import dataclass
from functools import lru_cache
import re
import unicodedata


# These aliases supplement the installed names with common Polish inflections.
_POLISH_NAMES = {
    "POL": ("Polska", "Polski", "Polsce", "Polskę", "Polsko", "Królestwo Polskie", "Królestwa Polskiego"),
    "PLC": ("Rzeczpospolita Obojga Narodów", "Rzeczypospolitej Obojga Narodów"),
    "LIT": ("Litwa", "Litwy", "Litwie", "Litwę", "Litwo"),
    "FRA": ("Francja", "Francji", "Francję", "Francjo"),
    "ENG": ("Anglia", "Anglii", "Anglię", "Anglio"),
    "HAB": ("Austria", "Austrii", "Austrię", "Austrio"),
    "MOS": ("Moskwa", "Moskwy", "Moskwie", "Moskwę"),
    "TUR": ("Osmanowie", "Osmanów", "Osmanom", "Imperium Osmańskie", "Imperium Osmańskiego"),
    "SPA": ("Hiszpania", "Hiszpanii", "Hiszpanię"),
    "BRA": ("Brandenburgia", "Brandenburgii", "Brandenburgię"),
    "PRU": ("Prusy", "Prus", "Prusach"),
    "TEU": ("Krzyżacy", "Krzyżaków", "Zakon Krzyżacki", "Zakonu Krzyżackiego", "Zakonne", "Zakonnego"),
    "SWE": ("Szwecja", "Szwecji", "Szwecję"),
    "MAM": ("Mamelucy", "Mameluków", "Mamelukom"),
}
_LOCALIZED_NAME = re.compile(r'^\s*([A-Z][A-Z0-9]{2}):\d*\s+"([^"\r\n]+)"', re.MULTILINE)
_PLAYER = re.compile(r"\b(?:kraj\w* gracza|panstw\w* gracza|ma gracz|gracz ma|u mnie|na moim koncie)\b")
_FIRST_PERSON = re.compile(
    r"mam|mamy|mial(?:em|am|ysmy)|gram|gramy|"
    r"moj(?:a|e|ej|ego|emu)?|moi(?:m|mi|ch)?|nasz(?:a|e|ej|ego|emu|ym|ymi|ych)?|"
    r"swoj(?:a|e|ej|ego|emu)?|swoi(?:m|mi|ch)?"
)
_THIRD_PERSON = re.compile(r"ma|maja|mial|miala|mieli|mialy|posiada\w*|ich|jego|jej")
_COMMON = re.compile(
    r"luna|prosze|poprosze|czy|co|jak(?:i|a|ie|iego|iej|ich|im)?|ile|ilu|ktory\w*|ktore\w*|kiedy|czego|"
    r"jest|sa|byl(?:a|o|y|i)?|wynos(?:i|il|ila|ily|ilo|za)|stan(?:u|ie|em)?|poziom|wartosc\w*|"
    r"zostal(?:a|o|y)?|pozostal(?:a|o|y)?|"
    r"odczytaj|sprawdz|podaj|pokaz|wyswietl|wymien|napisz|powiedz|daj|przedstaw|odpowiedz|mi|mnie|"
    r"obecn\w*|teraz|dzis|aktualn\w*|biezac\w*|wczesniej|wtedy|ostatni\w*|"
    r"tez|takze|rowniez|jeszcze|dokladn\w*|laczni\w*|laczn(?:y|a|e|ego|ej|ym|ych)|razem|"
    r"cal(?:y|a|e|ego|ej|ym|ych)|calkowit(?:y|a|e|ego|ej|ym|ych)|ogoln\w*|"
    r"w|we|z|ze|u|od|dla|na|do|za|i|oraz|wraz|o|"
    r"kraj(?:u|em|owi)?|panstw(?:o|a|ie|em|u)|tag(?:u|iem)?|konto|koncie"
)
_CONTEXT = re.compile(
    r"\b(?:w (?:grze|kampanii|tym momencie|tej chwili|zapisie|pliku)|z(?:e)? (?:zapisu|pliku)|"
    r"na (?:dzien dzisiejszy|dzis|gor(?:nym|ze) pasku)|"
    r"(?:podaj|pokaz|sprawdz) (?:mi )?(?:tez |takze |rowniez )?date(?: w grze)?)\b"
)
_NAVIGATION_OBJECT = r"(?:tej |otwartej |obecnej |zadnej )?(?:zakladk\w*|panel\w*|menu|ekran\w*|widok\w*|map\w*|gry|kursora|mysz\w*|interfejs\w*)"
_NAVIGATION_DIRECTIVE = re.compile(
    rf"\b(?:ale )?(?:bez (?:zmiany|zmieniania) {_NAVIGATION_OBJECT}|"
    rf"bez (?:otwierania|przelaczania|poruszania|sterowania|klikania)(?: {_NAVIGATION_OBJECT})?|"
    rf"nie (?:zmieniaj|otwieraj|przelaczaj|ruszaj|klikaj|pokazuj|wskazuj)(?: {_NAVIGATION_OBJECT})?|"
    r"(?:tylko|wylacznie|jedynie) (?:slownie|tekstowo|tekstem|opisowo)|sam opis)\b"
)
_TAG = re.compile(r"\b[A-Z][A-Z0-9]{2}\b")
_TAG_BY_COUNTRY = re.compile(r"(?i:\b(?:tag(?:u|iem)?|kraj(?:u)?|państw(?:a|o|u)))\s+([A-Z][A-Z0-9]{2})\b")
_TAG_BY_SUBJECT = re.compile(r"^\s*([A-Z][A-Z0-9]{2})\s*:\s*|(?i:\bskarbiec)\s+([A-Z][A-Z0-9]{2})(?=[\s?!.]*$)")
_WORDS = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True)
class CountrySubject:
    tag: str | None = None
    unresolved: bool = False


def player_country_name(tag, displayed=None):
    names = _POLISH_NAMES.get(tag)
    return names[0] if names else displayed or tag


def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold().replace("ł", "l"))
    return "".join(char for char in text if not unicodedata.combining(char))


@lru_cache(maxsize=4)
def _country_names(game_dir):
    names = {}
    for tag, aliases in _POLISH_NAMES.items():
        for alias in aliases:
            names.setdefault(normalize(alias), set()).add(tag)
    if game_dir:
        for language in ("english", "polish", "german", "french", "spanish"):
            try:
                path = game_dir / "localisation" / f"countries_l_{language}.yml"
                localization = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                continue
            for tag, name in _LOCALIZED_NAME.findall(localization):
                key = " ".join(_WORDS.findall(normalize(name)))
                names.setdefault(key, set()).add(tag)
    return names


def country_subject(text, topic_words, game_dir, *, require_subject=False):
    # Remaining words may form a country name even if it does not occur in the installed names.
    # Only a resolved name or a tag may be compared with the player before reading their values.
    marked_tags = set(_TAG_BY_COUNTRY.findall(text))
    if not text.isupper():
        marked_tags.update(tag for match in _TAG_BY_SUBJECT.findall(text) for tag in match if tag)
    marked = {tag.casefold() for tag in marked_tags}
    plain = _NAVIGATION_DIRECTIVE.sub(" ", normalize(text))
    first_person = bool(_PLAYER.search(plain))
    words = topic_words.sub(" ", _CONTEXT.sub(" ", _PLAYER.sub(" ", plain)))
    tag_tokens = {tag.casefold() for tag in _TAG.findall(text)}
    remaining = []
    third_person = False
    for word in _WORDS.findall(words):
        if word in marked:
            remaining.append(word)
        elif _FIRST_PERSON.fullmatch(word):
            first_person = True
        elif _THIRD_PERSON.fullmatch(word):
            third_person = True
        elif not _COMMON.fullmatch(word):
            remaining.append(word)
    if not remaining:
        return CountrySubject(unresolved=third_person or (require_subject and not first_person))

    alias = " ".join(remaining)
    tags = _country_names(game_dir).get(alias, ())
    if len(tags) == 1:
        return CountrySubject(tag=next(iter(tags)))
    if not tags and alias in tag_tokens and _TAG.fullmatch(alias.upper()):
        return CountrySubject(tag=alias.upper())
    return CountrySubject(unresolved=True)
