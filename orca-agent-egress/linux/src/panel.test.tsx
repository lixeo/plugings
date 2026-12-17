import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'

const status = {
  strict: true, configured: true, updating: false, backend: 'configured', error: null,
  global: 'block', overrides: {}, sessions: [], upstreams: [], lastDenied: null,
}

function config(overrides: Record<string, unknown> = {}) {
  return {
    strict: false,
    runtimePath: '',
    stateDirectory: '',
    policy: JSON.stringify({ version: 1, global: 'block', upstreams: {}, agents: {} }, null, 2),
    defaultRuntimePath: '/home/example/.local/libexec/orca-agent-egress/launch.py',
    defaultRuntimeAvailable: true,
    effectiveRuntimePath: '/home/example/.local/libexec/orca-agent-egress/launch.py',
    runtimePathSource: 'default',
    runtimePathError: null,
    ...overrides,
  }
}

test('edits and saves verified config through structured controls', async () => {
  let saved: Record<string, unknown> | undefined
  let validated: Record<string, unknown> | undefined
  const host = mockHost({
    requests: {
      'egress.status': status,
      'egress.config': config(),
      'egress.validate': (input) => {
        validated = input as Record<string, unknown>
        return { ok: true }
      },
      'egress.save': (input) => {
        saved = input as Record<string, unknown>
        return { ok: true, config: config({ strict: input.strict, policy: input.policy }) }
      },
    }
  })
  const view = await mount(panel, { host })
  try {
    assert.ok(view.find({ text: /\.local\/libexec\/orca-agent-egress\/launch\.py/ }))
    await view.toggle({ label: 'Enforce isolation on supported agent launches' })
    await view.press({ text: 'Add upstream' })
    await view.type({ label: 'Probe URL' }, 'https://proxy-health.example.test/ready')
    await view.select({ label: 'Default rule' }, 'upstream-1')
    await view.press({ text: 'Add agent override' })
    await view.type({ label: 'Agent ID' }, 'codex')
    await view.press({ text: 'Validate configuration' })
    assert.ok(view.find({ text: 'Configuration is valid.' }))
    assert.equal(JSON.parse(String(validated?.policy)).upstreams['upstream-1'].probe, 'https://proxy-health.example.test/ready')
    await view.press({ text: 'Save configuration' })
    assert.ok(view.find({ text: 'Configuration saved.' }))
    assert.equal(saved?.strict, true)
    assert.deepEqual(view.errors, [])
  } finally {
    await view.unmount()
  }
})

test('shows validation errors and accepts advanced JSON editing', async () => {
  const host = mockHost({
    requests: {
      'egress.status': status,
      'egress.config': config({ policy: '{broken' }),
      'egress.validate': () => ({ ok: false, error: 'Upstream host must be an IPv4 or IPv6 literal with a valid TCP port.' }),
      'egress.save': () => ({ ok: false, error: 'invalid' }),
    }
  })
  const view = await mount(panel, { host })
  try {
    assert.ok(view.find({ text: /Policy must be valid JSON/ }))
    assert.ok(view.find({ text: /\.local\/libexec\/orca-agent-egress\/launch\.py/ }))
    const policy = JSON.stringify({
      version: 1, global: 'block',
      upstreams: { bad: { host: 'example.test', port: 8080, probe: 'https://example.test/health' } },
      agents: {},
    })
    await view.type({ label: 'Proxy policy JSON' }, policy, { replace: true })
    await view.toggle({ label: 'Enforce isolation on supported agent launches' })
    await view.press({ text: 'Validate configuration' })
    assert.ok(view.find({ text: 'Upstream host must be an IPv4 or IPv6 literal with a valid TCP port.' }))
    assert.deepEqual(view.errors, [])
  } finally {
    await view.unmount()
  }
})
