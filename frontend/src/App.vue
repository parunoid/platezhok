<script setup lang="ts">
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import { computed, onMounted, ref, watch } from 'vue'
import { applySession } from './account'
import { api, ApiError } from './api'
import CaseCard from './CaseCard.vue'
import Inbox from './Inbox.vue'
import { messageOf } from './labels'
import { go, path } from './nav'
import { readCsrf, session } from './session'
import SetupWizard from './SetupWizard.vue'

type HealthName = 'live' | 'ready' | 'not_ready' | 'unavailable'

const username = ref('')
const password = ref('')
const loginMessage = ref('')
const loginBusy = ref(false)
const live = ref<HealthName>('unavailable')
const ready = ref<HealthName>('unavailable')

const healthText: Record<HealthName, string> = {
  live: 'отвечает',
  ready: 'готова',
  not_ready: 'не готова',
  unavailable: 'нет ответа',
}

const supportMatch = computed(() => /^\/support\/([a-z0-9][a-z0-9-]{0,62})$/.exec(path.value))
const isSupport = computed(() => path.value.startsWith('/support/'))
const caseMatch = computed(() =>
  /^\/cases\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i.exec(path.value),
)
const caseId = computed(() => caseMatch.value?.[1] ?? '')
const supportSlug = computed(() => supportMatch.value?.[1] ?? '')
const screen = computed(() => {
  if (path.value === '/setup') {
    return 'setup'
  }
  if (caseMatch.value) {
    return 'case'
  }
  return 'inbox'
})

watch(path, () => {
  if (isSupport.value) {
    document.title = 'Поддержка — ПлатёжОК'
    return
  }
  if (!session.signedIn) {
    document.title = 'Вход — ПлатёжОК'
    return
  }
  const titles = { inbox: 'Обращения', case: 'Карточка', setup: 'Подключение' }
  document.title = `${titles[screen.value]} — ПлатёжОК`
}, { immediate: true })

async function readStatus(target: string): Promise<HealthName> {
  try {
    const response = await fetch(target, { headers: { accept: 'application/json' } })
    const body: unknown = await response.json()
    if (typeof body === 'object' && body !== null && 'status' in body) {
      const status = (body as { status: unknown }).status
      if (status === 'live' || status === 'ready' || status === 'not_ready') {
        return status
      }
    }
  } catch {
    return 'unavailable'
  }
  return 'unavailable'
}

async function refreshHealth(): Promise<void> {
  live.value = await readStatus('/health/live')
  ready.value = await readStatus('/health/ready')
}

async function restore(): Promise<void> {
  try {
    const body = await api('/api/v1/session')
    if (!applySession(body, readCsrf())) {
      session.signedIn = false
    }
  } catch {
    session.signedIn = false
  }
}

async function login(): Promise<void> {
  if (loginBusy.value) {
    return
  }
  loginBusy.value = true
  loginMessage.value = ''
  try {
    const body = await api('/api/v1/session', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ username: username.value, password: password.value }),
    })
    const csrf = typeof body === 'object' && body !== null && 'csrf_token' in body
      ? String((body as { csrf_token: unknown }).csrf_token)
      : ''
    if (!csrf || !applySession(body, csrf)) {
      throw new ApiError('unparsed')
    }
    password.value = ''
    if (path.value !== '/setup' && !caseMatch.value) {
      go('/')
    }
  } catch (error) {
    loginMessage.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    loginBusy.value = false
  }
}

async function logout(): Promise<void> {
  if (loginBusy.value) {
    return
  }
  loginBusy.value = true
  try {
    await api('/api/v1/session', { method: 'DELETE' })
  } catch {
    loginMessage.value = ''
  } finally {
    session.signedIn = false
    session.csrf = ''
    session.activeProfileId = null
    loginBusy.value = false
    go('/')
  }
}

onMounted(() => {
  void restore()
  void refreshHealth()
})
</script>

<template>
  <a class="skip" href="#content">К содержанию</a>
  <main v-if="isSupport" id="content" class="page">
    <h1>Поддержка</h1>
    <p>Публичная форма ещё не принимает обращения.</p>
    <p>Статусы заказов, платежи и суммы здесь не показываются.</p>
    <p v-if="supportSlug">Магазин: {{ supportSlug }}</p>
    <p v-else>Ссылка не распознана.</p>
  </main>
  <div v-else class="page">
    <header class="top">
      <div class="brand-row">
        <p class="brand">ПлатёжОК</p>
        <p class="status">Процесс: {{ healthText[live] }}. База: {{ healthText[ready] }}.</p>
      </div>
      <nav v-if="session.signedIn" aria-label="Кабинет">
        <a href="/" @click.prevent="go('/')">Обращения</a>
        <a href="/setup" @click.prevent="go('/setup')">Подключение</a>
        <Button type="button" label="Выйти" severity="secondary" :disabled="loginBusy" @click="logout" />
      </nav>
    </header>
    <main id="content">
      <form v-if="!session.signedIn" class="panel stack form-col" @submit.prevent="login">
        <h1>Вход оператора</h1>
        <p>Пароль и ключи остаются на сервере.</p>
        <label for="username">Логин</label>
        <InputText id="username" v-model="username" autocomplete="username" required />
        <label for="password">Пароль</label>
        <InputText
          id="password"
          v-model="password"
          type="password"
          autocomplete="current-password"
          required
        />
        <Button type="submit" label="Войти" :disabled="loginBusy" :loading="loginBusy" />
        <p v-if="loginMessage" class="message" role="alert">{{ loginMessage }}</p>
      </form>
      <Inbox v-else-if="screen === 'inbox'" />
      <CaseCard v-else-if="caseId" :case-id="caseId" />
      <SetupWizard v-else />
    </main>
  </div>
</template>
