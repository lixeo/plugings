import { execFile } from 'node:child_process'
import { copyFile, mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { fixtureProxy, target } from './loopback.mjs'

const execute = promisify(execFile)
const runtimePath = resolve(process.argv[2] ?? fileURLToPath(new URL('../runtime/build/launch.py', import.meta.url)))
const PYTHON = '/usr/bin/python3'
const root = await mkdtemp('/tmp/orca-egress-host-test-')
const workspace = join(root, 'workspace')
const bin = join(workspace, 'bin')
const profile = join(root, 'orca-profile')
const stateDirectory = join(root, 'agent-homes')
const client = join(workspace, 'fixture-cli.py')
const agents = { codex: 'codex', antigravity: 'agy', dsh: 'dsh-tui' }
const observations = []
const cleanups = []
let sequence = 0
let input

async function agentRequest(agent, action) {
  const stem = join(workspace, `fixture-${agent}`)
  await readFile(`${stem}.ready`)
  await rm(`${stem}.response`, { force: true })
  await writeFile(`${stem}.tmp`, JSON.stringify(action))
  await rename(`${stem}.tmp`, `${stem}.request`)
  for (let attempt = 0; attempt < 80; attempt++) {
    try {
      return JSON.parse(await readFile(`${stem}.response`, 'utf8'))
    } catch (error) {
      if (error.code !== 'ENOENT') throw error
    }
    await delay(100)
  }
  throw new Error('The fixture CLI did not reply. Check the test Orca terminal.')
}

try {
  await mkdir(bin, { recursive: true })
  await mkdir(profile, { mode: 0o700 })
  await copyFile(fileURLToPath(new URL('./client.py', import.meta.url)), client)
  for (const [agent, executable] of Object.entries(agents)) {
    const script = [
      '#!/bin/sh',
      'case "${1-}" in',
      `  --version) printf '%s\\n' '${executable} 9.9.9'; exit 0 ;;`,
      `  --help|-h) printf '%s\\n' 'Usage: ${executable} [options]'; exit 0 ;;`,
      'esac',
      `exec '${PYTHON}' -I '${client}' 'fixture-${agent}'`,
      '',
    ].join('\n')
    await writeFile(join(bin, executable), script, { mode: 0o700 })
  }
  const origin4 = await target('127.0.0.1', observations, new Set())
  cleanups.push(() => origin4.stop())
  const origin6 = await target('::1', observations, new Set())
  cleanups.push(() => origin6.stop())
  const shared = await fixtureProxy('shared', '127.0.0.1', origin4, origin6)
  cleanups.push(shared.stop)
  const dedicated = await fixtureProxy('dedicated', '::1', origin4, origin6)
  cleanups.push(dedicated.stop)
  const probe = `http://health.test:${origin4.port}/health`
  const policy = {
    version: 1, global: 'shared', agents: { antigravity: 'dedicated', dsh: 'block' },
    upstreams: {
      shared: { host: '127.0.0.1', port: shared.port, probe },
      dedicated: { host: '::1', port: dedicated.port, probe },
    },
  }
  console.log(JSON.stringify({ workspace, bin, profile, runtimePath, stateDirectory, policy }, null, 2))
  console.log('Commands: baseline | codex | antigravity | dsh | shared off/on | dedicated off/on/auth/allow | report | quit')

  input = createInterface({ input: process.stdin })
  process.once('SIGINT', () => input.close())
  process.once('SIGTERM', () => input.close())
  for await (const line of input) {
    const [command, argument] = line.trim().split(/\s+/)
    if (command === 'quit') break
    const path = `/host-fixture-${++sequence}`
    const url = `http://127.0.0.1:${origin4.port}${path}`
    try {
      if (command === 'baseline') {
        const action = { kind: 'direct', url }
        const { stdout } = await execute(PYTHON, ['-I', client, 'once', JSON.stringify(action)])
        console.log(path, stdout.trim())
      } else if (Object.hasOwn(agents, command)) {
        const viaProxy = await agentRequest(command, {
          kind: 'http', url: `${url}-proxy`,
        })
        const direct = await agentRequest(command, { kind: 'direct', url: `${url}-direct` })
        console.log(JSON.stringify({ agent: command, path, viaProxy, direct }))
      } else if (command === 'shared' || command === 'dedicated') {
        const proxy = command === 'shared' ? shared : dedicated
        if (argument === 'off') await proxy.stop()
        if (argument === 'on') await proxy.start()
        if (argument === 'auth' || argument === 'allow') proxy.deny = argument === 'auth'
        console.log(command, argument)
      } else if (command === 'report') {
        console.log(JSON.stringify({ destinations: observations, shared: shared.seen, dedicated: dedicated.seen }, null, 2))
      }
    } catch (error) {
      console.log(error.code === 'ENOENT' ? 'Start the test CLI in the printed workspace first.' : error.message)
    }
  }
} finally {
  input?.close()
  process.stdin.pause()
  for (const cleanup of cleanups.reverse()) await cleanup()
  await rm(root, { recursive: true, force: true })
}
