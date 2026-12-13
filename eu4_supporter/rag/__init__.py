"""Lokalna baza RAG z plików gry (``sources/eu4/mechanics``) dla Supportera: wyszukiwanie, warunki,
źródła modyfikatorów, ścieżki misji. Moduły RAG ładują się leniwie (``RagIndex.open``)."""

from eu4_supporter.rag.index import RagIndex, RagUnavailable, is_game_file

__all__ = ["RagIndex", "RagUnavailable", "is_game_file"]
