import { execFile } from 'node:child_process'
import { closeSync, existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import http from 'node:http'
import { tmpdir } from 'node:os'
import { isAbsolute, join, relative, resolve as resolvePath } from 'node:path'
import { promisify } from 'node:util'
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { LOCK_FILE, releaseLockIfOwnedSync, startNativeBridge, tryReclaimStaleLock } from './native-bridge'
import { createLockFileSync } from './native-lock'
import {
  BRIDGE_DIR, BRIDGE_FILE, AGENT_ID_PATTERN, codexTerminalArgs, currentBot, isStructuredSession,
  launchOverlay, resolveOrcaCli, selectedBot, sign
} from './native-launcher.mjs'
import { samplePolicy } from './panel.check.ts'
import { PROBE_TIMEOUT_MS } from './probe'
import { HOOK_WAIT, NATIVE_HOOK_WAIT, activateWith } from './worker'

const exec = promisify(execFile)
const primary = samplePolicy.exits[0]
const secondary = samplePolicy.exits[1]
const ipByRoute: Record<string, string> = Object.fromEntries(
  samplePolicy.exits.map(({ url, expectedIp }) => [url, expectedIp])
)
const launchEvent = (agent: string, env: Record<string, string> = {}) => ({
  agent, workspaceId: 'workspace', workspaceKind: 'folder' as const, command: agent, env
})
const hostWithPolicy = () => mockHost({
  storage: { 'egress-policy-v1': JSON.stringify({ revision: 1, policy: samplePolicy }) }
})

async function tempProfile() {
  const base = tmpdir()
  const path = await mkdtemp(join(base, 'orca-egress-test-'))
  return {
    path,
    remove: async () => {
      const child = relative(base, path)
      if (!child.startsWith('orca-egress-test-') || isAbsolute(child)) {
        throw new Error('unexpected native-launch test directory')
      }
      await rm(path, { recursive: true, force: true, maxRetries: 2 })
    }
  }
}

test('routes native Chat and two Bots using the same agent without touching terminal rules', async () => {
  const fixture = await tempProfile()
  const policy = {
    ...samplePolicy,
    native: {
      chatDefault: { exitId: secondary.id, mode: 'proxy' },
      chatRules: [{ agent: 'codex', exitId: primary.id, mode: 'proxy' }],
      botDefault: { exitId: secondary.id, mode: 'inherit' },
      botRules: [{ botId: 'bot-one', exitId: secondary.id, mode: 'proxy' }]
    }
  }
  const host = mockHost({ storage: { 'egress-policy-v1': JSON.stringify({ policy, revision: 1 }) } })
  let ip = secondary.expectedIp
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => url === primary.url ? primary.expectedIp : ip,
    agents: async () => [], bots: async () => [],
    startBridge: (resolve) => startNativeBridge(fixture.path, resolve)
  }) }, { host })
  try {
    const initial = await worker.request('egress.read', { refresh: true })
    assert.ok(initial.native.launcher)
    assert.equal((await launchOverlay(fixture.path, 'codex', async () => null)).HTTPS_PROXY, primary.url)
    assert.equal((await launchOverlay(fixture.path, 'codex', async () => 'bot-one')).HTTPS_PROXY, secondary.url)
    assert.deepEqual(await launchOverlay(fixture.path, 'codex', async () => 'bot-two'), {})
    assert.equal((await launchOverlay(fixture.path, 'antigravity', async () => null)).HTTPS_PROXY, secondary.url)
    const terminal = await worker.hooks.fire('agent.launch.before', {
      agent: 'codex', workspaceId: null, workspaceKind: null, command: 'codex', env: {}
    })
    if (terminal.kind !== 'continue') throw new Error('terminal rule refused')
    assert.equal(terminal.event.env.HTTPS_PROXY, secondary.url)

    ip = '192.0.2.99'
    await worker.request('egress.read', { refresh: true })
    await assert.rejects(launchOverlay(fixture.path, 'codex', async () => 'bot-one'), /未通过校验/)
    assert.equal((await launchOverlay(fixture.path, 'codex', async () => null)).HTTPS_PROXY, primary.url)
  } finally {
    await worker.deactivate()
    await fixture.remove()
  }
})

test('launcher starts a child with its selected environment and refuses when the worker stops', async () => {
  const fixture = await tempProfile()
  const bridge = await startNativeBridge(fixture.path, async () => ({
    kind: 'allow', env: { HTTPS_PROXY: primary.url }
  }))
  const node = process.execPath
  const allowedEnvKeys = new Set([
    'SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'TEMP', 'TMP', 'LOCALAPPDATA', 'HOME', 'USERPROFILE'
  ])
  const inherited = Object.fromEntries(
    Object.entries(process.env).filter(([name]) => allowedEnvKeys.has(name.toUpperCase()))
  )
  const env = { ...inherited, ELECTRON_RUN_AS_NODE: '1', ORCA_USER_DATA_PATH: fixture.path,
    ORCA_STRUCTURED_SESSION: '1', ORCA_AGENT_SESSION_ID: 'test-session',
    https_proxy: 'http://old:9999', EGRESS_TEST_VALUE: 'kept' }
  const args = [bridge.launcher, '--agent', 'codex', '--', node, '-p',
    'JSON.stringify([process.env.HTTPS_PROXY, process.env.https_proxy ?? null, process.env.EGRESS_TEST_VALUE])']
  try {
    const { stdout } = await exec(node, args, { env, timeout: 8_000, windowsHide: true })
    assert.deepEqual(JSON.parse(stdout), [primary.url, process.platform === 'win32' ? primary.url : null, 'kept'])
    bridge.close()
    await assert.rejects(exec(node, args, { env, timeout: 8_000, windowsHide: true }), /未就绪|拒绝|ECONNREFUSED|认证失败/)
    const terminalEnv = { ...env, ORCA_STRUCTURED_SESSION: '0' }
    const terminal = await exec(node, args, { env: terminalEnv, timeout: 8_000, windowsHide: true })
    assert.deepEqual(JSON.parse(terminal.stdout), [process.platform === 'win32' ? 'http://old:9999' : null, 'http://old:9999', 'kept'])
  } finally {
    bridge.close()
    await fixture.remove()
  }
})

test('protects active bridge descriptors, takes over dead PIDs/unrelated ports, enforces nonce 429 and orderly 413', async () => {
  const fixture = await tempProfile()
  const bridge = await startNativeBridge(fixture.path, async () => ({
    kind: 'allow', env: { HTTPS_PROXY: primary.url }
  }), { maxNonces: 2 })
  const descriptorPath = join(fixture.path, BRIDGE_DIR, BRIDGE_FILE)
  try {
    // Active instance cannot be overwritten by another bridge on the same profile.
    await assert.rejects(
      startNativeBridge(fixture.path, async () => ({ kind: 'allow', env: {} })),
      /活跃实例占用/
    )

    // Nonce saturation returns 429 without evicting valid in-window nonces, and replay returns 403.
    const { port, key } = JSON.parse(await readFile(descriptorPath, 'utf8'))
    const post = (nonce: string, payload: string) => new Promise<{ status: number; body: string }>((resolve, reject) => {
      const mac = sign(key, 'request', nonce, payload)
      const req = http.request({
        hostname: '127.0.0.1', port, path: '/native/route', method: 'POST', agent: false,
        headers: {
          'content-type': 'application/json', 'content-length': Buffer.byteLength(payload),
          'x-egress-nonce': nonce, 'x-egress-mac': mac
        }
      }, (res) => {
        let data = ''
        res.setEncoding('utf8')
        res.on('data', (chunk) => { data += chunk })
        res.once('end', () => resolve({ status: res.statusCode ?? 0, body: data }))
      })
      req.once('error', reject)
      req.end(payload)
    })
    const validPayload = JSON.stringify({ agent: 'codex' })
    const nonce1 = 'a'.repeat(48)
    const nonce2 = 'b'.repeat(48)
    const nonce3 = 'c'.repeat(48)
    assert.equal((await post(nonce1, validPayload)).status, 200)
    assert.equal((await post(nonce2, validPayload)).status, 200)
    assert.equal((await post(nonce3, validPayload)).status, 429)
    // nonce1 must still be rejected as a replay (not evicted by nonce3).
    assert.equal((await post(nonce1, validPayload)).status, 403)

    // Oversized body with Content-Length receives an orderly 413 JSON response.
    const oversized = await post('d'.repeat(48), JSON.stringify({ agent: 'codex', pad: 'x'.repeat(2_200) }))
    assert.equal(oversized.status, 413)
    assert.match(oversized.body, /payload-too-large/)

    // Streaming chunked body (no Content-Length) > 2048 bytes also receives an orderly 413 JSON response.
    const streamed413 = await new Promise<{ status: number; body: string }>((resolve, reject) => {
      const req = http.request({
        hostname: '127.0.0.1', port, path: '/native/route', method: 'POST', agent: false,
        headers: {
          'content-type': 'application/json',
          'transfer-encoding': 'chunked',
          'x-egress-nonce': 'e'.repeat(48),
          'x-egress-mac': '0'.repeat(64)
        }
      }, (res) => {
        let data = ''
        res.setEncoding('utf8')
        res.on('data', (chunk) => { data += chunk })
        res.once('end', () => resolve({ status: res.statusCode ?? 0, body: data }))
      })
      req.once('error', reject)
      req.write('{"agent":"codex","pad":"')
      req.write('y'.repeat(1_500))
      req.write('z'.repeat(1_000) + '"}')
      req.end()
    })
    assert.equal(streamed413.status, 413)
    assert.deepEqual(JSON.parse(streamed413.body), { error: 'payload-too-large' })

    // B2 lock ownership & atomic reclaim:
    // 1) close() and tryReclaimStaleLock() must never delete a lock held by a live PID;
    // 2) releaseLockIfOwnedSync must not delete a replaced lock;
    // 3) a dead-PID lock is atomically reclaimed via rename and allows takeover.
    const lockPath = join(fixture.path, BRIDGE_DIR, LOCK_FILE)
    const liveLock = JSON.stringify({ ownerToken: 'other-live-owner', pid: process.pid, startedAt: Date.now() - 60_000 })
    await writeFile(lockPath, liveLock, 'utf8')
    assert.equal(await tryReclaimStaleLock(lockPath), 'busy')
    assert.equal(existsSync(lockPath), true)
    bridge.close()
    assert.equal(existsSync(lockPath), true)
    assert.equal(await readFile(lockPath, 'utf8'), liveLock)
    assert.equal(releaseLockIfOwnedSync(lockPath, 'stale-previous-owner'), false)
    assert.equal(existsSync(lockPath), true)
    assert.equal(releaseLockIfOwnedSync(lockPath, 'other-live-owner'), true)
    assert.equal(existsSync(lockPath), false)

    // Dead-PID stale lock is atomically reclaimed and allows a new bridge to take over.
    const deadLock = JSON.stringify({ ownerToken: 'dead-owner', pid: 999_999, startedAt: Date.now() })
    await writeFile(lockPath, deadLock, 'utf8')
    assert.equal(await tryReclaimStaleLock(lockPath), 'retry')
    assert.equal(existsSync(lockPath), false)

    // Test isolation guard in startNativeBridge rejects non-isolated profile before touching filesystem.
    await assert.rejects(
      startNativeBridge(fixture.path, async () => ({ kind: 'allow', env: {} }), {
        testIsolation: { userData: fixture.path }
      }),
      /非隔离桥接目录/
    )

    // After closing, a stale descriptor pointing to a dead PID / dead port can be taken over.
    await mkdir(join(fixture.path, BRIDGE_DIR), { recursive: true })
    await writeFile(descriptorPath, JSON.stringify({
      version: 1, port, key, pid: 999_999, instanceId: 'dead-instance'
    }), 'utf8')
    await assert.rejects(launchOverlay(fixture.path, 'codex'), /桥接服务未就绪或已重启/)

    // A legacy descriptor (no pid) whose port was reused by an unrelated server (404) can also be taken over.
    const unrelated = http.createServer((_req, res) => { res.writeHead(404).end() })
    await new Promise<void>((resolve) => unrelated.listen(0, '127.0.0.1', resolve))
    try {
      const addr = unrelated.address()
      if (!addr || typeof addr === 'string') throw new Error('unexpected address')
      await writeFile(descriptorPath, JSON.stringify({ version: 1, port: addr.port, key }), 'utf8')
      const replacement = await startNativeBridge(fixture.path, async () => ({
        kind: 'allow', env: { HTTPS_PROXY: secondary.url }
      }))
      try {
        assert.equal((await launchOverlay(fixture.path, 'codex')).HTTPS_PROXY, secondary.url)
      } finally {
        replacement.close()
      }
    } finally {
      unrelated.close()
      unrelated.closeAllConnections()
    }
  } finally {
    bridge.close()
    await fixture.remove()
  }
})

test('skips bot lookup only when no bot rules exist, and fails safe when bot rules are configured', async () => {
  const fixture = await tempProfile()
  const chatOnlyPolicy = {
    ...samplePolicy,
    native: { chatDefault: { exitId: primary.id, mode: 'proxy' }, chatRules: [], botDefault: null, botRules: [] }
  }
  const withBotRulePolicy = {
    ...samplePolicy,
    native: {
      chatDefault: { exitId: primary.id, mode: 'proxy' },
      chatRules: [],
      botDefault: null,
      botRules: [{ botId: 'bot-ag', exitId: secondary.id, mode: 'proxy' }]
    }
  }
  const host = mockHost({ storage: { 'egress-policy-v1': JSON.stringify({ policy: chatOnlyPolicy, revision: 1 }) } })
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => url === primary.url ? primary.expectedIp : secondary.expectedIp,
    agents: async () => [],
    bots: async () => [{ id: 'bot-ag', name: 'AG Bot', agent: 'antigravity' }],
    startBridge: (resolve) => startNativeBridge(fixture.path, resolve)
  }) }, { host })
  try {
    await worker.request('egress.read', { refresh: true })
    let botLookupCalls = 0
    const chatOverlay = await launchOverlay(fixture.path, 'codex', async () => {
      botLookupCalls++
      return null
    })
    assert.equal(chatOverlay.HTTPS_PROXY, primary.url)
    assert.equal(botLookupCalls, 0)

    // Once any bot rule exists, always query real bot identity (never rely on cached roster).
    await worker.request('egress.save', { revision: 1, policy: withBotRulePolicy })
    const botOverlay = await launchOverlay(fixture.path, 'codex', async () => {
      botLookupCalls++
      return 'bot-ag'
    })
    assert.equal(botOverlay.HTTPS_PROXY, secondary.url)
    assert.equal(botLookupCalls, 1)
  } finally {
    await worker.deactivate()
    await fixture.remove()
  }
})

test('reads only the local Bot which Orca marks as the calling chat', () => {
  const roster = (bots: object[]) => ({ ok: true, result: { bots } })
  assert.equal(selectedBot(roster([{ id: 'bot-remote', self: true, server: { name: 'remote' } }])), null)
  assert.equal(selectedBot(roster([{ id: 'bot-one', self: true }, { id: 'bot-two' }])), 'bot-one')
  assert.throws(() => selectedBot({ ok: false }), /确认 Bot 身份/)
  assert.throws(() => selectedBot(roster([{ id: 'bot-one', self: true }, { id: 'bot-two', self: true }])), /识别的 Bot/)
})

test('preserves Codex terminal isolation through the configured Node command', async () => {
  const help = async () => 'Options:\n    --no-daemon'
  const absCodex = resolvePath('/cli/codex.js')
  assert.deepEqual(await codexTerminalArgs('codex.exe', ['hello'], {}, help), ['--no-daemon', 'hello'])
  assert.deepEqual(await codexTerminalArgs('node.exe', [absCodex, 'hello'], {}, help),
    [absCodex, '--no-daemon', 'hello'])
  assert.deepEqual(await codexTerminalArgs('node.exe', ['codex.js', 'hello'], {}, help), ['codex.js', 'hello'])
  assert.deepEqual(await codexTerminalArgs('codex', ['hello'], {}, async () => 'old binary'), ['hello'])
  for (const args of [['--remote=ws://localhost:6543'], ['agents'], ['--no-daemon'], ['app-server']]) {
    assert.deepEqual(await codexTerminalArgs('codex', args, {}, help), args)
  }
  assert.deepEqual(await codexTerminalArgs('codex', ['hello'], { ORCA_CODEX_ISOLATE: '0' }, help), ['hello'])
  assert.equal(isStructuredSession('1'), true)
  assert.equal(isStructuredSession('0'), false)
  assert.equal(isStructuredSession('false'), false)
  assert.equal(isStructuredSession(''), false)
})

test('resolves the Orca CLI across override, runtime and parent candidates', async () => {
  const base = join(tmpdir(), 'orca-cli-resolution')
  const execPath = join(base, 'app', 'orca.exe')
  const runtime = join(base, 'app', 'resources', 'bin', 'orca.exe')
  const parent = join(base, 'Resources', 'bin', 'orca.exe')
  const present = new Set<string>()
  const exists = (path: string) => present.has(path)

  const custom = join(base, 'custom.exe')
  assert.equal(resolveOrcaCli({ env: { ORCA_CLI_COMMAND: 'relative/orca.exe' }, execPath, platform: 'win32', exists }), 'orca.exe')
  assert.equal(resolveOrcaCli({ env: { ORCA_CLI_COMMAND: join(base, 'missing.exe') }, execPath, platform: 'win32', exists }), 'orca.exe')
  present.add(parent)
  assert.equal(resolveOrcaCli({ env: {}, execPath, platform: 'win32', exists }), parent)
  present.add(runtime)
  assert.equal(resolveOrcaCli({ env: {}, execPath, platform: 'win32', exists }), runtime)
  present.add(custom)
  assert.equal(resolveOrcaCli({ env: { ORCA_CLI_COMMAND: custom }, execPath, platform: 'win32', exists }), custom)
  assert.equal(resolveOrcaCli({ env: { ORCA_CLI_COMMAND: 'relative/orca.exe' }, execPath, platform: 'win32', exists }), runtime)
  assert.equal(AGENT_ID_PATTERN.test('1-bot'), true)
  assert.equal(AGENT_ID_PATTERN.test('Bot'), false)
})

test('currentBot uses the discovered CLI when ORCA_CLI_COMMAND is absent or relative', async () => {
  const base = join(tmpdir(), 'orca-cli-resolution')
  const execPath = join(base, 'app', 'orca.exe')
  const runtime = join(base, 'app', 'resources', 'bin', 'orca.exe')
  const calls: string[] = []
  const run = async (file: string) => {
    calls.push(file)
    return { stdout: JSON.stringify({ ok: true, result: { bots: [{ id: 'bot-one', self: true }] } }) }
  }
  assert.equal(await currentBot({ env: { ORCA_CLI_COMMAND: 'relative/orca.exe' }, execPath, platform: 'win32', exists: (path) => path === runtime, run }), 'bot-one')
  assert.deepEqual(calls, [runtime])
  await assert.rejects(
    currentBot({ env: {}, execPath, platform: 'win32', exists: () => false, run: async () => { throw new Error('ENOENT') } }),
    /查询失败或超时/
  )
})

test('waits for a slow proxy probe instead of refusing a cold start', async () => {
  const primary = samplePolicy.exits[0]
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => {
      await new Promise<void>((resolve) => setTimeout(resolve, url === primary.url ? 1_400 : 10))
      return ipByRoute[url] ?? null
    },
    agents: async () => [],
    bots: async () => []
  }) }, { host: hostWithPolicy() })
  try {
    assert.equal(HOOK_WAIT < 2_000, true)
    assert.equal(NATIVE_HOOK_WAIT >= PROBE_TIMEOUT_MS, true)
    assert.equal((await worker.hooks.fire('agent.launch.before', launchEvent('dsh'))).kind, 'continue')
  } finally {
    await worker.deactivate()
  }
})

test('distinguishes a pending probe from a failed verification', async () => {
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: (url) => url === primary.url ? new Promise<string | null>(() => {}) : Promise.resolve(ipByRoute[url] ?? null),
    agents: async () => [],
    bots: async () => []
  }) }, { host: hostWithPolicy() })
  try {
    const started = Date.now()
    const decision = await worker.hooks.fire('agent.launch.before', launchEvent('dsh'))
    assert.equal(decision.kind, 'deny')
    if (decision.kind === 'deny') assert.match(decision.reason, /仍在校验/)
    assert.ok(Date.now() - started < 2_500)
  } finally {
    await worker.deactivate()
  }
})

test('native route waits for the full probe timeout budget', async () => {
  const fixture = await tempProfile()
  const policy = {
    ...samplePolicy,
    native: {
      chatDefault: { exitId: primary.id, mode: 'proxy' as const },
      chatRules: [], botDefault: null, botRules: []
    }
  }
  const host = mockHost({ storage: { 'egress-policy-v1': JSON.stringify({ policy, revision: 1 }) } })
  const started = Date.now()
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => {
      await new Promise<void>((resolve) => setTimeout(resolve, url === primary.url ? 2_950 : 10))
      return url === primary.url ? primary.expectedIp : secondary.expectedIp
    },
    agents: async () => [],
    bots: async () => [],
    startBridge: (resolve) => startNativeBridge(fixture.path, resolve)
  }) }, { host })
  try {
    await worker.request('egress.read', { refresh: false })
    const overlay = await launchOverlay(fixture.path, 'codex', async () => null)
    assert.ok(Date.now() - started >= 2_800)
    assert.equal(overlay.HTTPS_PROXY, primary.url)
  } finally {
    await worker.deactivate()
    await fixture.remove()
  }
})

test('bridge accepts Bot IDs with uppercase letters and 65-128 characters', async () => {
  const fixture = await tempProfile()
  const targets: unknown[] = []
  const bridge = await startNativeBridge(fixture.path, async (target) => {
    targets.push(target)
    return { kind: 'allow', env: { HTTPS_PROXY: primary.url } }
  })
  try {
    const { port, key } = JSON.parse(await readFile(join(fixture.path, BRIDGE_DIR, BRIDGE_FILE), 'utf8'))
    let sequence = 0
    const post = (payload: string) => new Promise<number>((resolve, reject) => {
      const nonce = (++sequence).toString(16).padStart(48, '0')
      const req = http.request({
        hostname: '127.0.0.1', port, path: '/native/route', method: 'POST', agent: false,
        headers: {
          'content-type': 'application/json', 'content-length': Buffer.byteLength(payload),
          'x-egress-nonce': nonce, 'x-egress-mac': sign(key, 'request', nonce, payload)
        }
      }, (res) => {
        res.once('end', () => resolve(res.statusCode ?? 0))
        res.resume()
      })
      req.once('error', reject)
      req.end(payload)
    })
    const longBot = 'B'.repeat(128)
    assert.equal(await post(JSON.stringify({ agent: 'codex', botId: 'Bot-A' })), 200)
    assert.equal(await post(JSON.stringify({ agent: 'codex', botId: longBot })), 200)
    assert.equal(await post(JSON.stringify({ agent: 'codex', botId: 'B'.repeat(129) })), 400)
    assert.deepEqual(targets, [{ agent: 'codex', botId: 'Bot-A' }, { agent: 'codex', botId: longBot }])
  } finally {
    bridge.close()
    await fixture.remove()
  }
})

test('lock creation removes a partial lock when writing or closing fails', async () => {
  const root = await mkdtemp(join(tmpdir(), 'orca-lock-fault-'))
  try {
    const lockPath = join(root, 'native-bridge.lock')
    assert.throws(() => createLockFileSync(lockPath, '{}', {
      write: () => { throw new Error('write failed') }
    }), /write failed/)
    assert.equal(existsSync(lockPath), false)
    assert.throws(() => createLockFileSync(lockPath, '{}', {
      close: (fd) => { closeSync(fd); throw new Error('close failed') }
    }), /close failed/)
    assert.equal(existsSync(lockPath), false)
    assert.equal(createLockFileSync(lockPath, 'payload'), 'created')
    assert.equal(await readFile(lockPath, 'utf8'), 'payload')
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})
