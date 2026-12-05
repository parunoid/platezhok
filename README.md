# ПлатёжОК

Универсальный агент платёжной поддержки.

## Быстрый старт

```bash
cp .env.example .env
docker compose --env-file .env config --quiet
docker compose --env-file .env up -d --build db
docker compose --env-file .env run --rm api alembic upgrade head
docker compose --env-file .env up -d --build
curl -fsS http://127.0.0.1:8080/health/live
curl -fsS http://127.0.0.1:8080/health/ready
```

Веб-оболочка открывается на http://127.0.0.1:8080. Кабинет оператора описан в [docs/operator.md](docs/operator.md), приём заказов — в [docs/integration.md](docs/integration.md), страница поддержки — в [docs/support.md](docs/support.md), три витрины — в [docs/demo.md](docs/demo.md). Пароль оператора и ключи профилей задаются только в `.env`.

Витрины Студия, Курс и Билет открываются на `/demo/studio`, `/demo/course` и `/demo/ticket`. Это один магазин и синтетический replay: каталог не содержит живых платёжных ID. `platezhok seed` без `--confirm` ничего не записывает и не вызывает создание платежа, счёта или возврата.

## Диагностика

```bash
uv run --project backend platezhok diagnose mcp
uv run --project backend platezhok diagnose llm
uv run --project backend platezhok diagnose read
uv run --project backend platezhok diagnose agent
```

`diagnose mcp` подключается к `https://mcp.yookassa.ru/hackathon` по Streamable HTTP с заголовком `Authorization: Bearer` и печатает имена и безопасные схемы `tools/list`. Если список оборвался или обязательного инструмента нет, команда завершается с ошибкой и не дописывает схему.

`diagnose llm` отправляет в Yandex AI Studio один безопасный вызов локальной функции `probe_marker` и просит модель повторить её маркер. Базовый URL в примере — `https://ai.api.cloud.yandex.net/v1` из официальных примеров AI Studio. `LLM_MODEL` — URI модели из каталога, `LLM_PROJECT` — идентификатор каталога, если клиент его требует. Без ключа, модели или успешного ответа команда останавливается и не подставляет результат.

`diagnose read` читает одну страницу `get_payments` с `limit` 1 и, если на ней есть платёж, вызывает `get_payment` и одну страницу `get_refunds`. Если возврат есть, дополнительно читает `get_refund`. Команда не считает возвратный остаток и не вызывает создание платежа, счёта или возврата.

`diagnose agent` один раз запускает расследование по заказу `agent-probe` с единственным платежом `00000000-0000-0000-0000-000000000000`. Модель может читать только этот платёж и его возвраты. Команда печатает исход, причину, число шагов и фактические задержки. Создание платежа, счёта и возврата ей недоступно.

`APP_MODE=demo` отключает эти команды.

Параметры MCP и сверка заказа описаны в [docs/mcp.md](docs/mcp.md). Операторская сверка: `POST /api/v1/orders/{order_id}/reconciliation` с сессией и `X-CSRF-Token`. Одобренный возврат описан в [docs/refunds.md](docs/refunds.md). Восстановление оплаты описано в [docs/recovery.md](docs/recovery.md).

## Проверки

```bash
cd backend
uv run ruff check
uv run pytest
cd ../frontend
npm ci
npm run build
```

Версии Python-зависимостей зафиксированы в `backend/uv.lock`, npm-зависимости — в `frontend/package-lock.json`.
