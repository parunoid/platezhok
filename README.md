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

Веб-оболочка открывается на http://127.0.0.1:8080. Приём заказов описан в [docs/integration.md](docs/integration.md). Пароль оператора и ключи профилей задаются только в `.env`.

## Диагностика

Обе команды только читают.

```bash
uv run --project backend platezhok diagnose mcp
uv run --project backend platezhok diagnose llm
```

`diagnose mcp` подключается к `https://mcp.yookassa.ru/hackathon` по Streamable HTTP с заголовком `Authorization: Bearer` и печатает имена и безопасные схемы `tools/list`. Если список оборвался или обязательного инструмента нет, команда завершается с ошибкой и не дописывает схему.

`diagnose llm` отправляет в Yandex AI Studio один безопасный вызов локальной функции `probe_marker` и просит модель повторить её маркер. Базовый URL в примере — `https://ai.api.cloud.yandex.net/v1` из официальных примеров AI Studio. `LLM_MODEL` — URI модели из каталога, `LLM_PROJECT` — идентификатор каталога, если клиент его требует. Без ключа, модели или успешного ответа команда останавливается и не подставляет результат.

`APP_MODE=demo` отключает обе команды.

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
