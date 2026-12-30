"""Мелкие вспомогательные функции для SQL-запросов."""

from __future__ import annotations

import re


def contains_pattern(value: str) -> str:
    """Готовит шаблон LIKE «содержит» с экранированием спецсимволов."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search_words(value: str) -> list[str]:
    """Слова поискового запроса без кавычек.

    Кавычки в названиях организаций бывают разными («ёлочки» и прямые),
    поэтому на поиск они не влияют.

    Args:
        value: Что ввёл пользователь.

    Returns:
        Слова запроса; пустой список, если искать нечего.
    """
    return re.sub(r"[«»\"'“”„]+", " ", value).split()
