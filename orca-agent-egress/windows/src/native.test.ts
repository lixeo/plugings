import { execFile } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { isAbsolute, join, relative } from 'node:path'
import { promisify } from 'node:util'
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { startNativeBridge } from './native-bridge'
import { codexTerminalArgs, launchOverlay, selectedBot } from './native-launcher.mjs'
import { samplePolicy } from './panel.check.ts'
import { activateWith } from './worker'

const exec = promisify(execFile)
const primary = samplePolicy.exits[0]
const secondary = samplePolicy.exits[1]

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
  const inherited = Object.fromEntries(Object.entries(process.env).filter(([name]) => name.toUpperCase() !== 'HTTPS_PROXY'))
  const env = { ...inherited, ELECTRON_RUN_AS_NODE: '1', ORCA_USER_DATA_PATH: fixture.path,
    ORCA_STRUCTURED_SESSION: '1', ORCA_AGENT_SESSION_ID: 'test-session',
    https_proxy: 'http://old:9999', EGRESS_TEST_VALUE: 'kept' }
  const args = [bridge.launcher, '--agent', 'codex', '--', node, '-p',
    'JSON.stringify([process.env.HTTPS_PROXY, process.env.https_proxy ?? null, process.env.EGRESS_TEST_VALUE])']
  try {
    const { stdout } = await exec(node, args, { env, timeout: 8_000, windowsHide: true })
    assert.deepEqual(JSON.parse(stdout), [primary.url, process.platform === 'win32' ? primary.url : null, 'kept'])
    bridge.close()
    await assert.rejects(exec(node, args, { env, timeout: 8_000, windowsHide: true }), /拒绝|ECONNREFUSED|认证失败/)
    const terminalEnv = { ...env, ORCA_STRUCTURED_SESSION: '' }
    const terminal = await exec(node, args, { env: terminalEnv, timeout: 8_000, windowsHide: true })
    assert.deepEqual(JSON.parse(terminal.stdout), [process.platform === 'win32' ? 'http://old:9999' : null, 'http://old:9999', 'kept'])
  } finally {
    bridge.close()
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
  assert.deepEqual(await codexTerminalArgs('codex.exe', ['hello'], {}, help), ['--no-daemon', 'hello'])
  assert.deepEqual(await codexTerminalArgs('node.exe', ['/cli/codex.js', 'hello'], {}, help),
    ['/cli/codex.js', '--no-daemon', 'hello'])
  assert.deepEqual(await codexTerminalArgs('codex', ['hello'], {}, async () => 'old binary'), ['hello'])
  for (const args of [['--remote=ws://localhost:6543'], ['agents'], ['--no-daemon'], ['app-server']]) {
    assert.deepEqual(await codexTerminalArgs('codex', args, {}, help), args)
  }
  assert.deepEqual(await codexTerminalArgs('codex', ['hello'], { ORCA_CODEX_ISOLATE: '0' }, help), ['hello'])
})
