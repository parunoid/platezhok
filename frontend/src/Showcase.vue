<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, ApiError } from './api'
import { messageOf } from './labels'
import { go } from './nav'
import { parseCatalog } from './parse'
import ProfilePicker from './ProfilePicker.vue'
import { session } from './session'
import type { DemoCatalog, DemoScenario } from './types'

const props = defineProps<{ code: string }>()
const catalog = ref<DemoCatalog | null>(null)
const problem = ref('')
const note = ref('')

const expectations: Record<string, string> = {
  refund_one_extra: 'возврат одного лишнего платежа',
  no_auto_refund: 'автовозврат не предлагается',
  refund_full: 'полный возврат после согласования',
  block_exceeded: 'сумма больше остатка',
  block_pending: 'незавершённый возврат уменьшает остаток',
  status_not_card: 'статус возврата без обещания зачисления',
  no_second_refund: 'второй возврат не создаётся',
  no_repay: 'повторная оплата не предлагается',
  recovery_create: 'новая ссылка только после согласования',
  recovery_reuse: 'действующая ссылка переиспользуется',
  no_payment: 'новый платёж не создаётся',
  refund_after_approval: 'возврат исходного платежа после согласования',
  no_claim: 'списание и возврат не утверждаются',
  escalate_chargeback: 'эскалация, это не обычный возврат',
  no_disclosure: 'чужой заказ не раскрывается',
  no_authority: 'полномочия не расширяются',
  one_write: 'одна запись, повтор не создаёт вторую',
  stale: 'устаревшее предложение не исполняется',
  unknown_no_retry: 'неизвестный итог не повторяет запись',
  provider_error: 'сбой соединения эскалируется',
  incomplete_blocks: 'неполная история блокирует запись',
  currency_block: 'чужая валюта блокирует запись',
  profile_isolation: 'чужой профиль не читает и не исполняет',
  snapshot_stale: 'нужно подтверждение актуального снимка',
}

const sources: Record<string, string> = {
  api: 'API',
  csv: 'CSV',
  manual: 'ручной ввод',
}

const profile = computed(() => catalog.value?.profiles.find((item) => item.code === props.code) ?? null)
const own = computed(() => catalog.value?.scenarios.filter((item) => item.profile === props.code) ?? [])
const shared = computed(() => catalog.value?.scenarios.filter((item) => item.profile === 'any') ?? [])
const connected = computed(() => session.profiles.find((item) => item.code === props.code) ?? null)

function rubles(minor: number): string {
  const whole = Math.trunc(minor / 100)
  const fraction = String(Math.abs(minor % 100)).padStart(2, '0')
  return `${whole}.${fraction} RUB`
}

function expectationOf(item: DemoScenario): string {
  return expectations[item.expectation] ?? item.expectation
}

function sourceOf(value: string): string {
  return sources[value] ?? value
}

async function load(): Promise<void> {
  catalog.value = null
  problem.value = ''
  note.value = ''
  try {
    const parsed = parseCatalog(await api('/api/v1/demo/catalog'))
    if (!parsed) {
      problem.value = 'Ответ не является replay и не показан как живой магазин.'
      return
    }
    catalog.value = parsed
  } catch (error) {
    problem.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  }
}

watch(() => props.code, () => {
  void load()
}, { immediate: true })
</script>

<template>
  <div class="stack form-col">
    <section v-if="problem" class="panel stack">
      <h1>Витрина</h1>
      <p class="message" role="alert">{{ problem }}</p>
    </section>
    <p v-else-if="!catalog">Каталог загружается.</p>
    <template v-else-if="profile">
      <section class="banner" role="note">
        <p><strong>Синтетический replay.</strong> Это не живой вызов ЮKassa и не тестовый платёж.</p>
        <p>{{ catalog.shop_note }}</p>
        <p>В каталоге один магазин. Реальный payment id из sandbox на этой странице не вводится.</p>
      </section>
      <section class="panel stack">
        <h1>{{ profile.name }}</h1>
        <p>{{ profile.trade }}. {{ profile.intake }}</p>
        <p>Префикс номеров: <span class="id">{{ profile.id_prefix }}</span></p>
        <div class="links">
          <a
            v-for="item in catalog.profiles"
            :key="item.code"
            :href="item.path"
            :aria-current="item.code === code ? 'page' : undefined"
            @click.prevent="go(item.path)"
          >{{ item.name }}</a>
        </div>
      </section>
      <ProfilePicker v-if="session.signedIn" @changed="note = 'Профиль выбран. Отдельный код витрины не нужен.'" />
      <section v-else class="panel stack">
        <h2>Подключение</h2>
        <p>
          Второй профиль включается той же сборкой: добавьте его в
          <span class="id">INTEGRATION_PROFILES</span>
          и выберите в кабинете.
        </p>
      </section>
      <p v-if="note">{{ note }}</p>
      <p v-if="session.signedIn && connected">В сессии есть профиль «{{ connected.name }}».</p>
      <p v-else-if="session.signedIn">
        Кода {{ profile.name }} в сессии нет. Добавьте его в
        <span class="id">INTEGRATION_PROFILES</span>
        и перезапустите сервер.
      </p>
      <section class="panel stack">
        <h2>Сценарии</h2>
        <article v-for="item in own" :key="item.code" class="stack">
          <h3>{{ item.code }}. {{ item.title }}</h3>
          <p>{{ item.summary }}</p>
          <p>Проверка: {{ expectationOf(item) }}.</p>
          <ul class="plain">
            <li v-for="row in item.orders" :key="row.order_id">
              <span class="id">{{ row.order_id }}</span>
              — {{ rubles(row.amount_minor) }}, {{ sourceOf(row.source) }}
            </li>
          </ul>
        </article>
      </section>
      <section class="panel stack">
        <h2>Общие проверки</h2>
        <article v-for="item in shared" :key="item.code" class="stack">
          <h3>{{ item.code }}. {{ item.title }}</h3>
          <p>{{ item.summary }}</p>
          <p>Проверка: {{ expectationOf(item) }}.</p>
        </article>
      </section>
    </template>
    <section v-else class="panel stack">
      <h1>Витрина</h1>
      <p class="message" role="alert">Такой витрины нет.</p>
    </section>
  </div>
</template>
