/**
 * 热度装饰的单元测试：轮次差 → heat ∈ [0,1]，本轮 = 1（绿），≥5 轮 = 0（灰）。
 *
 *     node tests/heat_smoke.mjs
 */

import assert from 'node:assert/strict'
import { yushangDecorateHeat, yushangHeatNode } from '../index.js'

const heat = new Map([
  ['s1', { turn: 10, last: new Map([['a', 10], ['b', 8], ['c', 1]]) }],
])

const snapshot = {
  nodes: [{ id: 'a' }, { id: 'b' }, { id: 'c' }, { id: 'd' }],
}

yushangDecorateHeat(snapshot, 's1', heat)
const [a, b, c, d] = snapshot.nodes

assert.equal(a.heat, 1, 'touched this turn is fully hot')
assert.equal(a.working, true, 'touched this turn is working')
assert.equal(a.turnDelta, 0)

assert.equal(b.turnDelta, 2)
assert.equal(b.heat.toFixed(3), '0.600', 'two turns ago cools to 0.6')
assert.equal(b.working, false)

assert.equal(c.turnDelta, 9)
assert.equal(c.heat, 0, 'beyond the five-turn window is gray')
assert.equal(c.working, false)

assert.equal(d.lastTurn, null)
assert.equal(d.heat, 0, 'never touched is gray')
assert.equal(d.working, false)

assert.equal(snapshot.heat.workingNode, 'a')
assert.equal(snapshot.heat.window, 5)
assert.equal(snapshot.heat.turn, 10)

// 单节点形状（node 详情走这条）
const single = yushangDecorateHeat({ id: 'b' }, 's1', heat)
assert.equal(single.heat.toFixed(3), '0.600')
assert.equal(single.turnDelta, 2)

// 没有该会话的热度账：全部算灰
const cold = { nodes: [{ id: 'x' }] }
yushangDecorateHeat(cold, 'unknown-session', heat)
assert.equal(cold.nodes[0].heat, 0)
assert.equal(cold.heat.workingNode, '')

// 边界：窗口正好 5 轮 = 0
const edge = yushangHeatNode({ id: 'a' }, { turn: 15, last: new Map([['a', 10]]) })
assert.equal(edge.heat, 0)
assert.equal(edge.turnDelta, 5)

// 跨会话 recency：任意会话两分钟内碰过 → recent（子代理也看得见）
const recent = new Map([['b', Date.now() - 5000], ['c', Date.now() - 600000]])
const live = { nodes: [{ id: 'a' }, { id: 'b' }, { id: 'c' }] }
yushangDecorateHeat(live, 'another-session', heat, recent)
const [la, lb, lc] = live.nodes
assert.equal(la.recent, false, 'untouched node is not recent')
assert.equal(lb.recent, true, 'touched 5s ago by another session is recent')
assert.equal(lc.recent, false, 'touched 10min ago is stale')

console.log('ALL PASS  (heat: 11 assertions)')
