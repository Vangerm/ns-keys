# ns-keys

Слой данных подписок и ключей доступа: модели SQLAlchemy 2, репозитории,
жизненный цикл (продление, истечение, ротация ключей) и миграции Alembic.

Выделен из рабочего сервиса: там эта логика жила внутри воркера и бота, из-за
чего один и тот же запрос «продлить и выдать ключ» существовал в двух версиях.
Здесь он один, с тестами.

## Что внутри

```
app/
├── config.py              настройки из env (pydantic-settings)
├── db/
│   ├── base.py            DeclarativeBase + соглашение об именах ограничений
│   ├── models.py          Subscription, AccessKey, Endpoint, AuditEvent
│   └── session.py         движок, sessionmaker, session_scope
├── repositories/
│   ├── subscriptions.py   выборки по подпискам и сводки
│   └── endpoints.py       площадки, лимиты, выдача и отзыв ключей
├── services/
│   ├── lifecycle.py       продление, истечение, ротация, массовый отзыв
│   └── audit.py           запись в журнал изменений
└── errors.py              доменные ошибки (не ValueError)
migrations/                Alembic: одна ревизия, upgrade/downgrade
tests/                     15 тестов на SQLite в памяти
```

## Модель

```
Subscription 1 ──── * AccessKey * ──── 1 Endpoint
     │                                      │
     └──────────── AuditEvent ──────────────┘
```

| Таблица | Что хранит | Ключевое решение |
|---|---|---|
| `subscriptions` | план, статус, дата окончания | один активный план на пользователя — частичный уникальный индекс |
| `access_keys` | выданные ключи | ключ не удаляется: отзыв = статус + дата |
| `endpoints` | площадки и лимит мест | лимит проверяется в сервисе, а не триггером |
| `audit_events` | журнал изменений | пишется в той же транзакции, что и изменение |

## Инженерные решения

**Один активный ключ на пару (подписка, площадка) — индексом, а не проверкой.**
Проверка «а нет ли уже ключа» в коде не спасает от двух параллельных выдач.
Частичный уникальный индекс `(subscription_id, endpoint_id) WHERE status='active'`
превращает гонку в `IntegrityError`, а он — в доменную ошибку `KeyAlreadyActive`.

**Продление от `max(now, expires_at)`.** Иначе оплата просроченной подписки
сначала «догоняет» долг: пользователь платит за 30 дней, получает 25.
Правило зафиксировано тестом `test_renew_expired_starts_from_now`.

**Истечение — один UPDATE.** `expire_due` не выбирает подписки в память,
а делает `UPDATE ... RETURNING` по нужным строкам: на тысячах подписок это
разница между секундами и минутами. Тест проверяет, что свежие подписки
не задеты.

**Аудит в той же транзакции.** Запись «постфактум» рано или поздно разойдётся
с реальностью: в журнале появятся события о том, чего не случилось.

**Время — из одного источника.** `now()` живёт в репозиториях и передаётся
параметром в тестах: без этого тесты на даты становятся нестабильными.

**Имена ограничений заданы явно** (`NAMING_CONVENTION`). Автогенерация Alembic
без этого создаёт индексы с именами, которые невозможно откатить.

## Быстрый старт

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env        # или задайте DATABASE_URL
alembic upgrade head

pytest -q                   # 15 тестов, без сети и без БД-сервера
ruff check .
```

Без PostgreSQL тесты работают на SQLite в памяти: схема создаётся из моделей.

## Пример использования

```python
from app.db.session import create_engine, create_sessionmaker, session_scope
from app.services import lifecycle

engine = create_engine("postgresql+asyncpg://keys:keys@localhost/keys")
sessionmaker = create_sessionmaker(engine)

async with session_scope(sessionmaker) as session:
    sub = await lifecycle.create_subscription(
        session, user_ref="tg:42", plan="monthly", days=30
    )
    await lifecycle.renew(session, sub.id, days=30)
    key = await lifecycle.rotate_key(
        session, sub.id, endpoint_id=endpoint_id, new_value="KEY-NEW"
    )
```

`session_scope` коммитит при выходе без исключения и откатывает при ошибке —
все операции в примере атомарны.

## CI

`.github/workflows/ci.yml`:

1. **tests** — `ruff` и `pytest` на SQLite;
2. **migrations** — PostgreSQL 16 в сервисе: `alembic upgrade head`,
   `alembic check` (модели и миграции не разошлись), `downgrade base` → `upgrade head`.

## Ограничения и что дальше

- Деньги, чеки и провайдеры здесь не живут: это ответственность платёжного
  сервиса (`ns-payments`). Стык — `user_ref` и событие об оплате.
- Нет проверки «ключ существует на площадке»: локальное состояние и фактическое
  расходятся при ручных правках в панели. Нужен периодический сверочный джоб
  (живёт в `ns-worker`).
- Массовое истечение не публикует событие об отзыве ключей — подписчики узнают
  об этом только по факту отказа. Следующий шаг: transactional outbox.
