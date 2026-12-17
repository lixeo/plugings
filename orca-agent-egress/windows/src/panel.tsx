import {
  atom, Badge, Box, Button, Callout, Card, Collapsible, Heading, IconButton, Input,
  plugin, read, Row, Select, set, Spinner, Stack, Tab, Tabs, Text, update
} from 'orca'
import {
  AGENT_ID, BOT_ID, EMPTY_NATIVE_RULES, MAX_EXITS, MAX_RULES, type Agent, type Assignment,
  type Exit, type Health, type Policy, type SavedPolicy, type Snapshot
} from './protocol'
import { createSnapshotGate, type SnapshotHandle } from './snapshot-gate'

const applied = atom<Snapshot | null>(null)
const editing = atom<SavedPolicy | null>(null)
const pending = atom<string | null>(null)
const error = atom('')
const feedback = atom('')
const tab = atom('rules')
const candidateAgent = atom('$choose')
const manualAgent = atom('')
const probes = atom<{ exit: Exit; health: Health }[]>([])
const setupAgent = atom<string | null>(null)
const setupProgram = atom('')
const setupNode = atom('node')
const now = atom(Date.now())
const snapshotGate = createSnapshotGate()

function beginRead(refresh: boolean): SnapshotHandle<Snapshot> {
  return snapshotGate.read(refresh, () => plugin.request('egress.read', { refresh }))
}

const emptyPolicy: Policy = {
  exits: [], defaultRule: { exitId: '', mode: 'proxy' }, rules: [], native: EMPTY_NATIVE_RULES
}
const STATUS = {
  verified: { text: '校验通过', tone: 'success' },
  pending: { text: '待校验', tone: 'neutral' },
  unavailable: { text: '连接失败', tone: 'danger' },
  mismatch: { text: '出口 IP 不符', tone: 'danger' },
  stale: { text: '结果已过期', tone: 'warning' }
} as const
const ROUTE_MODE = [
  { value: 'inherit', label: '继承系统分流' },
  { value: 'proxy', label: '设置进程代理' }
]

function sameEndpoint(a: Exit, b: Exit) {
  return a.id === b.id && a.url === b.url && a.expectedIp === b.expectedIp
}

function hasChanges() {
  const edited = read(editing)
  const current = read(applied)
  return edited !== null && current !== null &&
    (edited.revision !== current.revision || JSON.stringify(edited.policy) !== JSON.stringify(current.policy ?? emptyPolicy))
}

function loadEditor(result: Snapshot) {
  set(editing, { revision: result.revision, policy: result.policy ?? emptyPolicy })
  set(probes, [])
}

function applySnapshot(result: Snapshot, seq: number, loadEditorNow = false) {
  if (!snapshotGate.accept(seq)) return false
  const dirty = hasChanges()
  if (!read(applied) && !result.policy) set(tab, 'exits')
  set(applied, result)
  set(now, Date.now())
  if (loadEditorNow || !dirty) loadEditor(result)
  return true
}

async function perform(label: string, action: () => Promise<void>) {
  if (read(pending)) return
  set(pending, label)
  set(error, '')
  set(feedback, '')
  try {
    await action()
  } catch (reason) {
    set(error, reason instanceof Error ? reason.message : String(reason))
  } finally {
    set(pending, null)
  }
}

function refresh(check = true) {
  return perform('读取出口状态…', async () => {
    const handle = beginRead(check)
    const result = await handle.promise
    applySnapshot(result, handle.seq)
  })
}

export function setup(context?: { subscriptions?: { push: (item: { dispose: () => void }) => void } }) {
  let active = true
  const timer = setInterval(() => { if (active) set(now, Date.now()) }, 5_000)
  timer.unref?.()
  context?.subscriptions?.push({ dispose: () => { active = false; clearInterval(timer) } })
  void refresh(false).then(() => {
    if (!active) return
    const handle = beginRead(true)
    void handle.promise.then((result) => {
      if (!active) return
      applySnapshot(result, handle.seq)
    }).catch(() => {})
  })
}

function changePolicy(change: (policy: Policy) => Policy) {
  update(editing, (previous) => previous && ({ ...previous, policy: change(previous.policy) }))
  set(feedback, '')
  set(error, '')
}

function changeExit(id: string, changes: Partial<Exit>) {
  changePolicy((policy) => ({
    ...policy, exits: policy.exits.map((exit) => exit.id === id ? { ...exit, ...changes } : exit)
  }))
}

function addExit() {
  changePolicy((policy) => {
    let number = 1
    while (policy.exits.some(({ id }) => id === 'exit-' + number)) number++
    const id = 'exit-' + number
    return {
      ...policy,
      exits: [...policy.exits, { id, name: '出口 ' + number, url: '', expectedIp: '' }],
      defaultRule: policy.defaultRule.exitId ? policy.defaultRule : { exitId: id, mode: 'proxy' }
    }
  })
}

function showCheck(exit: Exit, live: Snapshot) {
  const manual = read(probes).find((item) => sameEndpoint(exit, item.exit))
  const saved = live.policy?.exits.find((item) => sameEndpoint(exit, item))
  const observed = manual?.health ?? (saved && live.health.find(({ id }) => id === exit.id)?.check)
  const currentTime = read(now)
  if (observed?.checkedAt !== null && observed?.checkedAt !== undefined) {
    if ((observed.status === 'verified' || observed.status === 'mismatch') && currentTime - observed.checkedAt >= 45_000) {
      return { ...observed, status: 'stale' as const }
    }
    if (observed.status === 'unavailable' && currentTime - observed.checkedAt >= 5_000) {
      return { ...observed, status: 'stale' as const }
    }
  }
  return observed ?? { status: 'pending', observedIp: null, checkedAt: null } as const
}

function ExitCard({ exit, policy, live, disabled }: { exit: Exit; policy: Policy; live: Snapshot; disabled: boolean }) {
  const check = showCheck(exit, live)
  const state = STATUS[check.status]
  const { native } = policy
  const referenced = [
    policy.defaultRule, ...policy.rules, native.chatDefault, ...native.chatRules,
    native.botDefault, ...native.botRules
  ].some((rule) => rule?.exitId === exit.id)
  return <Card>
    <Stack gap="sm">
      <Row justify="between" align="center" wrap>
        <Text weight="semibold">{exit.name || '未命名出口'}</Text>
        <Badge tone={state.tone}>{state.text}</Badge>
      </Row>
      {exit.url && <Text size="sm" muted>{exit.url}</Text>}
      {check.observedIp && <Text size="sm">实测 · {check.observedIp}</Text>}
      <Collapsible title="编辑出口" defaultOpen={!exit.url}>
        <Stack gap="sm">
          <Input label="出口名称" value={exit.name} disabled={disabled} maxLength={60} onChange={(name) => changeExit(exit.id, { name })} />
          <Input label="代理地址" value={exit.url} disabled={disabled} maxLength={300} placeholder="http://127.0.0.1:7890"
            onChange={(url) => changeExit(exit.id, { url })} />
          <Input label="预期公网 IP" value={exit.expectedIp} disabled={disabled} maxLength={64} placeholder="留空仅检查代理连通"
            onChange={(expectedIp) => changeExit(exit.id, { expectedIp })} />
          <Row wrap>
            <Button size="sm" variant="outline" icon="activity" disabled={disabled || !exit.url.trim()}
              onPress={() => perform('正在测试出口…', async () => {
                const outcome = await plugin.request('egress.test', exit)
                update(probes, (previous) => [...previous.filter((item) => item.exit.id !== exit.id), { exit, health: outcome }])
              })}>测试出口</Button>
            <IconButton label="删除此出口" icon="delete" variant="ghost" size="sm"
              tooltip={referenced ? '请先将引用此出口的规则改用其他出口' : '删除此出口'}
              disabled={disabled || referenced} onPress={() => changePolicy((previous) => ({
                ...previous, exits: previous.exits.filter(({ id }) => id !== exit.id)
              }))} />
          </Row>
        </Stack>
      </Collapsible>
    </Stack>
  </Card>
}

function RuleFields({ policy, rule, disabled, updateRule }: {
  policy: Policy; rule: Assignment; disabled: boolean; updateRule: (assignment: Assignment) => void
}) {
  return <Stack gap="sm">
    <Select label="使用出口" value={rule.exitId} disabled={disabled || !policy.exits.length}
      options={policy.exits.map(({ id, name }) => ({ value: id, label: name || id }))}
      onChange={(exitId) => updateRule({ ...rule, exitId })} />
    <Select label="应用方式" value={rule.mode} disabled={disabled} options={ROUTE_MODE}
      onChange={(mode) => updateRule({ ...rule, mode: mode === 'proxy' ? 'proxy' : 'inherit' })} />
  </Stack>
}

function resetRuleSelection() {
  set(candidateAgent, '$choose')
  set(manualAgent, '')
}

type Scope = 'rules' | 'chat' | 'bots'
type IdentifiedRule = Assignment & { id: string }
const SCOPE = {
  rules: { name: 'Agent', id: 'Agent ID', defaults: '没有专用规则的终端 Agent' },
  chat: { name: 'Chat Agent', id: 'Agent ID', defaults: '没有专用规则的原生会话' },
  bots: { name: 'Bot', id: 'Bot ID', defaults: '没有专用规则的本机 Bot' }
} as const

function routeRules(policy: Policy, scope: Scope): IdentifiedRule[] {
  if (scope === 'bots') return policy.native.botRules.map(({ botId, ...rule }) => ({ id: botId, ...rule }))
  const rules = scope === 'chat' ? policy.native.chatRules : policy.rules
  return rules.map(({ agent, ...rule }) => ({ id: agent, ...rule }))
}

function replaceRules(scope: Scope, rules: IdentifiedRule[]) {
  changePolicy((policy) => {
    if (scope === 'bots') return {
      ...policy, native: { ...policy.native, botRules: rules.map(({ id, ...rule }) => ({ botId: id, ...rule })) }
    }
    const agentRules = rules.map(({ id, ...rule }) => ({ agent: id, ...rule }))
    return scope === 'chat'
      ? { ...policy, native: { ...policy.native, chatRules: agentRules } }
      : { ...policy, rules: agentRules }
  })
}

function replaceDefault(scope: Scope, rule: Assignment | null) {
  changePolicy((policy) => {
    if (scope === 'rules') return rule ? { ...policy, defaultRule: rule } : policy
    const key = scope === 'chat' ? 'chatDefault' : 'botDefault'
    return { ...policy, native: { ...policy.native, [key]: rule } }
  })
}

function quoteArgument(value: string, windows: boolean): string {
  if (windows) return '"' + value.replace(/[`"$]/g, '`$&') + '"'
  return '"' + value.replace(/[\\"`$]/g, '\\$&') + '"'
}

function quoteProgramArgument(value: string, windows: boolean): string {
  return /^[A-Za-z0-9_./:\\-]+$/.test(value) ? value : quoteArgument(value, windows)
}

function parseAgentCommand(raw: string, windows: boolean): { program: string; args: string } | null {
  const text = raw.trim()
  if (!text) return null
  const first = text[0]
  if (first === '"' || first === "'") {
    let value = ''
    let index = 1
    let closed = false
    for (; index < text.length; index++) {
      const char = text[index]
      if (char === first) {
        if (first === "'" && text[index + 1] === "'") { value += "'"; index++; continue }
        closed = true
        break
      }
      if (first === '"' && char === '\\' && text[index + 1] === '"') { value += '"'; index++; continue }
      if (first === '"' && char === '`' && text[index + 1] !== undefined) { value += text[index + 1]; index++; continue }
      value += char
    }
    if (!closed || !value.trim()) return null
    return { program: value, args: text.slice(index + 1).trim() }
  }
  if (windows) {
    const boundary = /\.(?:exe|com|cmd|bat)(?=$|\s)/i.exec(text)
    if (boundary) {
      const end = boundary.index + boundary[0].length
      return { program: text.slice(0, end), args: text.slice(end).trim() }
    }
  }
  const split = /^(\S+)(?:\s+([\s\S]*))?$/.exec(text)
  if (!split) return null
  return { program: split[1], args: (split[2] ?? '').trim() }
}

function stripOuterQuotes(value: string): string {
  const text = value.trim()
  if (text.length >= 2) {
    const first = text[0]
    if ((first === '"' || first === "'") && text[text.length - 1] === first) {
      return text.slice(1, -1).trim()
    }
  }
  return text
}

function nodeCommandPrefix(node: string, windows: boolean): string {
  if (/^[A-Za-z0-9_.-]+$/.test(node)) return node
  const quoted = quoteArgument(node, windows)
  return windows ? '& ' + quoted : quoted
}

function isUsableNodePath(value: string): boolean {
  return value.length > 0 && !value.startsWith('-') && !/[\x00-\x1f\x7f]/.test(value)
}

function NativeSetup({ live, disabled }: { live: Snapshot; disabled: boolean }) {
  if (!live.native.launcher) return <Callout tone="warning" icon="info">
    {live.native.error || '启动器服务在当前 Orca 主机不可用。'}
  </Callout>
  const agent = (read(setupAgent) ?? live.agents[0]?.id ?? '').trim().toLowerCase()
  const node = stripOuterQuotes(read(setupNode))
  const program = read(setupProgram).trim()
  const canUseNode = isUsableNodePath(node)
  const parsed = parseAgentCommand(program, live.native.windows)
  const command = AGENT_ID.test(agent) && canUseNode && parsed
    ? nodeCommandPrefix(node, live.native.windows) + ' ' + quoteArgument(live.native.launcher, live.native.windows) +
      ' --agent ' + agent + ' -- ' + quoteProgramArgument(parsed.program, live.native.windows) +
      (parsed.args ? ' ' + parsed.args : '')
    : ''
  return <Collapsible title="接入原生启动器" defaultOpen={!live.native.providersSeen.length}>
    <Stack gap="sm">
      <Text size="sm" muted>每个 Agent 配置一次。将接入命令填入 Orca「设置 → Agents」里该 Agent 的 Command，之后重启对应的 Chat 或 Bot 会话。</Text>
      <Input label="接入 Agent ID" value={agent} disabled={disabled} maxLength={64}
        onChange={(value) => set(setupAgent, value)} />
      <Input label="Node.js 程序" value={read(setupNode)} disabled={disabled}
        invalid={!!node && !canUseNode} onChange={(value) => set(setupNode, value)} />
      {!!node && !canUseNode && <Text size="sm" tone="warning">
        请填写不含控制字符且不以 - 开头的 Node.js 程序路径。
      </Text>}
      <Input label="原 Agent 命令" value={read(setupProgram)} disabled={disabled}
        placeholder="可执行文件路径和已有参数" onChange={(value) => set(setupProgram, value)} />
      {command && <Input label="接入命令" value={command} />}
      {!!live.native.providersSeen.length && <Text size="sm" muted>
        本次插件运行已收到启动请求 · {live.native.providersSeen.join('、')}
      </Text>}
    </Stack>
  </Collapsible>
}

function Rules({ policy, live, disabled, scope }: { policy: Policy; live: Snapshot; disabled: boolean; scope: Scope }) {
  if (!policy.exits.length) {
    return <Callout icon="info">先在「出口管理」添加代理地址，再设置默认或专用规则。</Callout>
  }
  const labels = SCOPE[scope]
  const rules = routeRules(policy, scope)
  const choices: Agent[] = scope === 'bots' ? live.bots.map(({ id, name, agent }) => ({
    id, name: name + ' · ' + agent
  })) : live.agents
  const available = choices.filter(({ id }) => !rules.some((rule) => rule.id === id))
  const candidate = read(candidateAgent)
  const typed = (candidate === '$manual' ? read(manualAgent) : candidate).trim()
  const id = scope === 'bots' ? typed : typed.toLowerCase()
  const canAdd = (scope === 'bots' ? BOT_ID : AGENT_ID).test(id) && rules.length < MAX_RULES &&
    !rules.some((rule) => rule.id === id)
  const defaultRule = scope === 'rules' ? policy.defaultRule
    : scope === 'chat' ? policy.native.chatDefault : policy.native.botDefault
  const initialRoute = { exitId: defaultRule?.exitId ?? policy.defaultRule.exitId, mode: 'proxy' as const }
  return <Stack gap="md">
    {scope !== 'rules' && <NativeSetup live={live} disabled={disabled} />}
    <Card title="默认规则" description={labels.defaults}>
      <Stack gap="sm">
        {scope !== 'rules' && <Select label="默认出口设置" value={defaultRule ? 'override' : 'follow'}
          options={[
            { value: 'follow', label: scope === 'bots' ? '沿用原生 Chat 规则' : '沿用 Orca 网络设置' },
            { value: 'override', label: '指定出口' }
          ]} disabled={disabled} onChange={(value) => replaceDefault(scope, value === 'override' ? initialRoute : null)} />}
        {defaultRule && <RuleFields policy={policy} rule={defaultRule} disabled={disabled}
          updateRule={(rule) => replaceDefault(scope, rule)} />}
      </Stack>
    </Card>
    <Heading level={3}>专用规则</Heading>
    {rules.map((rule) => {
      const name = choices.find(({ id }) => id === rule.id)?.name ?? rule.id
      return <Card key={rule.id}>
        <Stack gap="sm">
          <Row justify="between" align="center">
            <Text weight="semibold">{name}</Text>
            <IconButton size="sm" icon="remove" variant="ghost" label={'删除 ' + name + ' 的规则'} disabled={disabled}
              onPress={() => replaceRules(scope, rules.filter((entry) => entry.id !== rule.id))} />
          </Row>
          <RuleFields policy={policy} rule={rule} disabled={disabled}
            updateRule={(assignment) => replaceRules(scope, rules.map((entry) =>
              entry.id === rule.id ? { ...assignment, id: rule.id } : entry))} />
        </Stack>
      </Card>
    })}
    <Stack gap="xs">
      <Select label={'添加 ' + labels.name + ' 规则'} value={candidate} disabled={disabled}
        options={[
          { value: '$choose', label: '选择 ' + labels.name, disabled: true },
          ...available.map(({ id, name }) => ({ value: id, label: name })),
          { value: '$manual', label: '输入 ' + labels.id }
        ]}
        onChange={(value) => set(candidateAgent, value)} />
      {candidate === '$manual' && <Input label={labels.id} value={read(manualAgent)} maxLength={128} disabled={disabled}
        onChange={(value) => set(manualAgent, value)} />}
      <Button size="sm" variant="outline" icon="add" disabled={disabled || !canAdd}
        onPress={() => {
          replaceRules(scope, [...rules, { ...initialRoute, id }])
          resetRuleSelection()
        }}>添加规则</Button>
    </Stack>
    <Text size="sm" muted>{scope === 'rules' ? '出口调整在新建终端 Agent 时生效。'
      : '规则在启动器开启下一个 Agent 进程时生效。'}</Text>
  </Stack>
}

export default function Panel() {
  const live = read(applied)
  const edit = read(editing)
  const busy = read(pending)
  const failure = read(error) || live?.error
  const dirty = hasChanges()
  return <Box direction="column" padding="sm" gap="md">
    <Row justify="between" align="center">
      <Heading level={2}>代理出口</Heading>
      <IconButton icon="refresh" size="sm" variant="ghost" label="刷新出口状态" disabled={!!busy} onPress={() => refresh()} />
    </Row>
    {failure && <Callout tone="danger" icon="error" title="代理规则">{failure}</Callout>}
    {busy && <Spinner label={busy} />}
    {live && edit && <>
      <Tabs label="代理出口配置" value={read(tab)} onChange={(value) => { set(tab, value); resetRuleSelection() }}>
        <Tab value="rules" label="终端">
          <Rules policy={edit.policy} live={live} disabled={!!busy} scope="rules" />
        </Tab>
        <Tab value="chat" label="原生 Chat">
          <Rules policy={edit.policy} live={live} disabled={!!busy} scope="chat" />
        </Tab>
        <Tab value="bots" label="Bots">
          <Rules policy={edit.policy} live={live} disabled={!!busy} scope="bots" />
        </Tab>
        <Tab value="exits" label="出口管理">
          <Stack gap="md">
            {edit.policy.exits.map((exit) => <ExitCard key={exit.id} exit={exit} policy={edit.policy} live={live} disabled={!!busy} />)}
            <Button variant="outline" icon="add" size="sm" disabled={!!busy || edit.policy.exits.length >= MAX_EXITS}
              onPress={addExit}>添加出口</Button>
          </Stack>
        </Tab>
      </Tabs>
      <Row wrap>
        <Button icon="check" tone="accent" disabled={!!busy || !dirty}
          onPress={() => perform('保存代理规则…', async () => {
            const seq = snapshotGate.begin()
            const result = await plugin.request('egress.save', edit)
            applySnapshot(result, seq, true)
            set(feedback, '规则已保存')
          })}>保存规则</Button>
        {dirty && <Button variant="ghost" disabled={!!busy} onPress={() => { loadEditor(live); set(error, ''); set(feedback, '') }}>撤销编辑</Button>}
      </Row>
      {read(feedback) && <Text size="sm" tone="success">{read(feedback)}</Text>}
    </>}
  </Box>
}
