// 叶闸判定：没有 ACTIVE 叶 / ACTIVE 不是叶 → 拒绝写入。
import assert from 'node:assert/strict'
import { yushangLeafGate, YUSHANG_ACTIVE_TTL_MS } from '../leaf-gate.js'

const now = 1_800_000_000_000            // 固定"现在"，毫秒
const at = Math.floor(now / 1000)        // 快照时间，秒
const ws = 'F:\\Ariadne-分枝管理'

// 1. 没有 ACTIVE 叶：拒绝，并在理由里给出补流程的三步
const empty = yushangLeafGate({ at, workspace: ws, active: [] }, ws, now)
assert.ok(typeof empty === 'string', '没有 ACTIVE 必须拒绝')
assert.ok(empty.includes('ari_working_set'), '理由里要点名 STEP 1')
assert.ok(empty.includes('ari_add_node'), '理由里要点名建叶')
assert.ok(empty.includes('ari_open_work'), '理由里要点名 claim/open')
assert.ok(empty.includes('origin="user"'), '理由里要求用户需求标 user')

// 2. ACTIVE 有活子节点 = 不是叶：拒绝，并指名是哪个节点
const parent = yushangLeafGate({
  at, workspace: ws,
  active: [{ id: 'n0017', title: '面板伞节点', leaf: false, status: 'active' }],
}, ws, now)
assert.ok(typeof parent === 'string', '不是叶必须拒绝')
assert.ok(parent.includes('n0017'), '要指出具体节点 id')
assert.ok(parent.includes('ari_add_node parent=n0017'), '要给出切叶的命令')

// 3. 有 ACTIVE 叶：放行
assert.equal(yushangLeafGate({
  at, workspace: ws,
  active: [{ id: 'n0018', title: '热度渐变', leaf: true, status: 'active' }],
}, ws, now), null, 'ACTIVE 叶放行')

// 4. 多活跃里只要有一个叶就放行（子代理并行）
assert.equal(yushangLeafGate({
  at, workspace: ws,
  active: [
    { id: 'n0017', title: '伞', leaf: false },
    { id: 'n0018', title: '叶', leaf: true },
  ],
}, ws, now), null, '多活跃有一个叶即可写')

// 5. 过期快照（> 15 分钟）不拦，避免宿主掉线时全局锁死
const stale = yushangLeafGate({ at: at - 901, workspace: ws, active: [] }, ws, now)
assert.equal(stale, null, '过期快照放行（灯下黑不误锁）')
assert.equal(YUSHANG_ACTIVE_TTL_MS, 15 * 60 * 1000, '窗口 15 分钟')
const fresh = yushangLeafGate({ at: at - 900, workspace: ws, active: [] }, ws, now)
assert.ok(typeof fresh === 'string', '13 分钟内的快照仍然生效')

// 6. 别的 workspace 的账本不管本工作区
assert.equal(yushangLeafGate({ at, workspace: 'E:\\higan_trans', active: [] }, ws, now), null,
  '跨工作区的账本不越权拦截')

// 7. 没有快照文件（doc=null）/ 坏形状 → 放行，不猜
assert.equal(yushangLeafGate(null, ws, now), null, '没有快照不拦')
assert.equal(yushangLeafGate({ active: 'oops' }, ws, now), null, '形状不对不拦')

// 8. bridge 报插件子目录也算同一工作区（否则闸形同虚设）
assert.ok(typeof yushangLeafGate({
  at, workspace: 'F:\\\\Ariadne-分枝管理\\\\dsh-plugin', active: [],
}, 'F:\\\\Ariadne-分枝管理', now) === 'string', '父子目录算同一工作区')

// 9. 路径分隔符与大小写不同也算同一工作区
assert.ok(typeof yushangLeafGate({
  at, workspace: 'f:/ariadne-分枝管理/', active: [],
}, 'F:\\Ariadne-分枝管理', now) === 'string', '同一工作区不同写法要拦住')

console.log('ALL PASS  (leaf gate: 9 groups)')
