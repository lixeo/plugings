export const MAX_EXITS = 16
export const MAX_RULES = 64
export const AGENT_ID = /^[a-z0-9][a-z0-9._-]{0,63}$/
export const BOT_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/

export type Exit = { id: string; name: string; url: string; expectedIp: string }
export type Assignment = { exitId: string; mode: 'inherit' | 'proxy' }
export type AgentRule = Assignment & { agent: string }
export type BotRule = Assignment & { botId: string }
export type NativeRules = {
  chatDefault: Assignment | null
  chatRules: AgentRule[]
  botDefault: Assignment | null
  botRules: BotRule[]
}
export const EMPTY_NATIVE_RULES: NativeRules = {
  chatDefault: null, chatRules: [], botDefault: null, botRules: []
}
export type Policy = { exits: Exit[]; defaultRule: Assignment; rules: AgentRule[]; native: NativeRules }
export type SavedPolicy = { revision: number; policy: Policy }
export type Agent = { id: string; name: string }
export type Bot = Agent & { agent: string }
export type NativeState = { launcher: string | null; windows: boolean; providersSeen: string[]; error: string | null }
export type NativeTarget = { agent: string; botId?: string | null }
export type NativeDecision =
  | { kind: 'identify-bot' }
  | { kind: 'allow'; env: Record<string, string> }
  | { kind: 'deny'; reason: string }
export type Health = {
  status: 'pending' | 'verified' | 'unavailable' | 'mismatch' | 'stale'
  observedIp: string | null
  checkedAt: number | null
}
export type Snapshot = {
  revision: number
  policy: Policy | null
  health: { id: string; check: Health }[]
  agents: Agent[]
  bots: Bot[]
  native: NativeState
  error: string | null
}

declare module 'orca' {
  interface PluginRequests {
    'egress.read': { input: { refresh: boolean }; output: Snapshot }
    'egress.save': { input: SavedPolicy; output: Snapshot }
    'egress.test': { input: Exit; output: Health }
  }
}
