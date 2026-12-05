import { reactive } from 'vue'

export type Profile = {
  id: string
  code: string
  name: string
}

export const session = reactive({
  signedIn: false,
  username: '',
  csrf: '',
  profiles: [] as Profile[],
  activeProfileId: null as string | null,
})

export function readCsrf(): string {
  if (session.csrf) {
    return session.csrf
  }
  for (const part of document.cookie.split(';')) {
    const [name, value] = part.trim().split('=')
    if (name === 'platezhok_csrf') {
      return decodeURIComponent(value ?? '')
    }
  }
  return ''
}
