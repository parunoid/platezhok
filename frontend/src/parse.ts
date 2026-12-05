import type {
  CaseList,
  DemoCatalog,
  DemoOrder,
  DemoProfile,
  DemoScenario,
  Dossier,
  McpCheck,
  OrderRow,
  PreviewRow,
  ProposalCard,
  Setup,
  SupportTicket,
} from './types'

function record(value: unknown): Record<string, unknown> | null {
  if (typeof value === 'object' && value !== null) {
    return value as Record<string, unknown>
  }
  return null
}

function text(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function optionalText(value: unknown): string | null | undefined {
  if (value === null) {
    return null
  }
  return typeof value === 'string' ? value : undefined
}

function integer(value: unknown): number | null | undefined {
  if (value === null) {
    return null
  }
  if (typeof value === 'number' && Number.isSafeInteger(value)) {
    return value
  }
  return undefined
}

function flag(value: unknown): boolean | undefined {
  return typeof value === 'boolean' ? value : undefined
}

function texts(value: unknown): string[] | null {
  if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) {
    return null
  }
  return value
}

export function parseCard(value: unknown): ProposalCard | null {
  const body = record(value)
  if (!body) {
    return null
  }
  const id = text(body.id)
  const caseId = text(body.case_id)
  const orderId = text(body.order_id)
  const state = text(body.state)
  const version = integer(body.version)
  const paymentId = optionalText(body.payment_id)
  const amount = integer(body.amount_minor)
  const currency = optionalText(body.currency)
  const fingerprint = optionalText(body.fingerprint)
  const expires = optionalText(body.expires_at)
  const operationId = optionalText(body.operation_id)
  const operationState = optionalText(body.operation_state)
  const refundId = optionalText(body.refund_id)
  const remote = optionalText(body.remote_status)
  const kind = text(body.kind)
  const url = optionalText(body.confirmation_url)
  const paid = flag(body.paid)
  const notice = text(body.notice)
  if (
    !id ||
    !caseId ||
    orderId === null ||
    !state ||
    version === undefined ||
    version === null ||
    paymentId === undefined ||
    amount === undefined ||
    currency === undefined ||
    fingerprint === undefined ||
    expires === undefined ||
    operationId === undefined ||
    operationState === undefined ||
    refundId === undefined ||
    remote === undefined ||
    !kind ||
    url === undefined ||
    paid === undefined ||
    notice === null
  ) {
    return null
  }
  return {
    id,
    case_id: caseId,
    order_id: orderId,
    state,
    version,
    payment_id: paymentId,
    amount_minor: amount,
    currency,
    fingerprint,
    expires_at: expires,
    operation_id: operationId,
    operation_state: operationState,
    refund_id: refundId,
    remote_status: remote,
    kind,
    confirmation_url: url,
    paid,
    notice,
  }
}

export function parseDossier(value: unknown): Dossier | null {
  const body = record(value)
  if (!body) {
    return null
  }
  const id = text(body.id)
  const message = text(body.message)
  const state = text(body.state)
  const outcome = optionalText(body.outcome)
  const reason = optionalText(body.reason)
  const answer = optionalText(body.public_answer)
  const created = text(body.created_at)
  const updated = text(body.updated_at)
  const proposal = body.proposal === null ? null : parseCard(body.proposal)
  const evidence = parseEvidence(body.evidence)
  const calls = parseCalls(body.tool_calls)
  const checks = parseChecks(body.checks)
  const order = body.order === null ? null : parseOrder(body.order)
  const run = body.run === null ? null : parseRun(body.run)
  if (
    !id ||
    message === null ||
    !state ||
    outcome === undefined ||
    reason === undefined ||
    answer === undefined ||
    !created ||
    !updated ||
    (body.proposal !== null && !proposal) ||
    !evidence ||
    !calls ||
    !checks ||
    (body.order !== null && !order) ||
    (body.run !== null && !run)
  ) {
    return null
  }
  return {
    id,
    message,
    state,
    outcome,
    reason,
    public_answer: answer,
    created_at: created,
    updated_at: updated,
    order,
    proposal,
    evidence,
    tool_calls: calls,
    run,
    checks,
  }
}

export function parseTickets(value: unknown): SupportTicket[] | null {
  const body = record(value)
  if (!body || !Array.isArray(body.tickets)) {
    return null
  }
  const tickets: SupportTicket[] = []
  for (const item of body.tickets) {
    const row = record(item)
    if (!row) {
      return null
    }
    const id = text(row.id)
    const claimed = text(row.claimed_order_ref)
    const state = text(row.state)
    const message = text(row.message)
    const created = text(row.created_at)
    if (!id || claimed === null || !state || message === null || !created) {
      return null
    }
    tickets.push({
      id,
      claimed_order_ref: claimed,
      state,
      message,
      created_at: created,
    })
  }
  return tickets
}

export function parseCaseList(value: unknown): CaseList | null {
  const body = record(value)
  if (!body || !Array.isArray(body.cases) || typeof body.truncated !== 'boolean') {
    return null
  }
  const cases = []
  for (const item of body.cases) {
    const row = record(item)
    if (!row) {
      return null
    }
    const id = text(row.id)
    const orderId = text(row.order_id)
    const state = text(row.state)
    const outcome = optionalText(row.outcome)
    const reason = optionalText(row.reason)
    const created = text(row.created_at)
    const updated = text(row.updated_at)
    const proposalId = optionalText(row.proposal_id)
    const proposalState = optionalText(row.proposal_state)
    const proposalKind = optionalText(row.proposal_kind)
    const orderAmount = integer(row.order_amount_minor)
    const proposalAmount = integer(row.proposal_amount_minor)
    if (
      !id ||
      orderId === null ||
      !state ||
      outcome === undefined ||
      reason === undefined ||
      !created ||
      !updated ||
      proposalId === undefined ||
      proposalState === undefined ||
      proposalKind === undefined ||
      orderAmount === undefined ||
      proposalAmount === undefined
    ) {
      return null
    }
    cases.push({
      id,
      order_id: orderId,
      state,
      outcome,
      reason,
      created_at: created,
      updated_at: updated,
      proposal_id: proposalId,
      proposal_state: proposalState,
      proposal_kind: proposalKind,
      order_amount_minor: orderAmount,
      proposal_amount_minor: proposalAmount,
    })
  }
  return { cases, truncated: body.truncated }
}

export function parseSetup(value: unknown): Setup | null {
  const body = record(value)
  if (!body) {
    return null
  }
  const name = text(body.name)
  const slug = text(body.slug)
  const currency = text(body.currency)
  const maxAmount = integer(body.refund_max_minor)
  const current = flag(body.require_current_snapshot)
  const configured = flag(body.mcp_configured)
  const mode = text(body.app_mode)
  const support = text(body.support_path)
  if (
    !name ||
    !slug ||
    currency !== 'RUB' ||
    maxAmount === undefined ||
    current === undefined ||
    configured === undefined ||
    !mode ||
    support === null ||
    !safeSupport(support)
  ) {
    return null
  }
  return {
    name,
    slug,
    currency,
    refund_max_minor: maxAmount,
    require_current_snapshot: current,
    mcp_configured: configured,
    app_mode: mode,
    support_path: support,
  }
}

export function parseMcp(value: unknown): McpCheck | null {
  const body = record(value)
  if (!body || typeof body.ok !== 'boolean' || typeof body.complete !== 'boolean') {
    return null
  }
  const tools = toolNames(body.tools)
  const missing = toolNames(body.missing)
  if (!tools || !missing) {
    return null
  }
  return { ok: body.ok, complete: body.complete, tools, missing }
}

export function parseOrders(value: unknown): OrderRow[] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const rows: OrderRow[] = []
  for (const item of value) {
    const body = record(item)
    if (!body) {
      return null
    }
    const orderId = text(body.order_id)
    const amount = integer(body.amount_minor)
    const currency = text(body.currency)
    const status = text(body.status)
    const snapshot = text(body.snapshot_state)
    if (!orderId || amount === undefined || amount === null || !currency || !status || !snapshot) {
      return null
    }
    rows.push({
      order_id: orderId,
      amount_minor: amount,
      currency,
      status,
      snapshot_state: snapshot,
    })
  }
  return rows
}

export function parsePreview(value: unknown): { ok: boolean; rows: PreviewRow[] } | null {
  const body = record(value)
  if (!body || typeof body.ok !== 'boolean' || !Array.isArray(body.rows)) {
    return null
  }
  const rows: PreviewRow[] = []
  for (const item of body.rows) {
    const row = record(item)
    const line = row ? integer(row.line) : undefined
    const orderId = row ? text(row.order_id) : null
    const errors = row ? texts(row.errors) : null
    if (!row || line === undefined || line === null || orderId === null || !errors) {
      return null
    }
    rows.push({ line, order_id: orderId, errors })
  }
  return { ok: body.ok, rows }
}

function safeSupport(value: string): boolean {
  if (value === '') {
    return true
  }
  const slug = value.slice('/support/'.length)
  return value === `/support/${slug}` && /^[a-z0-9][a-z0-9-]{0,62}$/.test(slug)
}

function toolNames(value: unknown): string[] | null {
  const names = texts(value)
  if (!names || names.some((item) => !/^[a-z][a-z0-9_]{0,63}$/.test(item))) {
    return null
  }
  return names
}

function parseEvidence(value: unknown): Dossier['evidence'] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const rows: Dossier['evidence'] = []
  for (const item of value) {
    const body = record(item)
    if (!body) {
      return null
    }
    const id = text(body.id)
    const source = text(body.source)
    const recorded = text(body.recorded_at)
    const safeRef = text(body.safe_ref)
    const tool = optionalText(body.tool_name)
    const latency = integer(body.latency_ms)
    const status = optionalText(body.status)
    const amount = integer(body.amount_minor)
    const currency = optionalText(body.currency)
    if (
      !id ||
      !source ||
      !recorded ||
      safeRef === null ||
      tool === undefined ||
      latency === undefined ||
      status === undefined ||
      amount === undefined ||
      currency === undefined
    ) {
      return null
    }
    rows.push({
      id,
      source,
      recorded_at: recorded,
      safe_ref: safeRef,
      tool_name: tool,
      latency_ms: latency,
      status,
      amount_minor: amount,
      currency,
    })
  }
  return rows
}

function parseCalls(value: unknown): Dossier['tool_calls'] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const rows: Dossier['tool_calls'] = []
  for (const item of value) {
    const body = record(item)
    if (!body) {
      return null
    }
    const callId = text(body.call_id)
    const tool = text(body.tool_name)
    const latency = integer(body.latency_ms)
    const ok = flag(body.ok)
    const evidenceId = optionalText(body.evidence_id)
    if (!callId || !tool || latency === undefined || latency === null || ok === undefined || evidenceId === undefined) {
      return null
    }
    rows.push({
      call_id: callId,
      tool_name: tool,
      latency_ms: latency,
      ok,
      evidence_id: evidenceId,
    })
  }
  return rows
}

function parseChecks(value: unknown): Dossier['checks'] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const rows: Dossier['checks'] = []
  for (const item of value) {
    const body = record(item)
    const code = body ? text(body.code) : null
    const checkValue = body ? text(body.value) : null
    if (!code || checkValue === null) {
      return null
    }
    rows.push({ code, value: checkValue })
  }
  return rows
}

function parseOrder(value: unknown): Dossier['order'] | null {
  const body = record(value)
  if (!body) {
    return null
  }
  const orderId = text(body.order_id)
  const amount = integer(body.amount_minor)
  const currency = text(body.currency)
  const status = text(body.status)
  const fulfillment = text(body.fulfillment_status)
  const payments = texts(body.payment_ids)
  const revision = integer(body.revision)
  const source = text(body.source)
  const snapshot = text(body.snapshot_state)
  if (
    !orderId ||
    amount === undefined ||
    amount === null ||
    !currency ||
    !status ||
    !fulfillment ||
    !payments ||
    revision === undefined ||
    revision === null ||
    !source ||
    !snapshot
  ) {
    return null
  }
  return {
    order_id: orderId,
    amount_minor: amount,
    currency,
    status,
    fulfillment_status: fulfillment,
    payment_ids: payments,
    revision,
    source,
    snapshot_state: snapshot,
  }
}

function parseRun(value: unknown): Dossier['run'] | null {
  const body = record(value)
  if (!body) {
    return null
  }
  const state = text(body.state)
  const steps = integer(body.steps)
  const calls = integer(body.tool_calls)
  const latency = integer(body.llm_latency_ms)
  const started = text(body.started_at)
  const finished = optionalText(body.finished_at)
  if (
    !state ||
    steps === undefined ||
    steps === null ||
    calls === undefined ||
    calls === null ||
    latency === undefined ||
    latency === null ||
    !started ||
    finished === undefined
  ) {
    return null
  }
  return {
    state,
    steps,
    tool_calls: calls,
    llm_latency_ms: latency,
    started_at: started,
    finished_at: finished,
  }
}

function parseDemoOrder(value: unknown): DemoOrder | null {
  const body = record(value)
  if (!body) {
    return null
  }
  const orderId = text(body.order_id)
  const amount = integer(body.amount_minor)
  const status = text(body.status)
  const fulfillment = text(body.fulfillment_status)
  const source = text(body.source)
  if (
    !orderId ||
    amount === undefined ||
    amount === null ||
    amount <= 0 ||
    !status ||
    !fulfillment ||
    !source
  ) {
    return null
  }
  return {
    order_id: orderId,
    amount_minor: amount,
    status,
    fulfillment_status: fulfillment,
    source,
  }
}

function parseDemoScenario(value: unknown): DemoScenario | null {
  const body = record(value)
  if (!body || !Array.isArray(body.orders)) {
    return null
  }
  const code = text(body.code)
  const profile = text(body.profile)
  const title = text(body.title)
  const summary = text(body.summary)
  const expectation = text(body.expectation)
  const orders = body.orders.map(parseDemoOrder)
  if (!code || !profile || !title || !summary || !expectation || orders.some((item) => !item)) {
    return null
  }
  return {
    code,
    profile,
    title,
    summary,
    expectation,
    orders: orders.filter((item): item is DemoOrder => item !== null),
  }
}

function parseDemoProfile(value: unknown): DemoProfile | null {
  const body = record(value)
  if (!body) {
    return null
  }
  const code = text(body.code)
  const name = text(body.name)
  const trade = text(body.trade)
  const channel = text(body.channel)
  const intake = text(body.intake)
  const prefix = text(body.id_prefix)
  const path = text(body.path)
  if (!code || !name || !trade || !channel || !intake || !prefix || !path?.startsWith('/demo/')) {
    return null
  }
  return {
    code,
    name,
    trade,
    channel,
    intake,
    id_prefix: prefix,
    path,
  }
}

export function parseCatalog(value: unknown): DemoCatalog | null {
  const body = record(value)
  if (!body || !Array.isArray(body.profiles) || !Array.isArray(body.scenarios)) {
    return null
  }
  if (
    body.mode !== 'replay' ||
    body.synthetic !== true ||
    body.live !== false ||
    body.shop_count !== 1
  ) {
    return null
  }
  const shopNote = text(body.shop_note)
  const profiles = body.profiles.map(parseDemoProfile)
  const scenarios = body.scenarios.map(parseDemoScenario)
  if (!shopNote || profiles.some((item) => !item) || scenarios.some((item) => !item)) {
    return null
  }
  const parsedProfiles = profiles.filter((item): item is DemoProfile => item !== null)
  const parsedScenarios = scenarios.filter((item): item is DemoScenario => item !== null)
  const codes = parsedProfiles.map((item) => item.code).join(',')
  if (codes !== 'studio,course,ticket' || parsedScenarios.length < 24) {
    return null
  }
  return {
    mode: 'replay',
    synthetic: true,
    live: false,
    shop_count: 1,
    shop_note: shopNote,
    profiles: parsedProfiles,
    scenarios: parsedScenarios,
  }
}
