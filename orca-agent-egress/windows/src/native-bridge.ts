import { createHash, randomBytes, randomUUID } from 'node:crypto'
import { closeSync, openSync, readFileSync, statSync, unlinkSync, writeSync } from 'node:fs'
import { mkdir, open, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import http from 'node:http'
import { createConnection } from 'node:net'
import { isAbsolute, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { BRIDGE_DIR, BRIDGE_FILE, matchesMac, sign } from './native-launcher.mjs'
import { AGENT_ID, BOT_ID, type NativeDecision, type NativeTarget } from './protocol'

type ResolveNative = (target: NativeTarget) => Promise<NativeDecision>
type Bridge = { launcher: string; close: () => void }
type BridgeOptions = { maxNonces?: number }

export const LOCK_FILE = 'native-bridge.lock'
const LOCK_STALE_MS = 10_000
const MAX_BODY_BYTES = 2_048
const NONCE_TTL_MS = 60_000
const DEFAULT_MAX_NONCES = 1_024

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

function isLegacyBridgeAlive(port: number, timeoutMs = 400): Promise<boolean> {
  return new Promise((resolve) => {
    const body = '{}'
    const request = http.request({
      hostname: '127.0.0.1', port, path: '/native/route', method: 'POST', agent: false,
      headers: {
        'content-type': 'application/json',
        'content-length': Buffer.byteLength(body),
        'x-egress-nonce': '0'.repeat(48),
        'x-egress-mac': '0'.repeat(64)
      }
    }, (response) => {
      response.resume()
      // A live at-egress bridge rejects the intentionally invalid MAC on /native/route with 403.
      done(response.statusCode === 403)
    })
    let settled = false
    const done = (result: boolean) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      request.destroy()
      resolve(result)
    }
    const timer = setTimeout(() => done(false), timeoutMs)
    timer.unref?.()
    request.once('error', () => done(false))
    request.end(body)
  })
}

async function isLockStale(lockPath: string): Promise<boolean> {
  try {
    const raw = await readFile(lockPath, 'utf8')
    const parsed = JSON.parse(raw) as { pid?: unknown }
    if (typeof parsed?.pid === 'number') {
      // Never reclaim a lock owned by a still-living PID.
      return !isPidAlive(parsed.pid)
    }
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return true
  }
  // Only corrupt / unparseable lock files older than LOCK_STALE_MS may be reclaimed.
  try {
    const info = await stat(lockPath)
    return Date.now() - info.mtimeMs > LOCK_STALE_MS
  } catch {
    return true
  }
}

function isLockStaleSync(lockPath: string): boolean {
  try {
    const raw = readFileSync(lockPath, 'utf8')
    const parsed = JSON.parse(raw) as { pid?: unknown }
    if (typeof parsed?.pid === 'number') {
      return !isPidAlive(parsed.pid)
    }
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return true
  }
  try {
    const info = statSync(lockPath)
    return Date.now() - info.mtimeMs > LOCK_STALE_MS
  } catch {
    return true
  }
}

export function releaseLockIfOwnedSync(lockPath: string, ownerToken: string): boolean {
  try {
    const parsed = JSON.parse(readFileSync(lockPath, 'utf8')) as { ownerToken?: unknown }
    if (parsed?.ownerToken !== ownerToken) return false
    unlinkSync(lockPath)
    return true
  } catch {
    return false
  }
}

async function releaseLockIfOwned(lockPath: string, ownerToken: string): Promise<void> {
  try {
    const parsed = JSON.parse(await readFile(lockPath, 'utf8')) as { ownerToken?: unknown }
    if (parsed?.ownerToken === ownerToken) await rm(lockPath, { force: true })
  } catch {
    // Lock already removed or replaced by another owner.
  }
}

async function withBridgeLock<T>(dir: string, fn: () => Promise<T>): Promise<T> {
  await mkdir(dir, { recursive: true, mode: 0o700 })
  const lockPath = join(dir, LOCK_FILE)
  const ownerToken = randomUUID()
  const payload = JSON.stringify({ ownerToken, pid: process.pid, startedAt: Date.now() })
  let lockAcquired = false
  for (let attempt = 1; attempt <= 25; attempt++) {
    try {
      const handle = await open(lockPath, 'wx', 0o600)
      try {
        await handle.writeFile(payload, 'utf8')
      } finally {
        await handle.close()
      }
      lockAcquired = true
      break
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error
      if (await isLockStale(lockPath)) {
        await rm(lockPath, { force: true })
        continue
      }
      await new Promise((resolve) => setTimeout(resolve, Math.min(20 * attempt, 60)))
    }
  }
  if (!lockAcquired) throw new Error('代理出口桥接锁等待超时，请重试')
  try {
    return await fn()
  } finally {
    if (lockAcquired) await releaseLockIfOwned(lockPath, ownerToken)
  }
}

function cleanupDescriptorLocked(lockPath: string, descriptorPath: string, instanceId: string): void {
  const ownerToken = randomUUID()
  let fd: number | null = null
  let lockAcquired = false
  try {
    try {
      fd = openSync(lockPath, 'wx', 0o600)
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EEXIST') return
      if (!isLockStaleSync(lockPath)) return
      try {
        unlinkSync(lockPath)
        fd = openSync(lockPath, 'wx', 0o600)
      } catch {
        return
      }
    }
    writeSync(fd, JSON.stringify({ ownerToken, pid: process.pid, startedAt: Date.now() }))
    closeSync(fd)
    fd = null
    lockAcquired = true
    const current = JSON.parse(readFileSync(descriptorPath, 'utf8'))
    if (current && current.instanceId === instanceId) unlinkSync(descriptorPath)
  } catch {
    // Descriptor already replaced or removed.
  } finally {
    if (fd !== null) {
      try { closeSync(fd) } catch { /* ignore */ }
    }
    if (lockAcquired) releaseLockIfOwnedSync(lockPath, ownerToken)
  }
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
  if (typeof pid === 'number') {
    if (!isPidAlive(pid)) return
    if (await isPortListening(port)) {
      throw new Error('代理出口桥接服务已由其他活跃实例占用（PID ' + pid + ', 端口 ' + port + '）')
    }
    return
  }
  if (await isLegacyBridgeAlive(port)) {
    throw new Error('代理出口桥接服务已由其他活跃实例占用（端口 ' + port + '）')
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

function recordNonce(
  seenNonces: Map<string, number>, nonce: string, maxNonces: number, now = Date.now()
): 'ok' | 'replay' | 'saturated' {
  for (const [key, seenAt] of seenNonces) {
    if (now - seenAt > NONCE_TTL_MS) seenNonces.delete(key)
    else break
  }
  if (seenNonces.has(nonce)) return 'replay'
  if (seenNonces.size >= maxNonces) return 'saturated'
  seenNonces.set(nonce, now)
  return 'ok'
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

function readBoundedBody(
  request: http.IncomingMessage
): Promise<{ kind: 'ok'; body: string; bytes: number } | { kind: 'too-large' } | { kind: 'error' }> {
  return new Promise((resolveRead) => {
    const chunks: Buffer[] = []
    let receivedBytes = 0
    let tooLarge = false
    let settled = false
    const finish = (
      outcome: { kind: 'ok'; body: string; bytes: number } | { kind: 'too-large' } | { kind: 'error' }
    ) => {
      if (settled) return
      settled = true
      resolveRead(outcome)
    }
    request.on('data', (chunk: Buffer | string) => {
      const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
      receivedBytes += buffer.length
      if (receivedBytes > MAX_BODY_BYTES) {
        if (!tooLarge) {
          tooLarge = true
          chunks.length = 0
          finish({ kind: 'too-large' })
        }
        return
      }
      if (!tooLarge) chunks.push(buffer)
    })
    request.once('end', () => {
      if (!tooLarge) {
        finish({ kind: 'ok', body: Buffer.concat(chunks, receivedBytes).toString('utf8'), bytes: receivedBytes })
      }
    })
    request.once('error', () => finish({ kind: 'error' }))
  })
}

async function respond(
  request: http.IncomingMessage, response: http.ServerResponse, key: string,
  seenNonces: Map<string, number>, maxNonces: number, resolve: ResolveNative
) {
  const hasContentLength = request.headers['content-length'] !== undefined
  const length = hasContentLength ? Number(request.headers['content-length']) : null
  const isChunked = request.headers['transfer-encoding'] !== undefined
  const nonce = request.headers['x-egress-nonce']
  if (request.method !== 'POST' || request.url !== '/native/route' ||
      (hasContentLength && (!Number.isInteger(length) || length! < 1)) ||
      (!hasContentLength && !isChunked) ||
      typeof nonce !== 'string' || !/^[a-f0-9]{48}$/.test(nonce)) {
    response.writeHead(400, { connection: 'close' }).end()
    return
  }
  if (hasContentLength && length! > MAX_BODY_BYTES) {
    await new Promise<void>((resolveEnd) => {
      response.writeHead(413, { connection: 'close', 'content-type': 'application/json' })
      response.end(JSON.stringify({ error: 'payload-too-large' }), () => resolveEnd())
    })
    request.resume()
    return
  }
  const read = await readBoundedBody(request)
  if (read.kind === 'too-large') {
    if (!response.headersSent && !response.destroyed) {
      await new Promise<void>((resolveEnd) => {
        response.writeHead(413, { connection: 'close', 'content-type': 'application/json' })
        response.end(JSON.stringify({ error: 'payload-too-large' }), () => resolveEnd())
      })
    }
    return
  }
  if (read.kind === 'error' || read.bytes < 1 || (hasContentLength && read.bytes !== length)) {
    if (!response.headersSent && !response.destroyed) response.writeHead(400, { connection: 'close' }).end()
    return
  }
  const body = read.body
  if (!matchesMac(request.headers['x-egress-mac'], sign(key, 'request', nonce, body))) {
    response.writeHead(403, { connection: 'close' }).end()
    return
  }
  const nonceState = recordNonce(seenNonces, nonce, maxNonces)
  if (nonceState === 'replay') {
    response.writeHead(403, { connection: 'close' }).end()
    return
  }
  if (nonceState === 'saturated') {
    response.writeHead(429, { connection: 'close', 'content-type': 'application/json' })
      .end(JSON.stringify({ error: 'too-many-requests' }))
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

export async function startNativeBridge(
  profile: string, resolve: ResolveNative, options: BridgeOptions = {}
): Promise<Bridge> {
  if (!isAbsolute(profile)) throw new Error('Orca profile path must be absolute')
  const dir = join(profile, BRIDGE_DIR)
  const descriptor = join(dir, BRIDGE_FILE)
  const launcher = join(dir, 'launcher.mjs')
  const lockPath = join(dir, LOCK_FILE)
  const maxNonces = options.maxNonces ?? DEFAULT_MAX_NONCES

  const key = randomBytes(32).toString('hex')
  const instanceId = randomBytes(16).toString('hex')
  const staged = join(dir, 'native-' + instanceId.slice(0, 16) + '.tmp')
  const stagedLauncher = staged + '.mjs'
  const seenNonces = new Map<string, number>()
  const server = http.createServer({ requestTimeout: 4_000, headersTimeout: 2_000, keepAliveTimeout: 500 },
    (request, response) => {
      void respond(request, response, key, seenNonces, maxNonces, resolve).catch(() => {
        if (!response.headersSent && !response.destroyed) response.writeHead(500, { connection: 'close' }).end()
        else response.destroy()
      })
    })
  server.maxConnections = 32
  server.setTimeout(4_000, (socket) => socket.destroy())

  await withBridgeLock(dir, async () => {
    await assertNoActiveBridge(descriptor)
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
  })

  server.unref()
  return {
    launcher,
    close: () => {
      server.close()
      server.closeAllConnections()
      cleanupDescriptorLocked(lockPath, descriptor, instanceId)
    }
  }
}
