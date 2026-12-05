import { ref } from 'vue'

export const path = ref(window.location.pathname)

export function go(next: string): void {
  if (!next.startsWith('/') || next.startsWith('//') || next.includes('://')) {
    return
  }
  history.pushState(null, '', next)
  path.value = window.location.pathname
}

window.addEventListener('popstate', () => {
  path.value = window.location.pathname
})
