export const messages: Record<string, string> = {
  invalid_credentials: 'Неверный логин или пароль',
  csrf_rejected: 'Сессия устарела, войдите снова',
  profile_scope: 'Этот профиль недоступен для запроса',
  profile_required: 'Сначала выберите профиль',
  duplicate_payment: 'Платёж уже привязан к другому заказу',
  stale_revision: 'Импорт устарел',
  revision_conflict: 'Ревизия уже сохранена с другими данными',
  revision_gap: 'Ревизия пропускает предыдущую',
  currency_mismatch: 'Валюта заказа должна быть RUB',
  invalid_currency: 'Валюта заказа должна быть RUB',
  invalid_csv: 'CSV не прошёл проверку',
  invalid_header: 'Заголовок CSV не совпадает с шаблоном',
  csv_too_large: 'CSV больше допустимого размера',
  login_limited: 'Слишком много попыток входа',
  invalid_request: 'Проверьте поля формы',
  invalid_message: 'Текст обращения не принят',
  investigation_limited: 'Уже идут два расследования',
  demo_mode: 'Демо-режим не подключается к ЮKassa и не исполняет операции',
  mcp_timeout: 'ЮKassa не ответила вовремя',
  mcp_unavailable: 'Соединение с ЮKassa недоступно',
  already_decided: 'Решение по этому предложению уже записано',
  operation_limited: 'По этому заказу или платежу уже есть активная операция',
  proposal_expired: 'Срок предложения истёк',
  stale_proposal: 'Версия предложения устарела',
  snapshot_stale: 'Снимок заказа устарел',
  context_unconfirmed: 'Подтвердите актуальность ручного или CSV-заказа',
  not_refund: 'Это предложение не является возвратом',
  not_recovery: 'Обновление статуса доступно только для восстановления оплаты',
  refund_failed: 'Возврат отклонён, повтор не отправлен',
  refund_unknown: 'Итог возврата неизвестен, повтор не отправлен',
  payment_failed: 'Платёж отклонён, повтор не отправлен',
  payment_unknown: 'Итог платежа неизвестен, повтор не отправлен',
  stale: 'Заказ изменился, нужна новая карточка',
  policy: 'Политика магазина не разрешает эту сумму',
  incomplete: 'История платежа прочитана не полностью',
  missing_url: 'У действующей попытки нет безопасной ссылки',
  partial: 'Оплачена только часть заказа',
  price_changed: 'Сумма попытки не совпадает с заказом',
  not_allowed: 'Заказ нельзя оплачивать повторно',
  ambiguous: 'По заказу несколько неоднозначных попыток',
  unknown_status: 'Статус платежа не распознан',
  fulfillment: 'Заказ уже оплачен',
  slug_taken: 'Такой адрес магазина уже занят',
  invalid_capability: 'Ссылка поддержки недействительна или уже использована',
  not_waiting: 'Расследование уже начато или обращение не ждёт оператора',
  support_limited: 'Слишком много обращений, попробуйте позже',
  ticket_limited: 'Очередь обращений переполнена',
  invalid_amount: 'Сумма должна быть целым числом копеек больше нуля',
  too_many_rows: 'В CSV больше 500 строк',
  unsafe_cell: 'В ячейке CSV есть формула',
  invalid_row: 'Строка CSV не разобрана',
  invalid_order_id: 'Номер заказа не принят',
  invalid_customer: 'Ссылка покупателя не принята',
  invalid_status: 'Статус заказа не принят',
  invalid_fulfillment: 'Статус исполнения не принят',
  invalid_payment: 'Идентификатор платежа не принят',
  invalid_revision: 'Ревизия не принята',
  unparsed: 'Ответ сервера не разобран',
  network: 'Сервис не ответил',
}

const gloss: Record<string, string> = {
  open: 'открыто',
  investigating: 'идёт расследование',
  waiting: 'ждёт уточнения',
  resolved: 'решено',
  escalated: 'эскалировано',
  pending: 'ожидает решения',
  approved: 'одобрено',
  rejected: 'отклонено',
  expired: 'срок истёк',
  stale: 'устарело',
  reserved: 'зарезервировано',
  executing: 'исполняется',
  succeeded: 'succeeded',
  failed: 'ошибка вызова',
  unknown: 'неизвестно',
  unpaid: 'не оплачен',
  paid: 'оплачен в заказе',
  canceled: 'отменён',
  fulfilled: 'исполнен',
  manual: 'ручной ввод',
  csv: 'CSV',
  api: 'API',
  current: 'актуален',
  refund: 'возврат',
  recovery: 'восстановление оплаты',
  status_answer: 'ответ о статусе',
  refund_proposal: 'предложение возврата',
  recover_payment: 'восстановление оплаты',
  ask: 'нужно уточнение',
  escalate: 'эскалация',
  true: 'да',
  false: 'нет',
  operator_review: 'ждёт проверки оператора',
  received: 'принято',
  reviewing: 'проверяется',
  accepted: 'принято оператором',
  none: 'обращения ещё нет',
}

export function glossOf(value: string | null): string {
  if (!value) {
    return 'нет значения'
  }
  return gloss[value] ?? value
}

export function named(value: string | null, empty = 'не указано'): string {
  if (!value) {
    return empty
  }
  const glossText = glossOf(value)
  return glossText === value ? value : `${value} — ${glossText}`
}

export function messageOf(code: string): string {
  return messages[code] ?? code
}
