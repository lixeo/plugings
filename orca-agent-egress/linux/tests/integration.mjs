import assert from 'node:assert/strict'
import { execFile, spawn, spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import dgram from 'node:dgram'
import { once } from 'node:events'
import { closeSync, openSync } from 'node:fs'
import { access, copyFile, mkdir, mkdtemp, readdir, readFile, readlink, rename, rm, writeFile } from 'node:fs/promises'
import http from 'node:http'
import https from 'node:https'
import net from 'node:net'
import { dirname, join, resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { test } from 'node:test'
import { EgressBroker } from '../src/broker.mjs'
import { parsePolicy } from '../src/policy.mjs'
import activate, { deactivate } from '../src/worker.mjs'
import { at, fixtureProxy, hostAddress, target, trackedServer } from './loopback.mjs'

const execute = promisify(execFile)
const runtime = resolve(process.env.ORCA_EGRESS_TEST_RUNTIME ??
  fileURLToPath(new URL('../runtime/build/launch.py', import.meta.url)))
const clientSource = fileURLToPath(new URL('./client.py', import.meta.url))
const quote = (value) => "'" + value.replaceAll("'", "'\\''") + "'"
const PYTHON = '/usr/bin/python3'
const PTY = '/usr/bin/script'

async function waitFor(sample, label, timeout = 5000) {
  const until = Date.now() + timeout
  while (Date.now() < until) {
    const value = await sample()
    if (value) return value
    await delay(20)
  }
  assert.fail(`Timed out waiting for ${label}`)
}

async function readResult(path) {
  try {
    return JSON.parse(await readFile(path, 'utf8'))
  } catch (error) {
    if (error.code === 'ENOENT') return null
    throw error
  }
}

async function udpTarget(host, messages) {
  const server = dgram.createSocket(host === '::1' ? 'udp6' : 'udp4')
  server.on('message', (message) => messages.push(message.toString('hex')))
  server.bind(0, host)
  await once(server, 'listening')
  return server
}

function fixtureHost(settings, workspace) {
  let handleLaunch
  let requestStatus
  let onChange
  const host = {
    settings: {
      async get() { return { ...settings } },
      onDidChange(listener) { onChange = listener; return { dispose() {} } },
    },
    host: {
      async call(method) {
        if (method === 'workspace.list') return { workspaces: [{ id: 'test', hostId: 'local', path: workspace }] }
        if (method !== 'statusBar.update') throw new Error(`Unexpected host method ${method}`)
      },
    },
    panels: {
      handle(name, handler) { requestStatus = handler; return { dispose() {} } },
      post() {},
    },
    commands: { register() { return { dispose() {} } } },
    hooks: { on(name, handler) { handleLaunch = handler; return { dispose() {} } } },
  }
  return {
    start: () => activate(host),
    status: () => requestStatus(),
    launch: (agent, command, workspaceId = 'test') => handleLaunch({
      agent, command, workspaceId, workspaceKind: 'folder', env: {},
    }, (event) => event),
    binding: (event) => handleLaunch({ egressProtocol: 1, ...event }, () => {
      assert.fail('An egress protocol request must return directly')
    }),
    update(values) { Object.assign(settings, values); onChange(); return requestStatus() },
  }
}

test('active upstreams recheck idle tunnels and recover independently', async (t) => {
  const observed = []
  const probeFails = new Set()
  const origin = await target('127.0.0.1', observed, probeFails)
  const shared = await fixtureProxy('shared', '127.0.0.1', origin, null)
  const dedicated = await fixtureProxy('dedicated', '127.0.0.1', origin, null)
  const broker = new EgressBroker({ healthIntervalMs: 80, retryMs: 80 })
  t.after(async () => {
    broker.close()
    await Promise.all([shared.stop(), dedicated.stop(), origin.stop()])
  })
  const probe = `http://health.test:${origin.port}/health`
  broker.apply(parsePolicy(JSON.stringify({
    version: 1, global: 'shared', agents: { codex: 'dedicated' },
    upstreams: {
      shared: { host: '127.0.0.1', port: shared.port, probe },
      dedicated: { host: '127.0.0.1', port: dedicated.port, probe },
    },
  })))
  async function get(binding, path) {
    const [response] = await once(http.get({ socketPath: binding.path, path }), 'response')
    response.resume()
    return response.statusCode
  }
  async function attach(agent) {
    const binding = await broker.prepare({ agent })
    assert.equal(await get(binding, '/_orca_egress_attach'), 200)
    return binding
  }
  const first = await attach('codex')
  const other = await attach('antigravity')
  const url = (path) => `http://fixture.test:${origin.port}${path}`
  const probes = (via) => observed.filter((r) => r.via === via && r.path === '/health').length
  assert.equal(await get(other, url('/shared-before')), 200)
  const connect = http.request({ socketPath: first.path, method: 'CONNECT', path: `fixture.test:${origin.port}` })
  const connected = once(connect, 'connect')
  connect.end()
  const [response, stream] = await connected
  assert.equal(response.statusCode, 200)
  stream.resume()
  stream.write('GET /hold-idle HTTP/1.1\r\nHost: fixture.test\r\n\r\n')
  const held = await waitFor(() => observed.find((r) => r.path === '/hold-idle' && r.open), 'open idle tunnel')
  assert.equal(held.via, hostAddress.dedicated)

  probeFails.add(hostAddress.dedicated)
  await waitFor(() => !held.open, 'health failure to close the idle tunnel without another request', 2000)
  assert.equal(await get(first, url('/while-blocked')), 503)
  assert.ok(!observed.some((r) => r.path === '/while-blocked'))
  assert.equal(await get(other, url('/shared-during-failure')), 200)
  assert.ok(observed.some((r) => r.path === '/shared-during-failure' && r.via === hostAddress.shared))

  const stoppedAt = observed.length
  probeFails.delete(hostAddress.dedicated)
  await waitFor(() => broker.snapshot().upstreams.find((p) => p.id === 'dedicated').state === 'ready', 'recovery probe')
  assert.equal(await get(first, url('/after-recovery')), 200)
  const recovered = observed.slice(stoppedAt).filter((r) => r.via === hostAddress.dedicated)
  assert.equal(recovered[0].path, '/health')
  assert.ok(recovered.some((r) => r.path === '/after-recovery'))
  broker.release(first.bindingId)
  const sharedCount = probes(hostAddress.shared)
  await waitFor(() => probes(hostAddress.shared) > sharedCount, 'remaining attached route to recheck')
  const dedicatedCount = probes(hostAddress.dedicated)
  await waitFor(() => probes(hostAddress.shared) >= sharedCount + 3, 'subsequent health checks')
  assert.equal(probes(hostAddress.dedicated), dedicatedCount)
})

test('the worker and isolated Linux CLI share fail-closed proxy policy', { timeout: 65000 }, async (t) => {
  const root = await mkdtemp('/tmp/orca-egress-test-')
  const workspace = join(root, "workspace ' cli")
  const client = join(workspace, 'client.py')
  await mkdir(workspace)
  const exits = []
  let serial = 0
  let unixConnections = 0
  const observations = []
  const datagrams = []
  const probeFails = new Set()
  const resources = []
  t.after(async () => {
    deactivate()
    for (const { proc } of exits) if (proc.exitCode === null) proc.kill('SIGTERM')
    await Promise.allSettled(exits.map(({ done }) => done))
    for (const stop of resources.reverse()) await stop()
    await rm(root, { recursive: true, force: true })
  })
  await copyFile(clientSource, client)

  const origin4 = await target('127.0.0.1', observations, probeFails)
  resources.push(() => origin4.stop())
  const origin6 = await target('::1', observations, probeFails)
  resources.push(() => origin6.stop())
  const shared = await fixtureProxy('shared', '127.0.0.1', origin4, origin6)
  resources.push(shared.stop)
  const dedicated = await fixtureProxy('dedicated', '::1', origin4, origin6)
  resources.push(dedicated.stop)
  const udp4 = await udpTarget('127.0.0.1', datagrams)
  resources.push(() => udp4.close())
  const udp6 = await udpTarget('::1', datagrams)
  resources.push(() => udp6.close())
  const unix = net.createServer((stream) => {
    unixConnections++
    stream.resume()
    stream.end()
  })
  const unixPath = join(workspace, 'host.sock')
  unix.listen(unixPath)
  await once(unix, 'listening')
  resources.push(() => new Promise((resolve) => unix.close(resolve)))

  const ipv4 = (path) => `http://127.0.0.1:${origin4.port}${path}`
  const ipv6 = (path) => `http://[::1]:${origin6.port}${path}`
  const hostname = (path) => `http://fixture.test:${origin4.port}${path}`
  const udp = (server) => ({ kind: 'udp', host: server.address().address, port: server.address().port })
  const unixAction = { kind: 'unix', path: unixPath }
  for (const action of [
    { kind: 'direct', url: ipv4('/outside-v4') }, { kind: 'direct', url: ipv6('/outside-v6') },
    udp(udp4), udp(udp6), unixAction,
  ]) {
    const { stdout } = await execute(PYTHON, ['-I', client, 'once', JSON.stringify(action)])
    const result = JSON.parse(stdout)
    assert.ok(result.exit === 0 || result.sent)
  }
  await waitFor(() => observations.length === 2 && datagrams.length === 2 && unixConnections === 1,
    'direct TCP/UDP and pathname socket positive controls')

  const policy = {
    version: 1, global: 'shared', agents: { antigravity: 'dedicated', dsh: 'block' },
    upstreams: {
      shared: { host: '127.0.0.1', port: shared.port, probe: `http://health.test:${origin4.port}/health` },
      dedicated: { host: '::1', port: dedicated.port, probe: `http://health.test:${origin4.port}/health` },
    },
  }
  const host = fixtureHost({
    strict: true, runtimePath: runtime, stateDirectory: join(root, 'state'), policy: JSON.stringify(policy),
  }, workspace)
  host.start()
  async function attach(agent) {
    const name = `cli${++serial}`
    const command = [PYTHON, '-I', client, name].map(quote).join(' ')
    const decision = await host.launch(agent, command)
    assert.equal(decision?.deny, undefined)
    assert.notEqual(decision.command, command, 'the actual worker must install the launcher')
    const output = openSync(join(root, `${name}.log`), 'w')
    const proc = spawn(PTY, ['-eqc', `exec ${decision.command}`, '/dev/null'], {
      cwd: workspace, stdio: ['ignore', output, output],
      env: { PATH: '/usr/bin:/bin', SHELL: '/bin/bash', NO_PROXY: '*' },
    })
    closeSync(output)
    const done = once(proc, 'exit')
    exits.push({ proc, done })
    const ready = await waitFor(async () => {
      if (proc.exitCode !== null) assert.fail(await readFile(join(root, `${name}.log`), 'utf8'))
      return readResult(join(workspace, `${name}.ready`))
    }, `${agent} guarded agent`)
    assert.notEqual(ready.namespace, await readlink('/proc/self/ns/net'))
    assert.equal(ready.tty, true)
    assert.equal(ready.seccomp, '2')
    assert.deepEqual(ready.interfaces.map((line) => line.trim().split(':')[0]), ['lo'])
    return async (action) => {
      const response = join(workspace, `${name}.response`)
      await rm(response, { force: true })
      const file = join(workspace, `${name}.request`)
      await writeFile(`${file}.tmp`, JSON.stringify(action))
      await rename(`${file}.tmp`, file)
      return waitFor(() => readResult(response), `${agent} ${action.kind}`)
    }
  }

  const codex = await attach('codex')
  const antigravity = await attach('antigravity')
  const dsh = await attach('dsh')
  const newAgent = await attach('future-agent')
  const status = () => host.status()
  const get = (agent, path, kind = 'http') => agent({ kind, url: hostname(path) })
  const reached = (path, via) => observations.some((row) => row.path === path && row.via === hostAddress[via])
  const blocked = async (agent, path) => {
    assert.notEqual((await get(agent, path)).exit, 0)
    assert.notEqual((await agent({ kind: 'direct', url: ipv4(path) })).exit, 0)
    assert.ok(!observations.some((row) => row.path === path), `target must see zero requests for ${path}`)
  }

  assert.equal((await get(codex, '/global')).exit, 0)
  assert.equal((await codex({ kind: 'http', url: hostname('/strip-proxy-authorization'), fixture_header: true })).exit, 0)
  assert.equal((await get(newAgent, '/future', 'tunnel')).exit, 0)
  assert.equal((await get(antigravity, '/override')).exit, 0)
  assert.equal((await antigravity({ kind: 'http', url: ipv6('/ipv6-through-proxy') })).exit, 0)
  assert.ok(reached('/global', 'shared') && reached('/future', 'shared') && reached('/override', 'dedicated'))
  assert.ok(observations.some((row) => row.path === '/ipv6-through-proxy' && row.fixture === 'dedicated'))
  assert.ok(shared.seen.some(({ path }) => path.startsWith('http://fixture.test:')))
  assert.deepEqual((await status()).sessions.map(({ agent, binding, source, egress }) => [agent, binding, source, egress]),
    [
      ['codex', 'enforced', 'global', 'proxy-ready'],
      ['antigravity', 'enforced', 'override', 'proxy-ready'],
      ['dsh', 'enforced', 'override', 'policy-block'],
      ['future-agent', 'enforced', 'global', 'proxy-ready'],
    ])
  await blocked(dsh, '/explicit-block')

  assert.notEqual((await codex({ kind: 'direct', url: ipv6('/direct-v6') })).exit, 0)
  await codex(udp(udp4))
  await codex(udp(udp6))
  assert.equal((await codex(unixAction)).errno, 97)
  assert.ok(!observations.some((row) => row.path === '/direct-v6'))
  assert.equal(datagrams.length, 2, 'only the two outside positive-control DNS packets reached the listeners')
  assert.equal(unixConnections, 1, 'only the outside positive control reached the pathname socket')

  await antigravity({ kind: 'hold', name: 'authHold', url: hostname('/hold-before-auth-failure') })
  await waitFor(() => observations.some((row) => row.path === '/hold-before-auth-failure' && row.open), 'active dedicated tunnel')
  dedicated.deny = true
  await blocked(antigravity, '/dedicated-auth-failure')
  await waitFor(() => observations.some((row) => row.path === '/hold-before-auth-failure' && !row.open),
    'existing tunnel terminated after dedicated proxy refuses a new connection')
  assert.equal((await status()).sessions[1].egress, 'proxy-authentication')
  assert.equal((await get(codex, '/shared-during-dedicated-auth-failure')).exit, 0)
  assert.ok(reached('/shared-during-dedicated-auth-failure', 'shared'))
  await dedicated.stop()
  await blocked(antigravity, '/dedicated-offline')
  assert.equal((await get(newAgent, '/other-while-dedicated-offline')).exit, 0)

  probeFails.add(hostAddress.dedicated)
  dedicated.deny = false
  await dedicated.start()
  await waitFor(async () => (await status()).sessions[1].egress === 'probe-status', 'failed end-to-end probe')
  await blocked(antigravity, '/dedicated-probe-invalid')
  probeFails.delete(hostAddress.dedicated)
  await waitFor(async () => (await status()).sessions[1].egress === 'proxy-ready', 'dedicated end-to-end recovery', 6000)
  assert.equal((await get(antigravity, '/dedicated-recovered', 'tunnel')).exit, 0)

  await newAgent({ kind: 'hold', name: 'sharedHold', url: hostname('/hold-shared') })
  await waitFor(() => observations.some((row) => row.path === '/hold-shared' && row.open), 'shared tunnel in flight')
  await shared.stop()
  await blocked(codex, '/shared-offline-codex')
  await blocked(newAgent, '/shared-offline-future')
  await waitFor(() => observations.some((row) => row.path === '/hold-shared' && !row.open), 'closed failed tunnel')
  assert.equal((await get(antigravity, '/override-during-shared-fault')).exit, 0)
  assert.ok(reached('/override-during-shared-fault', 'dedicated'))
  await shared.start()
  await waitFor(async () => (await status()).sessions[0].egress === 'proxy-ready', 'shared end-to-end recovery', 6000)
  assert.equal((await get(codex, '/shared-recovered')).exit, 0)
  assert.equal((await get(newAgent, '/future-recovered')).exit, 0)

  await codex({ kind: 'hold', name: 'codexHold', url: hostname('/hold-rule-change') })
  await antigravity({ kind: 'hold', name: 'dedicatedHold', url: hostname('/hold-unaffected') })
  await waitFor(() => observations.filter((row) => row.path.startsWith('/hold-') && row.open).length === 2, 'two open tunnels')
  policy.agents.codex = 'dedicated'
  await host.update({ policy: JSON.stringify(policy) })
  await waitFor(() => observations.some((row) => row.path === '/hold-rule-change' && !row.open), 'reassigned tunnel cut')
  assert.ok(observations.some((row) => row.path === '/hold-unaffected' && row.open))
  assert.equal((await get(codex, '/rule-reassigned')).exit, 0)
  assert.ok(reached('/rule-reassigned', 'dedicated'))
  assert.equal((await get(newAgent, '/rule-inherited')).exit, 0)
  assert.ok(reached('/rule-inherited', 'shared'))
  await delay(4200)
  assert.equal((await antigravity({ kind: 'hold-status', name: 'dedicatedHold' })).exit, null,
    'an unaffected tunnel survives both policy change and the CONNECT timeout')

  await host.update({ policy: '{ invalid' })
  await blocked(codex, '/invalid-rules')
  assert.ok((await host.launch('codex', '/bin/false')).deny)
  await host.update({ policy: JSON.stringify(policy) })
  assert.ok((await host.launch('codex', '/bin/false', null)).deny)
  const nested = join(workspace, 'nested')
  await mkdir(nested)
  const subdirectory = await host.launch('dsh', 'pwd > cwd')
  await execute(PTY, ['-eqc', `exec ${subdirectory.command}`, '/dev/null'], { cwd: nested })
  assert.equal((await readFile(join(nested, 'cwd'), 'utf8')).trim(), nested)
  const marker = join(workspace, 'must-not-run')
  const unstarted = await host.launch('dsh', `/usr/bin/touch ${quote(marker)}`)
  deactivate()
  await assert.rejects(execute(PTY, ['-eqc', `exec ${unstarted.command}`, '/dev/null'], { cwd: workspace }),
    { stdout: /broker unavailable/ })
  await assert.rejects(access(marker), { code: 'ENOENT' })
  host.start()
  await blocked(codex, '/broker-restarted-old-session')
  assert.equal((await status()).sessions.length, 0)
  const relaunched = await attach('codex')
  assert.equal((await get(relaunched, '/broker-restarted-new-session')).exit, 0)
  await host.update({ runtimePath: `${root}/missing.py` })
  assert.match((await host.launch('codex', '/bin/false')).deny, /could not install isolation/)
  assert.equal((await get(relaunched, '/existing-still-isolated')).exit, 0)
  assert.ok(reached('/existing-still-isolated', 'dedicated'))
  await host.update({ strict: false })
  await blocked(relaunched, '/strict-disabled-running-session')
  assert.equal(await host.launch('codex', '/bin/false'), undefined)

  assert.equal(observations.filter(({ via }) => via === hostAddress.direct).length, 1)
  assert.equal(observations.filter(({ via, fixture }) => via === '::1' && !fixture).length, 1)
  assert.ok(shared.seen.every(({ authorization }) => authorization === undefined))
  assert.ok(dedicated.seen.every(({ authorization }) => authorization === undefined))
  t.diagnostic(`target requests: ${JSON.stringify({
    outsideDirect: 2,
    protectedDirect: 0,
    proxyShared: observations.filter(({ via }) => via === hostAddress.shared).length,
    proxyDedicated: observations.filter(({ via, fixture }) => via === hostAddress.dedicated || fixture === 'dedicated' && via === '::1').length,
    udpOutside: 2, udpProtected: 0, unixOutside: 1, unixProtected: 0,
  })}`)
})

class ProviderOutput {
  #iterator
  #bytes = Buffer.alloc(0)

  constructor(stream) {
    this.#iterator = stream[Symbol.asyncIterator]()
  }

  async #next() {
    const chunk = await this.#iterator.next()
    assert.ok(!chunk.done, 'provider output ended mid-message')
    this.#bytes = Buffer.concat([this.#bytes, chunk.value])
  }

  async bytes(count) {
    while (this.#bytes.length < count) await this.#next()
    const value = this.#bytes.subarray(0, count)
    this.#bytes = this.#bytes.subarray(count)
    return value
  }

  async line() {
    while (!this.#bytes.includes(10)) await this.#next()
    return (await this.bytes(this.#bytes.indexOf(10) + 1)).toString().slice(0, -1)
  }

  async json() {
    return JSON.parse(await this.line())
  }
}

async function namespaceGone(namespace) {
  const entries = (await readdir('/proc')).filter((name) => /^\d+$/.test(name))
  const links = await Promise.all(entries.map((pid) => readlink(`/proc/${pid}/ns/net`).catch(() => null)))
  return !links.includes(namespace)
}

test('protocol bindings launch a provider over genuine pipes and share proxy policy', { timeout: 40000 }, async (t) => {
  const root = await mkdtemp('/tmp/orca-egress-provider-')
  const workspace = join(root, "workspace ' provider")
  const cwd = join(workspace, 'subdirectory')
  const client = join(workspace, 'client.py')
  await mkdir(cwd, { recursive: true })
  const processes = []
  const servers = []
  t.after(async () => {
    deactivate()
    for (const { child } of processes) {
      if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM')
    }
    await Promise.allSettled(processes.map(({ done }) => done))
    for (const stop of servers.reverse()) await stop()
    await rm(root, { recursive: true, force: true })
  })
  await copyFile(clientSource, client)

  const raw = spawnSync(PYTHON, ['-I', '-c', 'import os,socket; print(",".join(socket.socket(fileno=os.dup(fd)).family.name for fd in range(3)))'], {
    encoding: 'utf8', stdio: ['pipe', 'pipe', 'pipe'],
  })
  assert.equal(raw.stdout.trim(), 'AF_UNIX,AF_UNIX,AF_UNIX')
  const rejected = spawnSync(join(dirname(runtime), 'guard'), ['--check'], {
    encoding: 'utf8', stdio: ['pipe', 'pipe', 'pipe'],
  })
  assert.equal(rejected.status, 125)
  assert.match(rejected.stderr, /could not install process restrictions/)

  const observations = []
  const probeFails = new Set()
  const origin4 = await target('127.0.0.1', observations, probeFails)
  servers.push(() => origin4.stop())
  const origin6 = await target('::1', observations, probeFails)
  servers.push(() => origin6.stop())
  const shared = await fixtureProxy('shared', '127.0.0.1', origin4, origin6)
  servers.push(shared.stop)
  const dedicated = await fixtureProxy('dedicated', '::1', origin4, origin6)
  servers.push(dedicated.stop)
  const host = fixtureHost({
    strict: true, runtimePath: runtime, stateDirectory: join(root, 'state'),
    policy: JSON.stringify({
      version: 1, global: 'shared', agents: { codex: 'dedicated', dsh: 'block' },
      upstreams: {
        shared: { host: '127.0.0.1', port: shared.port, probe: `http://health.test:${origin4.port}/health` },
        dedicated: { host: '::1', port: dedicated.port, probe: `http://health.test:${origin4.port}/health` },
      },
    }),
  }, workspace)
  host.start()
  const argv = ['', '--leading', 'two\nlines', '$(touch unpacked)', "quote ' \" and 名字", '--']
  const spec = (agent, extra = {}) => ({
    action: 'prepare', requestId: randomUUID(), executionHost: 'local', agent,
    sessionId: `provider-${agent}`, workspaceId: null, workspacePath: workspace, cwd,
    file: PYTHON, args: ['-I', client, 'structured', ...argv], stdio: 'pipe', ...extra,
  })
  const inspect = (bindingId) => host.binding({ action: 'inspect', bindingId })
  const origin = (path) => `http://127.0.0.1:${origin4.port}${path}`
  const observed = (path, via) => observations.some((item) => item.path === path && item.via === hostAddress[via])

  for (const [label, proxy] of [
    ['direct', ''], ['shared', `http://127.0.0.1:${shared.port}`], ['dedicated', `http://[::1]:${dedicated.port}`],
  ]) {
    await execute('/usr/bin/curl', ['--fail', '--silent', '--noproxy', '', '--proxy', proxy, origin(`/outside-${label}`)])
    assert.ok(observed(`/outside-${label}`, label))
  }

  assert.equal((await host.binding(spec('codex', { executionHost: 'ssh:fixture' }))).kind, 'denied')
  assert.equal((await host.binding(spec('codex', { cwd: root }))).kind, 'denied')
  assert.equal((await host.binding(spec('codex', { egressProtocol: 2 }))).kind, 'denied')
  const legacyRuntime = join(root, 'legacy-runtime.py')
  await writeFile(legacyRuntime, 'print(\'{"protocol":1}\')\n')
  await host.update({ runtimePath: legacyRuntime })
  assert.equal((await host.binding(spec('codex'))).kind, 'denied')
  await host.update({ runtimePath: runtime })
  const primary = spec('future-provider', { file: 'python3' })
  const [binding, replay] = await Promise.all([host.binding(primary), host.binding(primary)])
  assert.equal(binding.kind, 'prepared')
  assert.equal(binding.requestId, primary.requestId)
  assert.deepEqual(replay, binding)
  assert.equal((await host.binding({ ...primary, args: ['/bin/false'] })).kind, 'denied')

  async function attach(prepared) {
    assert.equal(prepared.kind, 'prepared', prepared.reason)
    assert.deepEqual(await inspect(prepared.bindingId), { egressProtocol: 1, kind: 'pending' })
    const child = spawn(prepared.file, prepared.args, {
      cwd: workspace, stdio: ['pipe', 'pipe', 'pipe', 'pipe'],
      env: { PATH: '/usr/bin:/bin', NO_PROXY: '*' },
    })
    const done = once(child, 'close')
    processes.push({ child, done })
    child.stdin.on('error', () => {})
    const stdout = new ProviderOutput(child.stdout)
    const stderr = new ProviderOutput(child.stderr)
    const identity = await stdout.json()
    assert.deepEqual(identity.argv, argv)
    assert.equal(identity.cwd, cwd)
    assert.deepEqual(identity.pipes, [true, true, true])
    assert.equal(identity.extraFd, false)
    assert.notEqual(identity.namespace, await readlink('/proc/self/ns/net'))
    assert.deepEqual(await inspect(prepared.bindingId), { egressProtocol: 1, kind: 'enforced' })
    const send = (action) => child.stdin.write(`${JSON.stringify(action)}\n`)
    const request = async (action) => {
      send(action)
      return stdout.json()
    }
    const end = async () => {
      child.stdin.end()
      assert.equal(await stdout.line(), 'stdin EOF')
      assert.equal(await stderr.line(), 'provider stderr EOF')
      assert.deepEqual(await done, [37, null])
      await waitFor(() => namespaceGone(identity.namespace), 'provider namespace cleanup')
    }
    return { child, done, end, identity, stdout, stderr, send, request, bindingId: prepared.bindingId }
  }

  const inherited = await attach(binding)
  assert.equal(inherited.identity.executableArgv0, 'python3')
  const override = await attach(await host.binding(spec('codex')))
  const offline = await attach(await host.binding(spec('dsh')))
  const bytes = Buffer.alloc(1024 * 1024)
  for (let offset = 0; offset < bytes.length; offset++) bytes[offset] = offset % 251
  inherited.send({ kind: 'exchange', size: bytes.length })
  inherited.child.stdin.write(bytes)
  await delay(50)
  const [echo, diagnostic] = await Promise.all([inherited.stdout.bytes(bytes.length), inherited.stderr.bytes(bytes.length)])
  assert.deepEqual(echo, bytes)
  assert.deepEqual(diagnostic, Buffer.from(bytes).reverse())

  const requestHttp = (agent, path, kind = 'http') => agent.request({ kind, url: origin(path) })
  const blocked = async (agent, path) => {
    assert.notEqual((await requestHttp(agent, path)).exit, 0)
    assert.notEqual((await requestHttp(agent, path, 'direct')).exit, 0)
    assert.ok(!observations.some((item) => item.path === path), `none of the attempts may reach ${path}`)
    assert.equal((await inspect(agent.bindingId)).kind, 'enforced')
  }
  assert.equal((await requestHttp(inherited, '/provider-inherited')).exit, 0)
  assert.equal((await requestHttp(override, '/provider-override')).exit, 0)
  assert.ok(observed('/provider-inherited', 'shared') && observed('/provider-override', 'dedicated'))
  assert.notEqual((await requestHttp(inherited, '/provider-direct', 'direct')).exit, 0)
  await blocked(offline, '/provider-rule-block')
  await offline.end()

  await dedicated.stop()
  await blocked(override, '/provider-dedicated-offline')
  assert.equal((await requestHttp(inherited, '/provider-shared-independent')).exit, 0)
  await dedicated.start()
  await waitFor(async () => (await host.status()).upstreams.find(({ id }) => id === 'dedicated')?.state === 'ready',
    'structured provider proxy recovery', 6000)
  assert.equal((await requestHttp(override, '/provider-dedicated-restored')).exit, 0)
  assert.ok(observed('/provider-dedicated-restored', 'dedicated'))

  assert.deepEqual(await host.binding({ action: 'release', bindingId: override.bindingId }),
    { egressProtocol: 1, kind: 'released' })
  assert.equal((await inspect(override.bindingId)).kind, 'missing')
  assert.notEqual((await requestHttp(override, '/provider-released')).exit, 0)
  assert.ok(!observations.some((item) => item.path === '/provider-released'))
  await override.end()

  deactivate()
  host.start()
  assert.equal((await inspect(inherited.bindingId)).kind, 'missing')
  assert.notEqual((await requestHttp(inherited, '/provider-old-worker')).exit, 0)
  assert.ok((await inherited.request({ kind: 'descendant' })).pid > 0)
  await inherited.end()

  const replacement = await attach(await host.binding(spec('future-provider')))
  assert.notEqual(replacement.bindingId, binding.bindingId)
  assert.equal((await requestHttp(replacement, '/provider-new-worker')).exit, 0)
  assert.ok((await replacement.request({ kind: 'descendant' })).pid > 0)
  assert.equal(await namespaceGone(replacement.identity.namespace), false)
  replacement.child.kill('SIGTERM')
  assert.deepEqual(await replacement.done, [null, 'SIGTERM'])
  await waitFor(() => namespaceGone(replacement.identity.namespace), 'cancelled provider and helper cleanup')
  await waitFor(async () => (await inspect(replacement.bindingId)).kind === 'missing', 'released cancellation binding')

  const pipeEof = await host.binding(spec('dsh', {
    args: ['-I', '-c', 'import os, sys; os.write(1, b"stdout done\\n"); os.close(1); assert os.read(0, 1) == b"x"; os.write(2, b"stderr after stdout EOF\\n"); sys.exit(41)'],
  }))
  assert.equal(pipeEof.kind, 'prepared')
  const split = spawn(pipeEof.file, pipeEof.args, { cwd: workspace, stdio: ['pipe', 'pipe', 'pipe'] })
  const splitDone = once(split, 'close')
  processes.push({ child: split, done: splitDone })
  const splitStdout = once(split.stdout, 'end')
  assert.equal(await new ProviderOutput(split.stdout).line(), 'stdout done')
  await splitStdout
  assert.equal(split.exitCode, null)
  split.stdin.end('x')
  assert.equal(await new ProviderOutput(split.stderr).line(), 'stderr after stdout EOF')
  assert.deepEqual(await splitDone, [41, null])

  const missing = await host.binding(spec('dsh', { file: join(cwd, 'missing-executable'), args: [] }))
  assert.equal(missing.kind, 'prepared')
  await assert.rejects(execute(missing.file, missing.args, { cwd: workspace }),
    { code: 126, stdout: '', stderr: /could not execute the isolated command/ })
  assert.equal((await inspect(missing.bindingId)).kind, 'missing')

  const terminal = await host.binding(spec('dsh', {
    stdio: 'pty',
    args: ['-I', '-c', 'import os,sys,json; print(json.dumps([os.isatty(0), sys.argv[1:]]))', ...argv],
  }))
  assert.equal(terminal.kind, 'prepared')
  const terminalCommand = [terminal.file, ...terminal.args].map(quote).join(' ')
  const { stdout: terminalOutput } = await execute(PTY, ['-eqc', `exec ${terminalCommand}`, '/dev/null'], {
    cwd: workspace, env: { PATH: '/usr/bin:/bin', SHELL: '/bin/bash' },
  })
  assert.deepEqual(JSON.parse(terminalOutput), [true, argv])

  await host.update({ strict: false })
  assert.deepEqual(await host.binding(spec('codex')), { egressProtocol: 1, kind: 'disabled' })
  assert.deepEqual(observations.filter((item) => item.via === hostAddress.direct).map((item) => item.path), ['/outside-direct'])
  t.diagnostic(`structured process targets: ${JSON.stringify({
    directControl: 1,
    providerDirect: 0,
    sharedRequests: observations.filter((item) => item.via === hostAddress.shared && item.path !== '/health').length,
    dedicatedRequests: observations.filter((item) => item.via === hostAddress.dedicated && item.path !== '/health').length,
  })}`)
})

test('an HTTPS health probe verifies the origin certificate over the proxy', { timeout: 10000 }, async (t) => {
  const root = await mkdtemp('/tmp/orca-egress-tls-')
  const key = join(root, 'key.pem')
  const cert = join(root, 'certificate.pem')
  const fixture = []
  t.after(async () => {
    for (const server of fixture.reverse()) await server.stop()
    await rm(root, { recursive: true, force: true })
  })
  await execute('/usr/bin/openssl', [
    'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=health.test',
    '-addext', 'subjectAltName=DNS:health.test', '-keyout', key, '-out', cert,
  ])
  const names = []
  const secure = trackedServer(https.createServer({
    key: await readFile(key), cert: await readFile(cert),
  }, (req, res) => {
    names.push(req.headers.host)
    res.writeHead(204).end()
  }))
  fixture.push(secure)
  const origin = await at(secure.server, '127.0.0.1')
  const attempts = []
  const proxy = trackedServer(http.createServer())
  proxy.server.on('connect', (request, socket, head) => {
    attempts.push(request.url)
    assert.ok([`health.test:${origin}`, `wrong.test:${origin}`].includes(request.url))
    const upstream = net.connect(origin, '127.0.0.1', () => {
      socket.write('HTTP/1.1 200 Connection Established\r\n\r\n')
      if (head.length) upstream.write(head)
      socket.pipe(upstream).pipe(socket)
    })
    upstream.on('error', () => socket.destroy())
    socket.on('close', () => upstream.destroy())
  })
  fixture.push(proxy)
  const port = await at(proxy.server, '127.0.0.1')
  const module = new URL('../src/upstream.mjs', import.meta.url).href
  const script = `
    import { verifyProxy } from ${JSON.stringify(module)}
    await verifyProxy({ host: '127.0.0.1', family: 4, port: Number(process.argv[1]), probe: new URL(process.argv[2]) },
      AbortSignal.timeout(3000))
  `
  const run = (host, ca) => execute(process.execPath, [
    '--input-type=module', '-e', script, String(port), `https://${host}:${origin}/health`,
  ], { env: { PATH: '/usr/bin:/bin', NODE_EXTRA_CA_CERTS: ca } })
  await assert.rejects(run('health.test', ''), { stderr: /self.signed certificate/i })
  await assert.rejects(run('wrong.test', cert), { stderr: /altnames/i })
  await run('health.test', cert)
  assert.deepEqual(attempts, [`health.test:${origin}`, `wrong.test:${origin}`, `health.test:${origin}`])
  assert.deepEqual(names, [`health.test:${origin}`])
})
