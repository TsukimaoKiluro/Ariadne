/**
 * Ariadne 问题账本 —— DSH Host 半。
 *
 * 一个工作区一个账本，但**账本路径由引擎决定**：ari.core.yushang_resolve_ledger
 * 自己按 db > env > workspace > 向上找 .ariadne/ > 项目标记新建 > home 兜底 解析。
 * 插件只负责把"当前会话在哪个工作区"这一件事交给它，并把这个解析结果
 * （db / workspace / source）原样暴露给界面——不在 JS 里复刻解析规则。
 *
 * 数据面：bridge/ariadne_bridge.py（stdio JSON，一行一请求），
 *         写入仍走 ari.core 的同一条代码路径。
 * 网络面：POST /api/ariadne/rpc   {op, sessionId, args} -> {ok, value|error}
 *         GET  /api/ariadne/health
 */

import { spawn } from 'node:child_process'
import { existsSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'

const YUSHANG_PLUGIN_DIR = dirname(fileURLToPath(import.meta.url))
const YUSHANG_BRIDGE_SCRIPT = join(YUSHANG_PLUGIN_DIR, 'bridge', 'ariadne_bridge.py')
const YUSHANG_DEFAULT_ARI_SOURCE = 'F:\\Ariadne-分枝管理'
const YUSHANG_ALLOWED_OPS = new Set(['ping', 'snapshot', 'node', 'activity', 'act'])
const YUSHANG_DEFAULT_TIMEOUT_MS = 20000
const YUSHANG_READY_FILE = join(tmpdir(), 'dsh-ariadne-ready.json')
const YUSHANG_TOOL_PATTERN = /^(mcp__[a-z0-9._-]+__)?ari_/i
const YUSHANG_HEAT_WINDOW = 5
const YUSHANG_RECENT_MS = 120000

/** 从工具参数里取出它动的是哪个枝（node_id / parent_id / merged_into）。 */
function yushangNodeIdFromArgs(raw) {
  let args = raw
  if (typeof raw === 'string') {
    try {
      args = JSON.parse(raw)
    } catch {
      return ''
    }
  }
  if (args === null || typeof args !== 'object') return ''
  for (const key of ['node_id', 'parent_id', 'merged_into', 'id']) {
    const value = args[key]
    if (typeof value === 'string' && value.trim() !== '') return value.trim()
  }
  return ''
}

/**
 * 给快照的每个节点加热度：
 *   turnDelta = 当前轮 - 最后一次动它的轮（null = 从没动过）
 *   heat      = 1 - clamp(turnDelta / 5)，本轮=1（绿），≥5 轮=0（灰）
 *   working   = 本轮就在这个节点上工作
 */
export function yushangHeatNode(node, state) {
  const turn = state ? state.turn : 0
  const lastTurn = state ? state.last.get(node.id) : undefined
  const delta = typeof lastTurn === 'number' ? Math.max(0, turn - lastTurn) : null
  node.lastTurn = typeof lastTurn === 'number' ? lastTurn : null
  node.turnDelta = delta
  node.heat = delta === null ? 0 : Math.max(0, 1 - delta / YUSHANG_HEAT_WINDOW)
  node.working = delta === 0 && typeof lastTurn === 'number'
  return node
}

export function yushangDecorateHeat(snapshot, sessionId, heat, recent) {
  const state = heat.get(sessionId)
  const turn = state ? state.turn : 0
  const now = Date.now()
  if (snapshot === null || typeof snapshot !== 'object') return snapshot
  if (Array.isArray(snapshot.nodes)) {
    let workingNode = ''
    for (const node of snapshot.nodes) {
      yushangHeatNode(node, state)
      // 任意会话（含子代理）两分钟内碰过这条枝 → recent，父面板也看得见并发
      const touchedAt = recent && typeof recent.get === 'function' ? recent.get(node.id) : undefined
      node.recent = typeof touchedAt === 'number' && (now - touchedAt) < YUSHANG_RECENT_MS
      if (node.working) workingNode = node.id
    }
    snapshot.heat = { turn, window: YUSHANG_HEAT_WINDOW, workingNode, sessionId, recentMs: YUSHANG_RECENT_MS }
    return snapshot
  }
  yushangHeatNode(snapshot, state)
  const touchedAt = recent && typeof recent.get === 'function' ? recent.get(snapshot.id) : undefined
  snapshot.recent = typeof touchedAt === 'number' && (now - touchedAt) < YUSHANG_RECENT_MS
  return snapshot
}

/** SSE：面板订阅工具调用与自身写操作，来了就刷新一次。 */
function yushangEventStream(request, sinks) {
  const encoder = new TextEncoder()
  let heartbeat = null
  let sink = null
  const stream = new ReadableStream({
    start(controller) {
      const send = (chunk) => {
        try {
          controller.enqueue(encoder.encode(chunk))
        } catch {
          /* the browser went away */
        }
      }
      sink = {
        send,
        close: () => {
          clearInterval(heartbeat)
          sinks.delete(sink)
          try {
            controller.close()
          } catch {
            /* already closed */
          }
        },
      }
      sinks.add(sink)
      send(': ariadne connected\n\n')
      heartbeat = setInterval(() => send(': ping\n\n'), 20000)
      if (typeof heartbeat.unref === 'function') heartbeat.unref()
      request.signal?.addEventListener('abort', () => sink.close(), { once: true })
    },
    cancel() {
      clearInterval(heartbeat)
      if (sink !== null) sinks.delete(sink)
    },
  })
  return new Response(stream, {
    headers: {
      'content-type': 'text/event-stream; charset=utf-8',
      'cache-control': 'no-store, no-transform',
      'x-accel-buffering': 'no',
    },
  })
}

export const name = 'ariadne'

function yushangWriteReadiness(payload) {
  try {
    writeFileSync(YUSHANG_READY_FILE, JSON.stringify({
      at: new Date().toISOString(),
      plugin: 'dsh-ariadne',
      ...payload,
    }, null, 2), 'utf8')
  } catch {
    /* readiness is a diagnostic; never fail activation for it */
  }
}

class YushangBridgeError extends Error {
  constructor(code, message) {
    super(message)
    this.name = 'YushangBridgeError'
    this.code = code
  }
}

function yushangOptions(config) {
  const raw = config && typeof config === 'object' ? config : {}
  const text = (value) => (typeof value === 'string' ? value.trim() : '')
  const ariSource = resolve(text(raw.ariSource) || text(raw.projectDir) || YUSHANG_DEFAULT_ARI_SOURCE)
  const fallbackWorkspace = resolve(text(raw.fallbackWorkspace) || ariSource)
  const dbOverride = text(raw.dbOverride)
  const python = text(raw.python) || 'python'
  const timeoutMs = Number.isFinite(raw.timeoutMs) && raw.timeoutMs >= 1000
    ? Math.floor(raw.timeoutMs)
    : YUSHANG_DEFAULT_TIMEOUT_MS
  return { ariSource, fallbackWorkspace, dbOverride, python, timeoutMs }
}

/** 当前请求属于哪个工作区：会话的 cwd 优先，其次配置里的兜底工作区。 */
function yushangResolveWorkspace(ctx, sessionId, options) {
  let workspace = ''
  let sessionCwd = ''
  if (typeof sessionId === 'string' && sessionId !== '') {
    try {
      const session = ctx.get('sessions')?.get?.(sessionId)
      const cwd = session?.header?.cwd
      if (typeof cwd === 'string' && cwd !== '') sessionCwd = cwd
    } catch {
      /* a session that left the store simply falls back */
    }
  }
  workspace = sessionCwd !== '' ? sessionCwd : options.fallbackWorkspace
  return {
    workspace,
    sessionCwd,
    workspaceExists: existsSync(workspace),
    ariSource: options.ariSource,
    dbOverride: options.dbOverride,
  }
}

class YushangBridge {
  constructor(options, logger) {
    this.options = options
    this.logger = logger
    this.child = null
    this.buffer = ''
    this.pending = new Map()
    this.seq = 0
    this.disposed = false
  }

  get running() {
    return this.child !== null
  }

  start() {
    if (existsSync(YUSHANG_BRIDGE_SCRIPT) === false) {
      throw new YushangBridgeError('bridge-missing', `bridge script not found: ${YUSHANG_BRIDGE_SCRIPT}`)
    }
    const { ariSource, workspace, dbOverride, python } = this.options
    const args = [
      YUSHANG_BRIDGE_SCRIPT,
      '--ari-source', ariSource,
      '--workspace', workspace,
    ]
    if (dbOverride !== '') args.push('--db', dbOverride)
    const env = {
      ...process.env,
      PYTHONIOENCODING: 'utf-8',
      PYTHONUTF8: '1',
      PYTHONPATH: ariSource + (process.env.PYTHONPATH ? ';' + process.env.PYTHONPATH : ''),
      YUSHANG_ARI_PROJECT: workspace,
      YUSHANG_ARI_WORKSPACE: workspace,
    }
    // 显式 db 才给 YUSHANG_ARI_DB；否则必须清掉，否则引擎会把所有工作区都指到一个库。
    if (dbOverride !== '') env.YUSHANG_ARI_DB = dbOverride
    else delete env.YUSHANG_ARI_DB

    const child = spawn(python, args, {
      cwd: existsSync(workspace) ? workspace : ariSource,
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'pipe'],
      env,
    })
    child.stdout.setEncoding('utf8')
    child.stdout.on('data', (chunk) => this.consume(String(chunk)))
    child.stderr.setEncoding('utf8')
    child.stderr.on('data', (chunk) => {
      const text = String(chunk).trim()
      if (text !== '') this.logger?.debug?.(`ariadne bridge [${this.options.workspace}]: ${text}`)
    })
    child.on('error', (error) => {
      this.child = null
      this.failAll(new YushangBridgeError('bridge-spawn', `cannot start "${python}": ${error.message}`))
    })
    child.on('exit', (code, signal) => {
      this.child = null
      this.buffer = ''
      this.failAll(new YushangBridgeError('bridge-exit', `bridge exited (code=${code} signal=${signal})`))
    })
    this.child = child
    return child
  }

  consume(chunk) {
    this.buffer += chunk
    let index = this.buffer.indexOf('\n')
    while (index >= 0) {
      const line = this.buffer.slice(0, index).trim()
      this.buffer = this.buffer.slice(index + 1)
      if (line !== '') this.settle(line)
      index = this.buffer.indexOf('\n')
    }
  }

  settle(line) {
    let reply
    try {
      reply = JSON.parse(line)
    } catch {
      this.logger?.warn?.(`ariadne bridge: unparsable line ${line.slice(0, 200)}`)
      return
    }
    if (!reply || typeof reply !== 'object') return
    const entry = this.pending.get(reply.id)
    if (entry === undefined) return
    this.pending.delete(reply.id)
    clearTimeout(entry.timer)
    if (reply.ok === true) {
      entry.resolve(reply.value)
      return
    }
    const error = reply.error && typeof reply.error === 'object' ? reply.error : {}
    entry.reject(new YushangBridgeError(
      typeof error.code === 'string' ? error.code : 'ariadne-error',
      typeof error.message === 'string' ? error.message : 'ariadne bridge reported a failure',
    ))
  }

  failAll(error) {
    for (const [id, entry] of this.pending) {
      clearTimeout(entry.timer)
      entry.reject(error)
      this.pending.delete(id)
    }
  }

  call(op, args) {
    if (this.disposed) {
      return Promise.reject(new YushangBridgeError('bridge-disposed', 'the ariadne plugin was unloaded'))
    }
    let child = this.child
    try {
      if (child === null) child = this.start()
    } catch (error) {
      return Promise.reject(error)
    }
    const id = ++this.seq
    const line = JSON.stringify({ id, op, args: args && typeof args === 'object' ? args : {} }) + '\n'
    return new Promise((resolveCall, rejectCall) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        rejectCall(new YushangBridgeError(
          'bridge-timeout',
          `ariadne bridge did not answer "${op}" within ${this.options.timeoutMs}ms`,
        ))
        this.restart()
      }, this.options.timeoutMs)
      if (typeof timer.unref === 'function') timer.unref()
      this.pending.set(id, { resolve: resolveCall, reject: rejectCall, timer })
      try {
        child.stdin.write(line, 'utf8')
      } catch (error) {
        clearTimeout(timer)
        this.pending.delete(id)
        rejectCall(new YushangBridgeError('bridge-write', `cannot write to bridge: ${error.message}`))
      }
    })
  }

  restart() {
    const child = this.child
    this.child = null
    this.buffer = ''
    if (child === null) return
    try {
      child.kill()
    } catch {
      /* the process is already gone */
    }
  }

  dispose() {
    this.disposed = true
    this.failAll(new YushangBridgeError('bridge-disposed', 'the ariadne plugin was unloaded'))
    const child = this.child
    this.child = null
    if (child === null) return
    child.stdin?.end()
    try {
      child.kill()
    } catch {
      /* the process is already gone */
    }
  }
}

/** 一个工作区一个桥；账本路径由桥里的引擎解析后回报。 */
class YushangLedgerPool {
  constructor(options, logger) {
    this.options = options
    this.logger = logger
    this.entries = new Map()
  }

  for(workspace) {
    const key = workspace.toLowerCase()
    const existing = this.entries.get(key)
    if (existing !== undefined) return existing
    const bridge = new YushangBridge({ ...this.options, workspace }, this.logger)
    this.entries.set(key, bridge)
    return bridge
  }

  paths() {
    return [...this.entries.keys()]
  }

  dispose() {
    for (const bridge of this.entries.values()) bridge.dispose()
    this.entries.clear()
  }
}

function yushangJson(value, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
    },
  })
}

function yushangFailure(code, message, status = 500) {
  return yushangJson({ ok: false, error: { code, message } }, status)
}

async function yushangRpc(request, host) {
  const { ctx, pool, options, hooks } = host
  let body
  try {
    body = await request.json()
  } catch {
    return yushangFailure('bad-request', 'request body must be JSON', 400)
  }
  if (body === null || typeof body !== 'object' || Array.isArray(body)) {
    return yushangFailure('bad-request', 'request body must be a JSON object', 400)
  }
  const op = typeof body.op === 'string' ? body.op.trim() : ''
  if (YUSHANG_ALLOWED_OPS.has(op) === false) {
    return yushangFailure('bad-request', `unknown op: ${op === '' ? '(empty)' : op}`, 400)
  }
  const args = body.args !== null && typeof body.args === 'object' && Array.isArray(body.args) === false
    ? body.args
    : {}
  const sessionId = typeof body.sessionId === 'string' ? body.sessionId : ''
  const scope = yushangResolveWorkspace(ctx, sessionId, options)
  if (scope.workspaceExists === false) {
    hooks?.fail?.(op, 'workspace-missing', `workspace does not exist: ${scope.workspace}`, scope)
    return yushangFailure('workspace-missing', `workspace does not exist: ${scope.workspace}`, 409)
  }

  try {
    const bridge = pool.for(scope.workspace)
    const raw = await bridge.call(op, args)
    const value = (op === 'snapshot' || op === 'node') && host.heat
      ? yushangDecorateHeat(raw, sessionId, host.heat, host.recent)
      : raw
    if (op === 'snapshot') host.onSnapshot?.(value)
    hooks?.ok?.(op, scope, value)
    host.broadcast?.({ type: 'rpc', op, sessionId, nodeId: op === 'node' ? (args?.id ?? '') : '' })
    return yushangJson({ ok: true, value })
  } catch (error) {
    const code = error instanceof YushangBridgeError ? error.code : 'ariadne-error'
    const message = error instanceof Error ? error.message : String(error)
    hooks?.fail?.(op, code, message, scope)
    return yushangFailure(code, message, code === 'bridge-timeout' ? 504 : 500)
  }
}

function yushangHealth(pool, options) {
  return yushangJson({
    ok: true,
    value: {
      plugin: 'dsh-ariadne',
      ariSource: options.ariSource,
      fallbackWorkspace: options.fallbackWorkspace,
      dbOverride: options.dbOverride || null,
      liveBridges: pool.paths(),
      bridgeScript: YUSHANG_BRIDGE_SCRIPT,
    },
  })
}

export function apply(ctx, config) {
  const options = yushangOptions(config)
  const pool = new YushangLedgerPool(options, ctx.logger)
  const status = { routes: false, bridge: null, rpc: null, lastError: null, selfTest: null, workspaces: {} }
  const publish = () => yushangWriteReadiness({
    ariSource: options.ariSource,
    fallbackWorkspace: options.fallbackWorkspace,
    dbOverride: options.dbOverride || null,
    routes: status.routes,
    bridge: status.bridge,
    rpc: status.rpc,
    lastError: status.lastError,
    selfTest: status.selfTest,
    lastTool: status.lastTool ?? null,
    promptLine: typeof promptState === 'object' && promptState !== null ? promptState.line : '',
    eventStreams: sinks.size,
    workspaces: status.workspaces,
    liveBridges: pool.paths(),
  })
  const note = (scope, value) => {
    if (!scope || typeof scope.workspace !== 'string') return
    const ledger = value && typeof value === 'object' && value.ledger ? value.ledger : null
    status.workspaces[scope.workspace] = {
      workspace: scope.workspace,
      ledger: ledger ? ledger.db : null,
      source: ledger ? ledger.source : null,
      at: new Date().toISOString(),
    }
  }
  const hooks = {
    ok: (op, scope, value) => {
      status.rpc = { op, at: new Date().toISOString(), ok: true, workspace: scope?.workspace ?? null }
      status.lastError = null
      note(scope, value)
      publish()
    },
    fail: (op, code, message, scope) => {
      status.rpc = { op, at: new Date().toISOString(), ok: false, workspace: scope?.workspace ?? null }
      status.lastError = { code, message }
      note(scope, null)
      publish()
    },
  }
  // 热度账：每个会话当前第几轮、每个枝最后一次被插件工具动过是第几轮。
  const heat = new Map()
  // 任意会话（含子代理）最近碰过的枝：nodeId -> 时间戳。并发协作时父面板靠它看见别人在干活。
  const recent = new Map()
  const markRecent = (nodeId) => {
    if (nodeId === '') return
    recent.set(nodeId, Date.now())
    if (recent.size > 800) {
      const cutoff = Date.now() - YUSHANG_RECENT_MS
      for (const [key, at] of recent) if (at < cutoff) recent.delete(key)
    }
  }
  const sinks = new Set()
  const broadcast = (payload) => {
    if (sinks.size === 0) return
    const chunk = 'data: ' + JSON.stringify(payload) + '\n\n'
    for (const sink of sinks) sink.send(chunk)
  }
  const heatOf = (sessionId) => {
    let state = heat.get(sessionId)
    if (state === undefined) {
      state = { turn: 0, last: new Map() }
      heat.set(sessionId, state)
    }
    return state
  }

  const host = { ctx, pool, options, hooks, heat, recent, broadcast, onSnapshot: null }

  // 把账本状态推进系统提示词：工具"可用"不会让人用，进提示词才会。
  const promptState = { line: '' }
  host.onSnapshot = (value) => {
    if (value === null || typeof value !== 'object' || Array.isArray(value.nodes) === false) return
    const counts = value.counts || {}
    const activeIds = (value.active || []).map((node) => node.id)
    const ledgerPath = value.ledger && value.ledger.db ? value.ledger.db : ''
    promptState.line = [
      '[账本 · ariadne]',
      'workspace: ' + (value.workspace || ''),
      'ledger: ' + ledgerPath +
        ' · ACTIVE ' + (counts.active || 0) + (activeIds.length > 0 ? ' (' + activeIds.join(', ') + ')' : '') +
        ' · NEXT ' + (value.next || []).length +
        ' · BLOCKED ' + (counts.blocked || 0) +
        ' · INBOX ' + ((value.inbox && value.inbox.count) || 0),
      '口径：动手前先 ari_working_set（它就是这一轮的上下文边界）；用户提出的要求用 ari_add_node(origin="user") 入账（面板标紫 ◆）；' +
        '要并行就 ari_claim / ari_release（active 可以多条）；做完用 ari_resolve_node 带 evidence，verified 没证据不成立。',
    ].join('\n')
  }
  ctx.inject(['systemPrompt'], (scope) => {
    const service = scope.get('systemPrompt')
    if (service === undefined || typeof service.section !== 'function') return
    let order = 900
    try {
      const base = service.getSectionOrder('DEPLOYMENT_PERSONA_SUFFIX')
      if (Number.isFinite(base)) order = base + 60
    } catch {
      /* 没有这个锚点就用默认值 */
    }
    scope.effect(() => service.section({
      name: 'ariadne:ledger',
      order,
      text: () => promptState.line,
      interpolate: false,
    }), 'ariadne: prompt section')
  })

  ctx.effect(() => ctx.on('session/event', (session, event) => {
    const sessionId = String(session?.id ?? '')
    if (sessionId === '') return
    if (event.type === 'turn/start') {
      heatOf(sessionId).turn = Number(event.data?.turn ?? 0)
      return
    }
    if (event.type !== 'tool/call') return
    const tool = String(event.data?.name ?? '')
    if (YUSHANG_TOOL_PATTERN.test(tool) === false) return
    const nodeId = yushangNodeIdFromArgs(event.data?.arguments)
    const turn = Number(event.data?.turn ?? 0)
    const state = heatOf(sessionId)
    if (turn > state.turn) state.turn = turn
    if (nodeId !== '') {
      state.last.set(nodeId, turn)
      markRecent(nodeId)
      if (state.last.size > 500) {
        const oldest = state.last.keys().next()
        if (oldest.done !== true) state.last.delete(oldest.value)
      }
    }
    broadcast({ type: 'tool', sessionId, tool, nodeId, turn })
    status.lastTool = { tool, nodeId, turn, sessionId, at: new Date().toISOString() }
    publish()
  }), 'ariadne: tool activity feed')

  ctx.effect(() => () => {
    for (const sink of sinks) sink.close()
    sinks.clear()
  }, 'ariadne: event streams')

  const probe = () => {
    const scope = yushangResolveWorkspace(ctx, '', options)
    if (scope.workspaceExists === false) {
      status.bridge = { ok: null, reason: 'workspace missing', workspace: scope.workspace }
      publish()
      return
    }
    pool.for(scope.workspace).call('ping', {}).then((value) => {
      status.bridge = {
        ok: true,
        version: value?.bridgeVersion ?? 'unknown',
        workspace: scope.workspace,
        ledger: value?.ledger ?? null,
      }
      note(scope, value)
    }).catch((error) => {
      status.bridge = { ok: false, code: error?.code ?? 'error', message: error?.message ?? String(error) }
    }).finally(publish)
  }

  // 启动自检：用同一个 RPC 处理函数跑一次 snapshot，证明 RPC 处理器 + 桥 + 账本能出数据，
  // 不需要浏览器凭据。结果写进就绪文件，界面出问题时先看这里。
  const selfTest = async () => {
    try {
      const request = new Request('http://ariadne.invalid/api/ariadne/rpc', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ op: 'snapshot', args: { limit: 6 } }),
      })
      const response = await yushangRpc(request, host)
      let payload = null
      try {
        payload = await response.json()
      } catch {
        payload = null
      }
      const value = payload !== null && payload.ok === true ? payload.value : null
      status.selfTest = {
        at: new Date().toISOString(),
        httpStatus: response.status,
        ok: value !== null,
        workspace: value?.workspace ?? null,
        ledger: value?.ledger ?? null,
        nodes: value === null ? 0 : (value.nodes || []).length,
        next: value === null ? 0 : (value.next || []).length,
        counts: value === null ? null : value.counts,
      }
    } catch (error) {
      status.selfTest = { at: new Date().toISOString(), ok: false, error: error?.message ?? String(error) }
    }
    publish()
  }

  publish()
  ctx.effect(() => () => pool.dispose(), 'ariadne: ledger bridges')

  ctx.inject(['connection'], (scope) => {
    const connection = scope.get('connection')
    const register = connection?.fetch?.register
    if (typeof register !== 'function') {
      ctx.logger.warn('ariadne: connection.fetch is unavailable; the Ariadne route stays unregistered')
      publish()
      return
    }
    scope.effect(() => register({
      path: '/api/ariadne/rpc',
      methods: ['POST'],
      requestBody: 'buffered',
      fetch: (request) => yushangRpc(request, host),
    }), 'ariadne: rpc route')
    scope.effect(() => register({
      path: '/api/ariadne/health',
      methods: ['GET'],
      requestBody: 'buffered',
      fetch: () => yushangHealth(pool, options),
    }), 'ariadne: health route')
    scope.effect(() => register({
      path: '/api/ariadne/events',
      methods: ['GET'],
      requestBody: 'buffered',
      fetch: (request) => yushangEventStream(request, sinks),
    }), 'ariadne: events route')
    status.routes = true
    publish()
    probe()
    selfTest()
  })

  ctx.logger.info(`ariadne: ready (ari=${options.ariSource}, ledger=<由 ari.core 按工作区解析>)`)
}
