import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'
import { sampleSnapshot } from './panel.check.ts'
import type { SavedPolicy } from './protocol'

test('adds a rule for an installed agent and saves its selected route', async () => {
  let saved: SavedPolicy | undefined
  const host = mockHost({
    requests: {
      'egress.read': sampleSnapshot,
      'egress.save': (rule) => {
        saved = rule
        return { ...sampleSnapshot, revision: rule.revision + 1, policy: rule.policy }
      }
    }
  })
  const view = await mount(panel, { host })
  try {
    await view.select({ label: '添加 Agent 规则' }, 'dsh')
    await view.press({ text: '添加规则' })
    await view.press({ text: '保存规则' })
    assert.deepEqual(saved?.policy.rules.at(-1), { agent: 'dsh', exitId: 'primary', mode: 'proxy' })
    assert.ok(view.find({ text: '规则已保存' }))
    assert.deepEqual(view.errors, [])
  } finally {
    await view.unmount()
  }
})

test('shows exit checks and lets the user configure an unconfigured install', async () => {
  const host = mockHost({ requests: {
    'egress.read': { ...sampleSnapshot, policy: null, revision: 0, health: [] },
    'egress.test': (exit) => ({ status: 'verified', observedIp: exit.expectedIp, checkedAt: Date.now() })
  } })
  const view = await mount(panel, { host })
  try {
    await view.press({ text: '添加出口' })
    await view.type({ label: '代理地址' }, 'http://127.0.0.1:7890')
    await view.type({ label: '预期公网 IP' }, '192.0.2.88')
    await view.press({ text: '测试出口' })
    assert.ok(view.find({ text: '校验通过' }))
    assert.ok(view.find({ text: '实测 · 192.0.2.88' }))
    assert.deepEqual(view.errors, [])
  } finally {
    await view.unmount()
  }
})

test('saves independent native Chat and Bot rules using the Orca roster IDs', async () => {
  let saved: SavedPolicy | undefined
  const view = await mount(panel, { host: mockHost({
    requests: {
      'egress.read': sampleSnapshot,
      'egress.save': (next) => {
        saved = next
        return { ...sampleSnapshot, revision: next.revision + 1, policy: next.policy }
      }
    }
  }) })
  try {
    await view.select({ label: '代理出口配置' }, 'chat')
    await view.select({ label: '添加 Chat Agent 规则' }, 'codex')
    await view.press({ text: '添加规则' })
    await view.select({ label: '代理出口配置' }, 'bots')
    await view.select({ label: '添加 Bot 规则' }, 'bot-example')
    await view.press({ text: '添加规则' })
    await view.press({ text: '保存规则' })
    assert.deepEqual(saved?.policy.rules, sampleSnapshot.policy?.rules)
    assert.deepEqual(saved?.policy.native.chatRules, [{ agent: 'codex', exitId: 'primary', mode: 'proxy' }])
    assert.deepEqual(saved?.policy.native.botRules, [{ botId: 'bot-example', exitId: 'primary', mode: 'proxy' }])
    assert.deepEqual(view.errors, [])
  } finally {
    await view.unmount()
  }
})

test('generates a Command usable in both native Chat and a PowerShell terminal', async () => {
  const windows = { ...sampleSnapshot.native, windows: true, launcher: 'C:\\Orca Profile\\launcher.mjs' }
  const view = await mount(panel, { host: mockHost({
    requests: { 'egress.read': { ...sampleSnapshot, native: windows } }
  }) })
  try {
    await view.select({ label: '代理出口配置' }, 'chat')
    await view.type({ label: '原 Agent 命令' }, '"C:\\Agent Programs\\codex.exe"')
    assert.equal(view.valueOf({ label: '接入命令' }),
      'node "C:\\Orca Profile\\launcher.mjs" --agent codex -- "C:\\Agent Programs\\codex.exe"')
    await view.type({ label: 'Node.js 程序' }, 'C:\\Program Files\\nodejs\\node.exe', { replace: true })
    assert.ok(view.find({ text: 'Windows 下请使用 PATH 中的 node.exe，或填入不含空格的 Node.js 路径。' }))
    assert.deepEqual(view.errors, [])
  } finally {
    await view.unmount()
  }
})

test('escapes PowerShell special characters in launcher path', async () => {
  const windows = { ...sampleSnapshot.native, windows: true, launcher: 'C:\\Users\\dev$1\\launcher.mjs' }
  const view = await mount(panel, { host: mockHost({
    requests: { 'egress.read': { ...sampleSnapshot, native: windows } }
  }) })
  try {
    await view.select({ label: '代理出口配置' }, 'chat')
    await view.type({ label: '原 Agent 命令' }, 'codex.exe')
    assert.equal(view.valueOf({ label: '接入命令' }),
      'node "C:\\Users\\dev`$1\\launcher.mjs" --agent codex -- codex.exe')
    assert.deepEqual(view.errors, [])
  } finally {
    await view.unmount()
  }
})
