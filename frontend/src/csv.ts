export const CSV_FIELDS = [
  ['order_id', 'Номер заказа'],
  ['customer_ref', 'Ссылка покупателя'],
  ['amount_minor', 'Сумма, копейки'],
  ['currency', 'Валюта'],
  ['status', 'Статус заказа'],
  ['fulfillment_status', 'Статус исполнения'],
  ['payment_ids', 'Платежи'],
  ['revision', 'Ревизия'],
] as const

export type CsvField = (typeof CSV_FIELDS)[number][0]

const HEADER = CSV_FIELDS.map(([field]) => field)

export function parseCsv(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index]
    if (quoted) {
      if (char === '"') {
        if (text[index + 1] === '"') {
          cell += '"'
          index += 1
        } else {
          quoted = false
        }
      } else {
        cell += char
      }
      continue
    }
    if (char === '"') {
      quoted = true
    } else if (char === ',') {
      row.push(cell)
      cell = ''
    } else if (char === '\n') {
      row.push(cell)
      rows.push(row)
      row = []
      cell = ''
    } else if (char !== '\r') {
      cell += char
    }
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell)
    rows.push(row)
  }
  return rows.filter((item) => item.some((value) => value.trim().length > 0))
}

export function templateMapping(header: string[]): Record<CsvField, number> | null {
  if (header.length !== HEADER.length || header.some((cell, index) => cell.trim() !== HEADER[index])) {
    return null
  }
  return Object.fromEntries(HEADER.map((field, index) => [field, index])) as Record<CsvField, number>
}

export function buildCsv(rows: string[][], mapping: Record<string, number | null>): string | null {
  if (HEADER.some((field) => mapping[field] === null || mapping[field] === undefined)) {
    return null
  }
  const lines = [HEADER.join(',')]
  for (const row of rows) {
    const cells = HEADER.map((field) => {
      const index = mapping[field]
      const value = index === null || index === undefined ? '' : (row[index] ?? '')
      return escapeCell(value.trim())
    })
    lines.push(cells.join(','))
  }
  return `${lines.join('\n')}\n`
}

function escapeCell(value: string): string {
  if (/[",\n\r]/.test(value) || value.startsWith('=') || value.startsWith('+') || value.startsWith('@')) {
    return `"${value.replaceAll('"', '""')}"`
  }
  return value
}
