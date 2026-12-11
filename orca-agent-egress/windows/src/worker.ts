import { execFile } from 'node:child_process'
import { existsSync, realpathSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, isAbsolute, join, relative, resolve as resolvePath, sep } from 'node:path'
import { promisify } from 'node:util'
import type { OrcaWorkerApi } from 'orca/worker'
import { startNativeBridge } from './native-bridge'
import { probeExit } from './probe'
import {
  activeExitIds, canonicalIp, effectiveNativeRule, effectiveRule, health, launchEnvironment,
  parseExit, parseSavedPolicy, requiredExits, type Sample
} from './policy'
import {
  AGENT_ID, BOT_ID, type Agent, type Bot, type Exit, type Health, type NativeDecision, type NativeTarget,
  type SavedPolicy, type Snapshot
} from './protocol'

const POLICY_KEY = 'egress-policy-v1'
const HOOK_WAIT = 1_200
const NATIVE_HOOK_WAIT = 2_800
const CHECK_PERIOD = 20_000
const STATUS_BAR_TEXT_LIMIT = 64
const STATUS_BAR_TOOLTIP_LIMIT = 256
const HEALTH_LABEL: Record<Health['status'], string> = {
  pending: '待校验',
  verified: '已校验',
  unavailable: '连接失败',
  mismatch: 'IP 不符',
  stale: '已过期'
}
const run = promisify(execFile)
type Dependencies = {
  probe: typeof probeExit
  agents: () => Promise<Agent[]>
  bots: () => Promise<Bot[]>
  startBridge?: (resolve: (target: NativeTarget) => Promise<NativeDecision>) => ReturnType<typeof startNativeBridge>
  isCurrent?: () => boolean
}

async function orcaQuery(args: string[]) {
  const name = process.platform === 'win32' ? 'orca.exe' : 'orca'
  const runtime = dirname(process.execPath)
  const cliOverride = process.env.ORCA_CLI_COMMAND
  const candidates = [
    cliOverride && isAbsolute(cliOverride) ? cliOverride : undefined,
    join(runtime, 'resources', 'bin', name),
    join(runtime, '..', 'Resources', 'bin', name)
  ]
  const executable = candidates.find((path) => path && existsSync(path)) ?? (process.platform === 'linux' ? 'orca-ide' : name)
  const { stdout } = await run(executable, [...args, '--environment=local', '--json'], {
    timeout: 6_000, maxBuffer: 2_000_000, windowsHide: true
  })
  const response = JSON.parse(stdout)
  if (!response.ok) throw new Error('Orca CLI 查询失败')
  return response.result
}

function isChoice(value: unknown, pattern: RegExp): value is Agent {
  if (!value || typeof value !== 'object') return false
  const choice = value as Record<string, unknown>
  return typeof choice.id === 'string' && pattern.test(choice.id) && typeof choice.name === 'string'
}

async function installedAgents(): Promise<Agent[]> {
  const { agents } = await orcaQuery(['agent', 'installed'])
  if (!Array.isArray(agents)) return []
  return agents.filter((agent): agent is Agent => isChoice(agent, AGENT_ID))
    .map(({ id, name }) => ({ id, name }))
}

async function installedBots(): Promise<Bot[]> {
  const { bots } = await orcaQuery(['bot', 'list'])
  if (!Array.isArray(bots)) return []
  return bots.filter((bot): bot is Bot =>
    isChoice(bot, BOT_ID) && !('server' in bot) &&
    'agent' in bot && typeof bot.agent === 'string' && AGENT_ID.test(bot.agent)
  ).map(({ id, name, agent }) => ({ id, name, agent }))
}

async function until(result: Promise<unknown>, deadline: number) {
  const remaining = deadline - Date.now()
  if (remaining <= 0) return
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    await Promise.race([result, new Promise<void>((resolve) => { timer = setTimeout(resolve, remaining) })])
  } finally {
    clearTimeout(timer)
  }
}

function fitStatusLabels(labels: string[], separator: string, limit: number): string {
  for (let count = labels.length; count > 0; count--) {
    const visible = labels.slice(0, count)
    if (count < labels.length) visible.push('+' + (labels.length - count))
    const text = visible.join(separator)
    if (text.length <= limit) return text
  }
  return '+' + labels.length
}

export function activateWith(orca: OrcaWorkerApi, dependencies: Partial<Dependencies> = {}) {
  const { probe = probeExit, agents = installedAgents, bots = installedBots, startBridge, isCurrent } = dependencies
  let saved: SavedPolicy | null = null
  let configError: string | null = null
  let loaded = false
  let saving = false
  let stopped = false
  const samples = new Map<string, Sample>()
  const pending = new Map<string, Promise<Sample>>()
  let installed: Agent[] = []
  let roster: Bot[] = []
  let listing: Promise<void> | undefined
  let bridge: Awaited<ReturnType<typeof startNativeBridge>> | undefined
  let bridgeError: string | null = null
  const providersSeen = new Set<string>()

  const ready = (async () => {
    try {
      const existing = await orca.storage.get(POLICY_KEY)
      if (existing !== null) {
        saved = parseSavedPolicy(typeof existing === 'string' ? JSON.parse(existing) : existing)
      }
    } catch {
      configError = '无法读取代理规则。请在「代理出口」面板中检查配置。'
    } finally {
      loaded = true
    }
  })()

  async function measure(url: string): Promise<Sample> {
    try {
      const ip = await probe(url)
      return { ip: ip ? canonicalIp(ip) : null, time: Date.now() }
    } catch {
      return { ip: null, time: Date.now() }
    }
  }

  function check(exit: Exit): Promise<Sample> {
    const ongoing = pending.get(exit.url)
    if (ongoing) return ongoing
    const request = measure(exit.url).then((sample) => {
      if (saved?.policy.exits.some(({ url }) => url === exit.url)) samples.set(exit.url, sample)
      return sample
    }).finally(() => pending.delete(exit.url))
    pending.set(exit.url, request)
    return request
  }

  function snapshot(): Snapshot {
    return {
      revision: saved?.revision ?? 0,
      policy: saved?.policy ?? null,
      health: (saved?.policy.exits ?? []).map((exit) => ({ id: exit.id, check: health(exit, samples.get(exit.url)) })),
      agents: installed,
      bots: roster,
      native: {
        launcher: bridge?.launcher ?? null, windows: process.platform === 'win32',
        providersSeen: [...providersSeen], error: bridgeError
      },
      error: configError
    }
  }

  async function statusBar() {
    if (stopped) return
    const readings = activeExits().map((exit) => ({ exit, ...health(exit, samples.get(exit.url)) }))
    const labels = readings.map(({ status, observedIp }) => {
      if (status === 'verified' && observedIp) return observedIp
      if (status === 'mismatch' && observedIp) return observedIp + '（不符）'
      return HEALTH_LABEL[status]
    })
    const details = readings.map(({ exit, status, observedIp }) => {
      const name = exit.name + ' · '
      if (status === 'verified' && observedIp) return name + observedIp + '（已校验）'
      if (status === 'mismatch' && observedIp) return name + observedIp + ' · IP 不符（预期 ' + exit.expectedIp + '）'
      return name + (observedIp ? observedIp + ' · ' : '') + HEALTH_LABEL[status]
    })
    const fallback = configError ? '代理出口 · 配置异常' : '代理出口 · 未配置'
    const text = labels.length ? fitStatusLabels(labels, ' / ', STATUS_BAR_TEXT_LIMIT) : fallback
    const tooltip = details.length ? fitStatusLabels(details, ' ｜ ', STATUS_BAR_TOOLTIP_LIMIT) : configError ?? fallback
    const warning = configError || readings.some(({ status }) => status !== 'verified')
    try {
      await orca.host.call('statusBar.update', {
        id: 'egress', text, tooltip,
        tone: warning ? 'warning' : readings.length ? 'success' : 'neutral'
      })
    } catch {
      // Status bar presentation has no effect on the hook decision.
    }
  }

  async function refresh(all = false) {
    await ready
    if (saved && !stopped) {
      const exits = all ? saved.policy.exits : activeExits()
      await Promise.all(exits.map(check))
    }
    await statusBar()
  }

  function discover() {
    listing ??= Promise.all([
      agents().then((choices) => { installed = choices }).catch(() => {}),
      bots().then((choices) => { roster = choices }).catch(() => {})
    ]).then(() => {}).finally(() => { listing = undefined })
    return listing
  }

  function activeExits() {
    if (!saved) return []
    const exitsById = new Map(saved.policy.exits.map((exit) => [exit.id, exit]))
    return [...activeExitIds(saved.policy)].map((id) => exitsById.get(id)!)
  }

  async function loadingError(deadline: number) {
    if (!loaded) await until(ready, deadline)
    return configError ?? (loaded ? null : '代理规则尚未加载。')
  }

  async function checkForLaunch(exits: Exit[], deadline: number) {
    const needing = exits.filter((exit) => {
      const status = health(exit, samples.get(exit.url)).status
      return status === 'pending' || status === 'stale' || pending.has(exit.url)
    })
    if (needing.length) await until(Promise.all(needing.map(check)), deadline)
  }

  function unverified(exits: Exit[]) {
    return exits.filter((exit) => health(exit, samples.get(exit.url)).status !== 'verified')
  }

  async function decide(agent: string | null) {
    const deadline = Date.now() + HOOK_WAIT
    const failed = await loadingError(deadline)
    if (failed) return { deny: failed }
    if (!saved) return { proxy: undefined }
    await checkForLaunch(requiredExits(saved.policy, agent), deadline)

    // A save during a check must use the newly applied policy and its own verification.
    const policy = saved.policy
    const blocked = unverified(requiredExits(policy, agent))
    if (blocked.length) {
      return { deny: (agent?.trim() || '未知 Agent') + ' 所需出口未通过校验 · ' + blocked.map(({ name }) => name).join('、') }
    }
    if (!agent?.trim()) return { proxy: undefined }
    const rule = effectiveRule(policy, agent)
    return { proxy: rule.mode === 'proxy' ? policy.exits.find(({ id }) => id === rule.exitId)!.url : undefined }
  }

  function nativeSelection(target: NativeTarget) {
    const policy = saved?.policy
    if (!policy) return null
    if (target.botId === undefined && (policy.native.botDefault !== null || policy.native.botRules.length > 0)) {
      return 'identify-bot' as const
    }
    const rule = effectiveNativeRule(policy.native, target)
    if (!rule) return null
    const exit = policy.exits.find(({ id }) => id === rule.exitId)!
    return { exit, proxy: rule.mode === 'proxy' ? exit.url : undefined }
  }

  async function decideNative(target: NativeTarget): Promise<NativeDecision> {
    const deadline = Date.now() + NATIVE_HOOK_WAIT
    const failed = await loadingError(deadline)
    if (failed) return { kind: 'deny', reason: failed }
    const before = nativeSelection(target)
    if (before === 'identify-bot') return { kind: before }
    if (before) await checkForLaunch([before.exit], deadline)
    const chosen = nativeSelection(target)
    if (chosen === 'identify-bot') return { kind: chosen }
    providersSeen.add(target.agent)
    if (chosen && unverified([chosen.exit]).length) {
      return { kind: 'deny', reason: '所需出口未通过校验 · ' + chosen.exit.name }
    }
    return { kind: 'allow', env: launchEnvironment({}, target.agent, chosen?.proxy) }
  }

  const bridgeReady = startBridge?.(decideNative).then((result) => {
    if (stopped || (isCurrent && !isCurrent())) result.close()
    else bridge = result
  }).catch((error) => {
    if (stopped || (isCurrent && !isCurrent())) return
    const detail = error instanceof Error && error.message ? '：' + error.message : ''
    bridgeError = '启动器服务不可用' + detail
  })

  orca.hooks.on('agent.launch.before', async (event, next) => {
    const decision = await decide(event.agent)
    return decision.deny ? { deny: decision.deny } : next({
      ...event, env: launchEnvironment(event.env, event.agent, decision.proxy)
    })
  })
  orca.hooks.on('agent.prompt.before', async (event, next) => {
    const decision = await decide(event.agent)
    return decision.deny ? { deny: decision.deny } : next(event)
  })
  orca.commands.register('check', async () => {
    await refresh(true)
    return snapshot()
  })
  orca.panels.handle('egress.read', async ({ refresh: requested }) => {
    await ready
    await Promise.all([bridgeReady, discover(), requested ? refresh(true) : Promise.resolve()])
    return snapshot()
  })
  orca.panels.handle('egress.save', async (input) => {
    await ready
    const edited = parseSavedPolicy(input)
    if (saving || edited.revision !== (saved?.revision ?? 0)) {
      throw new Error('规则已在其他窗口更新。刷新后再编辑。')
    }
    saving = true
    try {
      const next = { revision: edited.revision + 1, policy: edited.policy }
      await orca.storage.set(POLICY_KEY, JSON.stringify(next))
      saved = next
      configError = null
      for (const url of samples.keys()) {
        if (!next.policy.exits.some((exit) => exit.url === url)) samples.delete(url)
      }
    } finally {
      saving = false
    }
    await refresh()
    return snapshot()
  })
  orca.panels.handle('egress.test', async (input) => {
    const exit = parseExit(input)
    return health(exit, await measure(exit.url))
  })

  void refresh()
  const timer = setInterval(() => { void refresh() }, CHECK_PERIOD)
  timer.unref?.()
  return () => { stopped = true; clearInterval(timer); bridge?.close() }
}

function canonicalizePhysicalPath(target: string): string {
  let current = resolvePath(target)
  const tail: string[] = []
  while (true) {
    try {
      const realBase = realpathSync(current)
      const full = tail.length ? join(realBase, ...tail.reverse()) : realBase
      return process.platform === 'win32' ? full.toLowerCase() : full
    } catch {
      const parent = dirname(current)
      if (parent === current) {
        const full = tail.length ? join(current, ...tail.reverse()) : current
        return process.platform === 'win32' ? full.toLowerCase() : full
      }
      tail.push(basename(current))
      current = parent
    }
  }
}

export function isSameOrInside(parent: string, child: string): boolean {
  const rel = relative(canonicalizePhysicalPath(parent), canonicalizePhysicalPath(child))
  return rel === '' || (rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel))
}

export function isStrictlyInside(parent: string, child: string): boolean {
  const rel = relative(canonicalizePhysicalPath(parent), canonicalizePhysicalPath(child))
  return rel !== '' && rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel)
}

export function isTestEnvironment(
  env: NodeJS.ProcessEnv = process.env,
  execArgv: readonly string[] = process.execArgv
): boolean {
  return Boolean(env.NODE_TEST_CONTEXT) ||
    execArgv.includes('--test') ||
    env.ORCA_PLUGIN_TEST === '1' ||
    Boolean(env.VITEST) ||
    Boolean(env.JEST_WORKER_ID)
}

export function resolveBridgeProfile(
  env: NodeJS.ProcessEnv = process.env,
  execArgv: readonly string[] = process.execArgv
): string | undefined {
  const overrideDir = env.ORCA_EGRESS_BRIDGE_DIR?.trim()
  const userData = env.ORCA_USER_DATA_PATH?.trim()
  if (isTestEnvironment(env, execArgv)) {
    if (!overrideDir || !isAbsolute(overrideDir)) return undefined
    if (!isStrictlyInside(tmpdir(), overrideDir)) return undefined
    if (userData && isAbsolute(userData) && isSameOrInside(userData, overrideDir)) return undefined
    return overrideDir
  }
  if (overrideDir && isAbsolute(overrideDir)) return overrideDir
  return userData && isAbsolute(userData) ? userData : undefined
}

let stop: (() => void) | undefined
let activationSeq = 0
export default function activate(orca: OrcaWorkerApi) {
  const seq = ++activationSeq
  stop?.()
  const profile = resolveBridgeProfile()
  stop = activateWith(orca, {
    startBridge: profile ? (resolve) => startNativeBridge(profile, resolve) : undefined,
    isCurrent: () => seq === activationSeq
  })
}
export function deactivate() {
  activationSeq++
  stop?.()
  stop = undefined
}
