// 用真实快照文件过闸：证明当前 ACTIVE 0 时写入会被拒。
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { yushangLeafGate } from '../leaf-gate.js'

const doc = JSON.parse(readFileSync(join(tmpdir(), 'dsh-ariadne-active.json'), 'utf8'))
const workspace = 'F:\\Ariadne-分枝管理'
const refusal = yushangLeafGate(doc, workspace)

console.log('快照 workspace :', doc.workspace)
console.log('调用方 workspace:', workspace)
console.log('ACTIVE 数       :', doc.active.length)
console.log('闸判定          :', refusal === null ? '放行' : '拒绝')

// 造一个"已经 claim 了叶"的快照，应当放行
const withLeaf = {
  at: doc.at,
  workspace: 'F:\\Ariadne-分枝管理\\dsh-plugin',
  active: [{ id: 'n0019', title: '流程硬化', leaf: true, status: 'active' }],
}
const pass = yushangLeafGate(withLeaf, workspace)
console.log('有叶时          :', pass === null ? '放行' : '拒绝')

if (refusal === null) {
  console.error('FAIL：ACTIVE 0 竟然放行')
  process.exit(1)
}
if (pass !== null) {
  console.error('FAIL：有叶却拒绝 →', pass)
  process.exit(1)
}
console.log('ALL PASS  (real snapshot gate)')
