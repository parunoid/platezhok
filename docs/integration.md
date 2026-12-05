# Приём заказов

Один запущенный экземпляр обслуживает один бизнес. Демонстрационные профили — логические наборы заказов этого же магазина, а не отдельные аккаунты. Номера заказов и `payment_id` уникальны на весь магазин, поэтому профили не могут разделить одну привязку.

Секреты не возвращаются интерфейсом и не принимаются из браузера как доказательство доступа. Пароль оператора и ключи профилей задаются в серверном окружении. В базе хранятся только их хэши.

```text
OPERATOR_USERNAME=owner
OPERATOR_PASSWORD=
SHOP_NAME=ПлатёжОК
SHOP_SLUG=platezhok
SHOP_CURRENCY=RUB
INTEGRATION_PROFILES=studio|Студия|<ключ не короче 16 символов>;course|Курс|<другой ключ>
```

Пустые `OPERATOR_PASSWORD` и `INTEGRATION_PROFILES` не создают доступ. Значения `change-me...` отклоняются. Сервер не запрашивает произвольные URL клиента.

## Сессия оператора

`POST /api/v1/session` с полями `username` и `password` открывает серверную сессию. Идентификатор сессии записывается в cookie `platezhok_session` (`HttpOnly`, `SameSite=Lax`; в режиме `live` ещё и `Secure`). Токен CSRF приходит в JSON и в cookie `platezhok_csrf`. Изменяющие запросы оператора передают заголовок `X-CSRF-Token`.

Профиль выбирается отдельно: `POST /api/v1/session/profile` с `profile_id`. Запрос к заказам другого профиля или другого магазина отклоняется. Ручная форма и мастер подключения на http://127.0.0.1:8080 сохраняют заказ в выбранный профиль. Сумма вводится целым числом копеек, валюта только `RUB`. Токен ЮKassa в форму не вводится.

## Контракт заказа

`PUT /api/v1/integration/orders/{order_id}` и ответ этого метода используют один набор полей:

```json
{
  "order_id": "order-1001",
  "customer_ref": "customer-1001",
  "amount_minor": 150000,
  "currency": "RUB",
  "status": "unpaid",
  "fulfillment_status": "pending",
  "payment_ids": ["pay-1001"],
  "revision": 1,
  "updated_at": "2026-12-05T12:00:00+00:00"
}
```

`order_id` берётся из пути. В теле PUT его нет: там есть `customer_ref`, `amount_minor`, `currency`, `status`, `fulfillment_status`, `payment_ids` и `revision`. Допустимые статусы заказа: `unpaid`, `paid`, `canceled`. Статусы исполнения: `pending`, `fulfilled`, `canceled`.

Авторизация отдельная от сессии оператора: `Authorization: Bearer <ключ профиля>`. Ключ выбирает ровно один профиль. Cookie оператора этот маршрут не заменяет.

Повтор того же тела с той же ревизией возвращает сохранённый заказ и не меняет `updated_at`. Следующее изменение передаёт ревизию на единицу больше. Меньшая ревизия отклоняется как `stale_revision` и записывается в журнал как устаревший импорт. Пропуск ревизии — `revision_gap`. Та же ревизия с другими данными — `revision_conflict`. Первая запись начинается с ревизии `1`.

`payment_id`, уже привязанный к другому заказу этого магазина, отклоняется как `duplicate_payment`, в том числе между профилями. Чужая запись по тому же `order_id` отклоняется как `profile_scope`.

```bash
curl -sS -X PUT \
  -H "Authorization: Bearer $INTEGRATION_KEY" \
  -H "Content-Type: application/json" \
  -d '{"customer_ref":"customer-1001","amount_minor":150000,"currency":"RUB","status":"unpaid","fulfillment_status":"pending","payment_ids":["pay-1001"],"revision":1}' \
  http://127.0.0.1:8080/api/v1/integration/orders/order-1001
```

`GET /api/v1/integration/orders/{order_id}` тем же ключом возвращает тот же контракт, если заказ принадлежит профилю ключа.

## CSV

Шаблон доступен вошедшему оператору: `GET /api/v1/orders/template.csv`.

```text
order_id,customer_ref,amount_minor,currency,status,fulfillment_status,payment_ids,revision
order-1001,customer-1001,150000,RUB,unpaid,pending,pay-1001,1
```

Несколько платежей в одной ячейке разделяются символом `|`. `amount_minor` — целое число копеек, без округления и без десятичной точки. Файл не больше 256 КиБ и не больше 500 строк. Кодировка UTF-8. Неизвестный заголовок, формула в ячейке (`=`, `+`, `@`) и повторы внутри файла попадают в предпросмотр.

`POST /api/v1/orders/import/preview` с полем `file` ничего не записывает. `POST /api/v1/orders/import` записывает файл целиком или не записывает ничего. Повтор того же файла не создаёт вторую копию заказа. Заказы прошлого CSV-снимка, которых нет в новом файле, получают `snapshot_state=stale`; предыдущая партия импорта помечается `stale`. В списке оператора такой заказ показан как «устарел». Ручные заказы и заказы из push API этот пропуск сам по себе не делает устаревшими.

Идентификаторы заказа, покупателя и платежа — непрозрачные ссылки длиной до 64 символов. Отдельные адрес, телефон и почта в этот контракт не входят.
