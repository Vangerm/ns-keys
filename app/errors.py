"""Доменные ошибки слоя данных.

Отдельные типы, а не `ValueError`: вызывающий код должен различать
«пользователь не найден» и «площадка переполнена», не разбирая строки.
"""

from __future__ import annotations


class KeysError(Exception):
    """Базовая ошибка домена."""


class SubscriptionNotFound(KeysError):
    """Подписки с таким id нет."""


class EndpointNotFound(KeysError):
    """Площадки с таким id нет."""


class EndpointCapacityExceeded(KeysError):
    """На площадке закончились места под ключи."""


class KeyAlreadyActive(KeysError):
    """У подписки уже есть активный ключ на этой площадке."""


class SubscriptionAlreadyActive(KeysError):
    """У пользователя уже есть активная подписка."""

