import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import http from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { BRIDGE_DIR, BRIDGE_FILE } from './native-launcher.mjs'
import { samplePolicy, sampleSnapshot } from './panel.check.ts'
import { FAILURE_LIFETIME, health, parsePolicy } from './policy'
import { probeExit, probeExitDetailed } from './probe'
import activateDefault, { activateWith, deactivate, isStrictlyInside, isTestEnvironment, resolveBridgeProfile } from './worker'

const marker = 'HTTP_PROXY'
const ipByRoute = Object.fromEntries(samplePolicy.exits.map(({ url, expectedIp }) => [url, expectedIp]))

function launch(agent: string, env = {}) {
  return { agent, workspaceId: 'workspace', workspaceKind: 'folder' as const, command: agent, env }
}

function prompt(agent: string | null) {
  return { agent, terminalId: 'term', prompt: 'read one local fixture', inputKind: 'orchestration' as const }
}

function hostWithPolicy() {
  return mockHost({
    storage: { 'egress-policy-v1': JSON.stringify({ revision: 1, policy: samplePolicy }) }
  })
}

test('shows the measured default and dedicated IPs with clear probe failures', async () => {
  const host = mockHost({ storage: {
    'egress-policy-v1': JSON.stringify({ revision: 1, policy: { ...samplePolicy, exits: [...samplePolicy.exits].reverse() } })
  } })
  const [primary, secondary] = samplePolicy.exits
  let unavailable = false
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => unavailable ? (url === primary.url ? '192.0.2.99' : null) : ipByRoute[url],
    agents: async () => [],
    bots: async () => []
  }) }, { host })
  try {
    await worker.request('egress.read', { refresh: true })
    assert.deepEqual(host.callsOf('statusBar.update').at(-1), {
      id: 'egress',
      text: primary.expectedIp + ' / ' + secondary.expectedIp,
      tooltip: '主要出口 · 192.0.2.10（已校验） ｜ 专用出口 · 192.0.2.20（已校验）',
      tone: 'success'
    })

    unavailable = true
    await worker.request('egress.read', { refresh: true })
    assert.deepEqual(host.callsOf('statusBar.update').at(-1), {
      id: 'egress',
      text: '192.0.2.99（不符） / 连接失败',
      tooltip: '主要出口 · 192.0.2.99 · IP 不符（预期 192.0.2.10） ｜ 专用出口 · 连接失败',
      tone: 'warning'
    })
  } finally {
    await worker.deactivate()
  }
})

test('fits long exit IPs in the status bar without clipping an address', async () => {
  const ips = ['2001:db8:1111:2222:3333:4444:5555:6666', '2001:db8:7777:8888:9999:aaaa:bbbb:cccc']
  const exits = samplePolicy.exits.map((exit, index) => ({ ...exit, expectedIp: ips[index] }))
  const routes = Object.fromEntries(exits.map(({ url, expectedIp }) => [url, expectedIp]))
  const host = mockHost({ storage: {
    'egress-policy-v1': JSON.stringify({ revision: 1, policy: { ...samplePolicy, exits } })
  } })
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => routes[url],
    agents: async () => [],
    bots: async () => []
  }) }, { host })
  try {
    await worker.request('egress.read', { refresh: true })
    assert.deepEqual(host.callsOf('statusBar.update').at(-1), {
      id: 'egress',
      text: ips[0] + ' / +1',
      tooltip: '主要出口 · ' + ips[0] + '（已校验） ｜ 专用出口 · ' + ips[1] + '（已校验）',
      tone: 'success'
    })
  } finally {
    await worker.deactivate()
  }
})

test('loads legacy terminal rules and applies named overrides for new launches', async () => {
  const { native: _native, ...legacy } = samplePolicy
  const host = mockHost({
    storage: { 'egress-policy-v1': JSON.stringify({ revision: 1, policy: legacy }) }
  })
  const module = {
    default: (api: Parameters<typeof activateWith>[0]) => activateWith(api, {
      agents: async () => sampleSnapshot.agents,
      bots: async () => [],
      probe: async (url) => ipByRoute[url] ?? null
    })
  }
  let worker = await mountWorker(module, { host })
  try {
    const initial = await worker.request('egress.read', { refresh: true })
    assert.equal(initial.revision, 1)
    assert.deepEqual(initial.policy, samplePolicy)
    const defaults = await worker.hooks.fire('agent.launch.before', launch('unlisted'))
    const codex = await worker.hooks.fire('agent.launch.before', launch('CoDeX', { http_proxy: 'http://old:99', Http_Proxy: 'http://older:88' }))
    if (defaults.kind !== 'continue' || codex.kind !== 'continue') throw new Error('healthy route refused')
    assert.equal(defaults.event.env[marker], undefined)
    const expectedProxyKeys = process.platform === 'win32'
      ? ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY']
      : ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy']
    for (const key of expectedProxyKeys) {
      assert.equal(codex.event.env[key], samplePolicy.exits[1].url)
    }
    assert.equal(codex.event.env.Http_Proxy, undefined)
    if (process.platform === 'win32') {
      assert.equal(codex.event.env.http_proxy, undefined)
    }
    assert.equal(codex.event.env.NO_PROXY, 'localhost,127.0.0.1,::1')

    const edited = { ...samplePolicy, defaultRule: { exitId: 'primary', mode: 'proxy' as const } }
    assert.equal((await worker.request('egress.save', { revision: initial.revision, policy: edited })).revision, 2)
    await assert.rejects(worker.request('egress.save', { revision: initial.revision, policy: samplePolicy }), /已在其他窗口更新/)
    await worker.deactivate()
    worker = await mountWorker(module, { host })
    assert.deepEqual((await worker.request('egress.read', { refresh: true })).policy, edited)
    const dsh = await worker.hooks.fire('agent.launch.before', launch('dsh', { existing: 'kept' }))
    if (dsh.kind !== 'continue') throw new Error('healthy DeepSeek route refused')
    assert.equal(dsh.event.env[marker], samplePolicy.exits[0].url)
    assert.equal(dsh.event.env.existing, 'kept')
    assert.equal(dsh.event.env.DSH_TUI_DISABLE_WIN32_INPUT_MODE, process.platform === 'win32' ? '1' : undefined)
  } finally {
    await worker.deactivate()
  }
})

test('fails closed for an unhealthy route or an unknown agent with one unhealthy route', async () => {
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => url === samplePolicy.exits[1].url ? ipByRoute[url] : '192.0.2.99',
    agents: async () => [],
    bots: async () => []
  }) }, { host: hostWithPolicy() })
  try {
    const state = await worker.request('egress.read', { refresh: true })
    assert.deepEqual(state.health.map(({ check }) => check.status), ['mismatch', 'verified'])
    assert.equal((await worker.hooks.fire('agent.launch.before', launch('dsh'))).kind, 'deny')
    assert.equal((await worker.hooks.fire('agent.launch.before', launch('codex'))).kind, 'continue')
    assert.equal((await worker.hooks.fire('agent.prompt.before', prompt('codex'))).kind, 'continue')
    assert.equal((await worker.hooks.fire('agent.prompt.before', prompt(null))).kind, 'deny')
  } finally {
    await worker.deactivate()
  }
})

test('starts with a bounded wait and preserves normal null-agent handling', async () => {
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    probe: async (url) => {
      await new Promise<void>((resolve) => setTimeout(resolve, 35))
      return ipByRoute[url] ?? null
    },
    agents: async () => [],
    bots: async () => []
  }) }, { host: hostWithPolicy() })
  try {
    const result = await worker.hooks.fire('agent.prompt.before', prompt(null))
    assert.equal(result.kind, 'continue')
  } finally {
    await worker.deactivate()
  }
})

test('rejects invalid replacements and detects expired exit checks', () => {
  assert.throws(() => parsePolicy({ ...samplePolicy, defaultRule: { mode: 'proxy', exitId: 'deleted' } }), /选择规则引用/)
  assert.throws(() => parsePolicy({
    ...samplePolicy, rules: [...samplePolicy.rules, { ...samplePolicy.rules[0], agent: 'CODEX' }]
  }), /只能选择一条/)
  assert.throws(() => parsePolicy({
    ...samplePolicy, exits: [{ ...samplePolicy.exits[0], url: 'http://user:password@127.0.0.1:7890' }, samplePolicy.exits[1]]
  }), /代理地址/)
  assert.equal(health(samplePolicy.exits[0], { ip: '192.0.2.10', time: 1 }, 45_001).status, 'stale')
  assert.equal(health(samplePolicy.exits[0], { ip: null, time: 1 }, 2_000).status, 'unavailable')
  assert.equal(health(samplePolicy.exits[0], { ip: null, time: 1 }, 1 + FAILURE_LIFETIME).status, 'stale')
})

test('denies operations if a previously saved policy cannot be read', async () => {
  const host = mockHost({ storage: { 'egress-policy-v1': '{broken' } })
  const worker = await mountWorker({ default: (api) => activateWith(api, {
    agents: async () => [], bots: async () => []
  }) }, { host })
  try {
    assert.equal((await worker.hooks.fire('agent.launch.before', launch('codex'))).kind, 'deny')
    assert.match((await worker.request('egress.read', { refresh: false })).error ?? '', /无法读取/)
  } finally {
    await worker.deactivate()
  }
})

test('default activate never overwrites host native-bridge.json or launcher.mjs in test environments', async () => {
  const fakeHostProfile = await mkdtemp(join(tmpdir(), 'orca-egress-host-guard-'))
  const bridgeDir = join(fakeHostProfile, BRIDGE_DIR)
  const descriptorPath = join(bridgeDir, BRIDGE_FILE)
  const launcherPath = join(bridgeDir, 'launcher.mjs')
  const descriptorSentinel = JSON.stringify({ version: 1, port: 49999, key: 'a'.repeat(64), pid: 999999, instanceId: 'host-sentinel' })
  const launcherSentinel = '// host-launcher-sentinel\n'
  await mkdir(bridgeDir, { recursive: true })
  await writeFile(descriptorPath, descriptorSentinel, 'utf8')
  await writeFile(launcherPath, launcherSentinel, 'utf8')
  const prevProfile = process.env.ORCA_USER_DATA_PATH
  const prevTestFlag = process.env.ORCA_PLUGIN_TEST
  const prevOverride = process.env.ORCA_EGRESS_BRIDGE_DIR
  let worker: Awaited<ReturnType<typeof mountWorker>> | undefined
  try {
    process.env.ORCA_USER_DATA_PATH = fakeHostProfile
    process.env.ORCA_PLUGIN_TEST = '1'
    // Bare tmpdir() root must be rejected; override nested in ORCA_USER_DATA_PATH must also be rejected.
    process.env.ORCA_EGRESS_BRIDGE_DIR = tmpdir()
    assert.equal(resolveBridgeProfile(), undefined)
    process.env.ORCA_EGRESS_BRIDGE_DIR = join(fakeHostProfile, 'nested')
    assert.equal(resolveBridgeProfile(), undefined)
    // Directory names starting with '..' (like '..foo') inside tmpdir() are valid children, not parent traversal.
    const dotDotSibling = join(tmpdir(), '..egress-test-dir')
    assert.equal(isStrictlyInside(tmpdir(), dotDotSibling), true)
    assert.equal(isStrictlyInside(tmpdir(), tmpdir()), false)
    assert.equal(isTestEnvironment({ NODE_ENV: 'test' }, []), false)
    assert.equal(isTestEnvironment(), true)

    worker = await mountWorker({ default: activateDefault, deactivate }, { host: mockHost() })
    assert.equal(await readFile(descriptorPath, 'utf8'), descriptorSentinel)
    assert.equal(await readFile(launcherPath, 'utf8'), launcherSentinel)
  } finally {
    try {
      await worker?.deactivate()
    } catch {
      // Ensure environment variables and temporary directory are always restored.
    }
    if (prevProfile === undefined) delete process.env.ORCA_USER_DATA_PATH
    else process.env.ORCA_USER_DATA_PATH = prevProfile
    if (prevTestFlag === undefined) delete process.env.ORCA_PLUGIN_TEST
    else process.env.ORCA_PLUGIN_TEST = prevTestFlag
    if (prevOverride === undefined) delete process.env.ORCA_EGRESS_BRIDGE_DIR
    else process.env.ORCA_EGRESS_BRIDGE_DIR = prevOverride
    await rm(fakeHostProfile, { recursive: true, force: true, maxRetries: 2 })
  }
})

test('probeExit races echo targets concurrently, aborts the slower request, and handles HTTP 407 fast', async () => {
  let slowAborted = false
  let calls = 0
  const ip = await probeExit('http://127.0.0.1:18080', (_proxy, _target, signal) => {
    const index = calls++
    if (index === 0) {
      return new Promise<string>((_resolve, reject) => {
        signal?.addEventListener('abort', () => {
          slowAborted = true
          reject(new Error('timeout'))
        }, { once: true })
      })
    }
    return Promise.resolve('192.0.2.42')
  })
  assert.equal(ip, '192.0.2.42')
  assert.equal(slowAborted, true)

  const proxy407 = http.createServer((_req, res) => {
    res.writeHead(407, { connection: 'close' }).end()
  })
  proxy407.on('connect', (_req, socket) => {
    socket.end('HTTP/1.1 407 Proxy Authentication Required\r\nConnection: close\r\n\r\n')
  })
  await new Promise<void>((resolve) => proxy407.listen(0, '127.0.0.1', resolve))
  try {
    const addr = proxy407.address()
    if (!addr || typeof addr === 'string') throw new Error('unexpected address')
    const started = Date.now()
    const outcome = await probeExitDetailed('http://127.0.0.1:' + addr.port)
    assert.equal(outcome.ip, null)
    assert.equal(outcome.reason, 'auth-required')
    assert.ok(Date.now() - started < 1_500)
  } finally {
    proxy407.close()
    proxy407.closeAllConnections()
  }
})
