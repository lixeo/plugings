import { realpathSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, isAbsolute, join, relative, resolve as resolvePath, sep } from 'node:path'
import { BRIDGE_DIR } from './native-launcher.mjs'

export function canonicalizePhysicalPath(target: string): string | null {
  let current = resolvePath(target)
  const tail: string[] = []
  while (true) {
    try {
      const realBase = realpathSync(current)
      const full = tail.length ? join(realBase, ...tail.reverse()) : realBase
      return process.platform === 'win32' ? full.toLowerCase() : full
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') return null
      const parent = dirname(current)
      if (parent === current) return null
      tail.push(basename(current))
      current = parent
    }
  }
}

function isSameOrInsideCanonical(parent: string, child: string): boolean {
  const rel = relative(parent, child)
  return rel === '' || (rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel))
}

function isStrictlyInsideCanonical(parent: string, child: string): boolean {
  const rel = relative(parent, child)
  return rel !== '' && rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel)
}

export function isSameOrInside(parent: string, child: string): boolean {
  const realParent = canonicalizePhysicalPath(parent)
  const realChild = canonicalizePhysicalPath(child)
  return realParent !== null && realChild !== null && isSameOrInsideCanonical(realParent, realChild)
}

export function isStrictlyInside(parent: string, child: string): boolean {
  const realParent = canonicalizePhysicalPath(parent)
  const realChild = canonicalizePhysicalPath(child)
  return realParent !== null && realChild !== null && isStrictlyInsideCanonical(realParent, realChild)
}

export function isIsolatedTestBridgeProfile(profileDir: string, userData?: string): boolean {
  if (!isAbsolute(profileDir)) return false
  const realTmp = canonicalizePhysicalPath(tmpdir())
  const realProfile = canonicalizePhysicalPath(profileDir)
  const realBridgeDir = canonicalizePhysicalPath(join(profileDir, BRIDGE_DIR))
  if (!realTmp || !realProfile || !realBridgeDir) return false
  if (!isStrictlyInsideCanonical(realTmp, realProfile) ||
      !isStrictlyInsideCanonical(realTmp, realBridgeDir)) {
    return false
  }
  const trimmedUserData = userData?.trim()
  if (trimmedUserData && isAbsolute(trimmedUserData)) {
    const realUserData = canonicalizePhysicalPath(trimmedUserData)
    if (!realUserData) return false
    if (isSameOrInsideCanonical(realUserData, realProfile) ||
        isSameOrInsideCanonical(realUserData, realBridgeDir)) {
      return false
    }
  }
  return true
}
