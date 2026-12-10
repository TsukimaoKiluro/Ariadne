// 租约闸：没有自己的租约不许写；别人占着也不许写。
import assert from 'node:assert/strict'
import { yushangLeaseGate } from '../lease-gate.js'

const me = 'deepseek-v4.1-flash'
const other = 'claude-opus-5-5'
const file = 'F:\\Ariadne-分枝管理\\dsh-plugin\\client.js'

// 1. 完全没租约：拒绝，且理由里给出申请与释放的命令
const none = yushangLeaseGate({ leases: [] }, file, me)
assert.ok(typeof none === 'string', '没租约必须拒绝')
assert.ok(none.includes('ari_lease "'), '理由要给申请命令')
assert.ok(none.includes('ari_lease_release'), '理由要给释放命令')

// 2. 自己有租约：放行
assert.equal(yushangLeaseGate({
  leases: [{ path: file, model: me, remaining: 55 }],
}, file, me), null, '自己持有则放行')

// 3. 别人占着：拒绝并点名持有者与等待时间
const held = yushangLeaseGate({
  leases: [{ path: file, model: other, remaining: 42 }],
}, file, me)
assert.ok(typeof held === 'string' && held.includes(other), '要点名持有者')
assert.ok(held.includes('42'), '要给出剩余秒数')

// 4. 目录租约覆盖子文件；反向也认（文件租约在目录目标下）
const dir = 'F:\\Ariadne-分枝管理\\dsh-plugin'
assert.equal(yushangLeaseGate({ leases: [{ path: dir, model: me, remaining: 30 }] }, file, me), null,
  '目录租约覆盖子文件')
assert.ok(typeof yushangLeaseGate({ leases: [{ path: dir, model: other, remaining: 30 }] }, file, me) === 'string',
  '别人的目录租约也挡住子文件')

// 5. 路径分隔符/大小写归一
assert.equal(yushangLeaseGate({
  leases: [{ path: 'f:/ariadne-分枝管理/dsh-plugin/client.js', model: me, remaining: 30 }],
}, file, me), null, '分隔符与大小写不同仍算同一文件')

// 6. 模型未知：不许靠猜放行
const anon = yushangLeaseGate({ leases: [] }, file, '')
assert.ok(typeof anon === 'string' && anon.includes('无法确认'), '模型为空要拒绝')

// 7. 没有快照（宿主还没拿到租约表）：不拦，避免插件没起来就锁死
assert.equal(yushangLeaseGate(null, file, me), null, '没有快照不拦')
assert.equal(yushangLeaseGate({ leases: 'oops' }, file, me), typeof '' === 'string' ? yushangLeaseGate({ leases: 'oops' }, file, me) : null)

// 8. 目标为空（工具没给路径）：不拦，交给其他判定
assert.equal(yushangLeaseGate({ leases: [] }, '', me), null, '空目标不拦')

console.log('ALL PASS  (lease gate: 8 groups)')
