<script setup lang="ts">
import Button from 'primevue/button'
import Card from 'primevue/card'
import { onMounted, ref } from 'vue'
import OrderDesk from './OrderDesk.vue'

type HealthName = 'live' | 'ready' | 'not_ready' | 'unavailable'

const live = ref<HealthName>('unavailable')
const ready = ref<HealthName>('unavailable')

const labels: Record<HealthName, string> = {
  live: 'отвечает',
  ready: 'готова',
  not_ready: 'не готова',
  unavailable: 'нет ответа',
}

async function readStatus(path: string): Promise<HealthName> {
  try {
    const response = await fetch(path, { headers: { accept: 'application/json' } })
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

async function refresh(): Promise<void> {
  live.value = await readStatus('/health/live')
  ready.value = await readStatus('/health/ready')
}

onMounted(() => {
  void refresh()
})
</script>

<template>
  <main class="page">
    <Card>
      <template #title>ПлатёжОК</template>
      <template #content>
        <p>Сервис платёжной поддержки. Здесь только состояние процесса и базы.</p>
        <p>Живость: {{ labels[live] }}</p>
        <p>Готовность: {{ labels[ready] }}</p>
        <Button type="button" label="Обновить" @click="refresh" />
      </template>
    </Card>
    <OrderDesk />
  </main>
</template>
