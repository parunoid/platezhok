<script setup lang="ts">
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import { computed, onMounted, ref, watch } from 'vue'
import { api, ApiError } from './api'
import { buildCsv, CSV_FIELDS, parseCsv, templateMapping, type CsvField } from './csv'
import { rubles } from './format'
import { glossOf, messageOf } from './labels'
import { parseMcp, parseOrders, parsePreview, parseSetup } from './parse'
import ProfilePicker from './ProfilePicker.vue'
import { readCsrf, session } from './session'
import type { McpCheck, OrderRow, PreviewRow, Setup } from './types'

const setup = ref<Setup | null>(null)
const orders = ref<OrderRow[]>([])
const name = ref('')
const slug = ref('')
const refundMax = ref('')
const requireCurrent = ref(true)
const message = ref('')
const busy = ref('')
const mcp = ref<McpCheck | null>(null)
const header = ref<string[]>([])
const dataRows = ref<string[][]>([])
const mapping = ref<Record<CsvField, number | null>>(emptyMapping())
const mapped = ref(false)
const preview = ref<PreviewRow[]>([])
const previewOk = ref(false)
const prepared = ref<File | null>(null)
const copied = ref('')
const orderId = ref('')
const customerRef = ref('')
const amountMinor = ref('')
const paymentIds = ref('')
const orderStatus = ref('unpaid')
const fulfillment = ref('pending')

const orderStatuses = [
  { value: 'unpaid', label: 'unpaid — не оплачен' },
  { value: 'paid', label: 'paid — оплачен в заказе' },
  { value: 'canceled', label: 'canceled — отменён' },
]
const fulfillmentStatuses = [
  { value: 'pending', label: 'pending — не исполнен' },
  { value: 'fulfilled', label: 'fulfilled — исполнен' },
  { value: 'canceled', label: 'canceled — отменён' },
]
const apiText = [
  'PUT /api/v1/integration/orders/{order_id}',
  'Authorization: Bearer <ключ профиля из окружения сервера>',
  '',
  '{',
  '  "customer_ref": "customer-1001",',
  '  "amount_minor": 150000,',
  '  "currency": "RUB",',
  '  "status": "unpaid",',
  '  "fulfillment_status": "pending",',
  '  "payment_ids": ["pay-1001"],',
  '  "revision": 1',
  '}',
].join('\n')

const supportUrl = computed(() => {
  if (!setup.value?.support_path) {
    return ''
  }
  return `${window.location.origin}${setup.value.support_path}`
})

const linkHtml = computed(() => {
  if (!supportUrl.value) {
    return ''
  }
  return `<a href="${supportUrl.value}" rel="noreferrer">Поддержка оплаты</a>`
})

const frameHtml = computed(() => {
  if (!supportUrl.value) {
    return ''
  }
  const origin = new URL(supportUrl.value).origin
  const src = `${supportUrl.value}?parent=https%3A%2F%2Fsite.example`
  return [
    '<iframe id="platezhok-support" title="Поддержка"',
    `  src="${src}"`,
    '  referrerpolicy="no-referrer"',
    '  style="width:100%;min-height:40rem;border:0"></iframe>',
    '<script>',
    'window.addEventListener("message", function (event) {',
    '  var frame = document.getElementById("platezhok-support");',
    '  if (!frame || event.source !== frame.contentWindow) return;',
    `  if (event.origin !== ${JSON.stringify(origin)}) return;`,
    '  var data = event.data;',
    '  if (!data || data.type !== "platezhok-support-height") return;',
    '  if (typeof data.height !== "number") return;',
    '  if (data.height < 200 || data.height > 2000) return;',
    '  frame.style.height = data.height + "px";',
    '});',
    `</${'script'}>`,
  ].join('\n')
})

const serverExample = [
  'KEY = os.environ["INTEGRATION_KEY"]  # только на сервере бизнеса',
  'BASE = "http://127.0.0.1:8080"',
  '',
  'PUT {BASE}/api/v1/integration/orders/{order_id}',
  'Authorization: Bearer {KEY}',
  '',
  'POST {BASE}/api/v1/integration/orders/{order_id}/support-cases',
  'Authorization: Bearer {KEY}',
  '{"message": "Покупатель просит проверить оплату"}',
  '',
  'POST {BASE}/api/v1/integration/orders/{order_id}/support-capability',
  'Authorization: Bearer {KEY}',
  'Ответ: path и fragment. Ссылка для покупателя: {BASE}{path}#{fragment}',
  '',
  'GET {BASE}/api/v1/integration/orders/{order_id}/support-result',
  'Authorization: Bearer {KEY}',
  '',
  'Vue-сайт бизнеса только перенаправляет на эту ссылку.',
  'Ключ не попадает в браузерный код Vue.',
].join('\n')

const columnOptions = computed(() =>
  header.value.map((label, value) => ({ label: label || `Колонка ${value + 1}`, value })),
)

function emptyMapping(): Record<CsvField, number | null> {
  return Object.fromEntries(CSV_FIELDS.map(([field]) => [field, null])) as Record<CsvField, number | null>
}

async function load(): Promise<void> {
  busy.value = 'load'
  message.value = ''
  try {
    const [setupBody, orderBody] = await Promise.all([
      api('/api/v1/setup'),
      session.activeProfileId ? api('/api/v1/orders') : Promise.resolve([]),
    ])
    const parsed = parseSetup(setupBody)
    const parsedOrders = parseOrders(orderBody)
    if (!parsed || !parsedOrders) {
      throw new ApiError('unparsed')
    }
    setup.value = parsed
    name.value = parsed.name
    slug.value = parsed.slug
    refundMax.value = parsed.refund_max_minor === null ? '' : String(parsed.refund_max_minor)
    requireCurrent.value = parsed.require_current_snapshot
    orders.value = parsedOrders
  } catch (error) {
    message.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    busy.value = ''
  }
}

async function saveShop(): Promise<void> {
  if (busy.value) {
    return
  }
  const maxText = refundMax.value.trim()
  const refund = maxText === '' ? null : Number(maxText)
  if (refund !== null && !Number.isSafeInteger(refund)) {
    message.value = messageOf('invalid_amount')
    return
  }
  busy.value = 'save'
  message.value = ''
  try {
    const body = await api('/api/v1/setup', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        name: name.value,
        slug: slug.value,
        refund_max_minor: refund,
        require_current_snapshot: requireCurrent.value,
      }),
    })
    const parsed = parseSetup(body)
    if (!parsed) {
      throw new ApiError('unparsed')
    }
    setup.value = parsed
    message.value = 'Настройки магазина сохранены'
  } catch (error) {
    message.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    busy.value = ''
  }
}

async function checkMcp(): Promise<void> {
  if (busy.value) {
    return
  }
  busy.value = 'mcp'
  message.value = ''
  mcp.value = null
  try {
    const body = await api('/api/v1/setup/mcp', { method: 'POST' })
    const parsed = parseMcp(body)
    if (!parsed) {
      throw new ApiError('unparsed')
    }
    mcp.value = parsed
  } catch (error) {
    message.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    busy.value = ''
  }
}

function onFile(event: Event): void {
  const input = event.target
  if (!(input instanceof HTMLInputElement) || !input.files?.[0]) {
    return
  }
  const file = input.files[0]
  preview.value = []
  previewOk.value = false
  prepared.value = null
  mapped.value = false
  if (file.size > 256 * 1024) {
    message.value = messageOf('csv_too_large')
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    const text = typeof reader.result === 'string' ? reader.result : ''
    const rows = parseCsv(text)
    header.value = rows[0] ?? []
    dataRows.value = rows.slice(1)
    if (dataRows.value.length === 0 || dataRows.value.length > 500) {
      message.value = dataRows.value.length === 0 ? 'В CSV нет строк заказа' : messageOf('too_many_rows')
      return
    }
    const known = templateMapping(header.value)
    mapping.value = known ?? emptyMapping()
    mapped.value = known !== null
    message.value = known ? 'Заголовок совпадает с шаблоном' : 'Сопоставьте колонки с полями заказа'
  }
  reader.readAsText(file, 'utf-8')
}

async function sendCsv(path: string): Promise<void> {
  if (busy.value) {
    return
  }
  const csv = buildCsv(dataRows.value, mapping.value)
  if (!csv) {
    message.value = 'Сопоставьте все колонки'
    return
  }
  const file = new File([csv], 'orders.csv', { type: 'text/csv' })
  busy.value = path.endsWith('preview') ? 'preview' : 'import'
  message.value = ''
  try {
    const result = await postFile(path, file)
    if (path.endsWith('preview')) {
      const parsed = parsePreview(result.body)
      if (!parsed) {
        throw new ApiError('unparsed')
      }
      preview.value = parsed.rows
      previewOk.value = result.ok && parsed.ok
      prepared.value = previewOk.value ? file : null
      message.value = previewOk.value ? 'Предпросмотр без ошибок' : messageOf(errorCode(result.body) || 'invalid_csv')
      return
    }
    if (!result.ok) {
      const parsed = parsePreview(result.body)
      if (parsed) {
        preview.value = parsed.rows
      }
      throw new ApiError(errorCode(result.body) || 'invalid_csv')
    }
    const imported = record(result.body)
    const count = imported ? integer(imported.imported) : undefined
    const stale = imported ? integer(imported.stale) : undefined
    if (count === undefined || count === null || stale === undefined || stale === null) {
      throw new ApiError('unparsed')
    }
    message.value = `Импортировано: ${count}. Устаревших заказов: ${stale}`
    prepared.value = null
    previewOk.value = false
    await loadOrders()
  } catch (error) {
    message.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    busy.value = ''
  }
}

async function loadOrders(): Promise<void> {
  if (!session.activeProfileId) {
    orders.value = []
    return
  }
  const parsed = parseOrders(await api('/api/v1/orders'))
  orders.value = parsed ?? []
}

async function saveOrder(): Promise<void> {
  if (busy.value) {
    return
  }
  const amount = Number(amountMinor.value)
  if (!Number.isSafeInteger(amount)) {
    message.value = messageOf('invalid_amount')
    return
  }
  busy.value = 'order'
  message.value = ''
  try {
    await api('/api/v1/orders', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        order_id: orderId.value.trim(),
        customer_ref: customerRef.value.trim(),
        amount_minor: amount,
        currency: 'RUB',
        status: orderStatus.value,
        fulfillment_status: fulfillment.value,
        payment_ids: paymentIds.value
          .split(/[|,]/)
          .map((item) => item.trim())
          .filter((item) => item.length > 0),
      }),
    })
    orderId.value = ''
    customerRef.value = ''
    amountMinor.value = ''
    paymentIds.value = ''
    message.value = 'Заказ сохранён'
    await loadOrders()
  } catch (error) {
    message.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    busy.value = ''
  }
}

async function copy(value: string): Promise<void> {
  if (!value) {
    return
  }
  try {
    await navigator.clipboard.writeText(value)
    copied.value = 'Скопировано'
  } catch {
    copied.value = 'Не удалось скопировать автоматически'
  }
}

async function postFile(path: string, file: File): Promise<{ ok: boolean; body: unknown }> {
  const headers = new Headers({ accept: 'application/json' })
  const token = readCsrf()
  if (token) {
    headers.set('X-CSRF-Token', token)
  }
  const data = new FormData()
  data.set('file', file)
  let response: Response
  try {
    response = await fetch(path, { method: 'POST', body: data, headers, credentials: 'same-origin' })
  } catch {
    throw new ApiError('network')
  }
  return { ok: response.ok, body: await response.json().catch(() => null) }
}

function record(value: unknown): Record<string, unknown> | null {
  if (typeof value === 'object' && value !== null) {
    return value as Record<string, unknown>
  }
  return null
}

function integer(value: unknown): number | null | undefined {
  if (value === null) {
    return null
  }
  if (typeof value === 'number' && Number.isSafeInteger(value)) {
    return value
  }
  return undefined
}

function errorCode(value: unknown): string {
  const body = record(value)
  return body && typeof body.error === 'string' ? body.error : ''
}

watch(mapping, () => {
  previewOk.value = false
  prepared.value = null
}, { deep: true })

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="stack">
    <h1>Подключение</h1>
    <p>
      Токен ЮKassa задаётся администратором в окружении при развёртывании. Эта форма его не принимает и не показывает.
    </p>
    <form class="panel stack form-col" @submit.prevent="saveShop">
      <h2>Магазин</h2>
      <label for="shop-name">Название</label>
      <InputText id="shop-name" v-model="name" maxlength="120" autocomplete="organization" required />
      <label for="shop-slug">Адрес страницы поддержки</label>
      <InputText
        id="shop-slug"
        v-model="slug"
        maxlength="63"
        autocapitalize="off"
        autocomplete="off"
        spellcheck="false"
        pattern="[a-z0-9][a-z0-9-]{0,62}"
        required
      />
      <h2>Политика возврата</h2>
      <label for="refund-max">Предел возврата, копейки. Пустое поле снимает предел</label>
      <InputText id="refund-max" v-model="refundMax" inputmode="numeric" />
      <div class="check-row">
        <Checkbox v-model="requireCurrent" binary input-id="require-current" />
        <label for="require-current">Перед возвратом требовать актуальный снимок заказа</label>
      </div>
      <Button type="submit" label="Сохранить магазин" :disabled="busy !== ''" :loading="busy === 'save'" />
    </form>
    <h2>Профиль заказов</h2>
    <ProfilePicker @changed="load" />
    <section class="panel stack form-col">
    <h2>Соединение с ЮKassa</h2>
    <p v-if="setup?.app_mode === 'demo'">Демо-режим не выполняет эту проверку.</p>
    <p v-else-if="setup">
      {{ setup.mcp_configured ? 'Токен на сервере задан.' : 'Токен на сервере не задан.' }}
      В ответ попадут только имена инструментов.
    </p>
    <Button
      type="button"
      label="Проверить соединение"
      :disabled="busy !== ''"
      :loading="busy === 'mcp'"
      @click="checkMcp"
    />
    <div v-if="mcp">
      <p>Результат: {{ mcp.ok ? 'список инструментов полный' : 'соединение не подтверждено' }}</p>
      <p>Полнота списка: {{ mcp.complete ? 'да' : 'нет' }}</p>
      <ul class="plain">
        <li v-for="tool in mcp.tools" :key="tool">{{ tool }}</li>
      </ul>
      <p v-if="mcp.missing.length">Не хватает: {{ mcp.missing.join(', ') }}</p>
    </div>
    </section>
    <section class="panel stack form-col">
    <h2>Импорт CSV</h2>
    <p>
      <a href="/api/v1/orders/template.csv">Скачать шаблон CSV</a>
    </p>
    <label for="csv-file">Файл CSV</label>
    <input id="csv-file" type="file" accept=".csv,text/csv" @change="onFile" />
    <p v-if="mapped">Колонки уже совпадают с шаблоном.</p>
    <div v-else-if="header.length" class="stack">
      <div v-for="[field, label] in CSV_FIELDS" :key="field" class="stack">
        <label :for="`map-${field}`">{{ label }}</label>
        <Select
          v-model="mapping[field]"
          :input-id="`map-${field}`"
          :options="columnOptions"
          option-label="label"
          option-value="value"
          placeholder="Колонка"
        />
      </div>
    </div>
    <div class="actions">
      <Button
        type="button"
        label="Предпросмотр"
        severity="secondary"
        :disabled="busy !== '' || dataRows.length === 0"
        :loading="busy === 'preview'"
        @click="sendCsv('/api/v1/orders/import/preview')"
      />
      <Button
        type="button"
        label="Импортировать"
        :disabled="busy !== '' || !previewOk || !prepared"
        :loading="busy === 'import'"
        @click="sendCsv('/api/v1/orders/import')"
      />
    </div>
    <ul v-if="preview.length" class="plain">
      <li v-for="row in preview.slice(0, 20)" :key="row.line">
        Строка {{ row.line }}, {{ row.order_id || 'без номера' }}
        <span v-if="row.errors.length">: {{ row.errors.join(', ') }}</span>
      </li>
    </ul>
    <p v-if="preview.length > 20">Показаны первые 20 строк из {{ preview.length }}.</p>
    </section>
    <form class="panel stack form-col" @submit.prevent="saveOrder">
      <h2>Ручной заказ</h2>
      <label for="order-id">Номер заказа</label>
      <InputText id="order-id" v-model="orderId" required />
      <label for="customer-ref">Ссылка покупателя</label>
      <InputText id="customer-ref" v-model="customerRef" required />
      <label for="amount-minor">Сумма, копейки. 10000 = 100.00 RUB</label>
      <InputText id="amount-minor" v-model="amountMinor" inputmode="numeric" required />
      <label for="order-status">Статус заказа</label>
      <Select
        v-model="orderStatus"
        input-id="order-status"
        :options="orderStatuses"
        option-label="label"
        option-value="value"
      />
      <label for="fulfillment">Статус исполнения</label>
      <Select
        v-model="fulfillment"
        input-id="fulfillment"
        :options="fulfillmentStatuses"
        option-label="label"
        option-value="value"
      />
      <label for="payment-ids">Платежи через запятую</label>
      <InputText id="payment-ids" v-model="paymentIds" />
      <Button type="submit" label="Сохранить заказ" :disabled="busy !== ''" :loading="busy === 'order'" />
    </form>
    <h2>Заказы профиля</h2>
    <p v-if="orders.length === 0">Заказов нет.</p>
    <ul v-else class="plain">
      <li v-for="order in orders" :key="order.order_id">
        {{ order.order_id }} · {{ rubles(order.amount_minor) }} · {{ order.status }} —
        {{ glossOf(order.status) }} · снимок {{ order.snapshot_state }} — {{ glossOf(order.snapshot_state) }}
      </li>
    </ul>
    <section class="panel stack form-col">
    <h2>Страница поддержки</h2>
    <p>
      Одна страница для адреса магазина. Она не зависит от Vue-сайта клиента.
      Без проверки личности принимается только обращение и непрозрачный номер.
    </p>
    <label for="support-link">Ссылка</label>
    <InputText id="support-link" :model-value="supportUrl" readonly />
    <div class="actions">
      <Button type="button" label="Скопировать ссылку" severity="secondary" :disabled="!supportUrl" @click="copy(supportUrl)" />
      <a v-if="setup?.support_path" :href="setup.support_path">Открыть страницу</a>
    </div>
    <label for="link-html">HTML-ссылка</label>
    <textarea id="link-html" class="sample" readonly rows="3" :value="linkHtml" />
    <Button type="button" label="Скопировать HTML-ссылку" severity="secondary" :disabled="!linkHtml" @click="copy(linkHtml)" />
    <label for="frame-html">HTML-блок для iframe</label>
    <textarea id="frame-html" class="sample" readonly rows="12" :value="frameHtml" />
    <p>
      Замените <span class="id">https://site.example</span> на origin сайта.
      Этот origin нужно указать в <span class="id">SUPPORT_FRAME_ORIGINS</span>.
      Высота приходит через postMessage только с этого origin.
    </p>
    <Button type="button" label="Скопировать HTML-блок" severity="secondary" :disabled="!frameHtml" @click="copy(frameHtml)" />
    <h2>Сервер бизнеса</h2>
    <p>
      FastAPI, Vue или другой backend вызывает контракт своим ключом.
      В пример ключ не подставлен. Готового модуля для Битрикс нет:
      в конструктор или включаемую область вставляется ссылка или HTML-блок выше.
    </p>
    <label for="server-sample">Контракт push, обращение и результат</label>
    <textarea id="server-sample" class="sample" readonly rows="16" :value="serverExample" />
    <Button type="button" label="Скопировать контракт" severity="secondary" @click="copy(serverExample)" />
    <label for="api-sample">Тело заказа</label>
    <textarea id="api-sample" class="sample" readonly rows="12" :value="apiText" />
    <Button type="button" label="Скопировать тело заказа" severity="secondary" @click="copy(apiText)" />
    <p v-if="copied" role="status">{{ copied }}</p>
    </section>
    <p v-if="message" class="message" role="alert">{{ message }}</p>
  </section>
</template>
