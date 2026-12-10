/**
 * 租约闸：写文件之前，这个模型必须**自己**持有覆盖目标路径的租约。
 *
 * 旧行为只查「有没有别人占着」——没人占就直接放行，等于租约形同虚设。
 * 现在反过来：没有自己的租约就不许写，逼出 ari_lease / ari_lease_release 这对动作。
 *
 * 纯函数：快照与目标是入参，不读文件、不碰 ctx，测试直接喂对象。
 * 返回 null = 放行；返回字符串 = 拒绝理由。
 */
const norm = (value) => String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()

const covers = (held, target) =>
  held !== '' && target !== '' &&
  (target === held || target.startsWith(held + '/') || held.startsWith(target + '/'))

export function yushangLeaseGate(snapshot, target, model, nowMs = Date.now()) {
  if (snapshot === null || typeof snapshot !== 'object') return null   // 没有快照不拦
  const leases = Array.isArray(snapshot.leases) ? snapshot.leases : []
  const wanted = norm(target)
  if (wanted === '') return null
  const mine = String(model || '').trim()

  const live = leases.filter((lease) => lease && lease.path)
  for (const lease of live) {
    if (norm(lease.path) === '' || covers(norm(lease.path), wanted) === false) continue
    const holder = String(lease.model || '').trim()
    if (holder === '' || holder === mine) continue
    const wait = Math.max(1, Number(lease.remaining) || 0)
    return '该路径正被 ' + holder + ' 占用（约 ' + wait + ' 秒后自动释放）：' + lease.path +
      '。等它释放，或让对方 ari_lease_release <path>。'
  }

  if (mine === '') {
    return '无法确认调用方模型，不能证明你持有租约。先 ari_lease <path> 申请（带 model），再用同一模型写入。'
  }

  const owned = live.some((lease) => String(lease.model || '').trim() === mine &&
    covers(norm(lease.path), wanted))
  if (owned === false) {
    return '写之前要先申请租约：ari_lease "' + target + '"（同一模型），写完 ari_lease_release "' +
      target + '"。没有自己的租约一律不放行。'
  }
  return null
}
