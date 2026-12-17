import { randomUUID } from 'node:crypto'
import { closeSync, openSync, readFileSync, renameSync, statSync, unlinkSync, writeSync } from 'node:fs'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

export const LOCK_FILE = 'native-bridge.lock'
const LOCK_STALE_MS = 10_000

export function isPidAlive(pid: number): boolean {
  if (!Number.isInteger(pid) || pid <= 0) return false
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'EPERM'
  }
}

type LockFs = {
  open: (path: string, flags: string, mode?: number) => number
  write: (fd: number, data: string) => number
  close: (fd: number) => void
  unlink: (path: string) => void
}

const defaultLockFs: LockFs = {
  open: (path, flags, mode) => openSync(path, flags, mode),
  write: (fd, data) => writeSync(fd, data),
  close: (fd) => { closeSync(fd) },
  unlink: (path) => { unlinkSync(path) },
}

export function createLockFileSync(
  lockPath: string, payload: string, ops: Partial<LockFs> = {}
): 'created' | 'exists' {
  const fs = { ...defaultLockFs, ...ops }
  let fd: number
  try {
    fd = fs.open(lockPath, 'wx', 0o600)
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'EEXIST') return 'exists'
    throw error
  }
  let closed = false
  try {
    fs.write(fd, payload)
    fs.close(fd)
    closed = true
  } catch (error) {
    if (!closed) {
      try { fs.close(fd) } catch { /* ignore */ }
    }
    try { fs.unlink(lockPath) } catch { /* ignore */ }
    throw error
  }
  return 'created'
}

function inspectLockSync(lockPath: string): 'missing' | 'stale' | 'active' {
  let raw: string
  try {
    raw = readFileSync(lockPath, 'utf8')
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'ENOENT' ? 'missing' : 'active'
  }
  try {
    const parsed = JSON.parse(raw) as { pid?: unknown }
    if (typeof parsed?.pid === 'number') {
      return isPidAlive(parsed.pid) ? 'active' : 'stale'
    }
  } catch {
    // Fall through to mtime check for corrupt/unparseable lock files.
  }
  try {
    const info = statSync(lockPath)
    return Date.now() - info.mtimeMs > LOCK_STALE_MS ? 'stale' : 'active'
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'ENOENT' ? 'missing' : 'active'
  }
}

export function tryReclaimStaleLockSync(lockPath: string): 'retry' | 'busy' {
  const state = inspectLockSync(lockPath)
  if (state === 'missing') return 'retry'
  if (state === 'active') return 'busy'
  const reclaimPath = lockPath + '.reclaim-' + randomUUID()
  try {
    renameSync(lockPath, reclaimPath)
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'ENOENT' ? 'retry' : 'busy'
  }
  const recheck = inspectLockSync(reclaimPath)
  if (recheck === 'active') {
    try { renameSync(reclaimPath, lockPath) } catch { /* ignore */ }
    return 'busy'
  }
  if (recheck === 'stale') {
    try { unlinkSync(reclaimPath) } catch { /* ignore */ }
  }
  return 'retry'
}

export async function tryReclaimStaleLock(lockPath: string): Promise<'retry' | 'busy'> {
  return tryReclaimStaleLockSync(lockPath)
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

export async function withBridgeLock<T>(dir: string, fn: () => Promise<T>): Promise<T> {
  await mkdir(dir, { recursive: true, mode: 0o700 })
  const lockPath = join(dir, LOCK_FILE)
  const ownerToken = randomUUID()
  const payload = JSON.stringify({ ownerToken, pid: process.pid, startedAt: Date.now() })
  let acquired = false
  for (let attempt = 1; attempt <= 25; attempt++) {
    if (createLockFileSync(lockPath, payload) === 'created') {
      acquired = true
      break
    }
    const action = tryReclaimStaleLockSync(lockPath)
    if (action === 'retry') continue
    await new Promise((resolve) => setTimeout(resolve, Math.min(20 * attempt, 60)))
  }
  if (!acquired) throw new Error('代理出口桥接锁等待超时，请重试')
  try {
    return await fn()
  } finally {
    if (acquired) releaseLockIfOwnedSync(lockPath, ownerToken)
  }
}

export function cleanupDescriptorLocked(
  lockPath: string, descriptorPath: string, instanceId: string
): void {
  const ownerToken = randomUUID()
  const payload = JSON.stringify({ ownerToken, pid: process.pid, startedAt: Date.now() })
  let lockAcquired = false
  try {
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        if (createLockFileSync(lockPath, payload) === 'created') {
          lockAcquired = true
          break
        }
      } catch {
        return
      }
      if (attempt === 1 || tryReclaimStaleLockSync(lockPath) !== 'retry') return
    }
    if (!lockAcquired) return
    const current = JSON.parse(readFileSync(descriptorPath, 'utf8'))
    if (current && current.instanceId === instanceId) unlinkSync(descriptorPath)
  } catch {
    // ignore
  } finally {
    if (lockAcquired) releaseLockIfOwnedSync(lockPath, ownerToken)
  }
}
