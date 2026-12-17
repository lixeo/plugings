import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assert, hostError, mockHost, mountWorker, test } from 'orca/testing'
import { assertValidSocketPath, selectSocketBaseDir } from './broker.mjs'
import { AGENT_ID, isAgentId, parsePolicy, selectRoute } from './policy.mjs'
import { hopHeaders } from './upstream.mjs'
import * as worker from './worker.mjs'

const policy = {
  version: 1, global: 'shared',
  upstreams: {
    shared: { host: '192.0.2.10', port: 8080, probe: 'https://example.test/health' },
    dedicated: { host: '2001:db8::10', port: 8080, probe: 'https://other.example.test/health' },
  },
  agents: { codex: 'dedicated', dsh: 'block' },
}

const event = {
  agent: 'future-cli', workspaceId: 'workspace', workspaceKind: 'folder' as const,
  command: '/bin/false', env: {},
}

test('unseen agent IDs inherit the default and overrides take precedence', () => {
  const parsed = parsePolicy(JSON.stringify(policy))
  assert.equal(selectRoute(parsed, 'future-cli').upstream?.id, 'shared')
  assert.equal(selectRoute(parsed, 'codex').upstream?.id, 'dedicated')
  assert.deepEqual(selectRoute(parsed, 'dsh'), { source: 'override', upstream: null })
})

test('ambiguous, unconfigured and credential-bearing upstreams are rejected', () => {
  const shared = policy.upstreams.shared
  for (const invalid of [
    { ...policy, global: 'missing' },
    { ...policy, upstreams: { ...policy.upstreams, duplicate: { ...shared, host: '::ffff:192.0.2.10' } } },
    { ...policy, upstreams: { ...policy.upstreams, shared: { ...shared, host: 'proxy.example.test' } } },
    { ...policy, upstreams: { ...policy.upstreams, shared: { ...shared, probe: 'https://user:pass@example.test/' } } },
  ]) {
    assert.throws(() => parsePolicy(JSON.stringify(invalid)))
  }
})

test('strict mode denies a launch without a configured executor', async () => {
  const host = mockHost({ settings: { strict: true, policy: JSON.stringify(policy), runtimePath: '' } })
  const mounted = await mountWorker(worker, { host })
  try {
    const decision = await mounted.hooks.fire('agent.launch.before', event)
    assert.equal(decision.kind, 'deny')
    assert.equal(host.callsOf('workspace.list').length, 0)
    assert.equal(mounted.refusals.length, 0)
  } finally {
    await mounted.deactivate()
  }
})

test('explicitly disabled strict mode leaves new launches alone', async () => {
  const mounted = await mountWorker(worker, {
    host: mockHost({ settings: { strict: false, policy: JSON.stringify(policy) } }),
  })
  try {
    assert.deepEqual(await mounted.hooks.fire('agent.launch.before', event), { kind: 'continue', event })
  } finally {
    await mounted.deactivate()
  }
})

test('a remote workspace is refused before the runtime is used', async () => {
  const host = mockHost({
    settings: { strict: true, policy: JSON.stringify(policy), runtimePath: '/abs/unused/launch.py' },
    results: {
      'workspace.list': { workspaces: [
        { id: 'workspace', kind: 'folder', name: 'Remote', path: '/work/remote', branch: null, hostId: 'ssh:fixture' },
      ], truncated: false },
    },
  })
  const mounted = await mountWorker(worker, { host })
  try {
    const decision = await mounted.hooks.fire('agent.launch.before', event)
    assert.equal(decision.kind, 'deny')
    if (decision.kind === 'deny') assert.match(decision.reason, /isolate this execution host/)
  } finally {
    await mounted.deactivate()
  }
})

test('hopHeaders strips array connection headers and mixed-case hop-by-hop keys', () => {
  const cleaned = hopHeaders({
    Connection: ['keep-alive', 'X-Custom-Hop'],
    'X-Custom-Hop': 'drop',
    'Proxy-Authorization': 'secret',
    'Content-Type': 'application/json',
  })
  assert.deepEqual(cleaned, { 'Content-Type': 'application/json' })
})

test('selectSocketBaseDir and assertValidSocketPath enforce 107-byte UTF-8 sun_path budget', () => {
  assert.equal(selectSocketBaseDir('/tmp/short'), '/tmp/short')
  // 28 Chinese characters = 84 UTF-8 bytes; with /orca-egress-XXXXXX/cli-999999.sock (36 bytes) > 107 bytes.
  const multiByteDir = '/' + '测试目录'.repeat(7)
  assert.equal(selectSocketBaseDir(multiByteDir), '/tmp')
  assert.equal(assertValidSocketPath('/tmp/orca-egress-abcdef/cli-1.sock'), '/tmp/orca-egress-abcdef/cli-1.sock')
  assert.throws(
    () => assertValidSocketPath(multiByteDir + '/orca-egress-abcdef/cli-1234567890.sock'),
    /Unix domain socket limit/
  )
})

test('agent ID pattern matches runtime/launch.py', () => {
  for (const valid of ['a', '1-cli', 'codex_2', 'future.cli']) {
    assert.equal(isAgentId(valid), true, valid)
    assert.equal(AGENT_ID.test(valid), true, valid)
  }
  for (const invalid of ['', 'Codex', ' bad', 'a b', '-cli']) {
    assert.equal(isAgentId(invalid), false, JSON.stringify(invalid))
  }
})

test('worker discovers the default runtime path but explicit paths win', () => {
  const home = join(tmpdir(), 'egress-home')
  const defaultFile = worker.defaultRuntimePath(home)
  assert.equal(defaultFile, join(home, '.local/libexec/orca-agent-egress/launch.py'))
  assert.deepEqual(worker.resolveRuntimePath({ runtimePath: '' }, {
    home, exists: (path: string) => path === defaultFile
  }), { runtimePath: defaultFile, source: 'default', error: null })
  assert.deepEqual(worker.resolveRuntimePath({ runtimePath: '' }, {
    home, exists: () => false
  }), { runtimePath: null, source: null, error: null })
  assert.equal(worker.resolveRuntimePath({ runtimePath: '/custom/launch.py' }, {
    home, exists: () => true
  }).runtimePath, '/custom/launch.py')
  assert.match(worker.resolveRuntimePath({ runtimePath: 'relative/launch.py' }, { home }).error ?? '', /absolute/)
})

test('runtime check cache respects TTL and does not cache failures', async () => {
  let clock = 1_000
  const cache = worker.createRuntimeCheckCache({ ttlMs: 100, now: () => clock })
  let calls = 0
  const run = async () => { calls++; return '/runtime/launch.py' }
  assert.equal(await cache.check('a', run), '/runtime/launch.py')
  clock += 50
  assert.equal(await cache.check('a', run), '/runtime/launch.py')
  assert.equal(calls, 1)
  clock += 100
  await cache.check('a', run)
  assert.equal(calls, 2)
  let failedCalls = 0
  const fail = async () => { failedCalls++; throw new Error('broken') }
  await assert.rejects(cache.check('b', fail), /broken/)
  await assert.rejects(cache.check('b', fail), /broken/)
  assert.equal(failedCalls, 2)
  assert.ok(worker.RUNTIME_CHECK_TTL_MS > 0)
})

test('panel configuration handlers validate and save settings', async () => {
  const policy = JSON.stringify({ version: 1, global: 'block', upstreams: {}, agents: {} })
  const host = mockHost({ settings: { strict: false, runtimePath: '', stateDirectory: '', policy } })
  const mounted = await mountWorker(worker, { host })
  try {
    const config = await mounted.request('egress.config')
    assert.equal(config.strict, false)
    assert.equal(config.policy, policy)
    const invalid = await mounted.request('egress.validate', {
      strict: true, runtimePath: 'relative/launch.py', stateDirectory: '', policy
    })
    assert.equal(invalid.ok, false)
    const nextPolicy = JSON.stringify({
      version: 1, global: 'shared',
      upstreams: { shared: { host: '127.0.0.1', port: 8080, probe: 'https://example.test/health' } },
      agents: {},
    })
    const saved = await mounted.request('egress.save', {
      strict: true, runtimePath: '/opt/egress/launch.py', stateDirectory: '', policy: nextPolicy
    })
    assert.equal(saved.ok, true)
    assert.equal(saved.config.effectiveRuntimePath, '/opt/egress/launch.py')
    assert.equal(saved.config.runtimePathSource, 'explicit')
    assert.equal(JSON.parse(host.data().settings.policy).global, 'shared')
  } finally {
    await mounted.deactivate()
  }
})

test('re-activation disposes the previous instance and drops stale settings loads', async () => {
  const disposed: string[] = []
  let releaseOld!: (value: unknown) => void
  let newStatus: (() => Promise<unknown>) | undefined
  const oldSettings = new Promise((resolve) => { releaseOld = resolve })
  const subscription = (tag: string) => ({ dispose: () => disposed.push(tag) })
  const makeHost = (settings: Promise<unknown>, tag: string) => ({
    settings: {
      get: () => settings,
      set: async () => ({ ok: true }),
      onDidChange: () => subscription(`${tag}:settings`),
    },
    host: { call: async () => { if (tag === 'old') disposed.push('old:host-call'); return { workspaces: [] } } },
    panels: {
      handle: (name: string, _handler: unknown) => {
        if (tag === 'new' && name === 'egress.status') newStatus = _handler as () => Promise<unknown>
        return subscription(`${tag}:${name}`)
      },
      post: () => { if (tag === 'old') disposed.push('old:post') },
    },
    commands: { register: () => subscription(`${tag}:command`) },
    hooks: { on: (_event: string, _handler: unknown) => subscription(`${tag}:hook`) },
  })
  try {
    worker.default(makeHost(oldSettings, 'old') as never)
    worker.default(makeHost(Promise.resolve({
      strict: false,
      policy: JSON.stringify({ version: 1, global: 'block', upstreams: {}, agents: {} }),
      runtimePath: '',
    }), 'new') as never)
    releaseOld({
      strict: true,
      policy: '{}',
      runtimePath: '/old/launch.py',
    })
    await new Promise((resolve) => setTimeout(resolve, 20))
    assert.equal(disposed.includes('old:settings'), true)
    assert.equal(disposed.includes('old:hook'), true)
    assert.equal(disposed.includes('old:host-call'), false)
    const state = await newStatus!()
    assert.equal((state as { strict: boolean }).strict, false)
    worker.deactivate()
    assert.equal(disposed.includes('new:settings'), true)
  } finally {
    worker.deactivate()
  }
})

test('strict defaults off unless explicitly enabled and config view reports read errors', async () => {
  const policyText = JSON.stringify({ version: 1, global: 'block', upstreams: {}, agents: {} })
  const defaultConfig = worker.readConfiguration({ policy: policyText }, { exists: () => false })
  assert.equal(defaultConfig.strict, false)
  assert.equal(defaultConfig.error, null)
  assert.equal(worker.readConfiguration({ strict: true, policy: policyText }, { exists: () => false }).strict, true)
  assert.equal(worker.readConfiguration({ strict: false, policy: policyText }, { exists: () => false }).strict, false)

  const host = mockHost({
    results: { 'settings.get': () => { throw hostError('unavailable', 'boom') } }
  })
  const mounted = await mountWorker(worker, { host })
  try {
    const view = await mounted.request('egress.config')
    assert.equal(view.strict, true)
    assert.equal(view.error, 'Orca settings could not be read.')
    const status = await mounted.request('egress.status')
    assert.equal(status.strict, true)
    assert.match(status.error ?? '', /could not be read/)
  } finally {
    await mounted.deactivate()
  }
})
