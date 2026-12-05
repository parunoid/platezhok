export function rubles(minor: number | null): string {
  if (minor === null || !Number.isSafeInteger(minor)) {
    return 'нет суммы'
  }
  const sign = minor < 0 ? '-' : ''
  const absolute = Math.abs(minor)
  const whole = Math.trunc(absolute / 100)
  const fraction = String(absolute % 100).padStart(2, '0')
  return `${sign}${whole}.${fraction} RUB`
}

export function stamp(value: string | null): string {
  if (!value) {
    return 'нет времени'
  }
  return value.replace('T', ' ').replace('+00:00', ' UTC').replace('Z', ' UTC')
}

export function paymentLink(value: string | null): string | null {
  if (!value || value.length > 2000 || /\s/.test(value)) {
    return null
  }
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  if (url.protocol !== 'https:' || url.hostname !== 'yoomoney.ru') {
    return null
  }
  if (url.username || url.password || url.hash || (url.port !== '' && url.port !== '443')) {
    return null
  }
  if (!url.pathname.startsWith('/api-pages/v2/payment-confirm/')) {
    return null
  }
  return `${url.origin}${url.pathname}${url.search}`
}
