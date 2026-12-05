# Страница поддержки

Один адрес `/support/{slug}` обслуживает магазин этого экземпляра. Страница — отдельный HTML с небольшим скриптом `/support/portal.js`. Сайт бизнеса может быть на Vue, FastAPI, Битрикс или в конструкторе: ему не нужен код кабинета.

Админка по-прежнему не встраивается. Страницу поддержки можно встроить только с origin из `SUPPORT_FRAME_ORIGINS`. Пустое значение запрещает iframe. В iframe не используются сторонние cookie: после обмена токен хранится в памяти страницы.

## Без проверки личности

`POST /api/v1/support/{slug}/tickets`

```json
{"message": "Не прошла оплата", "order_ref": "order-1001"}
```

Ответ: `{"receipt": "<непрозрачный номер>"}`. Номер заказа в теле не проверяется и ничего не подтверждает. В ответе нет заказа, платежа, суммы и статуса. Расследование не запускается.

`POST /api/v1/support/{slug}/receipts` с `{"receipt": "..."}` возвращает только `{"state": "received"}` или `{"state": "accepted"}`. Чужой или неизвестный номер не открывает чужой заказ.

Оператор видит текст и заявленный номер в кабинете. Заказ для расследования он выбирает сам.

## Проверенный покупатель

Одноразовая ссылка живёт 10 минут. Её выдаёт сервер бизнеса ключом профиля или оператор после проверки личности:

`POST /api/v1/integration/orders/{order_id}/support-capability`

`POST /api/v1/orders/{order_id}/support-capability` — сессия оператора и `X-CSRF-Token`.

```json
{"path": "/support/platezhok", "fragment": "c=<токен>", "expires_at": "2026-12-05T12:10:00+00:00"}
```

Ссылка для покупателя: `{origin}{path}#{fragment}`. Фрагмент не уходит на сервер и не попадает в Referer. Страница сразу обменивает его на короткий токен доступа, стирает фрагмент из адреса и держит токен только в памяти. Повторный обмен не проходит. В базе хранится только хэш.

`GET /api/v1/support/result` с `Authorization: Bearer <токен доступа>` возвращает результат только того заказа, для которого выдали ссылку. Поля: `order_id`, `state`, `outcome`, `public_answer`. Суммы отдельным полем, платежи и ссылки оплаты не возвращаются. Если в тексте ответа есть адрес, страница подставляет нейтральную фразу.

## Контракт сервера бизнеса

Ключ остаётся в окружении сервера бизнеса. В браузерный JavaScript его не кладут.

```text
PUT /api/v1/integration/orders/{order_id}
POST /api/v1/integration/orders/{order_id}/support-cases
GET /api/v1/integration/orders/{order_id}/support-result
```

Все три запроса: `Authorization: Bearer <ключ профиля>`. Создание обращения записывает состояние `waiting` и не вызывает модель. Расследование начинает оператор. Результат — тот же безопасный набор полей, что у проверенного покупателя.

Пример HTML-ссылки:

```html
<a href="https://127.0.0.1:8080/support/platezhok" rel="noreferrer">Поддержка оплаты</a>
```

Пример блока для своего сайта или конструктора Битрикс. Готового модуля Битрикс нет: вставляется ссылка или этот HTML. `parent` — origin сайта, и он же должен быть в `SUPPORT_FRAME_ORIGINS`.

```html
<iframe id="platezhok-support" title="Поддержка"
  src="https://127.0.0.1:8080/support/platezhok?parent=https%3A%2F%2Fsite.example"
  referrerpolicy="no-referrer"
  style="width:100%;min-height:40rem;border:0"></iframe>
<script>
window.addEventListener("message", function (event) {
  var frame = document.getElementById("platezhok-support");
  if (!frame || event.source !== frame.contentWindow) return;
  if (event.origin !== "https://127.0.0.1:8080") return;
  var data = event.data;
  if (!data || data.type !== "platezhok-support-height") return;
  if (typeof data.height !== "number" || data.height < 200 || data.height > 2000) return;
  frame.style.height = data.height + "px";
});
</script>
```

Vue-сайт бизнеса только перенаправляет покупателя на ссылку, которую собрал его сервер. Ключ профиля в компонент Vue не передаётся.
