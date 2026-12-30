"""Szacunek kosztu jednego zapytania. To SZACUNEK z cenników sprawdzonych 2026-12-10,
nie rachunek: faktyczny koszt widać tylko w konsoli rozliczeń dostawcy.

- Gemini 3+: płatne za każde wykonane zapytanie wyszukiwarki ($14 / 1000), ale pierwsze 5000
  w miesiącu (wspólne dla modeli Gemini 3+) są darmowe. Szacunek liczy je jako płatne
  (górna granica). ``webSearchQueries`` może nie zawierać wszystkich zapytań.
- OpenAI web_search: $10 / 1000 wywołań; treść z wyszukiwania liczona jako tokeny wejścia modelu
  (zakładamy, że jest już w ``input_tokens``).
"""

from __future__ import annotations

from typing import Any

# USD za 1M tokenów: (wejście, wyjście)
TOKEN_PRICES: dict[str, tuple[float, float]] = {
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-5.6-luna": (0.20, 1.20),
    "gpt-5.4-mini": (0.75, 4.50),
    "claude-haiku-5-5": (0.10, 0.50),  # podział rad na twierdzenia (do 100 tys. tokenów wejścia)
    "claude-sonnet-5-6": (2.00, 10.00),  # ocena faktów z rad w plikach gry
}
SEARCH_PRICE: dict[str, float] = {
    "gemini": 14.0 / 1000,  # za zapytanie wyszukiwarki (Gemini 3+)
    "openai": 10.0 / 1000,  # za wywołanie web_search
}
PER_PROMPT_GROUNDING: dict[str, float] = {
    "gemini-2.5-flash-lite": 35.0 / 1000,  # 2.5: płatne za zapytanie z groundingiem, nie za wyszukiwanie
}


def estimate_cost_usd(provider: str, model: str, usage: dict[str, Any]) -> float | None:
    """Szacunek w USD albo ``None``, gdy model nie ma ceny w tabeli."""
    prices = TOKEN_PRICES.get(model)
    if prices is None:
        return None
    tokens_in = float(usage.get("input_tokens") or 0)
    tokens_out = float(usage.get("output_tokens") or 0)
    cost = tokens_in * prices[0] / 1e6 + tokens_out * prices[1] / 1e6
    if model in PER_PROMPT_GROUNDING:
        cost += PER_PROMPT_GROUNDING[model]
    else:
        cost += float(usage.get("searches") or 0) * SEARCH_PRICE.get(provider, 0.0)
    return round(cost, 6)
