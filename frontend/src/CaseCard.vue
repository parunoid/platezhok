<script setup lang="ts">
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import { onMounted, ref } from 'vue'
import { api, ApiError } from './api'
import { paymentLink, rubles, stamp } from './format'
import { glossOf, messageOf, named } from './labels'
import { go } from './nav'
import { parseDossier } from './parse'
import type { Dossier } from './types'

const props = defineProps<{ caseId: string }>()
const dossier = ref<Dossier | null>(null)
const loading = ref(false)
const action = ref('')
const failed = ref('')
const contextCurrent = ref(false)
const hiddenLink = ref(false)

const checkNames: Record<string, string> = {
  case_state: 'Статус обращения',
  outcome: 'Исход',
  reason: 'Причина',
  order_status: 'Статус заказа',
  fulfillment_status: 'Исполнение',
  snapshot_state: 'Снимок',
  source: 'Источник заказа',
  revision: 'Ревизия',
  order_amount_minor: 'Сумма заказа',
  currency: 'Валюта',
  proposal_state: 'Статус предложения',
  proposal_kind: 'Тип предложения',
  proposal_amount_minor: 'Сумма предложения',
  operation_state: 'Статус операции',
  remote_status: 'Статус в ЮKassa',
  paid: 'Оплата подтверждена сервером',
  run_state: 'Статус прогона',
  steps: 'Шаги модели',
  tool_calls: 'Вызовы инструментов',
  llm_latency_ms: 'Задержка модели, мс',
}

async function load(): Promise<void> {
  loading.value = true
  failed.value = ''
  hiddenLink.value = false
  try {
    const body = await api(`/api/v1/cases/${props.caseId}/dossier`)
    const parsed = parseDossier(body)
    if (!parsed || parsed.id !== props.caseId) {
      throw new ApiError('unparsed')
    }
    dossier.value = parsed
    const url = parsed.proposal?.confirmation_url ?? null
    hiddenLink.value = url !== null && paymentLink(url) === null
  } catch (error) {
    dossier.value = null
    failed.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    loading.value = false
  }
}

async function startInvestigation(): Promise<void> {
  if (!dossier.value || action.value || dossier.value.state !== 'waiting') {
    return
  }
  action.value = 'investigate'
  let problem = ''
  try {
    await api(`/api/v1/cases/${props.caseId}/investigate`, { method: 'POST' })
  } catch (error) {
    problem = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  }
  await load()
  if (problem) {
    failed.value = problem
  }
  action.value = ''
}

async function decide(kind: 'approve' | 'reject' | 'clarification'): Promise<void> {
  const card = dossier.value?.proposal
  if (!card || action.value || card.state !== 'pending') {
    return
  }
  action.value = kind
  let problem = ''
  try {
    await api(`/api/v1/proposals/${card.id}/${kind}`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ version: card.version, context_current: contextCurrent.value }),
    })
  } catch (error) {
    problem = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  }
  await load()
  if (problem) {
    failed.value = problem
  }
  action.value = ''
}

async function refreshPayment(): Promise<void> {
  const card = dossier.value?.proposal
  if (!card || action.value || card.kind !== 'recovery' || !card.payment_id) {
    return
  }
  action.value = 'refresh'
  let problem = ''
  try {
    await api(`/api/v1/proposals/${card.id}/refresh`, { method: 'POST' })
  } catch (error) {
    problem = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  }
  await load()
  if (problem) {
    failed.value = problem
  }
  action.value = ''
}

function checkText(code: string, value: string): string {
  if (code.endsWith('amount_minor') && /^-?\d+$/.test(value)) {
    return `${rubles(Number(value))} (${value} коп.)`
  }
  const gloss = glossOf(value)
  return gloss === value ? value : `${value} — ${gloss}`
}

function linkOf(card: Dossier['proposal']): string | null {
  return paymentLink(card?.confirmation_url ?? null)
}

onMounted(() => {
  void load()
})
</script>

<template>
  <article class="stack" :aria-busy="loading || action !== ''">
    <header class="section-head">
      <h1>Карточка обращения</h1>
      <div class="actions">
        <Button type="button" label="К списку" severity="secondary" @click="go('/')" />
        <Button type="button" label="Обновить" severity="secondary" :disabled="loading" @click="load" />
      </div>
    </header>
    <p v-if="loading && !dossier">Загрузка карточки.</p>
    <p v-if="failed" class="message" role="alert">{{ failed }}</p>
    <template v-if="dossier">
      <p>
        Статус: <strong>{{ dossier.state }}</strong> — {{ glossOf(dossier.state) }}
      </p>
      <h2>Исходный текст</h2>
      <p class="message-text">{{ dossier.message || 'Текст не сохранён' }}</p>
      <h2>Рекомендация</h2>
      <p>{{ dossier.public_answer || 'Рекомендации нет' }}</p>
      <p>Причина: {{ named(dossier.reason, 'не указана') }}</p>
      <p>Исход: {{ named(dossier.outcome, 'не указан') }}</p>
      <Button
        v-if="dossier.state === 'waiting' && dossier.reason === 'operator_review'"
        type="button"
        label="Начать расследование"
        :disabled="action !== ''"
        :loading="action === 'investigate'"
        @click="startInvestigation"
      />
      <h2>Сумма</h2>
      <p v-if="dossier.order">
        Заказ {{ dossier.order.order_id }}: {{ rubles(dossier.order.amount_minor) }}
        ({{ dossier.order.amount_minor }} коп.), {{ dossier.order.currency }}
      </p>
      <p v-else>Заказ к обращению не привязан.</p>
      <p v-if="dossier.proposal">
        Предложение: {{ rubles(dossier.proposal.amount_minor) }}
        <template v-if="dossier.proposal.amount_minor !== null">
          ({{ dossier.proposal.amount_minor }} коп.)
        </template>
      </p>
      <h2>Проверки</h2>
      <p v-if="dossier.checks.length === 0">Сохранённых проверок нет.</p>
      <div v-else class="table-scroll">
        <table>
          <caption>Проверки, записанные сервером</caption>
          <thead>
            <tr>
              <th scope="col">Проверка</th>
              <th scope="col">Значение</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in dossier.checks" :key="item.code">
              <th scope="row">{{ checkNames[item.code] ?? item.code }}</th>
              <td>{{ checkText(item.code, item.value) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <template v-if="dossier.proposal">
        <h2>Решение</h2>
        <p>
          {{ dossier.proposal.kind }} — {{ glossOf(dossier.proposal.kind) }}, версия
          {{ dossier.proposal.version }}, состояние {{ dossier.proposal.state }} —
          {{ glossOf(dossier.proposal.state) }}
        </p>
        <p>Платёж: <span class="id">{{ dossier.proposal.payment_id || 'ещё не привязан' }}</span></p>
        <p v-if="dossier.proposal.refund_id">
          Возврат: <span class="id">{{ dossier.proposal.refund_id }}</span>
        </p>
        <p>
          Операция: {{ dossier.proposal.operation_state || 'не создана' }}
          <template v-if="dossier.proposal.operation_state">
            — {{ glossOf(dossier.proposal.operation_state) }}
          </template>
        </p>
        <p>Статус в ЮKassa: {{ dossier.proposal.remote_status || 'нет значения' }}</p>
        <p>Оплата подтверждена сервером: {{ dossier.proposal.paid ? 'да' : 'нет' }}</p>
        <p>{{ dossier.proposal.notice }}</p>
        <p v-if="linkOf(dossier.proposal)">
          <a
            :href="linkOf(dossier.proposal) ?? undefined"
            rel="noopener noreferrer"
            referrerpolicy="no-referrer"
            target="_blank"
          >Ссылка на оплату</a>
        </p>
        <p v-else-if="hiddenLink">Сервер прислал ссылку вне страницы оплаты. Она скрыта.</p>
        <p v-else>Ссылка на оплату не выдана.</p>
        <p v-if="dossier.order && (dossier.order.source === 'manual' || dossier.order.source === 'csv')">
          Для ручного заказа и CSV сервер примет одобрение только после подтверждения актуальности.
        </p>
        <form class="panel stack form-col" @submit.prevent>
          <div class="check-row">
            <Checkbox v-model="contextCurrent" binary input-id="context-current" :disabled="action !== ''" />
            <label for="context-current">Снимок заказа актуален</label>
          </div>
          <div class="actions">
            <Button
              type="button"
              label="Одобрить"
              :disabled="action !== '' || dossier.proposal.state !== 'pending'"
              :loading="action === 'approve'"
              @click="decide('approve')"
            />
            <Button
              type="button"
              label="Отклонить"
              severity="secondary"
              :disabled="action !== '' || dossier.proposal.state !== 'pending'"
              :loading="action === 'reject'"
              @click="decide('reject')"
            />
            <Button
              type="button"
              label="Эскалировать"
              severity="secondary"
              :disabled="action !== '' || dossier.proposal.state !== 'pending'"
              :loading="action === 'clarification'"
              @click="decide('clarification')"
            />
            <Button
              v-if="dossier.proposal.kind === 'recovery' && dossier.proposal.payment_id"
              type="button"
              label="Обновить статус платежа"
              severity="secondary"
              :disabled="action !== ''"
              :loading="action === 'refresh'"
              @click="refreshPayment"
            />
          </div>
        </form>
        <p>Пока запрос идёт, кнопки выключены. Повтор одобрения сервер не исполняет.</p>
      </template>
      <p v-else>Предложения для одобрения нет.</p>
      <h2>Доказательства</h2>
      <p v-if="dossier.evidence.length === 0">Доказательств нет.</p>
      <div v-else class="table-scroll">
        <table>
          <caption>Сохранённые чтения</caption>
          <thead>
            <tr>
              <th scope="col">Источник</th>
              <th scope="col">Время</th>
              <th scope="col">ID</th>
              <th scope="col">Инструмент</th>
              <th scope="col">Статус</th>
              <th scope="col">Сумма</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in dossier.evidence" :key="item.id">
              <td>{{ item.source }}</td>
              <td>{{ stamp(item.recorded_at) }}</td>
              <td class="id">{{ item.safe_ref }}</td>
              <td>{{ item.tool_name || 'нет' }}</td>
              <td>{{ item.status || 'нет' }}</td>
              <td>{{ item.amount_minor === null ? 'нет' : rubles(item.amount_minor) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <h2>Журнал вызовов</h2>
      <p v-if="dossier.run">
        Прогон {{ dossier.run.state }} — {{ glossOf(dossier.run.state) }}, шагов {{ dossier.run.steps }},
        вызовов {{ dossier.run.tool_calls }}, задержка модели {{ dossier.run.llm_latency_ms }} мс.
      </p>
      <p v-if="dossier.tool_calls.length === 0">Вызовов инструментов нет.</p>
      <div v-else class="table-scroll">
      <table>
        <caption>Фактические вызовы инструментов</caption>
        <thead>
          <tr>
            <th scope="col">Инструмент</th>
            <th scope="col">ID вызова</th>
            <th scope="col">Задержка, мс</th>
            <th scope="col">Успех</th>
            <th scope="col">Доказательство</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="call in dossier.tool_calls" :key="call.call_id">
            <td>{{ call.tool_name }}</td>
            <td class="id">{{ call.call_id }}</td>
            <td>{{ call.latency_ms }}</td>
            <td>{{ call.ok ? 'да' : 'нет' }}</td>
            <td class="id">{{ call.evidence_id || 'нет' }}</td>
          </tr>
        </tbody>
      </table>
      </div>
    </template>
  </article>
</template>
