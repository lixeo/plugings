import { defineCheck } from 'orca/testing'
import { EMPTY_NATIVE_RULES, type Policy, type Snapshot } from './protocol'

export const samplePolicy: Policy = {
  exits: [
    { id: 'primary', name: '主要出口', url: 'http://127.0.0.1:18080', expectedIp: '192.0.2.10' },
    { id: 'secondary', name: '专用出口', url: 'http://127.0.0.1:18081', expectedIp: '192.0.2.20' }
  ],
  defaultRule: { exitId: 'primary', mode: 'inherit' },
  rules: [{ agent: 'codex', exitId: 'secondary', mode: 'proxy' }],
  native: EMPTY_NATIVE_RULES
}
export const sampleSnapshot: Snapshot = {
  revision: 1,
  policy: samplePolicy,
  health: [
    { id: 'primary', check: { status: 'verified', observedIp: '192.0.2.10', checkedAt: Date.now() } },
    { id: 'secondary', check: { status: 'mismatch', observedIp: '192.0.2.11', checkedAt: Date.now() } }
  ],
  agents: [{ id: 'codex', name: 'Codex' }, { id: 'dsh', name: 'DeepSeek Harness' }],
  bots: [{ id: 'bot-example', name: '示例 Bot', agent: 'codex' }],
  native: { launcher: '/example/orca-agent-egress/launcher.mjs', windows: false, providersSeen: [], error: null },
  error: null
}

export default defineCheck({
  configured: { requests: { 'egress.read': sampleSnapshot } },
  setup: { requests: { 'egress.read': { ...sampleSnapshot, policy: null, revision: 0, health: [] } } }
})
