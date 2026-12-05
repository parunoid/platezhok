<script setup lang="ts">
import { onMounted, ref } from 'vue'
import Button from 'primevue/button'
import Card from 'primevue/card'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'

type Profile = { id: string; code: string; name: string }
type SessionBody = {
  username: string
  csrf_token?: string
  active_profile_id: string | null
  profiles: Profile[]
}
type OrderRow = {
  order_id: string
  customer_ref: string
  amount_minor: number
  currency: string
  status: string
  fulfillment_status: string
  payment_ids: string[]
  revision: number
  snapshot_state: string
}
type PreviewRow = { line: number; order_id: string; errors: string[] }

const username = ref('')
const password = ref('')
const csrf = ref('')
const signedIn = ref(false)
const profiles = ref<Profile[]>([])
const profileId = ref('')
const activeProfileId = ref<string | null>(null)
const orders = ref<OrderRow[]>([])
const preview = ref<PreviewRow[]>([])
const message = ref('')
const orderId = ref('')
const customerRef = ref('')
const amountMinor = ref('')
const paymentIds = ref('')
const file = ref<File | null>(null)

const messages: Record<string, string> = {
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
}

function readCsrf(): string {
  if (csrf.value) {
    return csrf.value
  }
  for (const part of document.cookie.split(';')) {
    const [name, value] = part.trim().split('=')
    if (name === 'platezhok_csrf') {
      return decodeURIComponent(value ?? '')
    }
  }
  return ''
}

async function api(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  headers.set('accept', 'application/json')
  const token = readCsrf()
  if (token && init.method && init.method !== 'GET') {
    headers.set('X-CSRF-Token', token)
  }
  return fetch(path, { ...init, headers, credentials: 'same-origin' })
}

async function errorText(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json()
    if (typeof body === 'object' && body !== null && 'error' in body) {
      const code = String((body as { error: unknown }).error)
      return messages[code] ?? code
    }
  } catch {
    return 'Сервис не ответил'
  }
  return 'Запрос отклонён'
}

async function loadOrders(): Promise<void> {
  if (!activeProfileId.value) {
    orders.value = []
    return
  }
  const response = await api('/api/v1/orders')
  if (!response.ok) {
    message.value = await errorText(response)
    return
  }
  orders.value = (await response.json()) as OrderRow[]
}

async function restore(): Promise<void> {
  const response = await api('/api/v1/session')
  if (!response.ok) {
    signedIn.value = false
    return
  }
  const body = (await response.json()) as SessionBody
  signedIn.value = true
  profiles.value = body.profiles
  activeProfileId.value = body.active_profile_id
  profileId.value = body.active_profile_id ?? body.profiles[0]?.id ?? ''
  await loadOrders()
}

async function login(): Promise<void> {
  message.value = ''
  const response = await api('/api/v1/session', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ username: username.value, password: password.value }),
  })
  if (!response.ok) {
    message.value = await errorText(response)
    return
  }
  const body = (await response.json()) as SessionBody
  csrf.value = body.csrf_token ?? ''
  password.value = ''
  signedIn.value = true
  profiles.value = body.profiles
  profileId.value = body.profiles[0]?.id ?? ''
  activeProfileId.value = body.active_profile_id
  await loadOrders()
}

async function chooseProfile(): Promise<void> {
  message.value = ''
  const response = await api('/api/v1/session/profile', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ profile_id: profileId.value }),
  })
  if (!response.ok) {
    message.value = await errorText(response)
    return
  }
  const body = (await response.json()) as SessionBody
  activeProfileId.value = body.active_profile_id
  await loadOrders()
}

async function submitOrder(): Promise<void> {
  message.value = ''
  const amount = Number(amountMinor.value)
  if (!Number.isInteger(amount)) {
    message.value = 'Сумма указывается целым числом копеек'
    return
  }
  const response = await api('/api/v1/orders', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      order_id: orderId.value.trim(),
      customer_ref: customerRef.value.trim(),
      amount_minor: amount,
      currency: 'RUB',
      status: 'unpaid',
      fulfillment_status: 'pending',
      payment_ids: paymentIds.value
        .split(/[|,]/)
        .map((item) => item.trim())
        .filter((item) => item.length > 0),
    }),
  })
  if (!response.ok) {
    message.value = await errorText(response)
    return
  }
  orderId.value = ''
  customerRef.value = ''
  amountMinor.value = ''
  paymentIds.value = ''
  message.value = 'Заказ сохранён'
  await loadOrders()
}

function onFile(event: Event): void {
  const input = event.target
  if (!(input instanceof HTMLInputElement)) {
    return
  }
  file.value = input.files?.[0] ?? null
}

async function sendCsv(path: string): Promise<Response | null> {
  if (!file.value) {
    message.value = 'Выберите CSV'
    return null
  }
  const data = new FormData()
  data.set('file', file.value)
  return api(path, { method: 'POST', body: data })
}

async function previewCsv(): Promise<void> {
  message.value = ''
  const response = await sendCsv('/api/v1/orders/import/preview')
  if (!response) {
    return
  }
  if (!response.ok && response.status !== 422) {
    message.value = await errorText(response)
    return
  }
  const body = (await response.json()) as { ok?: boolean; rows?: PreviewRow[]; error?: string }
  preview.value = body.rows ?? []
  message.value = body.ok ? 'Предпросмотр без ошибок' : (messages[body.error ?? ''] ?? 'Есть ошибки в CSV')
}

async function importCsv(): Promise<void> {
  message.value = ''
  const response = await sendCsv('/api/v1/orders/import')
  if (!response) {
    return
  }
  if (!response.ok) {
    const body = (await response.json()) as { error?: string; rows?: PreviewRow[] }
    preview.value = body.rows ?? preview.value
    message.value = messages[body.error ?? ''] ?? 'Импорт отклонён'
    return
  }
  const body = (await response.json()) as { imported: number; stale: number }
  message.value = `Импортировано: ${body.imported}. Устаревших заказов: ${body.stale}`
  await loadOrders()
}

onMounted(() => {
  void restore()
})
</script>

<template>
  <Card>
    <template #title>Заказы</template>
    <template #content>
      <p v-if="!signedIn">Вход оператора. Пароль и ключи интеграции остаются на сервере.</p>
      <form v-if="!signedIn" class="stack" @submit.prevent="login">
        <label>
          Логин
          <InputText v-model="username" autocomplete="username" />
        </label>
        <label>
          Пароль
          <InputText v-model="password" type="password" autocomplete="current-password" />
        </label>
        <Button type="submit" label="Войти" />
      </form>
      <div v-else class="stack">
        <label>
          Профиль
          <Select
            v-model="profileId"
            :options="profiles"
            option-label="name"
            option-value="id"
            placeholder="Профиль"
          />
        </label>
        <Button type="button" label="Выбрать профиль" @click="chooseProfile" />
        <form class="stack" @submit.prevent="submitOrder">
          <label>
            Номер заказа
            <InputText v-model="orderId" />
          </label>
          <label>
            Ссылка покупателя
            <InputText v-model="customerRef" />
          </label>
          <label>
            Сумма, копейки
            <InputText v-model="amountMinor" inputmode="numeric" />
          </label>
          <label>
            Платежи через запятую
            <InputText v-model="paymentIds" />
          </label>
          <Button type="submit" label="Сохранить заказ" />
        </form>
        <p>
          <a href="/api/v1/orders/template.csv">Скачать шаблон CSV</a>
        </p>
        <label>
          CSV
          <input type="file" accept=".csv,text/csv" @change="onFile" />
        </label>
        <div class="actions">
          <Button type="button" label="Предпросмотр" severity="secondary" @click="previewCsv" />
          <Button type="button" label="Импортировать" @click="importCsv" />
        </div>
        <ul v-if="preview.length" class="plain">
          <li v-for="row in preview" :key="row.line">
            Строка {{ row.line }} {{ row.order_id }}
            <span v-if="row.errors.length">: {{ row.errors.join(', ') }}</span>
          </li>
        </ul>
        <ul class="plain">
          <li v-if="orders.length === 0">Заказов в профиле нет</li>
          <li v-for="order in orders" :key="order.order_id">
            {{ order.order_id }} · {{ order.amount_minor }} {{ order.currency }} ·
            {{ order.snapshot_state === 'stale' ? 'устарел' : 'актуален' }}
          </li>
        </ul>
      </div>
      <p v-if="message" class="message">{{ message }}</p>
    </template>
  </Card>
</template>
