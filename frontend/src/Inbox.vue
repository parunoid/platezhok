<script setup lang="ts">
import Button from 'primevue/button'
import Select from 'primevue/select'
import Textarea from 'primevue/textarea'
import { onMounted, ref } from 'vue'
import { api, ApiError } from './api'
import { rubles } from './format'
import { glossOf, messageOf } from './labels'
import { go } from './nav'
import { parseCaseList, parseOrders } from './parse'
import ProfilePicker from './ProfilePicker.vue'
import { session } from './session'
import type { CaseList, OrderRow } from './types'

const list = ref<CaseList | null>(null)
const orders = ref<OrderRow[]>([])
const orderId = ref('')
const appeal = ref('')
const loading = ref(false)
const opening = ref(false)
const failed = ref('')

async function load(): Promise<void> {
  if (!session.activeProfileId) {
    list.value = { cases: [], truncated: false }
    orders.value = []
    return
  }
  loading.value = true
  failed.value = ''
  try {
    const [casesBody, orderBody] = await Promise.all([
      api('/api/v1/cases'),
      api('/api/v1/orders'),
    ])
    const cases = parseCaseList(casesBody)
    const parsedOrders = parseOrders(orderBody)
    if (!cases || !parsedOrders) {
      throw new ApiError('unparsed')
    }
    list.value = cases
    orders.value = parsedOrders
    if (!orders.value.some((item) => item.order_id === orderId.value)) {
      orderId.value = orders.value[0]?.order_id ?? ''
    }
  } catch (error) {
    list.value = null
    failed.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    loading.value = false
  }
}

async function openCase(): Promise<void> {
  if (opening.value || !orderId.value || !appeal.value.trim()) {
    return
  }
  opening.value = true
  failed.value = ''
  try {
    const body = await api('/api/v1/cases', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ order_id: orderId.value, message: appeal.value }),
    })
    const dossier = recordId(body)
    if (!dossier) {
      throw new ApiError('unparsed')
    }
    appeal.value = ''
    go(`/cases/${dossier}`)
  } catch (error) {
    failed.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    opening.value = false
  }
}

function recordId(value: unknown): string | null {
  if (typeof value !== 'object' || value === null || !('id' in value)) {
    return null
  }
  const id = (value as { id: unknown }).id
  return typeof id === 'string' ? id : null
}

function open(id: string): void {
  go(`/cases/${id}`)
}

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="stack" :aria-busy="loading || opening">
    <header class="section-head">
      <h1>Обращения</h1>
      <Button type="button" label="Обновить" severity="secondary" :disabled="loading" @click="load" />
    </header>
    <ProfilePicker @changed="load" />
    <p v-if="!session.activeProfileId">Выберите профиль, чтобы увидеть его обращения.</p>
    <p v-if="loading">Загрузка обращений.</p>
    <p v-if="failed" class="message" role="alert">{{ failed }}</p>
    <p v-if="list && list.cases.length === 0 && !loading">Обращений в этом профиле нет.</p>
    <p v-if="list?.truncated">Показаны последние 100 обращений.</p>
    <ul v-if="list && list.cases.length" class="inbox">
      <li v-for="item in list.cases" :key="item.id">
        <a :href="`/cases/${item.id}`" @click.prevent="open(item.id)">
          <span class="id">{{ item.order_id || 'без заказа' }}</span>
          <span>{{ item.state }} — {{ glossOf(item.state) }}</span>
          <span v-if="item.proposal_state">
            предложение {{ item.proposal_state }} — {{ glossOf(item.proposal_state) }}
          </span>
          <span v-if="item.order_amount_minor !== null">{{ rubles(item.order_amount_minor) }}</span>
        </a>
      </li>
    </ul>
    <form class="panel stack form-col" @submit.prevent="openCase">
      <h2>Новое обращение</h2>
      <p>
        Сервер сам читает платежи заказа. Создание платежа и возврата на этом шаге не вызывается.
      </p>
      <label for="case-order">Заказ</label>
      <Select
        v-model="orderId"
        input-id="case-order"
        :options="orders"
        option-label="order_id"
        option-value="order_id"
        placeholder="Нет заказов"
        :disabled="orders.length === 0 || opening"
      />
      <label for="case-message">Текст обращения</label>
      <Textarea id="case-message" v-model="appeal" rows="4" maxlength="2000" :disabled="opening" />
      <Button
        type="submit"
        label="Начать расследование"
        :disabled="opening || !orderId || !appeal.trim()"
        :loading="opening"
      />
    </form>
  </section>
</template>
