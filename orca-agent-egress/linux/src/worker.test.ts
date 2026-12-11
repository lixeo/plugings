import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { assertValidSocketPath, selectSocketBaseDir } from './broker.mjs'
import { parsePolicy, selectRoute } from './policy.mjs'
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
