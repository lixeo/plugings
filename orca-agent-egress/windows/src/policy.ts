import { isIP } from 'node:net'
import {
  AGENT_ID, BOT_ID, EMPTY_NATIVE_RULES, MAX_EXITS, MAX_RULES,
  type Assignment, type Exit, type Health, type NativeRules, type NativeTarget, type Policy, type SavedPolicy
} from './protocol'

export const SAMPLE_LIFETIME = 45_000
export const FAILURE_LIFETIME = 5_000
export type Sample = { ip: string | null; time: number }

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('规则格式无效。')
  return value as Record<string, unknown>
}

function boundedText(value: unknown, name: string, max: number) {
  if (typeof value !== 'string' || value.length > max || /[\x00-\x1f\x7f]/.test(value)) {
    throw new Error(name + '格式无效或过长。')
  }
  return value.trim()
}

export function canonicalIp(value: string): string | null {
  const version = isIP(value)
  if (version === 6) return new URL('http://[' + value + ']').hostname.slice(1, -1)
  return version === 4 ? value : null
}

export function parseExit(value: unknown): Exit {
  const raw = object(value)
  const id = boundedText(raw.id, '出口编号', 64)
  const name = boundedText(raw.name, '出口名称', 60)
  const address = boundedText(raw.url, '代理地址', 300)
  const expected = boundedText(raw.expectedIp, '预期 IP', 64)
  if (!AGENT_ID.test(id) || !name) throw new Error('请填写出口名称和有效编号。')
  const url = URL.parse(address)
  if (!url || !['http:', 'https:'].includes(url.protocol) || !url.hostname ||
    url.username || url.password || url.search || url.hash || url.pathname !== '/') {
    throw new Error('「' + name + '」需要 HTTP 或 HTTPS 代理地址。请填写主机与端口。')
  }
  const expectedIp = expected === '' ? '' : canonicalIp(expected)
  if (expectedIp === null) throw new Error('「' + name + '」的预期 IP 无效。')
  return { id, name, url: url.origin, expectedIp }
}

function parseAssignment(value: unknown, exits: Exit[]): Assignment {
  const { exitId, mode } = object(value)
  if (typeof exitId !== 'string' || !exits.some((exit) => exit.id === exitId)) throw new Error('请选择规则引用的出口。')
  if (mode !== 'proxy' && mode !== 'inherit') throw new Error('无效的代理应用方式。')
  return { exitId, mode }
}

function parseAgentRules(values: unknown, exits: Exit[]) {
  if (!Array.isArray(values) || values.length > MAX_RULES) throw new Error('Agent 规则数量超出限制。')
  const rules = values.map((value) => {
    const raw = object(value)
    const agent = boundedText(raw.agent, 'Agent ID', 64).toLowerCase()
    if (!AGENT_ID.test(agent)) throw new Error('Agent ID 应为 Orca 使用的字母、数字或连字符。')
    return { agent, ...parseAssignment(raw, exits) }
  })
  if (new Set(rules.map(({ agent }) => agent)).size !== rules.length) throw new Error('每个 Agent 只能选择一条专用规则。')
  return rules
}

function parseNativeRules(value: unknown, exits: Exit[]): NativeRules {
  if (value === undefined) return { ...EMPTY_NATIVE_RULES }
  const raw = object(value)
  if (!Array.isArray(raw.botRules) || raw.botRules.length > MAX_RULES) throw new Error('Bot 规则数量超出限制。')
  const botRules = raw.botRules.map((value) => {
    const rule = object(value)
    const botId = boundedText(rule.botId, 'Bot ID', 128)
    if (!BOT_ID.test(botId)) throw new Error('请使用 Orca 的 Bot ID。')
    return { botId, ...parseAssignment(rule, exits) }
  })
  if (new Set(botRules.map(({ botId }) => botId)).size !== botRules.length) {
    throw new Error('每个 Bot 只能选择一条专用规则。')
  }
  return {
    chatDefault: raw.chatDefault === null ? null : parseAssignment(raw.chatDefault, exits),
    chatRules: parseAgentRules(raw.chatRules, exits),
    botDefault: raw.botDefault === null ? null : parseAssignment(raw.botDefault, exits),
    botRules
  }
}

export function parsePolicy(value: unknown): Policy {
  const input = object(value)
  if (!Array.isArray(input.exits) || !input.exits.length || input.exits.length > MAX_EXITS) {
    throw new Error('请配置 1 至 ' + MAX_EXITS + ' 个出口。')
  }
  const exits = input.exits.map(parseExit)
  if (new Set(exits.map(({ id }) => id)).size !== exits.length) throw new Error('同一个出口被添加了多次。')
  return {
    exits,
    defaultRule: parseAssignment(input.defaultRule, exits),
    rules: parseAgentRules(input.rules, exits),
    native: parseNativeRules(input.native, exits)
  }
}

export function parseSavedPolicy(value: unknown): SavedPolicy {
  const { revision, policy } = object(value)
  if (typeof revision !== 'number' || !Number.isSafeInteger(revision) || revision < 0 ||
    revision >= Number.MAX_SAFE_INTEGER) throw new Error('规则版本无效。')
  return { revision, policy: parsePolicy(policy) }
}

export function effectiveRule(policy: Policy, agent: string): Assignment {
  return policy.rules.find((rule) => rule.agent === agent.trim().toLowerCase()) ?? policy.defaultRule
}

export function effectiveNativeRule(native: NativeRules, { agent, botId }: NativeTarget): Assignment | null {
  const normalizedAgent = agent.trim().toLowerCase()
  const botRule = botId ? native.botRules.find((rule) => rule.botId === botId) ?? native.botDefault : null
  return botRule ?? native.chatRules.find((rule) => rule.agent === normalizedAgent) ?? native.chatDefault
}

export function activeExitIds({ defaultRule, rules, native }: Policy): Set<string> {
  return new Set([
    defaultRule, ...rules, native.chatDefault, ...native.chatRules, native.botDefault, ...native.botRules
  ].flatMap((rule) => rule ? [rule.exitId] : []))
}

export function requiredExits(policy: Policy, agent: string | null): Exit[] {
  const id = agent?.trim()
  const ids = new Set(id
    ? [effectiveRule(policy, id).exitId]
    : [policy.defaultRule.exitId, ...policy.rules.map((rule) => rule.exitId)])
  return policy.exits.filter((exit) => ids.has(exit.id))
}

export function health(exit: Exit, sample: Sample | undefined, now = Date.now()): Health {
  if (!sample) return { status: 'pending', observedIp: null, checkedAt: null }
  const report = { observedIp: sample.ip, checkedAt: sample.time }
  if (!sample.ip) {
    if (now < sample.time || now - sample.time >= FAILURE_LIFETIME) return { ...report, status: 'stale' }
    return { ...report, status: 'unavailable' }
  }
  if (now < sample.time || now - sample.time >= SAMPLE_LIFETIME) return { ...report, status: 'stale' }
  return { ...report, status: exit.expectedIp && exit.expectedIp !== sample.ip ? 'mismatch' : 'verified' }
}

const MANAGED_PROXY_KEYS = new Set(['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'NODE_USE_ENV_PROXY'])

export function launchEnvironment(env: Record<string, string>, agent: string, proxy?: string) {
  const next: Record<string, string> = {}
  for (const [key, value] of Object.entries(env)) {
    if (proxy && MANAGED_PROXY_KEYS.has(key.toUpperCase())) continue
    next[key] = value
  }
  if (proxy) {
    // Keep loopback listeners reachable. On Windows, env keys are case-insensitive so avoid duplicate-case entries.
    const noProxy = 'localhost,127.0.0.1,::1'
    const includeLowercase = process.platform !== 'win32'
    for (const key of ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'] as const) {
      next[key] = proxy
      if (includeLowercase) next[key.toLowerCase()] = proxy
    }
    next.NO_PROXY = noProxy
    if (includeLowercase) next.no_proxy = noProxy
    next.NODE_USE_ENV_PROXY = '1'
  }
  if (process.platform === 'win32' && agent.trim().toLowerCase() === 'dsh') {
    next.DSH_TUI_DISABLE_WIN32_INPUT_MODE = '1'
  }
  return next
}
