/**
 * 叶闸：写文件之前必须有一个 ACTIVE 叶。
 *
 * 只做纯判定，不读文件、不碰 ctx —— 宿主半把结算好的快照传进来，测试直接喂对象。
 * 返回 null = 放行；返回 string = 拒绝理由（会出现在工具错误里）。
 *
 * 数据来自 bridge 每次 snapshot 时写出的 %TEMP%\dsh-ariadne-active.json：
 *   { at: 秒, workspace, active: [{ id, title, leaf, status }] }
 */
export const YUSHANG_ACTIVE_TTL_MS = 15 * 60 * 1000

const norm = (value) => String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()

/** 父子目录算同一个工作区：bridge 报的是脚本所在目录，guard 拿的是会话工作区。 */
const sameWorkspace = (left, right) => {
  if (left === '' || right === '') return true
  return left === right || left.startsWith(right + '/') || right.startsWith(left + '/')
}

export function yushangLeafGate(doc, workspace, nowMs = Date.now()) {
  if (doc === null || typeof doc !== 'object') return null
  const at = Number(doc.at) || 0
  const age = nowMs - at * 1000
  if (at === 0 || age > YUSHANG_ACTIVE_TTL_MS) return null   // 快照过期 = 灯下黑，不拦
  const mine = norm(workspace)
  const theirs = norm(doc.workspace)
  if (sameWorkspace(mine, theirs) === false) return null
  const active = Array.isArray(doc.active) ? doc.active.filter((node) => node && node.id) : []
  if (active.length === 0) {
    return '没有 ACTIVE 叶，写入被挡下。按顺序补三步再动手：' +
      '① ari_working_set 看清树；② 这一轮要改的东西不在树里就先 ari_add_node(origin="user") 建叶（用户提的需求必须 origin="user"）；' +
      '③ ari_open_work <叶ID>（或 ari_claim）。补齐后重发同一条写入。'
  }
  const leaf = active.filter((node) => node.leaf !== false)
  if (leaf.length === 0) {
    const names = active.map((node) => node.id + '「' + (node.title || '') + '」').join('、')
    return '当前 ACTIVE 不是叶：' + names + ' 还有活的子节点。' +
      '先在它下面切一个可验收的叶（ari_add_node parent=' + active[0].id + ' ...），再 ari_open_work 那个叶。'
  }
  return null
}
