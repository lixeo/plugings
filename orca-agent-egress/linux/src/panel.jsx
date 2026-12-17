import {
  Badge, Button, Callout, Card, Collapsible, Input, List, ListItem, Row, Select, Stack,
  Switch, Text, Textarea, atom, plugin, read, set
} from 'orca'

const view = atom(null)
const failed = atom(false)
const server = atom(null)
const draft = atom(null)
const busy = atom('')
const formError = atom('')
const formNotice = atom('')

const backendLabels = {
  unconfigured: 'Launcher path missing',
  configured: 'Launcher configured · awaits launch check',
  'verified-for-launch': 'Launcher passed its last isolation check',
  unavailable: 'Launcher isolation unavailable',
  'unsupported-host': 'Linux x86-64 runtime unavailable on this host',
}
const egressLabels = {
  'awaiting-runtime': 'Waiting for runtime',
  'awaiting-probe': 'Blocked pending proxy check',
  'policy-block': 'Blocked by policy',
  'strict-disabled': 'Blocked after strict mode was turned off',
  'invalid-policy': 'Blocked by invalid configuration',
  'configuration-pending': 'Applying settings',
  'proxy-ready': 'Proxy ready',
  'proxy-authentication': 'Blocked · upstream requires authentication',
  'proxy-rejected': 'Blocked · upstream refused forwarding',
  'proxy-unreachable': 'Blocked · upstream connection failed',
  'proxy-timeout': 'Blocked · upstream timed out',
  'proxy-interrupted': 'Blocked · upstream tunnel closed without a reply',
  'probe-status': 'Blocked · probe did not return HTTP 204',
}
const upstreamLabels = {
  unchecked: 'Awaiting first request',
  checking: 'Checking proxy health',
  ready: 'Proxy health check passed',
  blocked: 'Proxy blocked',
}

function parsePolicyText(text) {
  try {
    const value = JSON.parse(text)
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
      return { error: 'Policy must be a JSON object.' }
    }
    return { value }
  } catch {
    return { error: 'Policy must be valid JSON.' }
  }
}

function readUpstreams(policy) {
  const upstreams = policy?.upstreams
  if (!upstreams || typeof upstreams !== 'object' || Array.isArray(upstreams)) return []
  return Object.entries(upstreams).map(([id, entry]) => ({
    id,
    host: typeof entry?.host === 'string' ? entry.host : '',
    port: typeof entry?.port === 'number' || typeof entry?.port === 'string' ? String(entry.port) : '',
    probe: typeof entry?.probe === 'string' ? entry.probe : '',
  }))
}

function writeUpstreams(rows) {
  const upstreams = new Map()
  for (const row of rows) {
    const id = String(row.id)
    if (upstreams.has(id)) throw new Error(`Upstream ID "${id || '(empty)'}" is duplicated.`)
    const port = /^\d+$/.test(String(row.port).trim()) ? Number(row.port) : row.port
    upstreams.set(id, { host: row.host, port, probe: row.probe })
  }
  return Object.fromEntries(upstreams)
}

function readOverrides(policy) {
  const agents = policy?.agents
  if (!agents || typeof agents !== 'object' || Array.isArray(agents)) return []
  return Object.entries(agents).map(([agent, rule]) => ({
    agent,
    rule: typeof rule === 'string' ? rule : 'block',
  }))
}

function writeOverrides(rows) {
  const agents = new Map()
  for (const row of rows) {
    const agent = String(row.agent)
    if (agents.has(agent)) throw new Error(`Agent ID "${agent || '(empty)'}" is duplicated.`)
    agents.set(agent, row.rule)
  }
  return Object.fromEntries(agents)
}

function draftFrom(config) {
  return {
    strict: config.strict === true,
    runtimePath: config.runtimePath,
    stateDirectory: config.stateDirectory,
    policy: config.policy,
  }
}

async function refresh() {
  try {
    set(view, await plugin.request('egress.status'))
    set(failed, false)
  } catch {
    set(failed, true)
  }
}

async function loadConfig() {
  try {
    const next = await plugin.request('egress.config')
    set(server, {
      defaultRuntimePath: next.defaultRuntimePath,
      defaultRuntimeAvailable: next.defaultRuntimeAvailable,
      effectiveRuntimePath: next.effectiveRuntimePath,
      runtimePathSource: next.runtimePathSource,
      runtimePathError: next.runtimePathError,
      error: next.error ?? null,
      strict: next.strict,
      runtimePath: next.runtimePath,
      stateDirectory: next.stateDirectory,
      policy: next.policy,
    })
    set(draft, draftFrom(next))
  } catch {
    set(formError, 'Configuration could not be loaded.')
  }
}

function mutatePolicy(change) {
  const current = read(draft)
  if (!current) return
  const parsed = parsePolicyText(current.policy)
  if (parsed.error) { set(formError, parsed.error); return }
  let next
  try {
    next = change(JSON.parse(JSON.stringify(parsed.value)))
  } catch (reason) {
    set(formError, reason instanceof Error ? reason.message : String(reason))
    set(formNotice, '')
    return
  }
  set(draft, { ...current, policy: JSON.stringify(next, null, 2) })
  set(formError, '')
  set(formNotice, '')
}

function ruleOptions(policy) {
  const rows = readUpstreams(policy)
  const ids = rows.map((row) => row.id).filter(Boolean)
  const options = [{ value: 'block', label: 'block' }, ...ids.map((id) => ({ value: id, label: id }))]
  if (typeof policy?.global === 'string' && !options.some(({ value }) => value === policy.global)) {
    options.push({ value: policy.global, label: policy.global })
  }
  return options
}

function optionsFor(policy, value) {
  const options = ruleOptions(policy)
  return options.some((option) => option.value === value)
    ? options
    : [...options, { value, label: value }]
}

function PolicyEditor({ policy, disabled }) {
  const ruleRows = readUpstreams(policy)
  return <Stack gap="md">
    <Select label="Default rule" value={typeof policy.global === 'string' ? policy.global : 'block'}
      options={optionsFor(policy, typeof policy.global === 'string' ? policy.global : 'block')}
      disabled={disabled}
      onChange={(global) => mutatePolicy((next) => ({ ...next, global }))} />
    <Text weight="semibold">Upstreams</Text>
    <Row wrap gap="sm">
      {ruleRows.map((row, index) => <Stack key={'upstream-' + index} gap="sm">
        <Input label="Upstream ID" value={row.id} disabled={disabled} maxLength={64}
          onChange={(id) => mutatePolicy((next) => ({
            ...next,
            upstreams: writeUpstreams(readUpstreams(next).map((item, i) => i === index
              ? { ...item, id, host: item.host, port: item.port, probe: item.probe }
              : item)),
          }))} />
        <Input label="Host" value={row.host} disabled={disabled} maxLength={253}
          onChange={(host) => mutatePolicy((next) => ({
            ...next,
            upstreams: writeUpstreams(readUpstreams(next).map((item, i) => i === index ? { ...item, host } : item)),
          }))} />
        <Input label="Port" value={row.port} disabled={disabled} maxLength={5}
          onChange={(port) => mutatePolicy((next) => ({
            ...next,
            upstreams: writeUpstreams(readUpstreams(next).map((item, i) => i === index
              ? { ...item, port: /^\d+$/.test(String(port).trim()) ? Number(port) : port }
              : item)),
          }))} />
        <Input label="Probe URL" value={row.probe} disabled={disabled} maxLength={2048}
          onChange={(probe) => mutatePolicy((next) => ({
            ...next,
            upstreams: writeUpstreams(readUpstreams(next).map((item, i) => i === index ? { ...item, probe } : item)),
          }))} />
        <Button size="sm" variant="ghost" icon="remove" disabled={disabled}
          onPress={() => removeUpstream(index)}>Remove upstream</Button>
      </Stack>)}
    </Row>
    <Button variant="outline" size="sm" icon="add" disabled={disabled} onPress={addUpstream}>Add upstream</Button>
  </Stack>
}

function addUpstream() {
  mutatePolicy((next) => {
    const rows = readUpstreams(next)
    let number = 1
    while (rows.some((row) => row.id === 'upstream-' + number)) number++
    rows.push({ id: 'upstream-' + number, host: '127.0.0.1', port: '8080', probe: '' })
    return { ...next, upstreams: writeUpstreams(rows) }
  })
}

function removeUpstream(index) {
  mutatePolicy((next) => ({
    ...next,
    upstreams: writeUpstreams(readUpstreams(next).filter((_, i) => i !== index)),
  }))
}

function OverridesEditor({ policy, disabled }) {
  const rows = readOverrides(policy)
  return <Stack gap="sm">
    <Text weight="semibold">Per-agent rules</Text>
    {rows.map((row, index) => <Row key={'override-' + index} wrap gap="sm">
      <Input label="Agent ID" value={row.agent} disabled={disabled} maxLength={64}
        onChange={(agent) => mutatePolicy((next) => ({
          ...next,
          agents: writeOverrides(readOverrides(next).map((item, i) => i === index ? { ...item, agent } : item)),
        }))} />
      <Select label="Agent rule" value={row.rule} disabled={disabled}
        options={optionsFor(policy, row.rule)}
        onChange={(rule) => mutatePolicy((next) => ({
          ...next,
          agents: writeOverrides(readOverrides(next).map((item, i) => i === index ? { ...item, rule } : item)),
        }))} />
      <Button size="sm" variant="ghost" icon="remove" disabled={disabled}
        onPress={() => mutatePolicy((next) => ({
          ...next,
          agents: writeOverrides(readOverrides(next).filter((_, i) => i !== index)),
        }))}>Remove override</Button>
    </Row>)}
    <Button variant="outline" size="sm" icon="add" disabled={disabled}
      onPress={() => mutatePolicy((next) => ({
        ...next,
        agents: writeOverrides([...readOverrides(next), { agent: '', rule: 'block' }]),
      }))}>Add agent override</Button>
  </Stack>
}

function currentPayload() {
  const form = read(draft)
  return { strict: form.strict, runtimePath: form.runtimePath, stateDirectory: form.stateDirectory, policy: form.policy }
}

async function validateConfiguration() {
  if (read(busy)) return
  set(busy, 'Validating configuration…')
  set(formError, '')
  set(formNotice, '')
  try {
    const result = await plugin.request('egress.validate', currentPayload())
    if (result?.ok) set(formNotice, 'Configuration is valid.')
    else set(formError, result?.error || 'Configuration is invalid.')
  } catch (reason) {
    set(formError, reason instanceof Error ? reason.message : String(reason))
  } finally {
    set(busy, '')
  }
}

async function saveConfiguration() {
  if (read(busy)) return
  set(busy, 'Saving configuration…')
  set(formError, '')
  set(formNotice, '')
  try {
    const result = await plugin.request('egress.save', currentPayload())
    if (!result?.ok) {
      set(formError, result?.error || 'Configuration could not be saved.')
      return
    }
    set(server, { ...read(server), ...result.config })
    set(draft, draftFrom(result.config))
    set(formNotice, 'Configuration saved.')
    void refresh()
  } catch (reason) {
    set(formError, reason instanceof Error ? reason.message : String(reason))
  } finally {
    set(busy, '')
  }
}

function ConfigCard({ disabled }) {
  const config = read(server)
  const form = read(draft)
  if (!config || !form) return null
  const parsed = parsePolicyText(form.policy)
  const policy = parsed.error ? null : parsed.value
  const effective = config.effectiveRuntimePath
    ? `${config.effectiveRuntimePath} (${config.runtimePathSource === 'default' ? 'discovered default' : 'explicit override'})`
    : 'none — run make install or set an explicit path'
  return <Card title="Configuration">
    <Stack gap="md">
      <Text size="sm" muted>Edit settings here or under Settings → Plugins → Agent Egress Control. Validation uses the same policy checks as launch time.</Text>
      {config.error && <Callout tone="danger" icon="error" title="Settings"><Text>{config.error}</Text></Callout>}
      <Switch label="Enforce isolation on supported agent launches" checked={form.strict}
        disabled={disabled} onChange={(strict) => set(draft, { ...form, strict })} />
      <Input label="Linux launcher path" value={form.runtimePath} disabled={disabled} maxLength={4096}
        placeholder={config.defaultRuntimePath}
        onChange={(runtimePath) => set(draft, { ...form, runtimePath })} />
      <Text size="sm" muted>Leave empty to discover {config.defaultRuntimePath}{config.defaultRuntimeAvailable ? '' : ' (not installed yet; run make install)'}. Effective launcher: {effective}.</Text>
      {config.runtimePathError && <Text size="sm" tone="danger">{config.runtimePathError}</Text>}
      <Input label="Isolated agent home directory" value={form.stateDirectory} disabled={disabled} maxLength={4096}
        placeholder="~/.local/state/orca-agent-egress"
        onChange={(stateDirectory) => set(draft, { ...form, stateDirectory })} />
      {policy && <>
        <PolicyEditor policy={policy} disabled={disabled} />
        <OverridesEditor policy={policy} disabled={disabled} />
      </>}
      <Collapsible title="Advanced JSON policy" defaultOpen={!!parsed.error}>
        <Stack gap="sm">
          <Text size="sm" muted>Edit the raw policy JSON. Validate or save to check it before applying.</Text>
          <Textarea label="Proxy policy JSON" value={form.policy} rows={10} disabled={disabled}
            onChange={(value) => { set(draft, { ...form, policy: value }); set(formError, ''); set(formNotice, '') }} />
        </Stack>
      </Collapsible>
      {parsed.error && <Callout tone="danger" title="Policy JSON">{parsed.error}</Callout>}
      {read(formError) && <Callout tone="danger" icon="error" title="Configuration"><Text>{read(formError)}</Text></Callout>}
      {read(formNotice) && <Text size="sm" tone="success">{read(formNotice)}</Text>}
      <Row wrap gap="sm">
        <Button variant="outline" size="sm" disabled={disabled} onPress={validateConfiguration}>Validate configuration</Button>
        <Button tone="accent" size="sm" icon="check" disabled={disabled} onPress={saveConfiguration}>Save configuration</Button>
        <Button variant="ghost" size="sm" disabled={disabled}
          onPress={() => { set(draft, draftFrom(config)); set(formError, ''); set(formNotice, '') }}>Reset edits</Button>
      </Row>
    </Stack>
  </Card>
}

export function setup({ subscriptions }) {
  subscriptions.push(plugin.on('egress.changed', (status) => {
    set(view, status)
    set(failed, false)
  }))
  void refresh()
  void loadConfig()
}

export default function Panel() {
  const status = read(view)
  const config = read(server)
  const form = read(draft)
  const saving = read(busy)
  if (read(failed) || !status) {
    return <Stack gap="sm">
      <Text>{read(failed) ? 'Worker status unavailable. Isolation is unconfirmed.' : 'Loading egress status…'}</Text>
      <Button variant="outline" onPress={refresh}>Refresh status</Button>
    </Stack>
  }
  return <Stack gap="md">
    <Callout title="Scope" tone="neutral">
      <Text>Enforcement requires a local Linux CLI launch or an execution host that prepares an egress binding. Existing sessions and separate services need their own binding.</Text>
    </Callout>
    <ConfigCard disabled={!!saving} />
    <Card title="Policy" description="Effective configuration and launcher status.">
      <Stack gap="sm">
        <Row wrap gap="xs">
          <Badge tone={status.strict ? 'accent' : 'neutral'}>{status.updating ? 'Applying settings' : status.strict ? 'Strict enabled' : 'Strict off'}</Badge>
          <Badge tone={status.configured ? 'neutral' : 'warning'}>{status.configured ? 'Policy configured' : 'Policy unavailable'}</Badge>
        </Row>
        <Text>{backendLabels[status.backend]}</Text>
        {status.error && <Text tone="danger">{status.error}</Text>}
        {status.global && <Text>Default rule {status.global}</Text>}
        {Object.entries(status.overrides).map(([agent, rule]) => <Text key={agent}>{agent} uses {rule}</Text>)}
      </Stack>
    </Card>
    <Card title="Agent sessions">
      {status.sessions.length ? <List label="Managed agent sessions">
        {status.sessions.map((session) => <ListItem key={session.id}
          title={`${session.agent} · ${session.id}`}
          description={`${session.binding === 'enforced' ? 'Isolation enforced' : 'Isolation unconfirmed'} · ${egressLabels[session.egress]}`}>
          {session.source && <Text muted>{session.source === 'override' ? 'Agent override' : 'Global rule'} · {session.upstream ?? 'block'}</Text>}
        </ListItem>)}
      </List> : <Text muted>No attached agent sessions in this worker.</Text>}
    </Card>
    {status.upstreams.length > 0 && <Card title="Upstreams">
      <List label="Proxy health">
        {status.upstreams.map((upstream) => <ListItem key={upstream.id} title={upstream.id}
          description={egressLabels[upstream.reason] ?? upstreamLabels[upstream.state]} />)}
      </List>
    </Card>}
    {status.lastDenied && <Callout title="Last refused launch" tone="warning">
      <Text>{status.lastDenied.agent ?? 'Unknown agent'}. {status.lastDenied.reason}</Text>
    </Callout>}
    <Button variant="outline" onPress={refresh}>Refresh status</Button>
  </Stack>
}
