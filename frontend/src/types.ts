export type CaseItem = {
  id: string
  order_id: string
  state: string
  outcome: string | null
  reason: string | null
  created_at: string
  updated_at: string
  proposal_id: string | null
  proposal_state: string | null
  proposal_kind: string | null
  order_amount_minor: number | null
  proposal_amount_minor: number | null
}

export type CaseList = {
  cases: CaseItem[]
  truncated: boolean
}

export type SupportTicket = {
  id: string
  claimed_order_ref: string
  state: string
  message: string
  created_at: string
}

export type EvidenceItem = {
  id: string
  source: string
  recorded_at: string
  safe_ref: string
  tool_name: string | null
  latency_ms: number | null
  status: string | null
  amount_minor: number | null
  currency: string | null
}

export type ToolCall = {
  call_id: string
  tool_name: string
  latency_ms: number
  ok: boolean
  evidence_id: string | null
}

export type OrderFacts = {
  order_id: string
  amount_minor: number
  currency: string
  status: string
  fulfillment_status: string
  payment_ids: string[]
  revision: number
  source: string
  snapshot_state: string
}

export type RunFacts = {
  state: string
  steps: number
  tool_calls: number
  llm_latency_ms: number
  started_at: string
  finished_at: string | null
}

export type ProposalCard = {
  id: string
  case_id: string
  order_id: string
  state: string
  version: number
  payment_id: string | null
  amount_minor: number | null
  currency: string | null
  fingerprint: string | null
  expires_at: string | null
  operation_id: string | null
  operation_state: string | null
  refund_id: string | null
  remote_status: string | null
  kind: string
  confirmation_url: string | null
  paid: boolean
  notice: string
}

export type CheckItem = {
  code: string
  value: string
}

export type Dossier = {
  id: string
  message: string
  state: string
  outcome: string | null
  reason: string | null
  public_answer: string | null
  created_at: string
  updated_at: string
  order: OrderFacts | null
  proposal: ProposalCard | null
  evidence: EvidenceItem[]
  tool_calls: ToolCall[]
  run: RunFacts | null
  checks: CheckItem[]
}

export type Setup = {
  name: string
  slug: string
  currency: string
  refund_max_minor: number | null
  require_current_snapshot: boolean
  mcp_configured: boolean
  app_mode: string
  support_path: string
}

export type McpCheck = {
  ok: boolean
  complete: boolean
  tools: string[]
  missing: string[]
}

export type PreviewRow = {
  line: number
  order_id: string
  errors: string[]
}

export type OrderRow = {
  order_id: string
  amount_minor: number
  currency: string
  status: string
  snapshot_state: string
}

export type DemoOrder = {
  order_id: string
  amount_minor: number
  status: string
  fulfillment_status: string
  source: string
}

export type DemoScenario = {
  code: string
  profile: string
  title: string
  summary: string
  expectation: string
  orders: DemoOrder[]
}

export type DemoProfile = {
  code: string
  name: string
  trade: string
  channel: string
  intake: string
  id_prefix: string
  path: string
}

export type DemoCatalog = {
  mode: 'replay'
  synthetic: true
  live: false
  shop_count: 1
  shop_note: string
  profiles: DemoProfile[]
  scenarios: DemoScenario[]
}
