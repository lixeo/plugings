import { execFile } from 'node:child_process'
import { existsSync } from 'node:fs'
import { lstat, readlink, realpath, stat } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, isAbsolute, join, relative } from 'node:path'
import { promisify } from 'node:util'
import { EgressBroker } from './broker.mjs'
import { isAgentId, parsePolicy } from './policy.mjs'

const PYTHON = '/usr/bin/python3'
const DEFAULT_RUNTIME_RELATIVE = '.local/libexec/orca-agent-egress/launch.py'
export const RUNTIME_CHECK_TTL_MS = 5_000
const DEFAULT_POLICY_TEXT = '{\n  "version": 1,\n  "global": "block",\n  "upstreams": {},\n  "agents": {}\n}'
const runFile = promisify(execFile)
const supportedHost = process.platform === 'linux' && process.arch === 'x64'
const EGRESS_PROTOCOL = 1
const MAX_PENDING_REQUESTS = 256
const UUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i
const settingPath = (value) => typeof value === 'string' && isAbsolute(value) &&
  !value.startsWith('//') && !/[\u0000-\u001f\u007f]/.test(value)
const quote = (argument) => "'" + argument.replaceAll("'", "'\\''") + "'"
let stop
let activationSeq = 0

export function defaultRuntimePath(home = homedir()) {
  return join(home, DEFAULT_RUNTIME_RELATIVE)
}

export function resolveRuntimePath(settings, { home = homedir(), exists = existsSync } = {}) {
  const raw = typeof settings?.runtimePath === 'string' ? settings.runtimePath.trim() : ''
  if (raw) {
    if (!settingPath(raw)) return { runtimePath: null, source: null, error: 'Linux launcher path requires an absolute local path.' }
    return { runtimePath: raw, source: 'explicit', error: null }
  }
  const candidate = defaultRuntimePath(home)
  if (settingPath(candidate) && exists(candidate)) {
    return { runtimePath: candidate, source: 'default', error: null }
  }
  return { runtimePath: null, source: null, error: null }
}

export function readConfiguration(settings, options = {}) {
  // An unreadable setting must never be interpreted as opting out.
  const strict = settings?.strict === true
  let policy
  try {
    policy = parsePolicy(settings.policy)
  } catch (error) {
    return { strict, policy: null, error: error.message }
  }
  const runtime = resolveRuntimePath(settings, options)
  if (runtime.error) return { strict, policy, runtimePath: null, runtimePathSource: null, error: runtime.error }
  if (settings.stateDirectory && !settingPath(settings.stateDirectory)) {
    return { strict, policy, runtimePath: runtime.runtimePath, runtimePathSource: runtime.source, error: 'Agent home requires an absolute local path.' }
  }
  return { strict, policy, runtimePath: runtime.runtimePath, runtimePathSource: runtime.source, stateDirectory: settings.stateDirectory || null, error: null }
}

export function createRuntimeCheckCache({ ttlMs = RUNTIME_CHECK_TTL_MS, now = Date.now } = {}) {
  const entries = new Map()
  return {
    async check(identity, run) {
      const cached = entries.get(identity)
      const current = now()
      if (cached && current - cached.at < ttlMs) return cached.launcher
      const launcher = await run()
      const stamp = now()
      if (entries.size >= 64) {
        for (const [key, entry] of entries) {
          if (stamp - entry.at >= ttlMs) entries.delete(key)
        }
        if (entries.size >= 64) entries.clear()
      }
      entries.set(identity, { at: stamp, launcher })
      return launcher
    },
    clear() { entries.clear() }
  }
}

const runtimeCache = createRuntimeCheckCache()

function withinWorkspace(workspace, path) {
  const part = relative(workspace, path)
  return !isAbsolute(part) && part !== '..' && !part.startsWith('../')
}

async function resolveOutsideWorkspace(path, workspace, allowMissing = false) {
  // A link inside the workspace is writable by the agent even when its target is outside.
  const parts = path.split('/').reverse()
  let current = '/'
  let links = 0
  while (parts.length) {
    const part = parts.pop()
    if (!part || part === '.') continue
    if (part === '..') {
      current = dirname(current)
      continue
    }
    current = join(current, part)
    if (withinWorkspace(workspace, current)) return null
    let entry
    try {
      entry = await lstat(current)
    } catch (error) {
      if (allowMissing && error.code === 'ENOENT' && !parts.length) return current
      throw error
    }
    if (entry.isSymbolicLink()) {
      if (++links > 40) throw new Error('Too many symbolic links in the runtime path.')
      const target = await readlink(current)
      current = isAbsolute(target) ? '/' : dirname(current)
      parts.push(...target.split('/').reverse())
    } else if (parts.length && !entry.isDirectory()) {
      throw new Error('Invalid runtime directory.')
    }
  }
  return withinWorkspace(workspace, current) ? null : current
}

async function checkRuntime(path, workspace, structured) {
  const launcher = await resolveOutsideWorkspace(path, workspace)
  if (!launcher) return null
  // Standalone legacy launchers need no sibling guard. The installed runtime checks its own dependencies.
  const guard = await resolveOutsideWorkspace(join(dirname(launcher), 'guard'), workspace, true)
  if (!guard) return null
  const realLauncher = await realpath(launcher)
  const info = await stat(realLauncher)
  let guardIdentity = 'missing'
  try {
    const realGuard = await realpath(guard)
    const guardInfo = await stat(realGuard)
    guardIdentity = `${realGuard}\0${guardInfo.mtimeMs}\0${guardInfo.size}`
  } catch {
    // A missing guard is rejected by the runtime's own check; it is never cached.
  }
  const identity = `${realLauncher}\0${info.mtimeMs}\0${info.size}\0${guardIdentity}\0${structured ? 'argv' : 'pty'}`
  return runtimeCache.check(identity, async () => {
    const { stdout } = await runFile(PYTHON, ['-I', realLauncher, 'check'], {
      cwd: '/', env: { PATH: '/usr/bin:/bin' }, timeout: 1300, maxBuffer: 4096,
    })
    const version = JSON.parse(stdout)
    if (version.protocol !== 1 || (structured && version.structuredArgv !== true)) {
      throw new Error('Unsupported runtime protocol.')
    }
    return realLauncher
  })
}

function validPrepare(event) {
  return typeof event.requestId === 'string' && UUID.test(event.requestId) &&
    event.requestId.length === 36 && event.executionHost === 'local' && isAgentId(event.agent) &&
    typeof event.sessionId === 'string' && event.sessionId.length > 0 &&
    (event.workspaceId === null || typeof event.workspaceId === 'string' && event.workspaceId.length > 0) &&
    settingPath(event.workspacePath) && settingPath(event.cwd) &&
    typeof event.file === 'string' && event.file.length > 0 && !event.file.includes('\0') &&
    Array.isArray(event.args) && Array.from(event.args).every((arg) => typeof arg === 'string' && !arg.includes('\0')) &&
    ['pty', 'pipe'].includes(event.stdio)
}

async function structuredWorkspace(event) {
  const [workspace, cwd] = await Promise.all([realpath(event.workspacePath), realpath(event.cwd)])
  if (!withinWorkspace(workspace, cwd)) return null
  const [workspaceType, cwdType] = await Promise.all([stat(workspace), stat(cwd)])
  return workspaceType.isDirectory() && cwdType.isDirectory() ? workspace : null
}

function buildConfigView(raw, error = null) {
  const settings = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}
  const runtime = resolveRuntimePath(settings)
  return {
    strict: settings.strict === true,
    runtimePath: typeof settings.runtimePath === 'string' ? settings.runtimePath : '',
    stateDirectory: typeof settings.stateDirectory === 'string' ? settings.stateDirectory : '',
    policy: typeof settings.policy === 'string' ? settings.policy : DEFAULT_POLICY_TEXT,
    defaultRuntimePath: defaultRuntimePath(),
    defaultRuntimeAvailable: existsSync(defaultRuntimePath()),
    effectiveRuntimePath: runtime.runtimePath,
    runtimePathSource: runtime.source,
    runtimePathError: runtime.error,
    error,
  }
}

function validateConfig(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    return { ok: false, error: 'Configuration is invalid.' }
  }
  if (typeof input.strict !== 'boolean') return { ok: false, error: 'Strict mode must be a boolean.' }
  if (typeof input.runtimePath !== 'string' || input.runtimePath.length > 4096) {
    return { ok: false, error: 'Linux launcher path is invalid.' }
  }
  if (typeof input.stateDirectory !== 'string' || input.stateDirectory.length > 4096) {
    return { ok: false, error: 'Agent home directory is invalid.' }
  }
  if (typeof input.policy !== 'string' || input.policy.length > 10000) {
    return { ok: false, error: 'Proxy policy is invalid or too long.' }
  }
  const runtimePath = input.runtimePath.trim()
  if (runtimePath && !settingPath(runtimePath)) {
    return { ok: false, error: 'Linux launcher path requires an absolute local path.' }
  }
  const stateDirectory = input.stateDirectory.trim()
  if (stateDirectory && !settingPath(stateDirectory)) {
    return { ok: false, error: 'Agent home requires an absolute local path.' }
  }
  try {
    parsePolicy(input.policy)
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error) }
  }
  return { ok: true, values: { strict: input.strict, runtimePath, stateDirectory, policy: input.policy } }
}

export default function activate(orca) {
  const activation = ++activationSeq
  stop?.()
  let stopped = false
  let publishTimer
  let revision = 0
  let config = { strict: null, policy: null, error: null }
  let backend = supportedHost ? 'unconfigured' : 'unsupported-host'
  let lastDenied = null
  const broker = new EgressBroker({ changed: publish })
  const requests = new Map()
  let read
  reload()

  async function configView() {
    try {
      return buildConfigView(await orca.settings.get())
    } catch {
      return { ...buildConfigView({}), strict: true, error: 'Orca settings could not be read.' }
    }
  }

  function reload() {
    const generation = ++revision
    broker.pause()
    read = orca.settings.get().then(
      (settings) => readConfiguration(settings),
      () => ({ strict: true, policy: null, error: 'Orca settings could not be read.' }),
    ).then((next) => {
      if (stopped || generation !== revision || activation !== activationSeq) return
      if (supportedHost && next.runtimePath !== config.runtimePath) {
        backend = next.runtimePath ? 'configured' : 'unconfigured'
      }
      config = next
      broker.apply(config.strict && !config.error ? config.policy : null,
        config.strict ? 'invalid-policy' : 'strict-disabled')
    })
  }

  async function status() {
    await read
    return currentStatus()
  }

  function currentStatus() {
    const runtime = broker.snapshot()
    return {
      strict: config.strict,
      configured: config.policy !== null && config.error === null,
      global: config.policy?.global?.id ?? (config.policy ? 'block' : null),
      overrides: config.policy ? Object.fromEntries(
        [...config.policy.overrides].map(([agent, rule]) => [agent, rule?.id ?? 'block']),
      ) : {},
      error: config.error, backend, lastDenied,
      updating: runtime.updating, upstreams: runtime.upstreams, sessions: runtime.sessions,
    }
  }

  function publish() {
    if (stopped || publishTimer) return
    publishTimer = setTimeout(() => {
      publishTimer = null
      const state = currentStatus()
      orca.panels.post('egress.changed', state)
      const enforced = state.sessions.filter((session) => session.binding === 'enforced')
      const blocked = enforced.filter((session) => session.egress !== 'proxy-ready').length
      let text = 'Egress idle'
      if (blocked) text = `Egress ${blocked}/${enforced.length} blocked`
      else if (enforced.length) text = `Egress ${enforced.length} isolated`
      else if (state.strict === false) text = 'Egress off'
      else if (state.error || backend !== 'configured' && backend !== 'verified-for-launch') text = 'Egress setup required'
      void orca.host.call('statusBar.update', {
        id: 'egress', text, icon: 'globe',
        tooltip: 'Agent Egress status for local agent launches',
        tone: state.error || backend === 'unavailable' ? 'danger' : blocked ? 'warning' : 'neutral',
      }).catch(() => {})
    }, 100)
    publishTimer.unref()
  }

  function deny(agent, reason) {
    lastDenied = { agent: isAgentId(agent) ? agent : null, reason }
    publish()
    return { kind: 'denied', reason: `Agent Egress: ${reason}` }
  }

  async function prepareLaunch(event, structured, onClose) {
    const generation = revision
    const stale = () => stopped || generation !== revision
    const retry = () => deny(event.agent, 'Settings are being applied. Retry the launch.')
    await read
    if (stale()) return retry()
    if (config.strict === false) return { kind: 'disabled' }
    if (config.error) return deny(event.agent, config.error)
    if (!config.runtimePath) return deny(event.agent, 'Configure the Linux launcher in plugin settings.')
    if (!isAgentId(event.agent)) {
      return deny(event.agent, 'This launch has no supported local Linux execution context.')
    }
    let workspace
    try {
      if (structured) {
        if (!supportedHost) {
          return deny(event.agent, 'This launch has no supported local Linux execution context.')
        }
        workspace = await structuredWorkspace(event)
      } else if (event.workspaceId && typeof event.command === 'string' && event.command) {
        const { workspaces } = await orca.host.call('workspace.list')
        const row = workspaces.find(({ id }) => id === event.workspaceId)
        if (row && [null, 'local'].includes(row.hostId) && settingPath(row.path)) {
          if (!supportedHost) {
            return deny(event.agent, 'This launch has no supported local Linux execution context.')
          }
          workspace = await realpath(row.path)
        }
      }
    } catch {
      return deny(event.agent, 'Orca could not establish the local workspace.')
    }
    if (!workspace) return deny(event.agent, 'The plugin cannot isolate this execution host or directory.')
    if (stale()) return retry()
    let launcher
    try {
      launcher = await checkRuntime(config.runtimePath, workspace, structured)
    } catch {
      if (stale()) return retry()
      backend = 'unavailable'
      return deny(event.agent, 'The Linux launcher could not install isolation. Run its check command.')
    }
    if (stale()) return retry()
    if (!launcher) {
      backend = 'unavailable'
      return deny(event.agent, 'Install the Linux launcher and guard outside the writable workspace.')
    }
    backend = 'verified-for-launch'
    let session
    try {
      session = await broker.prepare({
        agent: event.agent, workspaceId: event.workspaceId, terminalId: event.terminalId ?? null,
        ...(structured ? { sessionId: event.sessionId, stdio: event.stdio } : {}),
      }, onClose)
    } catch {
      return deny(event.agent, 'The egress broker cannot accept the session.')
    }
    if (stale()) {
      session.cancel()
      return retry()
    }
    const args = [
      '-I', launcher, structured ? 'run-argv' : 'run', '--agent', event.agent,
      '--socket', session.path, '--workspace', workspace,
    ]
    if (config.stateDirectory) args.push('--state-root', config.stateDirectory)
    if (structured) args.push('--cwd', event.cwd, '--stdio', event.stdio, '--', event.file, ...event.args)
    else args.push('--', event.command)
    return { kind: 'prepared', bindingId: session.bindingId, file: PYTHON, args }
  }

  function prepareBinding(event) {
    if (!validPrepare(event)) return deny(event.agent, 'Invalid local egress preparation context.')
    const key = JSON.stringify([
      event.agent, event.sessionId, event.workspaceId, event.workspacePath,
      event.cwd, event.stdio, event.file, event.args,
    ])
    const current = requests.get(event.requestId)
    if (current) {
      if (current.key !== key || current.generation !== revision) {
        return deny(event.agent, 'The preparation request was already used with different launch settings.')
      }
      return current.result
    }
    if (requests.size >= MAX_PENDING_REQUESTS) {
      return deny(event.agent, 'Too many concurrent egress preparation requests.')
    }
    const entry = { key, generation: revision }
    const forget = () => {
      if (requests.get(event.requestId) === entry) requests.delete(event.requestId)
    }
    entry.result = prepareLaunch(event, true, forget).then((result) => {
      if (result.kind === 'prepared') return { ...result, requestId: event.requestId }
      forget()
      return result
    }, () => {
      forget()
      return deny(event.agent, 'The plugin could not prepare isolation.')
    })
    requests.set(event.requestId, entry)
    return entry.result
  }

  async function bindingHook(event) {
    let result
    if (event.egressProtocol !== EGRESS_PROTOCOL) {
      result = deny(event.agent, 'Unsupported egress protocol.')
    } else if (event.action === 'prepare') {
      result = await prepareBinding(event)
    } else if (event.action === 'inspect') {
      result = { kind: broker.inspect(event.bindingId) }
    } else if (event.action === 'release') {
      broker.release(event.bindingId)
      result = { kind: 'released' }
    } else {
      result = deny(event.agent, 'Unsupported egress action.')
    }
    return { egressProtocol: EGRESS_PROTOCOL, ...result }
  }

  const subscriptions = [
    orca.settings.onDidChange(reload),
    orca.panels.handle('egress.status', status),
    orca.panels.handle('egress.config', configView),
    orca.panels.handle('egress.validate', async (input) => {
      const valid = validateConfig(input)
      return valid.ok ? { ok: true } : { ok: false, error: valid.error }
    }),
    orca.panels.handle('egress.save', async (input) => {
      const valid = validateConfig(input)
      if (!valid.ok) return { ok: false, error: valid.error }
      try {
        for (const [key, value] of Object.entries(valid.values)) {
          await orca.settings.set(key, value)
        }
      } catch (error) {
        return { ok: false, error: error instanceof Error ? error.message : String(error) }
      }
      reload()
      await read
      return { ok: true, config: await configView() }
    }),
    orca.commands.register('agent-egress.status', status),
    orca.hooks.on('agent.launch.before', async (event, next) => {
      if (Object.hasOwn(event, 'egressProtocol')) return bindingHook(event)
      const launch = await prepareLaunch(event, false)
      if (launch.kind === 'disabled') return
      if (launch.kind === 'denied') return { deny: launch.reason }
      return next({ ...event, command: [launch.file, ...launch.args].map(quote).join(' ') })
    }),
  ]

  stop = () => {
    stopped = true
    clearTimeout(publishTimer)
    for (const subscription of subscriptions) subscription.dispose()
    broker.close()
    requests.clear()
  }
}

export function deactivate() {
  activationSeq++
  stop?.()
  stop = undefined
}
