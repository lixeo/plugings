import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { copyFile, mkdir, mkdtemp, realpath, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import activate, { deactivate } from '../src/worker.mjs'

const runtime = resolve(process.env.ORCA_EGRESS_TEST_RUNTIME ??
  fileURLToPath(new URL('../runtime/build/launch.py', import.meta.url)))
const policy = JSON.stringify({ version: 1, global: 'block', upstreams: {}, agents: {} })

async function prepareBoth(workspacePath, runtimePath) {
  let launch
  const subscription = () => ({ dispose() {} })
  activate({
    settings: { get: async () => ({ strict: true, policy, runtimePath }), onDidChange: subscription },
    host: { call: async () => ({ workspaces: [{ id: 'local', hostId: 'local', path: workspacePath }] }) },
    panels: { handle: subscription, post() {} }, commands: { register: subscription },
    hooks: { on(name, handler) { launch = handler; return subscription() } },
  })
  try {
    const event = { workspaceId: 'local', agent: 'codex' }
    const cli = await launch({ ...event, command: '/bin/true' }, (prepared) => prepared)
    const structured = await launch({
      ...event, egressProtocol: 1, action: 'prepare', executionHost: 'local', requestId: randomUUID(),
      sessionId: 'test', workspacePath, cwd: workspacePath, file: '/bin/true', args: [], stdio: 'pipe',
    })
    return { cli, structured }
  } finally {
    deactivate()
  }
}

test('both launch hooks validate the install location before checking the runtime', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'egress-install-'))
  t.after(() => rm(root, { force: true, recursive: true }))
  const workspace = join(root, 'work')
  const alias = join(root, 'workspace-alias')
  const install = join(root, 'work-runtime')
  await mkdir(workspace)
  await mkdir(install)
  await symlink(workspace, alias)

  const safe = join(install, 'safe-launcher')
  await symlink(runtime, safe)
  const { cli, structured } = await prepareBoth(alias, safe)
  const canonicalRuntime = await realpath(runtime)
  assert.ok(cli.command.includes(canonicalRuntime))
  assert.equal(structured.kind, 'prepared')
  assert.equal(structured.args[1], canonicalRuntime)
  assert.equal(structured.args[structured.args.indexOf('--workspace') + 1], await realpath(workspace))

  const inWorkspace = join(workspace, 'placeholder.py')
  await writeFile(inWorkspace, '', { mode: 0o600 })
  const workspaceLink = join(alias, 'runtime')
  await symlink(dirname(runtime), workspaceLink)
  const guardCase = join(install, 'launch.py')
  await copyFile(runtime, guardCase)
  await symlink(join(dirname(runtime), 'guard'), join(workspace, 'guard-link'))
  await symlink('../work/guard-link', join(install, 'guard'))

  const outside = /install the Linux launcher and guard outside the writable workspace/i
  for (const candidate of [inWorkspace, join(workspaceLink, 'launch.py'), guardCase]) {
    const denied = await prepareBoth(alias, candidate)
    assert.match(denied.cli.deny, outside, candidate)
    assert.equal(denied.structured.kind, 'denied')
    assert.match(denied.structured.reason, outside, candidate)
  }
})
