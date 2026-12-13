"""Badacz społeczności: co radzą doświadczeni gracze EU4 (r/eu4, wiki, forum Paradoxu).

Pyta tani model z wyszukiwarką (domyślnie OpenAI web_search, zapasowo Gemini z Google Search)
i oddaje krótkie podsumowanie po polsku ze źródłami. Agent ma to jako lokalne narzędzie
``community_research`` (``tools.py``): najpierw pamięć odpowiedzi i notatki (``cache.py``), dopiero
potem płatne wyszukiwanie z licznikami (``usage.py``); odpowiedzi ze źródłami same trafiają do
notatek (``service.py``). Zbieranie na zapas: ``harvest.py``.
"""

from eu4_supporter.community.base import CommunityError, CommunityProvider, ResearchResult, Source
from eu4_supporter.community.researcher import CommunityResearcher, render_for_model, to_note

__all__ = [
    "CommunityError", "CommunityProvider", "CommunityResearcher", "ResearchResult", "Source",
    "render_for_model", "to_note",
]
