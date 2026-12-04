export const BRIDGE_DIR: string
export const BRIDGE_FILE: string
export function sign(key: string, direction: 'request' | 'response', nonce: string, body: string): string
export function matchesMac(actual: unknown, expected: string): boolean
export function selectedBot(result: unknown): string | null
export function launchOverlay(
  profile: string, agent: string, lookupBot?: () => Promise<string | null>
): Promise<Record<string, string>>
