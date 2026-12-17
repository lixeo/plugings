import { createHash, randomBytes } from 'node:crypto'
import { readFile, rename, rm, writeFile } from 'node:fs/promises'
import { isAbsolute, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { BRIDGE_DIR, BRIDGE_FILE } from './native-launcher.mjs'
import {
  LOCK_FILE, cleanupDescriptorLocked, isPidAlive, withBridgeLock
} from './native-lock'
import { isIsolatedTestBridgeProfile } from './native-paths'
import {
  DEFAULT_MAX_NONCES, isLegacyBridgeAlive, isPortListening, startBridgeServer,
  type ResolveNative
} from './native-server'

type Bridge = { launcher: string; close: () => void }
type BridgeOptions = { maxNonces?: number; testIsolation?: { userData?: string } }

function sha256(content: Buffer): string {
  return createHash('sha256').update(content).digest('hex')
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

export async function startNativeBridge(
  profile: string, resolve: ResolveNative, options: BridgeOptions = {}
): Promise<Bridge> {
  if (!isAbsolute(profile)) throw new Error('Orca profile path must be absolute')
  if (options.testIsolation && !isIsolatedTestBridgeProfile(profile, options.testIsolation.userData)) {
    throw new Error('测试模式下禁止写入非隔离桥接目录')
  }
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
  const server = startBridgeServer(key, seenNonces, maxNonces, resolve)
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

export { LOCK_FILE }
export { releaseLockIfOwnedSync, tryReclaimStaleLock, tryReclaimStaleLockSync } from './native-lock'
export {
  canonicalizePhysicalPath, isSameOrInside, isStrictlyInside
} from './native-paths'
export { isIsolatedTestBridgeProfile } from './native-paths'
