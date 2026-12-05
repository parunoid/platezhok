# Документация

Запуск и проверки описаны в корневом README.

`GET /health/live` и `GET /health/ready` возвращают только поле `status`. Строка подключения, токены и модель в ответ не входят.

Диагностика MCP проверяет имена, которые 5 декабря 2026 вернул живой `tools/list`: `create_payment`, `get_payment`, `get_payments`, `create_invoice`, `get_invoice`, `create_refund`, `get_refund`, `get_refunds` и `get_receipts`. В локальной документации списки названы `get_payments_list` и `get_refunds_list`; этих имён на сервере нет. Параметры чтения и правила остатка описаны в [mcp.md](mcp.md).

Приём заказов описан в [integration.md](integration.md).
