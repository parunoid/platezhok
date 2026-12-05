# Документация

Запуск и проверки описаны в корневом README.

`GET /health/live` и `GET /health/ready` возвращают только поле `status`. Строка подключения, токены и модель в ответ не входят.

Диагностика MCP проверяет наличие имён `create_payment`, `get_payment`, `get_payments_list`, `create_invoice`, `get_invoice`, `create_refund`, `get_refund`, `get_refunds_list` и `get_receipts`. Параметры этих инструментов в репозиторий не записаны: команда печатает схему из фактического `tools/list`.

Приём заказов описан в [integration.md](integration.md).
