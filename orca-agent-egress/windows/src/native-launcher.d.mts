export const BRIDGE_DIR: string
export const BRIDGE_FILE: string
export const AGENT_ID_PATTERN: RegExp
export function resolveOrcaCli(options?: {
  env?: NodeJS.ProcessEnv
  execPath?: string
  platform?: NodeJS.Platform
  exists?: (path: string) => boolean
}): string
export function currentBot(options?: {
  env?: NodeJS.ProcessEnv
  execPath?: string
  platform?: NodeJS.Platform
  exists?: (path: string) => boolean
  run?: (file: string, args: readonly string[], options?: unknown) => Promise<{ stdout: string }>
}): Promise<string | null>
export function sign(key: string, direction: 'request' | 'response', nonce: string, body: string): string
export function matchesMac(actual: unknown, expected: string): boolean
export function selectedBot(result: unknown): string | null
export function launchOverlay(
  profile: string, agent: string, lookupBot?: () => Promise<string | null>
): Promise<Record<string, string>>
export function isStructuredSession(value: string | undefined): boolean
export function codexTerminalArgs(
  executable: string, args: string[], env: NodeJS.ProcessEnv,
  help?: (executable: string, args: string[], env: NodeJS.ProcessEnv) => Promise<string>
): Promise<string[]>
