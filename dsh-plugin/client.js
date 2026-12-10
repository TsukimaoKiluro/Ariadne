/**
 * Ariadne 问题账本 —— DSH 网页半（右栏标签页，纯命令终端）。
 *
 * 没有按钮、没有可点的行：所有操作都从底部命令行走。
 * 数据只从 POST /api/ariadne/rpc 来，这里不碰数据库，也不做状态机。
 */

window.__ModuleLoader__.load({
  id: 'dsh-ariadne',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const NS = 'ariadne'
    const TAB_ID = 'ariadne'

    const GLYPH = {
      proposed: '◇',
      open: '○',
      active: '●',
      blocked: '⊘',
      resolved: '◐',
      verified: '✓',
      archived: '·',
      merged: '⇥',
    }

    const STATUS_TONE = {
      active: 'ok',
      verified: 'ok',
      blocked: 'err',
      proposed: 'magenta',
      resolved: 'warn',
      merged: 'magenta',
      archived: 'dim',
      open: 'text',
    }

    const GIT_MARK = { committed: '✓', modified: '~', untracked: '·' }
    const GIT_TONE = { committed: 'ok', modified: 'warn', untracked: 'dim' }
    const GIT_LABEL = { committed: '已提交', modified: '提交后改过', untracked: '从未提交' }

    // 树上用的 git 轨迹徽标。只有"异常"才给底色，最常见的"未纳入 git"用灰字虚一点，
    // 否则一屏五十个紫块，读不下去。
    //   ✔ 与 HEAD 一致（绿）  ± 与 HEAD 不一致（橙）  + 未纳入 git（灰，无底）
    //   ⚠ 账本冲突（红）      → 合并去向（灰）
    const GIT_BADGE = {
      committed: { text: '✔', background: 'rgba(78, 201, 122, 0.16)', color: '#4ec97a' },
      modified: { text: '±', background: 'rgba(229, 192, 123, 0.18)', color: '#e5c07b' },
      untracked: { text: '+', background: 'transparent', color: '#5c6773' },
      conflict: { text: '⚠', background: 'rgba(224, 108, 117, 0.20)', color: '#e06c75' },
      merged: { text: '→', background: 'transparent', color: '#7d8590' },
    }

    const BADGE_STYLE = {
      padding: '0 3px',
      borderRadius: '2px',
      fontSize: '10.5px',
      lineHeight: '1.35',
      marginLeft: '6px',
    }

    function badgeSpan(key, text, extra) {
      const badge = GIT_BADGE[key]
      return h('span', {
        style: {
          ...BADGE_STYLE,
          background: badge.background,
          color: badge.color,
        },
      }, text === undefined ? badge.text : text, extra === undefined ? '' : extra)
    }

    function gitBadgeSegments(node, gitInfo) {
      const segments = []
      const repo = gitInfo !== null && gitInfo !== undefined && gitInfo.repo === true
      if (repo && gitInfo.conflict === true && node.git !== 'committed') {
        segments.push({ t: GIT_BADGE.conflict.text, tone: 'text', style: { ...BADGE_STYLE, background: GIT_BADGE.conflict.background, color: GIT_BADGE.conflict.color } })
      } else if (repo && node.git && GIT_BADGE[node.git]) {
        const badge = GIT_BADGE[node.git]
        segments.push({ t: badge.text, tone: 'text', style: { ...BADGE_STYLE, background: badge.background, color: badge.color } })
      }
      if (node.mergedInto) {
        const badge = GIT_BADGE.merged
        segments.push({ t: badge.text + node.mergedInto, tone: 'text', style: { ...BADGE_STYLE, background: badge.background, color: badge.color } })
      }
      return segments
    }

    const HEAT_GREEN = [78, 201, 122]
    const HEAT_GRAY = [107, 116, 128]

    /** 热度 1 = 本轮动过（绿），0 = 五轮开外（灰），中间线性过渡。
     *  带一点点 gamma：刚凉下来时还留着暖色，快到底时才明显发灰，
     *  比纯线性更像"褪色"而不是"换色"。 */
    function heatColor(heat) {
      const value = Math.max(0, Math.min(1, typeof heat === 'number' ? heat : 0))
      const eased = Math.pow(value, 0.8)
      const blend = (green, gray) => Math.round(green + (gray - green) * (1 - eased))
      return 'rgb(' + blend(HEAT_GREEN[0], HEAT_GRAY[0]) + ',' +
        blend(HEAT_GREEN[1], HEAT_GRAY[1]) + ',' +
        blend(HEAT_GREEN[2], HEAT_GRAY[2]) + ')'
    }

    // 热度不是跳变：Host 每轮给一个目标值，这里按时间把显示值缓动过去。
    // 所以某条枝从"本轮"变"五轮前"时，圆点是滑过去的，不是绿一下变灰。
    const HEAT_EASE_MS = 260
    const heatAnim = new Map()
    const raf = typeof requestAnimationFrame === 'function'
      ? (fn) => requestAnimationFrame(fn)
      : (fn) => setTimeout(() => fn(Date.now()), 16)
    const caf = typeof cancelAnimationFrame === 'function'
      ? (handle) => cancelAnimationFrame(handle)
      : (handle) => clearTimeout(handle)

    function heatTarget(node) {
      return Math.max(0, Math.min(1, typeof node.heat === 'number' ? node.heat : 0))
    }

    function heatShown(node) {
      const entry = heatAnim.get(node.id)
      return entry ? entry.shown : heatTarget(node)
    }

    /** 第一次出现就直接用目标值，避免加载瞬间全体从 0 淡上来。 */
    function heatSync(nodes) {
      const seen = new Set()
      for (const node of nodes) {
        if (!node || !node.id) continue
        seen.add(node.id)
        const target = heatTarget(node)
        const entry = heatAnim.get(node.id)
        if (entry) entry.target = target
        else heatAnim.set(node.id, { shown: target, target })
      }
      for (const id of Array.from(heatAnim.keys())) {
        if (!seen.has(id)) heatAnim.delete(id)
      }
    }

    /** 推进一帧；返回 true 表示还有差值没走完，需要继续渲染。 */
    function heatStep(deltaMs) {
      const k = 1 - Math.exp(-Math.max(1, deltaMs) / HEAT_EASE_MS)
      let moving = false
      for (const entry of heatAnim.values()) {
        const gap = entry.target - entry.shown
        if (Math.abs(gap) < 0.004) {
          entry.shown = entry.target
          continue
        }
        entry.shown += gap * k
        moving = true
      }
      return moving
    }

    function heatLabel(node) {
      if (typeof node.lastTurn !== 'number') return '未参与'
      if (node.turnDelta === 0) return '本轮'
      return node.turnDelta + ' 轮前'
    }

    const BANNER = [
      '█▀▀█ █▀▀▄ ▀█▀ █▀▀█ █▀▀▄ █▄ █ █▀▀▀',
      '█▄▄█ █▄▄▀  █  █▀▀█ █  █ █ ▀█ █▀▀ ',
      '▀  ▀ ▀  ▀ ▀▀▀ ▀  ▀ ▀▀▀  ▀  ▀ ▀▀▀▀',
    ].join('\n')

    const zh = {
      'title': '问题账本',
      'guide.description': '当前工作区的问题树、工作集与剪枝历史（命令行操作）',
      'lead': '只修 ACTIVE 一件，其余登记不展开。',
      'hint': '输入 help 看命令；alt+方向键平移上方看板。',
      'section.work': '工作集',
      'section.tree': '因果树',
      'section.activity': '最近事件',
      'label.active': 'ACTIVE',
      'label.next': 'NEXT',
      'label.blocked': 'BLOCKED',
      'label.proposed': '待确认',
      'label.inbox': 'INBOX',
      'empty.active': '没有 ACTIVE。用 work <id> 选一个。',
      'empty.next': '没有可动的 NEXT。',
      'help.title': '命令',
      'help.1': 'help                          这些说明',
      'help.2': 'ls [live] · tree [live]       回看板；默认含归档（灰字删除线），live 只看活的',
      'help.3': 'show <id>                     节点详情（含 git 状态）',
      'help.4': 'work <id>                     设为当前 ACTIVE（排他：其它 active 降回 open）',
      'help.5': 'claim <id> / release <id>     并入 / 释放 active——可多条并存（子代理并行）',
      'help.6': 'accept <id>                   确认 proposed 候选',
      'help.7': 'resolve <id> <说明>            标记 resolved',
      'help.8': 'verify <id> <说明与证据>       标记 verified（证据必填）',
      'help.9': 'prune <id> archive|defer|merge <理由> [--into <id>] [--force]',
      'help.10': 'restore <id>                 撤销归档 / 休眠 / 合并',
      'help.11': 'pull <id>                    INBOX 拉进工作集',
      'help.12': 'add <标题>                    新建节点',
      'help.13': 'git                          git 三态汇总',
      'help.14': 'refresh                      重新读账本',
      'help.15': 'clear                        清屏（Ctrl+L 同）',
      'help.16': 'alt+↑↓ · alt+←→             上下 / 左右平移上方看板',
      'help.17': 'who [id]                      溯源：哪个模型什么时候动了哪条枝（面板平时不显示）',
      'help.18': '（自动）插件工具一被调用就刷新；○ 颜色=热度，绿=本轮，随轮数逐轮变暗，≥8 轮变灰',
      'help.19': '只在叶里工作：work/claim 的目标若还有活的子节点会被直接拒绝；先定归属的根，add 出一个叶再 claim',
      'help.20': 'file <id> <path>            把节点关联到文件（存 sha+blob+锚点，路径只是提示）',
      'help.21': 'files [id]                  看关联与状态：ok / modified / moved / missing',
      'help.22': 'check                       体检：改名自动跟，删除标 missing 但链接不丢',
      'help.23': 'lease <path>                申请文件/目录租约（写前必须；60s 没动静自动释放）',
      'help.24': 'unlease <path> [--force]    释放自己的租约（写完就放，不用等过期）；别人的要 --force',
      'git.none': '这个工作区不在 git 仓库里。',
      'git.untrackedLedger': '账本文件没有被 git 跟踪，所有节点算未提交。',
      'cmd.unknown': '没有这个命令：',
      'cmd.missingId': '缺节点 id。',
      'cmd.missingText': '缺说明文字。',
      'cmd.working': '…',
      'cmd.done': '完成',
    }

    const en = {
      'title': 'Issue ledger',
      'guide.description': 'Cause tree, working set and prune history of this workspace (command line)',
      'lead': 'Fix only the ACTIVE item; keep everything else registered.',
      'hint': 'Type help; alt+arrows pan the board above.',
      'section.work': 'Working set',
      'section.tree': 'Cause tree',
      'section.activity': 'Recent events',
      'label.active': 'ACTIVE',
      'label.next': 'NEXT',
      'label.blocked': 'BLOCKED',
      'label.proposed': 'Proposed',
      'label.inbox': 'INBOX',
      'empty.active': 'No ACTIVE item. Pick one with work <id>.',
      'empty.next': 'Nothing is ready to move.',
      'help.title': 'Commands',
      'help.1': 'help                          this text',
      'help.2': 'ls [all] · tree [all]         redraw the board; all includes archive and INBOX',
      'help.3': 'show <id>                     node detail including git state',
      'help.4': 'work <id>                     make it THE active item (exclusive)',
      'help.5': 'claim <id> / release <id>     add / drop an active item; many may coexist (parallel agents)',
      'help.6': 'accept <id>                   accept a proposed candidate',
      'help.7': 'resolve <id> <text>           mark resolved',
      'help.8': 'verify <id> <text + evidence> mark verified; evidence is required',
      'help.9': 'prune <id> archive|defer|merge <reason> [--into <id>] [--force]',
      'help.10': 'restore <id>                 undo archive / defer / merge',
      'help.11': 'pull <id>                    move an INBOX item into the working set',
      'help.12': 'add <title>                   add a node',
      'help.13': 'git                          git three-state summary',
      'help.14': 'refresh                      re-read the ledger',
      'help.15': 'clear                        clear the screen (Ctrl+L)',
      'help.16': 'alt+↑↓ · alt+←→             pan the board above',
      'help.17': 'who [id]                      provenance: which model touched which branch, and when',
      'help.18': 'auto: refresh on every ariadne tool call; ○ colour is heat: green this turn, dimming each turn, gray after 8',
      'help.19': 'leaves only: work/claim is refused while the node still has live children - find the root, add a leaf, then claim it',
      'help.20': 'file <id> <path>            link a node to a file (sha+blob+anchor; path is only a hint)',
      'help.21': 'files [id]                  linked files and state: ok / modified / moved / missing',
      'help.22': 'check                       re-resolve links: renames followed, deletions marked but kept',
      'git.none': 'This workspace is not inside a git repository.',
      'git.untrackedLedger': 'The ledger file is not tracked by git, so every node counts as uncommitted.',
      'cmd.unknown': 'unknown command: ',
      'cmd.missingId': 'missing node id.',
      'cmd.missingText': 'missing text.',
      'cmd.working': '…',
      'cmd.done': 'done',
    }

    const CSS = `
.ari-root {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #0b0f14;
  color: #c9d1d9;
  font-family: ui-monospace, 'Cascadia Mono', 'JetBrains Mono', 'Sarasa Mono SC', Consolas, 'Courier New', monospace;
  font-size: 12px;
  line-height: 1.5;
}
.ari-head { padding: 10px 12px 6px; border-bottom: 1px solid #1e2a36; flex: 0 0 auto; }
.ari-banner {
  margin: 0 0 6px;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1.06;
  color: #56b6c2;
  white-space: pre;
  overflow: hidden;
  text-shadow: 0 0 12px rgba(86, 182, 194, 0.28);
}
.ari-meta { font-size: 10.5px; color: #7d8590; word-break: break-all; }
.ari-meta b { color: #c9d1d9; font-weight: 600; }
.ari-out { flex: 0 1 auto; max-height: 50%; min-height: 0; overflow: auto; padding: 6px 12px 8px; border-top: 1px dashed #1e2a36; white-space: pre; }
.ari-board { flex: 1 1 auto; min-height: 0; overflow: auto; padding: 8px 12px 10px; white-space: pre; }
.ari-board::-webkit-scrollbar, .ari-out::-webkit-scrollbar { width: 8px; height: 8px; }
.ari-board::-webkit-scrollbar-thumb, .ari-out::-webkit-scrollbar-thumb { background: #22303f; border-radius: 4px; }
.ari-board::-webkit-scrollbar-corner, .ari-out::-webkit-scrollbar-corner { background: transparent; }
.ari-line { white-space: pre-wrap; word-break: break-word; }
.ari-board .ari-line { white-space: pre; word-break: normal; }
.t-text { color: #c9d1d9; }
.t-dim { color: #7d8590; }
.t-ok { color: #4ec97a; }
.t-err { color: #e06c75; }
.t-warn { color: #e5c07b; }
.t-magenta { color: #c678dd; }
.t-accent { color: #56b6c2; }
.t-id { color: #61afef; }
.ari-sec { margin: 10px 0 3px; color: #56b6c2; letter-spacing: 0.12em; }
.ari-legend { color: #7d8590; font-size: 10.5px; margin: 2px 0 6px; line-height: 1.8; white-space: pre-wrap !important; }
.ari-legend > span { vertical-align: baseline; }
.ari-sec:first-child { margin-top: 0; }
.ari-foot {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-top: 1px solid #1e2a36;
  background: #0e131a;
}
.ari-prompt { color: #56b6c2; flex: 0 0 auto; user-select: none; }
.ari-cmd {
  flex: 1 1 auto;
  min-width: 0;
  background: transparent;
  border: 0;
  outline: none;
  color: #c9d1d9;
  font: inherit;
  caret-color: #56b6c2;
}
.ari-cmd::placeholder { color: #4b5563; }
.ari-busy { color: #e5c07b; flex: 0 0 auto; font-size: 10.5px; }
`

    async function rpc(op, args, sessionId) {
      const response = await fetch('/api/ariadne/rpc', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          op,
          sessionId: typeof sessionId === 'string' ? sessionId : '',
          args: args && typeof args === 'object' ? args : {},
        }),
      })
      let payload = null
      try {
        payload = await response.json()
      } catch (error) {
        payload = null
      }
      if (payload !== null && payload.ok === true) return payload.value
      const failure = payload && typeof payload.error === 'object' && payload.error !== null ? payload.error : {}
      const message = typeof failure.message === 'string' && failure.message !== ''
        ? failure.message
        : 'HTTP ' + response.status
      const error = new Error(message)
      error.code = typeof failure.code === 'string' ? failure.code : 'rpc-failed'
      throw error
    }

    function text(t, key) {
      const value = t(key)
      return typeof value === 'string' && value !== '' ? value : key
    }

    function TabIcon(props) {
      const size = typeof props.size === 'number' && props.size > 0 ? props.size : 18
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 36 36',
        fill: 'none',
        'aria-hidden': true,
        style: { display: 'block', opacity: 0.9 },
      },
        h('path', { d: 'M18 30.5 V17.6', stroke: 'currentColor', strokeWidth: 2.8, strokeLinecap: 'round' }),
        h('path', { d: 'M18 23.4 C14.6 22.1 12.1 19.2 11.5 14.9', stroke: 'currentColor', strokeWidth: 2.5, strokeLinecap: 'round' }),
        h('path', { d: 'M18 20.2 C21 19.1 23.1 16.9 24.2 13.8', stroke: 'currentColor', strokeWidth: 2.5, strokeLinecap: 'round' }),
        h('circle', { cx: 11.4, cy: 13.4, r: 2.7, fill: 'currentColor' }),
        h('circle', { cx: 24.6, cy: 12.4, r: 2.7, fill: '#e5c07b' }),
      )
    }

    /** 一个节点的树行：字形按热度上色，正在工作的节点标题带底色，标题后跟 git 轨迹。 */
    // 已归档 / 已并入的枝：编号转灰但不划线，只有标题文字加删除线。
    // 数字上划线只让 id 变难读，划线留给"这件事被划掉了"这个语义。
    // 恢复用 restore，取消归档会立刻变回正常颜色。
    const OBSOLETE_DIM = { color: '#5c6773' }
    const OBSOLETE_TEXT = { color: '#5c6773', textDecoration: 'line-through' }

    function nodeSegments(node, prefix, gitInfo) {
      const segments = []
      const obsolete = node.status === 'archived' || node.status === 'merged'
      const dim = (style) => (obsolete ? { ...(style || {}), ...OBSOLETE_DIM } : style)
      if (prefix) segments.push({ t: prefix, tone: 'dim', style: dim() })
      const heat = heatShown(node)
      const heatTone = node.status === 'open' || node.status === 'proposed' || node.status === 'blocked'
      segments.push({
        t: GLYPH[node.status] || '?',
        tone: obsolete ? 'dim' : (heatTone ? 'text' : (STATUS_TONE[node.status] || 'text')),
        style: dim(heatTone ? { color: heatColor(heat) } : undefined),
      })
      segments.push({ t: ' ' + node.id, tone: obsolete ? 'dim' : 'id', style: dim() })
      // 用户提出的要求：紫色 ◆，和 AI 自己发现的问题分开看
      if (node.source === 'user') {
        segments.push({ t: ' ◆', tone: 'text', style: dim({ color: '#c678dd' }) })
      }
      // 活跃底色：active 可以同时有多条（子代理并行），最近被任何人碰过的更亮一档。
      const touched = node.working === true || node.recent === true
      const activeBg = node.status === 'active'
        ? (touched ? 'rgba(78, 201, 122, 0.34)' : 'rgba(78, 201, 122, 0.18)')
        : (node.working ? 'rgba(78, 201, 122, 0.26)' : (node.recent ? 'rgba(78, 201, 122, 0.14)' : undefined))
      segments.push({
        t: ' ' + node.title,
        tone: obsolete ? 'dim' : 'text',
        style: obsolete
          ? OBSOLETE_TEXT
          : (activeBg ? { background: activeBg, borderRadius: '2px' } : undefined),
      })
      segments.push({ t: '  ' + node.severity, tone: 'dim', style: dim() })
      for (const badge of gitBadgeSegments(node, gitInfo)) segments.push(obsolete ? { ...badge, style: dim(badge.style) } : badge)
      return segments
    }

    function forestOf(nodes, showArchive) {
      const present = new Set(nodes.map((node) => node.id))
      const byParent = new Map()
      for (const node of nodes) {
        const parent = node.parentId && present.has(node.parentId) ? node.parentId : ''
        if (byParent.has(parent) === false) byParent.set(parent, [])
        byParent.get(parent).push(node)
      }
      const rank = { high: 0, med: 1, low: 2 }
      for (const list of byParent.values()) {
        list.sort((left, right) => {
          const delta = (rank[left.severity] ?? 3) - (rank[right.severity] ?? 3)
          return delta !== 0 ? delta : left.id.localeCompare(right.id)
        })
      }
      const visible = (node) => showArchive === true
        || (node.status !== 'archived' && node.status !== 'merged' && node.parked !== 1)
      const forest = []
      for (const root of byParent.get('') || []) {
        if (visible(root) === false) continue
        const rows = []
        const walk = (list, prefix) => {
          const shown = list.filter(visible)
          shown.forEach((node, index) => {
            const last = index === shown.length - 1
            rows.push({ node, prefix: prefix + (last ? '└─ ' : '├─ ') })
            walk(byParent.get(node.id) || [], prefix + (last ? '   ' : '│  '))
          })
        }
        walk(byParent.get(root.id) || [], '')
        forest.push({ root, rows })
      }
      return forest
    }

    function LedgerTab(props) {
      const t = props.t
      const sessionId = typeof props.sessionId === 'string' ? props.sessionId : ''
      const [snapshot, setSnapshot] = React.useState(null)
      const [log, setLog] = React.useState([])
      const [input, setInput] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      const [history, setHistory] = React.useState([])
      const [historyAt, setHistoryAt] = React.useState(-1)
      const [showArchive, setShowArchive] = React.useState(true)
      const [heatTick, setHeatTick] = React.useState(0)
      const inputRef = React.useRef(null)
      const outRef = React.useRef(null)
      const modelRef = React.useRef('')
      const boardRef = React.useRef(null)

      const print = React.useCallback((tone, value) => {
        const body = typeof value === 'string' ? value : String(value === undefined ? '' : value)
        setLog((current) => current.concat([{ tone, text: body }]).slice(-400))
      }, [])

      const load = React.useCallback(async () => {
        try {
          const value = await rpc('snapshot', { limit: 6 }, sessionId)
          setSnapshot(value)
          modelRef.current = value && value.heat && value.heat.model ? value.heat.model : ''
        } catch (failure) {
          print('err', 'ERR ' + failure.message)
        }
      }, [print, sessionId])

      React.useEffect(() => {
        setSnapshot(null)
        setLog([])
        load()
      }, [load])

      React.useEffect(() => {
        const node = outRef.current
        if (node) node.scrollTop = node.scrollHeight
      }, [log, snapshot, showArchive, busy])

      // 热度缓动：snapshot 一到就把所有节点对齐到新的目标值，然后逐帧滑过去。
      React.useEffect(() => {
        const nodes = (snapshot && Array.isArray(snapshot.nodes)) ? snapshot.nodes : []
        heatSync(nodes)
        let frame = null
        let last = 0
        const run = (stamp) => {
          const deltaMs = last === 0 ? 16 : stamp - last
          last = stamp
          const moving = heatStep(deltaMs)
          setHeatTick((value) => value + 1)
          frame = moving ? raf(run) : null
        }
        frame = raf(run)
        return () => {
          if (frame !== null) caf(frame)
        }
      }, [snapshot])

      // 实时刷新：插件工具一被调用（session/event 里的 tool/call），Host 就推一条；
      // 面板收到就重读一次账本。流断了退回 5s 轮询。
      React.useEffect(() => {
        let source = null
        let poll = null
        const startPoll = () => {
          if (poll !== null) return
          poll = setInterval(() => load(), 5000)
        }
        try {
          source = new EventSource('/api/ariadne/events')
          source.onmessage = (message) => {
            try {
              const payload = JSON.parse(message.data)
              if (payload !== null && (payload.type === 'tool' || payload.type === 'rpc')) load()
            } catch (error) {
              /* heartbeat or a shape we ignore */
            }
          }
          source.onerror = () => startPoll()
          source.onopen = () => {
            if (poll !== null) {
              clearInterval(poll)
              poll = null
            }
          }
        } catch (error) {
          startPoll()
        }
        return () => {
          if (source !== null) source.close()
          if (poll !== null) clearInterval(poll)
        }
      }, [load])

      const act = React.useCallback(async (payload) => {
        setBusy(true)
        try {
          const result = await rpc('act', { ...payload, model: modelRef.current }, sessionId)
          print('ok', '✓ ' + (typeof result.message === 'string' ? result.message : text(t, 'cmd.done')))
        } catch (failure) {
          print('err', 'ERR ' + failure.message)
        } finally {
          setBusy(false)
          await load()
        }
      }, [load, print, sessionId, t])

      const showNode = React.useCallback(async (id) => {
        try {
          const node = await rpc('node', { id }, sessionId)
          print('accent', node.id + '  ' + node.title)
          print('dim', 'type=' + node.type + ' status=' + node.status + ' severity=' + node.severity +
            (node.parked === 1 ? ' parked' : ''))
          if (node.path) print('dim', 'path  ' + node.path)
          if (typeof node.heat === 'number') {
            print(node.working ? 'ok' : 'dim',
              'heat  ' + heatLabel(node) + (node.working ? '  ← AI 正在这个枝上' : ''))
          }
          if (node.git) {
            const git = snapshot && snapshot.git ? snapshot.git : {}
            const where = git.repo ? (git.branch + '@' + (git.head || '?')) : ''
            print(GIT_TONE[node.git] || 'dim', 'git   ' + (GIT_LABEL[node.git] || node.git) + (where ? '  (' + where + ')' : ''))
          }
          if (node.acceptance) print('text', 'acc   ' + node.acceptance)
          if (node.invariants) print('text', 'inv   ' + node.invariants)
          if (node.detail) print('text', 'note  ' + node.detail)
          if (node.evidence) print('text', 'evid  ' + node.evidence)
          if (node.resolution) print('text', 'res   ' + node.resolution)
          if ((node.blockers || []).length) {
            print('warn', 'blocked by  ' + node.blockers.map((item) => item.id + '(' + item.status + ')').join(', '))
          }
          if ((node.children || []).length) {
            print('dim', 'children    ' + node.children.map((item) => item.id + '(' + item.status + ')').join(', '))
          }
          if ((node.edgesOut || []).length) {
            print('dim', 'out    ' + node.edgesOut.map((item) => item.kind + '→' + item.id).join('  '))
          }
          if ((node.edgesIn || []).length) {
            print('dim', 'in     ' + node.edgesIn.map((item) => item.kind + '←' + item.id).join('  '))
          }
          if ((node.history || []).length) {
            print('dim', 'history')
            node.history.slice(0, 8).forEach((item) => {
              print('dim', '  ' + item.ts + '  ' + item.action + '  ' + item.actor)
            })
          }
        } catch (failure) {
          print('err', 'ERR ' + failure.message)
        }
      }, [print, sessionId, snapshot])

      const printGit = React.useCallback((snap) => {
        const git = snap && snap.git ? snap.git : null
        if (git === null || git.repo !== true) {
          print('dim', text(t, 'git.none'))
          return
        }
        print('accent', 'repo   ' + git.root)
        print('text', 'head   ' + git.branch + '@' + (git.head || '?') + (git.subject ? '  ' + git.subject : ''))
        if (git.upstream) {
          print('text', 'track  ' + git.upstream + '  ⇡' + (git.ahead || 0) + ' ⇣' + (git.behind || 0))
        } else {
          print('dim', 'track  （没有 upstream，⇡⇣ 不可用）')
        }
        print('dim', 'ledger ' + (git.ledgerRel || '?') +
          '  tracked=' + (git.ledgerTracked ? 'yes' : 'no') +
          '  ±dirty=' + (git.ledgerDirty === null ? 'n/a' : (git.ledgerDirty ? 'yes' : 'no')) +
          (git.conflict ? '  ⚠conflict' : ''))
        if (git.ledgerTracked !== true) print('warn', text(t, 'git.untrackedLedger'))
        print('text', 'nodes  ' +
          '✔committed ' + git.committedCount +
          ' · pending ' + git.pendingCount)
        ;(snap.nodes || []).forEach((node) => {
          if (node.git && node.git !== 'committed') {
            const badge = GIT_BADGE[node.git] || GIT_BADGE.untracked
            print(GIT_TONE[node.git] || 'dim', '  ' + badge.text + ' ' + node.id + '  ' +
              (GIT_LABEL[node.git] || node.git) + '  ' + node.title)
          }
          if (node.mergedInto) {
            print('dim', '  ' + GIT_BADGE.merged.text + node.mergedInto + ' ' + node.id + '  已并入')
          }
        })
      }, [print, t])

      const run = React.useCallback(async (raw) => {
        const line = raw.trim()
        if (line === '') return
        setHistory((current) => current.concat([line]).slice(-100))
        setHistoryAt(-1)
        print('dim', '❯ ' + line)
        const parts = line.split(/\s+/)
        const name = parts[0].toLowerCase()
        const arg = (index) => (parts.length > index ? parts[index] : '')
        const rest = (from) => {
          const trimmed = line.trim()
          let index = 0
          for (let count = 0; count < from; count += 1) {
            while (index < trimmed.length && /\s/.test(trimmed[index])) index += 1
            while (index < trimmed.length && !/\s/.test(trimmed[index])) index += 1
          }
          return trimmed.slice(index).trim()
        }

        if (name === 'help' || name === '?') {
          print('accent', text(t, 'help.title'))
          for (let index = 1; index <= 24; index += 1) print('text', text(t, 'help.' + index))
          return
        }
        if (name === 'clear') {
          setLog([])
          return
        }
        if (name === 'ls' || name === 'tree' || name === 'board') {
          setShowArchive(arg(1).toLowerCase() !== 'live')
          setLog([])
          return
        }
        if (name === 'refresh' || name === 'reload') {
          await load()
          print('dim', '已重新读取账本')
          return
        }
        if (name === 'lease') {
          if (arg(1) === '') { print('err', '用法：lease <path>'); return }
          try {
            const result = await rpc('lease_acquire', { path: arg(1), model: modelRef.current, root: '' }, sessionId)
            print('ok', result.text)
            await load()
          } catch (failure) {
            print('err', '占用中：' + failure.message)
          }
          return
        }
        if (name === 'unlease') {
          if (arg(1) === '') { print('err', '用法：unlease <path> [--force]'); return }
          try {
            const result = await rpc('lease_release', { path: arg(1), model: modelRef.current, force: arg(2) === '--force', root: '' }, sessionId)
            print('ok', result.text)
            await load()
          } catch (failure) {
            print('err', 'ERR ' + failure.message)
          }
          return
        }
        if (name === 'file') {
          if (arg(1) === '' || arg(2) === '') { print('err', '用法：file <id> <path>'); return }
          try {
            const result = await rpc('link_file', { nodeId: arg(1), path: arg(2), root: '' }, sessionId)
            print('ok', result.text)
            await load()
          } catch (failure) {
            print('err', 'ERR ' + failure.message)
          }
          return
        }
        if (name === 'files') {
          try {
            const result = await rpc('files', { nodeId: arg(1) || '' }, sessionId)
            String(result.text || '').split('\n').forEach((line) => print(line.startsWith('==') ? 'accent' : 'text', line))
          } catch (failure) {
            print('err', 'ERR ' + failure.message)
          }
          return
        }
        if (name === 'check') {
          try {
            const result = await rpc('check_files', { root: '' }, sessionId)
            String(result.text || '').split('\n').forEach((line) => print(line.startsWith('==') || line.startsWith('n00') ? 'accent' : 'text', line))
            await load()
          } catch (failure) {
            print('err', 'ERR ' + failure.message)
          }
          return
        }
        if (name === 'who') {
          try {
            const result = await rpc('who', { node_id: arg(1) || '', limit: 30 }, sessionId)
            String(result.text || '').split('\n').forEach((line) => print(line.startsWith('==') ? 'accent' : 'text', line))
          } catch (failure) {
            print('err', 'ERR ' + failure.message)
          }
          return
        }
        if (name === 'git' || name === 'status') {
          try {
            const value = await rpc('snapshot', { limit: 6 }, sessionId)
            setSnapshot(value)
            printGit(value)
          } catch (failure) {
            print('err', 'ERR ' + failure.message)
          }
          return
        }
        if (name === 'show' || name === 'cat') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          await showNode(arg(1))
          return
        }
        if (name === 'work') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          await act({ action: 'open_work', id: arg(1) })
          return
        }
        if (name === 'claim') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          await act({ action: 'claim', id: arg(1) })
          return
        }
        if (name === 'release') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          await act({ action: 'release', id: arg(1) })
          return
        }
        if (name === 'accept') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          await act({ action: 'accept', id: arg(1) })
          return
        }
        if (name === 'resolve') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          const body = rest(2)
          if (body === '') { print('err', text(t, 'cmd.missingText')); return }
          await act({ action: 'resolve', id: arg(1), resolution: body })
          return
        }
        if (name === 'verify') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          const body = rest(2)
          if (body === '') { print('err', text(t, 'cmd.missingText')); return }
          await act({ action: 'resolve', id: arg(1), resolution: body, evidence: body, verified: true })
          return
        }
        if (name === 'prune') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          const action = arg(2).toLowerCase()
          if (['archive', 'defer', 'merge'].indexOf(action) === -1) {
            print('err', '用法：prune <id> archive|defer|merge <理由> [--into <id>] [--force]')
            return
          }
          let body = rest(3)
          let target = ''
          let force = false
          const intoAt = body.indexOf('--into')
          if (intoAt >= 0) {
            const after = body.slice(intoAt + 6).trim().split(/\s+/)
            target = after[0] || ''
            body = (body.slice(0, intoAt) + ' ' + after.slice(1).join(' ')).trim()
          }
          if (body.indexOf('--force') >= 0) {
            force = true
            body = body.replace('--force', '').trim()
          }
          if (body === '') { print('err', text(t, 'cmd.missingText')); return }
          await act({ action: 'prune', id: arg(1), pruneAction: action, reason: body, mergedInto: target, force })
          return
        }
        if (name === 'restore') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          await act({ action: 'restore', id: arg(1) })
          return
        }
        if (name === 'pull') {
          if (arg(1) === '') { print('err', text(t, 'cmd.missingId')); return }
          await act({ action: 'adopt_pull', id: arg(1) })
          return
        }
        if (name === 'add') {
          const title = rest(1)
          if (title === '') { print('err', text(t, 'cmd.missingText')); return }
          await act({ action: 'add_node', title })
          return
        }
        print('err', text(t, 'cmd.unknown') + name)
      }, [act, load, print, showNode, t])

      // 打开标签时把光标放进命令行；之后不再抢焦点，免得打断对话输入。
      React.useEffect(() => {
        const element = inputRef.current
        if (element) element.focus()
      }, [])

      const snapshotGit = snapshot && snapshot.git ? snapshot.git : null
      const heat = snapshot && snapshot.heat ? snapshot.heat : null
      const heatLine = heat === null
        ? ''
        : (heat.workingNode
          ? 'ai ● ' + heat.workingNode + '   turn ' + heat.turn
          : 'ai · idle   turn ' + heat.turn)
      const ledger = snapshot && snapshot.ledger ? snapshot.ledger : {}
      const gitLine = snapshotGit === null
        ? ''
        : (snapshotGit.repo
          ? 'git ' + snapshotGit.branch + '@' + (snapshotGit.head || '?') +
            (snapshotGit.upstream
              ? ' → ' + snapshotGit.upstream +
                (snapshotGit.ahead ? ' ⇡' + snapshotGit.ahead : '') +
                (snapshotGit.behind ? ' ⇣' + snapshotGit.behind : '')
              : '') +
            '  committed ' + snapshotGit.committedCount + '/' + (snapshotGit.committedCount + snapshotGit.pendingCount) +
            (snapshotGit.ledgerDirty ? '  ±dirty' : '') +
            (snapshotGit.conflict ? '  ⚠conflict' : '')
          : 'git 不在仓库里')

      const head = h('div', { className: 'ari-head' },
        h('pre', { className: 'ari-banner', 'aria-hidden': true }, BANNER),
        h('div', { className: 'ari-meta' },
          h('b', null, text(t, 'title')),
          (typeof ledger.workspace === 'string' && ledger.workspace !== '' ? '  ·  ' + ledger.workspace : ''),
        ),
        h('div', { className: 'ari-meta' },
          'ledger ' + (ledger.db || '?') +
          (typeof ledger.source === 'string' && ledger.source !== '' ? '  ·  ' + ledger.source : ''),
        ),
        h('div', { className: 'ari-meta' }, gitLine),
        heatLine !== '' ? h('div', { className: 'ari-meta' }, heatLine) : null,
      )

      let boardLines
      if (snapshot === null) {
        boardLines = [h('div', { className: 'ari-line t-dim', key: 'wait' }, '…')]
      } else {
        const counts = snapshot.counts || {}
        const stats = snapshot.stats || {}
        const inbox = snapshot.inbox || { count: 0, items: [] }
        const active = snapshot.active || []
        const next = snapshot.next || []
        const forest = forestOf(snapshot.nodes || [], showArchive)
        const lines = []

        lines.push(h('div', { className: 'ari-line', key: 'counts' },
          h('span', { className: 't-dim' }, text(t, 'label.active') + ' '),
          h('span', { className: 't-ok' }, String(counts.active || 0)),
          h('span', { className: 't-dim' }, '   ' + text(t, 'label.next') + ' '),
          h('span', { className: 't-accent' }, String(next.length)),
          h('span', { className: 't-dim' }, '   ' + text(t, 'label.blocked') + ' '),
          h('span', { className: 't-err' }, String(counts.blocked || 0)),
          h('span', { className: 't-dim' }, '   ' + text(t, 'label.proposed') + ' '),
          h('span', { className: 't-magenta' }, String(counts.proposed || 0)),
          h('span', { className: 't-dim' }, '   ' + text(t, 'label.inbox') + ' '),
          h('span', { className: 't-warn' }, String(inbox.count || 0)),
        ))

          // 符号图例压成一行：和 CLI `ari dash` 尾行同一句，不再占半屏
          lines.push(h('div', { className: 'ari-line ari-legend', key: 'legend-sym' },
            h('span', { style: { color: '#c678dd' } }, '\u25c6'), h('span', null, '用户提出 '),
            h('span', { style: { color: '#4ec97a' } }, '\u25cb'), h('span', null, '热度 '),
            h('span', {
              style: { background: 'rgba(78, 201, 122, 0.34)', borderRadius: '2px', padding: '0 3px', color: '#c9d1d9' },
            }, 'ACTIVE'),
            h('span', null, '在做 '),
            h('span', { style: { color: '#5c6773', textDecoration: 'line-through' } }, '已归档'),
            h('span', null, '灰字划线'),
          ))

        if (snapshotGit !== null && snapshotGit.repo === true) {
          // 图例压成一行：符号本身带色块，文字只做最短注释，不再占半屏。
          lines.push(h('div', { className: 'ari-line ari-legend', key: 'legend' },
            badgeSpan('committed'), h('span', null, ' 已提交 '),
            badgeSpan('modified'), h('span', null, ' ±HEAD '),
            badgeSpan('untracked'), h('span', null, ' 未入库 '),
            badgeSpan('conflict'), h('span', null, ' ⚠冲突 '),
            badgeSpan('merged'), h('span', null, ' →合并'),
          ))
        }

        lines.push(h('div', { className: 'ari-line ari-sec', key: 'work-sec' }, text(t, 'section.work')))
        if (active.length === 0) {
          lines.push(h('div', { className: 'ari-line t-dim', key: 'work-empty' }, text(t, 'empty.active')))
        }
        active.forEach((node) => {
          lines.push(h('div', { className: 'ari-line', key: 'a-' + node.id },
            nodeSegments(node, '', snapshotGit).map((segment, index) => h('span', { className: 't-' + segment.tone, style: segment.style, key: index }, segment.t)),
          ))
        })
        if (next.length === 0) {
          lines.push(h('div', { className: 'ari-line t-dim', key: 'next-empty' }, text(t, 'empty.next')))
        }
        next.forEach((node, index) => {
          lines.push(h('div', { className: 'ari-line', key: 'n-' + node.id },
            [{ t: '  ' + (index + 1) + '. ', tone: 'dim' }]
              .concat(nodeSegments(node, '', snapshotGit))
              .map((segment, at) => h('span', { className: 't-' + segment.tone, style: segment.style, key: at }, segment.t)),
          ))
        })

        lines.push(h('div', { className: 'ari-line ari-sec', key: 'tree-sec' },
          text(t, 'section.tree') + ' · ' + forest.length + ' 根' + (showArchive ? ' · 含归档（标题划线）' : ' · 仅活跃')))
        forest.forEach((branch, index) => {
          const root = branch.root
          lines.push(h('div', { className: 'ari-line', key: 'r-' + root.id },
            h('span', { className: 't-dim' }, '根 ' + (index + 1) + '  '),
            nodeSegments(root, '', snapshotGit).map((segment, at) => h('span', { className: 't-' + segment.tone, style: segment.style, key: at }, segment.t)),
            h('span', { className: 't-dim' }, '  (' + branch.rows.length + ' 项)'),
          ))
          branch.rows.forEach((row) => {
            lines.push(h('div', { className: 'ari-line', key: 't-' + row.node.id },
              nodeSegments(row.node, '  ' + row.prefix, snapshotGit).map((segment, at) =>
                h('span', { className: 't-' + segment.tone, style: segment.style, key: at }, segment.t)),
            ))
          })
        })

        const activity = snapshot.activity || []
        if (activity.length > 0) {
        const leases = Array.isArray(snapshot.leases) ? snapshot.leases : []
        lines.push(h('div', { className: 'ari-line ari-sec', key: 'lease-sec' },
          '资源调配 · ' + leases.length + ' 个租约' + (leases.length ? '' : '（没有 AI 在占用文件）')))
        leases.slice(0, 8).forEach((lease) => {
          const hot = lease.remaining <= 15
          lines.push(h('div', { className: 'ari-line', key: 'lease-' + lease.path },
            h('span', { className: 't-dim' }, '  ' + (lease.path || '').slice(-44).padEnd(44, ' ')),
            h('span', { className: hot ? 't-warn' : 't-ok' }, ' ' + (lease.model || '?').padEnd(20, ' ')),
            h('span', { className: 't-dim' }, ' idle ' + String(lease.idle).padStart(2, ' ') + 's '),
            h('span', { className: hot ? 't-warn' : 't-dim' }, '剩 ' + String(lease.remaining).padStart(2, ' ') + 's'),
          ))
        })

          lines.push(h('div', { className: 'ari-line ari-sec', key: 'act-sec' }, text(t, 'section.activity')))
          activity.slice(0, 8).forEach((event) => {
            lines.push(h('div', { className: 'ari-line', key: 'e-' + event.seq },
              h('span', { className: 't-dim' }, (event.ts || '').slice(5, 16) + '  '),
              h('span', { className: 't-text' }, event.action + '  '),
              h('span', { className: 't-id' }, event.nodeId + ' '),
              h('span', { className: 't-dim' }, (event.nodeTitle || '').slice(0, 48)),
            ))
          })
        }

        lines.push(h('div', { className: 'ari-line t-dim', key: 'stats' },
          'nodes ' + (stats.total || 0) + ' · depth ' + (stats.maxDepth || 0) +
          ' · ai ' + (stats.aiCreated || 0) +
          ' · 恢复 ' + (stats.restoreRate === null || stats.restoreRate === undefined ? 'n/a' : stats.restoreRate + '%')))
        lines.push(h('div', { className: 'ari-line t-dim', key: 'hint' }, text(t, 'hint')))
        boardLines = lines
      }

      const board = h('div', { className: 'ari-board', ref: boardRef }, boardLines)
      const outPanel = log.length > 0
        ? h('div', { className: 'ari-out', ref: outRef },
          log.map((entry, index) => h('div', { className: 'ari-line t-' + entry.tone, key: index }, entry.text)),
        )
        : null

      const foot = h('div', { className: 'ari-foot' },
        h('span', { className: 'ari-prompt' }, '❯'),
        h('input', {
          className: 'ari-cmd',
          ref: inputRef,
          value: input,
          spellCheck: false,
          autoComplete: 'off',
          placeholder: text(t, 'hint'),
          onChange: (event) => setInput(event.target.value),
          onKeyDown: (event) => {
            if (event.altKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown' || event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
              event.preventDefault()
              const panel = boardRef.current
              if (panel) {
                const step = 44
                if (event.key === 'ArrowUp') panel.scrollTop = Math.max(0, panel.scrollTop - step)
                if (event.key === 'ArrowDown') panel.scrollTop = panel.scrollTop + step
                if (event.key === 'ArrowLeft') panel.scrollLeft = Math.max(0, panel.scrollLeft - step * 2)
                if (event.key === 'ArrowRight') panel.scrollLeft = panel.scrollLeft + step * 2
              }
              return
            }
            if (event.key === 'Enter') {
              event.preventDefault()
              const line = input
              setInput('')
              run(line)
              return
            }
            if (event.key === 'ArrowUp') {
              event.preventDefault()
              if (history.length === 0) return
              const nextAt = historyAt < 0 ? history.length - 1 : Math.max(0, historyAt - 1)
              setHistoryAt(nextAt)
              setInput(history[nextAt] || '')
              return
            }
            if (event.key === 'ArrowDown') {
              event.preventDefault()
              if (historyAt < 0) return
              const nextAt = historyAt + 1
              if (nextAt >= history.length) {
                setHistoryAt(-1)
                setInput('')
                return
              }
              setHistoryAt(nextAt)
              setInput(history[nextAt] || '')
              return
            }
            if (event.key === 'l' && (event.ctrlKey || event.metaKey)) {
              event.preventDefault()
              setLog([])
            }
          },
        }),
        busy ? h('span', { className: 'ari-busy' }, text(t, 'cmd.working')) : null,
      )

      return h('div', { className: 'ari-root' },
        h('style', null, CSS),
        head,
        board,
        outPanel,
        foot,
      )
    }

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { en, zh }), 'ariadne: locale')
        const t = ctx.locale.bind(NS)
        const title = () => {
          const value = t('title')
          return typeof value === 'string' && value !== '' ? value : '问题账本'
        }

        ctx.inject(['sidebarRightTabs'], (scope) => {
          const tabs = scope.sidebarRightTabs
          if (tabs === undefined || typeof tabs.register !== 'function') {
            console.error('[ariadne] sidebarRightTabs is unavailable; the ledger tab stays unregistered')
            return
          }
          scope.effect(() => tabs.register({
            id: TAB_ID,
            kind: TAB_ID,
            title,
            guide: [{
              order: 40,
              title,
              description: () => text(t, 'guide.description'),
              icon: TabIcon,
            }],
          }), 'ariadne: tab definition')
          scope.effect(() => scope.slots.inject('sidebar.right.pane.tab', () => scope.slots.register({
            name: 'sidebar.right.pane.tab',
            key: TAB_ID,
          }, (slotProps) => h(LedgerTab, { ...slotProps, t }))), 'ariadne: tab body')
          scope.effect(() => scope.slots.inject('sidebar.right.pane.tab.title', () => scope.slots.register({
            name: 'sidebar.right.pane.tab.title',
            key: TAB_ID,
          }, () => h('span', null, title()))), 'ariadne: tab title')
        })
      },
    }
  },
})
