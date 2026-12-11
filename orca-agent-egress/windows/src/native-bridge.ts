import { createHash, randomBytes } from 'node:crypto'
import { readFileSync, unlinkSync } from 'node:fs'
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises'
import http from 'node:http'
import { createConnection } from 'node:net'
import { isAbsolute, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { BRIDGE_DIR, BRIDGE_FILE, matchesMac, sign } from './native-launcher.mjs'
import { AGENT_ID, BOT_ID, type NativeDecision, type NativeTarget } from './protocol'

type ResolveNative = (target: NativeTarget) => Promise<NativeDecision>
type Bridge = { launcher: string; close: () => void }

const MAX_BODY_BYTES = 2_048
const NONCE_TTL_MS = 60_000
const MAX_NONCES = 1_024

function sha256(content: Buffer): string {
  return createHash('sha256').update(content).digest('hex')
}

function isPidAlive(pid: number): boolean {
  if (!Number.isInteger(pid) || pid <= 0) return false
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'EPERM'
  }
}

function isPortListening(port: number, timeoutMs = 400): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = createConnection({ host: '127.0.0.1', port })
    let settled = false
    const done = (result: boolean) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      socket.destroy()
      resolve(result)
    }
    const timer = setTimeout(() => done(false), timeoutMs)
    timer.unref?.()
    socket.once('connect', () => done(true))
    socket.once('error', () => done(false))
  })
}

async function assertNoActiveBridge(descriptorPath: string): Promise<void> {
  let raw: string
  try {
    raw = await readFile(descriptorPath, 'utf8')
  } catch {
    return
  }
  let existing: unknown
  try {
    existing = JSON.parse(raw)
  } catch {
    return
  }
  if (!existing || typeof existing !== 'object') return
  const { port, pid } = existing as { port?: unknown; pid?: unknown }
  if (typeof port !== 'number' || !Number.isInteger(port) || port < 1 || port > 65_535) return
  if (typeof pid === 'number' && !isPidAlive(pid)) return
  if (await isPortListening(port)) {
    const owner = typeof pid === 'number' ? 'PID ' + pid + ', 端口 ' + port : '端口 ' + port
    throw new Error('代理出口桥接服务已由其他活跃实例占用（' + owner + '）')
  }
}

async function renameWithRetry(from: string, to: string, attempts = 3): Promise<void> {
  for (let attempt = 1; attempt <= attempts; attempt++) {
    try {
      await rename(from, to)
      return
    } catch (error) {
      const code = (error as NodeJS.ErrnoException).code
      if (attempt === attempts || (code !== 'EPERM' && code !== 'EBUSY')) throw error
      await new Promise((resolve) => setTimeout(resolve, 50 * attempt))
    }
  }
}

async function syncLauncher(launcherPath: string, stagedLauncher: string): Promise<void> {
  const source = await readFile(fileURLToPath(new URL('./native-launcher.mjs', import.meta.url)))
  const expectedHash = sha256(source)
  try {
    const existing = await readFile(launcherPath)
    if (sha256(existing) === expectedHash) return
  } catch {
    // Missing or unreadable launcher will be created below.
  }
  await writeFile(stagedLauncher, source, { mode: 0o600, flag: 'wx' })
  await renameWithRetry(stagedLauncher, launcherPath)
}

function recordNonce(seenNonces: Map<string, number>, nonce: string, now = Date.now()): boolean {
  for (const [key, seenAt] of seenNonces) {
    if (now - seenAt > NONCE_TTL_MS) seenNonces.delete(key)
    else break
  }
  if (seenNonces.has(nonce)) return false
  while (seenNonces.size >= MAX_NONCES) {
    const oldest = seenNonces.keys().next().value
    if (oldest === undefined) break
    seenNonces.delete(oldest)
  }
  seenNonces.set(nonce, now)
  return true
}

function parseTarget(json: string): NativeTarget | null {
  try {
    const value = JSON.parse(json)
    if (!value || typeof value.agent !== 'string' || !AGENT_ID.test(value.agent)) return null
    const { agent, botId } = value
    if (botId !== undefined && botId !== null &&
        (typeof botId !== 'string' || !BOT_ID.test(botId))) return null
    return { agent, botId }
  } catch {
    return null
  }
}

async function respond(
  request: http.IncomingMessage, response: http.ServerResponse, key: string,
  seenNonces: Map<string, number>, resolve: ResolveNative
) {
  const length = Number(request.headers['content-length'])
  const nonce = request.headers['x-egress-nonce']
  if (request.method !== 'POST' || request.url !== '/native/route' ||
      request.headers['transfer-encoding'] !== undefined ||
      !Number.isInteger(length) || length < 1 ||
      typeof nonce !== 'string' || !/^[a-f0-9]{48}$/.test(nonce)) {
    response.writeHead(400, { connection: 'close' }).end()
    return
  }
  if (length > MAX_BODY_BYTES) {
    response.writeHead(413, { connection: 'close' }).end()
    request.destroy()
    return
  }
  const chunks: Buffer[] = []
  let receivedBytes = 0
  for await (const chunk of request) {
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
    receivedBytes += buffer.length
    if (receivedBytes > MAX_BODY_BYTES) {
      if (!response.headersSent && !response.destroyed) {
        response.writeHead(413, { connection: 'close' }).end()
      }
      request.destroy()
      return
    }
    chunks.push(buffer)
  }
  if (receivedBytes !== length) {
    response.writeHead(400, { connection: 'close' }).end()
    return
  }
  const body = Buffer.concat(chunks, receivedBytes).toString('utf8')
  if (!matchesMac(request.headers['x-egress-mac'], sign(key, 'request', nonce, body))) {
    response.writeHead(403, { connection: 'close' }).end()
    return
  }
  if (!recordNonce(seenNonces, nonce)) {
    response.writeHead(403, { connection: 'close' }).end()
    return
  }
  const target = parseTarget(body)
  if (!target) {
    response.writeHead(400, { connection: 'close' }).end()
    return
  }
  const decision = await resolve(target)
  const json = JSON.stringify(decision)
  response.writeHead(200, {
    'content-type': 'application/json',
    'x-egress-mac': sign(key, 'response', nonce, json)
  }).end(json)
}

export async function startNativeBridge(profile: string, resolve: ResolveNative): Promise<Bridge> {
  if (!isAbsolute(profile)) throw new Error('Orca profile path must be absolute')
  const dir = join(profile, BRIDGE_DIR)
  const descriptor = join(dir, BRIDGE_FILE)
  const launcher = join(dir, 'launcher.mjs')

  // Check for an active owner before creating or touching any files in the profile directory.
  await assertNoActiveBridge(descriptor)

  const key = randomBytes(32).toString('hex')
  const instanceId = randomBytes(16).toString('hex')
  const staged = join(dir, 'native-' + instanceId.slice(0, 16) + '.tmp')
  const stagedLauncher = staged + '.mjs'
  const seenNonces = new Map<string, number>()
  const server = http.createServer({ requestTimeout: 4_000, headersTimeout: 2_000, keepAliveTimeout: 500 },
    (request, response) => {
      void respond(request, response, key, seenNonces, resolve).catch(() => {
        if (!response.headersSent && !response.destroyed) response.writeHead(500, { connection: 'close' }).end()
        else response.destroy()
      })
    })
  server.maxConnections = 32
  server.setTimeout(4_000, (socket) => socket.destroy())
  await mkdir(dir, { recursive: true, mode: 0o700 })
  try {
    await syncLauncher(launcher, stagedLauncher)
    await new Promise<void>((resolveListen, reject) => {
      server.once('error', reject)
      server.listen(0, '127.0.0.1', () => {
        server.off('error', reject)
        resolveListen()
      })
    })
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('代理出口监听失败')
    const payload = JSON.stringify({
      version: 1,
      port: address.port,
      key,
      pid: process.pid,
      instanceId,
      startedAt: Date.now()
    })
    await writeFile(staged, payload, { mode: 0o600, flag: 'wx' })
    await renameWithRetry(staged, descriptor)
  } catch (error) {
    server.close()
    await Promise.all([rm(staged, { force: true }), rm(stagedLauncher, { force: true })])
    throw error
  }
  server.unref()
  return {
    launcher,
    close: () => {
      server.close()
      server.closeAllConnections()
      try {
        const current = JSON.parse(readFileSync(descriptor, 'utf8'))
        if (current && current.instanceId === instanceId) unlinkSync(descriptor)
      } catch {
        // Descriptor already replaced or removed.
      }
    }
  }
}
