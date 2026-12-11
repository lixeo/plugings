import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { lstatSync, realpathSync, statSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { delimiter, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { createInterface } from 'node:readline'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const PYTHON_ENTRY = process.platform === 'win32' ? join('Scripts', 'python.exe') : join('bin', 'python')
const PREPARED_FLAGS = ['-E', '-B', '-s', '-X', 'utf8']
const ENV_WHITELIST = [
  'SystemRoot', 'WINDIR', 'SystemDrive', 'ComSpec', 'PATHEXT',
]

function inside(root, path, label) {
  const physical = realpathSync(path)
  const rel = relative(root, physical)
  assert.ok(rel && rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel),
    `${label} is outside the current physical root`)
  return physical
}

function entryExists(path) {
  try {
    lstatSync(path)
    return true
  } catch (error) {
    if (error.code === 'ENOENT') return false
    throw error
  }
}

function venvPython(root) {
  const path = join(root, '.venv')
  const prefix = inside(root, path, 'virtual environment')
  inside(prefix, join(path, 'pyvenv.cfg'), 'virtual environment configuration')
  const command = join(path, PYTHON_ENTRY)
  inside(prefix, dirname(command), 'interpreter directory')
  assert.ok(statSync(command).isFile(), 'virtual environment interpreter must be a file')
  // POSIX venvs normally symlink their interpreter to CPython. Spawn the venv path
  // so Python uses its adjacent pyvenv.cfg and check the resulting prefix.
  if (process.platform === 'win32') inside(prefix, command, 'interpreter')
  return { command, prefix }
}

function sourcePython(bundleRoot, sourceRoot) {
  const explicit = process.env.GEMLATCH_TEST_PYTHON
  if (explicit) {
    assert.ok(isAbsolute(explicit), 'GEMLATCH_TEST_PYTHON must be an absolute path')
    assert.ok(statSync(explicit).isFile(), 'GEMLATCH_TEST_PYTHON must name a file')
    return { command: explicit }
  }
  for (const root of new Set([sourceRoot, bundleRoot])) {
    if (entryExists(join(root, '.venv'))) return venvPython(root)
  }
  assert.fail('create a .venv for the current source or set GEMLATCH_TEST_PYTHON to an absolute interpreter path')
}

function buildIsolatedEnv(scratch, extraEnv) {
  const env = {}
  for (const key of ENV_WHITELIST) {
    if (process.env[key]) {
      env[key] = process.env[key]
    }
  }
  env.PATH = process.platform === 'win32'
    ? join(env.SystemRoot || 'C:\\Windows', 'System32')
    : '/usr/bin:/bin'
  return {
    ...env,
    USERPROFILE: scratch,
    LOCALAPPDATA: scratch,
    APPDATA: scratch,
    HOME: scratch,
    TEMP: scratch,
    TMP: scratch,
    TMPDIR: scratch,
    ...extraEnv,
  }
}

function resolveLauncher(pluginDir, server) {
  const bundleDir = dirname(pluginDir)
  const bundleRoot = realpathSync(bundleDir)
  const pluginReal = inside(bundleRoot, pluginDir, 'plugin directory')
  const launcher = join(pluginReal, 'gemlatch_orca.py')
  assert.equal(relative(pluginReal, inside(pluginReal, launcher, 'launcher')), 'gemlatch_orca.py')
  assert.ok(statSync(launcher).isFile(), 'launcher must be a file')
  if (isAbsolute(server.command)) {
    const { command, prefix } = venvPython(bundleRoot)
    assert.ok([command, join(bundleDir, '.venv', PYTHON_ENTRY)].some((path) => relative(path, server.command) === ''),
      'manifest must use the interpreter of the current package')
    assert.equal(relative(realpathSync(command), realpathSync(server.command)), '',
      'manifest interpreter resolves to a different executable')
    const args = server.args
    assert.ok(Array.isArray(args) && args.length === PREPARED_FLAGS.length + 2,
      'prepared manifest must use the generated Python flags, launcher and stdio')
    const script = args[PREPARED_FLAGS.length]
    assert.ok(typeof script === 'string' && isAbsolute(script), 'prepared manifest needs an absolute launcher path')
    assert.deepEqual(args, [...PREPARED_FLAGS, script, 'stdio'],
      'prepared manifest must use the generated Python flags, launcher and stdio')
    assert.ok([launcher, join(pluginDir, 'gemlatch_orca.py')].some((path) => relative(path, script) === ''),
      'manifest must launch gemlatch_orca.py in the current plugin')
    assert.equal(relative(launcher, realpathSync(script)), '', 'manifest launcher resolves to a different script')
    return { command: server.command, args, prefix, extraEnv: {} }
  }
  assert.equal(server.command, 'gemlatch-prepare-required', 'unexpected manifest command placeholder')
  const sourceRoot = entryExists(join(pluginReal, 'gemlatch_queue.py')) ? bundleRoot : dirname(bundleRoot)
  const moduleRoot = sourceRoot === bundleRoot ? pluginReal : sourceRoot
  inside(moduleRoot, join(moduleRoot, 'gemlatch_queue.py'), 'shared source module')
  return {
    ...sourcePython(bundleRoot, sourceRoot),
    args: ['-B', '-s', '-X', 'utf8', launcher, 'stdio'],
    extraEnv: { PYTHONPATH: [pluginReal, moduleRoot].join(delimiter) },
  }
}

test('the Orca contribution advertises the legacy and Agent tools over stdio', { timeout: 15_000 }, async (t) => {
  // Node resolves the module URL through symlinks. The runner argument preserves the selected package.
  const testPath = resolve(process.argv[1])
  const pluginDir = dirname(testPath)
  const bundleRoot = realpathSync(dirname(pluginDir))
  const pluginReal = inside(bundleRoot, pluginDir, 'plugin directory')
  inside(pluginReal, testPath, 'test module')
  assert.equal(relative(realpathSync(testPath), fileURLToPath(import.meta.url)), '')
  const manifestPath = inside(pluginReal, join(pluginDir, 'orca-plugin.json'), 'manifest')
  const manifest = JSON.parse(await readFile(manifestPath, 'utf8'))
  assert.equal(manifest.execution, 'declarative')
  assert.deepEqual(Object.keys(manifest.contributes), ['mcpServers'])
  assert.equal(manifest.contributes.mcpServers.length, 1)
  const [server] = manifest.contributes.mcpServers
  assert.equal(server.name, 'gemlatch_orca')
  assert.equal(typeof server.command, 'string')
  assert.deepEqual(Object.keys(server).sort(),
    isAbsolute(server.command) ? ['args', 'command', 'name'] : ['command', 'name'])

  const { command, args, prefix, extraEnv } = resolveLauncher(pluginDir, server)
  const scratch = await mkdtemp(join(tmpdir(), 'gemlatch-plugin-test-'))
  let child
  let output
  t.after(async () => {
    if (child) {
      output?.close()
      child.stdin.destroy()
      if (child.exitCode === null && child.signalCode === null) {
        const exited = once(child, 'exit', { signal: AbortSignal.timeout(2000) }).catch(() => {})
        child.kill()
        await exited
      }
    }
    await rm(scratch, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 })
  })
  const env = buildIsolatedEnv(scratch, extraEnv)
  const probe = spawnSync(command, ['-I', '-B', '-c',
    'import json, sys; print(json.dumps([sys.executable, sys.prefix]))'],
  { cwd: scratch, env, encoding: 'utf8', timeout: 5000, windowsHide: true })
  assert.equal(probe.status, 0, 'the selected Python interpreter could not start')
  const [executable, runningPrefix] = JSON.parse(probe.stdout)
  assert.equal(relative(realpathSync(command), realpathSync(executable)), '', 'unexpected Python executable')
  if (prefix) {
    assert.equal(relative(prefix, realpathSync(runningPrefix)), '', 'Python did not activate the current virtual environment')
  }
  child = spawn(command, args, { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true, env, cwd: scratch })
  await once(child, 'spawn')
  let stderr = ''
  child.stderr.on('data', (chunk) => {
    stderr += chunk.toString('utf8')
  })
  output = createInterface({ input: child.stdout })
  const read = output[Symbol.asyncIterator]()
  const rpc = async (method, params, id) => {
    child.stdin.write(JSON.stringify({ jsonrpc: '2.0', method, params, id }) + '\n')
    if (id === undefined) return
    const line = await read.next()
    assert.equal(line.done, false, `stdio server exited before replying${stderr ? ': ' + stderr : ''}`)
    const envelope = JSON.parse(line.value)
    assert.equal(envelope.id, id)
    assert.ok(envelope.result, JSON.stringify(envelope.error))
    return envelope.result
  }

  const welcome = await rpc('initialize', {
    protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'orca-plugin-test', version: '1' },
  }, 1)
  assert.equal(welcome.serverInfo.version, manifest.version)
  await rpc('notifications/initialized')
  const listed = await rpc('tools/list', {}, 2)
  assert.deepEqual(listed.tools.map((tool) => tool.name), ['gemlatch_task', 'gemlatch_agent_task'])
})

test('a prepared manifest can only launch its current physical package', async (t) => {
  const scratch = await mkdtemp(join(tmpdir(), 'gemlatch-launcher-path-test-'))
  t.after(() => rm(scratch, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 }))
  const fixture = async (name) => {
    const root = join(scratch, name)
    const plugin = join(root, 'plugin')
    const launcher = join(plugin, 'gemlatch_orca.py')
    const command = join(root, '.venv', PYTHON_ENTRY)
    await mkdir(plugin, { recursive: true })
    await mkdir(dirname(command), { recursive: true })
    for (const path of [launcher, command, join(root, '.venv', 'pyvenv.cfg')]) await writeFile(path, '')
    return { plugin, server: { command, args: [...PREPARED_FLAGS, launcher, 'stdio'] } }
  }
  const old = await fixture('previous')
  const current = await fixture('current')
  assert.equal(resolveLauncher(current.plugin, current.server).command, current.server.command)
  assert.throws(() => resolveLauncher(current.plugin, { ...current.server, command: old.server.command }),
    /interpreter of the current package/)
  assert.throws(() => resolveLauncher(current.plugin, { ...current.server, args: old.server.args }),
    /launch gemlatch_orca.py in the current plugin/)
  const misleadingArgs = ['-c', 'pass', ...current.server.args.slice(2)]
  assert.throws(() => resolveLauncher(current.plugin, { ...current.server, args: misleadingArgs }),
    /generated Python flags/)

  const linkType = process.platform === 'win32' ? 'junction' : 'dir'
  const linked = join(scratch, 'linked')
  await mkdir(join(linked, 'plugin'), { recursive: true })
  const linkedLauncher = join(linked, 'plugin', 'gemlatch_orca.py')
  await writeFile(linkedLauncher, '')
  await symlink(join(scratch, 'previous', '.venv'), join(linked, '.venv'), linkType)
  assert.throws(() => resolveLauncher(join(linked, 'plugin'),
    { command: old.server.command, args: [...PREPARED_FLAGS, linkedLauncher, 'stdio'] }),
  /virtual environment is outside/)
  const linkedPlugin = join(linked, 'linked-plugin')
  await symlink(old.plugin, linkedPlugin, linkType)
  assert.throws(() => resolveLauncher(linkedPlugin, old.server), /plugin directory is outside/)
})
