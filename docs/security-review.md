# Проверка безопасности

Это отчёт по фактическому прогону, не сертификат production. Публичный MCP не обещает production-возвраты. Живые `create_payment`, `create_refund` и `create_invoice` не вызывались.

## Что исправлено

Страница `/support/{slug}` без разрешённых origin отдавала полную политику `default-src 'none'`, а промежуточный слой заменял её на одну директиву `frame-ancestors 'none'`. Теперь исходная политика сохраняется, и при `frame-ancestors 'none'` добавляется `X-Frame-Options: DENY`. Если origin заданы, политика с `frame-ancestors 'self'` остаётся, а `X-Frame-Options` не ставится.

`get_refund_status` читал MCP до проверки, что возврат относится к платежу заказа. Сначала читается список возвратов разрешённых платежей. `get_refund` вызывается только если идентификатор есть в полном списке и платёж входит в заказ. Чужой идентификатор не уходит в MCP.

Вход ограничен восемью ошибками на имя за 10 минут и двадцатью попытками на процесс за то же окно. Одновременно выполняется одна проверка Argon2id. Пока она идёт, следующий вход получает `login_limited`.

## Что осталось

`Secure` у cookie сессии и CSRF ставится только при `APP_MODE=live`. Локальный кабинет на `http://127.0.0.1:8080` работает без `Secure`: браузер не сохранил бы такую cookie по HTTP. `HttpOnly` у сессии и `SameSite=Lax` стоят в обоих режимах. Если перед режимом `local` поставить HTTPS-прокси, cookie не будет `Secure`. Это ограничение конфигурации, код не переключался.

Лимит публичной поддержки считает `request.client.host`. За nginx все посетители видны как один адрес прокси, поэтому 120 запросов за 10 минут — общий бюджет. `X-Forwarded-For` по-прежнему не принимается.

## Секреты и сборка

`git ls-files` не содержит `.env`, `*.pem` и `secrets/`. `git check-ignore` игнорирует `.env`, `/dev-tools/` и `documentation.html`. `git grep` по отслеживаемым файлам не нашёл приватный ключ и шаблоны `AKIA` / `sk-`.

Контексты `backend` и `frontend` собраны отдельными образами с `COPY .`. В каждом `find` по `.env`, `*.pem`, `*.key` и `secrets` дал `FOUND_COUNT=0`. Контексты: 1.123 MB и 185 kB. Проверочные образы удалены. Образ `nginxinc/nginx-unprivileged:1.31.7-alpine3.24` локально имеет пользователя `101`. API-образ в Dockerfile создаёт пользователя `app` и переключается на него. В `docker-compose.yml` опубликованы только `127.0.0.1:8080`; у `db` и `api` нет host-портов. У `api` и `web` стоят `read_only`, `no-new-privileges` и `cap_drop: ALL`.

CORS-middleware нет. `fetch` во фронтенде и на странице поддержки ходит на пути того же origin. Произвольный URL клиента не принимается: MCP и LLM зафиксированы на `mcp.yookassa.ru` и `ai.api.cloud.yandex.net`.

Зависимости Python и npm записаны точными версиями, lock-файлы есть. CSV ограничен 256 КиБ и 500 строками, список обращений обрезается после 100, текст обращения ограничен в домене.

## Живые чтения

`uv run --project backend platezhok diagnose mcp` завершился с кодом 0. В ответе `ok: true`, `complete: true`. В тексте ответа не было `bearer`, `mcp_token`, `api_key` и `password`.

`uv run --project backend platezhok diagnose read` завершился с кодом 0. Один вызов `get_payments` вернул `count: 0`, `complete: true`, `remainder: not_calculated`. Запись не выполнялась. `diagnose agent` и `seed --confirm` не запускались.

## База и тесты

Пустая Postgres `19.0` на `127.0.0.1:54329` прошла `alembic upgrade head` с пустой базы до `20261205_0008`. В `public` появились таблицы заказов, расследований, операций и поддержки. Контейнер удалён. Повторный прогон тех же тестов после ограничения входа тоже шёл с пустой базы и тоже был зелёным; контейнер снова удалён.

Без `TEST_DATABASE_URL`: `ruff check` без замечаний, pytest `120 passed, 7 skipped`, одно предупреждение FastAPI про `opentelemetry._logs`. Пропущены:

- `test_operator_desk_requires_session_and_csrf`
- `test_migration_creates_business_tables`
- `test_invalid_auth_and_scope`
- `test_repeat_import_duplicate_payment_and_invalid_csv`
- `test_case_api_states_csrf_limit_and_demo`
- `test_concurrent_approvals_let_one_session_reserve`
- `test_proposal_routes_require_session_and_csrf`

С `TEST_DATABASE_URL` на этой пустой базе `tests/test_orders_api.py`, `tests/test_refunds.py` и `tests/test_desk.py`: `20 passed`, пропусков нет. Туда входят авторизация, CSRF, изоляция профиля, CSV и одновременное подтверждение.

`npm run build` во `frontend` прошёл: `vue-tsc` и Vite 8.4.1, `dist/assets/index-DSNlYQBA.js`.

## Сценарии

| Тема | Где проверяется | Итог этого прогона |
| --- | --- | --- |
| Деньги и копейки | `test_money.py`, `test_settlement.py` | прошло в наборе без Postgres |
| Полный список возвратов | `test_settlement.py`, `test_mcp_gateway.py` | прошло в наборе без Postgres |
| Нет ложного дубля | `test_settlement.py`, `test_mcp_gateway.py` | прошло в наборе без Postgres |
| Устаревшее предложение | `test_refunds.py` | прошло в наборе без Postgres |
| Одновременное подтверждение | `test_concurrent_approvals_let_one_session_reserve` | пропуск без базы; прошло на пустой Postgres |
| Таймаут и неизвестный итог | `test_refunds.py`, `test_recovery.py`, `test_mcp_gateway.py` | прошло в наборе без Postgres |
| Чужой доступ | `test_invalid_auth_and_scope` | пропуск без базы; прошло на пустой Postgres |
| CSRF | `test_operator_desk_requires_session_and_csrf`, `test_proposal_routes_require_session_and_csrf` | пропуск без базы; прошло на пустой Postgres |
| Непроверенный портал | `test_support.py` | прошло в наборе без Postgres |
| Чужой профиль | `test_showcases.py`, `test_invalid_auth_and_scope` | витрины без базы; изоляция ключа на Postgres |
| Внедрение в текст | `test_agent.py` | прошло в наборе без Postgres |
| Плохой CSV | `test_money.py`, `test_repeat_import_duplicate_payment_and_invalid_csv` | формула без базы; HTTP-импорт на Postgres |
| Предел агента | `test_agent.py` | прошло в наборе без Postgres |
| Таймаут инструмента | `test_agent.py`, `test_mcp_gateway.py` | прошло в наборе без Postgres |
| Кривой ответ MCP | `test_mcp_gateway.py` | прошло в наборе без Postgres |
| canceled, pending, succeeded | `test_recovery.py`, `test_settlement.py` | прошло в наборе без Postgres |

Новые проверки этого прохода: полная CSP страницы поддержки, чужой `get_refund` не вызывается, известный возврат читается только после списка, лимит входа на разные имена и одна одновременная проверка пароля.
