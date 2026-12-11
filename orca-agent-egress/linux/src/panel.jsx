import { Badge, Button, Callout, Card, List, ListItem, Row, Stack, Text, atom, plugin, read, set } from 'orca'

const view = atom(null)
const failed = atom(false)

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

async function refresh() {
  try {
    set(view, await plugin.request('egress.status'))
    set(failed, false)
  } catch {
    set(failed, true)
  }
}

export function setup({ subscriptions }) {
  subscriptions.push(plugin.on('egress.changed', (status) => {
    set(view, status)
    set(failed, false)
  }))
  void refresh()
}

export default function Panel() {
  const status = read(view)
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
    <Card title="Policy" description="Edit in Settings → Plugins → Agent Egress Control.">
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
