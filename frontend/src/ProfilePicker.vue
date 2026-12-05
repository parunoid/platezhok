<script setup lang="ts">
import Button from 'primevue/button'
import Select from 'primevue/select'
import { ref } from 'vue'
import { applySession } from './account'
import { api, ApiError } from './api'
import { messageOf } from './labels'
import { readCsrf, session } from './session'

const emit = defineEmits<{ changed: [] }>()
const profileId = ref(session.activeProfileId ?? session.profiles[0]?.id ?? '')
const message = ref('')
const busy = ref(false)

async function choose(): Promise<void> {
  if (busy.value || !profileId.value) {
    return
  }
  busy.value = true
  message.value = ''
  try {
    const body = await api('/api/v1/session/profile', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ profile_id: profileId.value }),
    })
    if (!applySession(body, readCsrf())) {
      throw new ApiError('unparsed')
    }
    emit('changed')
  } catch (error) {
    message.value = error instanceof ApiError ? messageOf(error.code) : messageOf('network')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <form class="panel stack form-col" @submit.prevent="choose">
    <label for="profile">Профиль заказов</label>
    <Select
      v-model="profileId"
      input-id="profile"
      :options="session.profiles"
      option-label="name"
      option-value="id"
      placeholder="Выберите профиль"
    />
    <Button type="submit" label="Выбрать профиль" :disabled="busy || !profileId" :loading="busy" />
    <p v-if="message" class="message" role="alert">{{ message }}</p>
  </form>
</template>
