// 验证 client.js 里的热度缓动：直接从源文件抽函数原文来跑，
// 不复制一份数学，避免"测试通过但界面没变"。
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const source = readFileSync(join(here, '..', 'client.js'), 'utf8')

function extract(name, open = '{', close = '}') {
  const start = source.indexOf('function ' + name + '(')
  assert.notEqual(start, -1, 'client.js 里找不到 ' + name)
  const bodyStart = source.indexOf(open, start)
  let depth = 0
  for (let at = bodyStart; at < source.length; at += 1) {
    if (source[at] === open) depth += 1
    else if (source[at] === close) {
      depth -= 1
      if (depth === 0) return source.slice(start, at + 1)
    }
  }
  throw new Error('没闭合：' + name)
}

function constLine(name) {
  const match = source.match(new RegExp('const ' + name + ' = [^\\n]+'))
  assert.ok(match, 'client.js 里找不到常量 ' + name)
  return match[0]
}

const code = [
  constLine('HEAT_GREEN'),
  constLine('HEAT_GRAY'),
  constLine('HEAT_EASE_MS'),
  'const heatAnim = new Map()',
  extract('heatColor'),
  extract('heatTarget'),
  extract('heatShown'),
  extract('heatSync'),
  extract('heatStep'),
  'return { heatColor, heatTarget, heatShown, heatSync, heatStep, heatAnim, HEAT_EASE_MS }',
].join('\n')

const heat = new Function(code)()

// 1. 两端是纯绿 / 纯灰
const green = heat.heatColor(1)
const gray = heat.heatColor(0)
assert.equal(green, 'rgb(78,201,122)', 'hot end is the green used by the panel')
assert.equal(gray, 'rgb(107,116,128)', 'cold end is the gray used by the panel')

// 2. 中间值是渐变的：九档全不同，且绿色分量单调下降
const ladder = [1, 0.875, 0.75, 0.625, 0.5, 0.375, 0.25, 0.125, 0]
const colors = ladder.map((value) => heat.heatColor(value))
assert.equal(new Set(colors).size, 9, '九档不同颜色，不是两档')
const greens = colors.map((value) => Number(value.match(/rgb\((\d+)/)[1]))
for (let at = 1; at < greens.length; at += 1) {
  assert.ok(greens[at] > greens[at - 1], 'R 分量逐档上升（越冷越向灰靠）：' + greens.join(','))
}
const middle = colors[4].match(/rgb\((\d+),(\d+),(\d+)\)/).slice(1).map(Number)
assert.ok(middle[0] > 78 && middle[0] < 107, '中间档落在绿与灰之间')
assert.ok(middle[1] > 116 && middle[1] < 201, '中间档仍是绿到灰的过渡')

// 3. 第一次出现直接用目标值（加载瞬间不整体淡入）
heat.heatSync([{ id: 'n1', heat: 0.625 }])
assert.equal(heat.heatShown({ id: 'n1', heat: 0.625 }), 0.625)

// 4. 目标从 1 掉到 0：逐帧逼近，中间帧颜色不会一步跳到灰
heat.heatSync([{ id: 'n1', heat: 0 }])
const seen = []
let moving = true
let frames = 0
while (moving && frames < 400) {
  moving = heat.heatStep(16)
  frames += 1
  seen.push(heat.heatShown({ id: 'n1', heat: 0 }))
}
assert.ok(frames > 8, '至少十几帧才滑完，不是一帧切换：' + frames)
assert.ok(seen.length >= 10, '有中间帧：' + seen.length)
const perFrame = seen.slice(1).map((value, at) => seen[at] - value)
assert.ok(perFrame.every((step) => step >= 0), '热度单调下降，不回弹')
assert.ok(Math.max(...perFrame) < 0.3, '单帧最大跌幅不到 0.3，视觉上是滑过去')
assert.equal(seen[seen.length - 1].toFixed(3), '0.000', '最终落到灰')
assert.ok(frames < 200, '一秒多就滑完，不拖沓：' + frames)

// 5. 反向也一致：冷节点被碰了会滑回暖色
heat.heatSync([{ id: 'n1', heat: 1 }])
let warmer = true
let back = 0
while (warmer && back < 400) {
  warmer = heat.heatStep(16)
  back += 1
}
assert.equal(heat.heatShown({ id: 'n1', heat: 1 }), 1, '被碰到就回到满热')

// 6. 节点从树里消失就清掉，不留内存
heat.heatSync([{ id: 'n2', heat: 1 }])
assert.equal(heat.heatAnim.has('n1'), false, '不存在的节点会被清掉')
assert.equal(heat.heatAnim.has('n2'), true)

console.log('ALL PASS  (heat ease: 6 groups)')
