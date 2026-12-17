import { isIP } from 'node:net'

export const AGENT_ID = /^[a-z0-9][a-z0-9._-]{0,63}$/
export const isAgentId = (id) => typeof id === 'string' && AGENT_ID.test(id)
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
const onlyKeys = (value, keys) => isObject(value) && Object.keys(value).every((key) => keys.includes(key))

export function parsePolicy(text) {
  let config
  try {
    if (typeof text !== 'string') throw new Error()
    config = JSON.parse(text)
  } catch {
    throw new Error('Policy must be valid JSON.')
  }
  if (!onlyKeys(config, ['version', 'global', 'upstreams', 'agents']) || config.version !== 1 ||
      !isObject(config.upstreams) || !isObject(config.agents)) {
    throw new Error('Policy version 1 requires global, upstreams and agents.')
  }

  const upstreams = new Map()
  const endpoints = new Set()
  for (const [id, value] of Object.entries(config.upstreams)) {
    if (!isAgentId(id) || id === 'block' || !onlyKeys(value, ['host', 'port', 'probe'])) {
      throw new Error('Each upstream needs a unique ID, host, port and probe.')
    }
    const { host, port } = value
    let family = typeof host === 'string' ? isIP(host) : 0
    if (!family || host.includes('%') || !Number.isInteger(port) || port < 1 || port > 65535) {
      throw new Error('Upstream host must be an IPv4 or IPv6 literal with a valid TCP port.')
    }
    let address = family === 6 ? new URL(`http://[${host}]`).hostname.slice(1, -1) : host
    const mapped = /^::ffff:([0-9a-f]+):([0-9a-f]+)$/.exec(address)
    if (mapped) {
      const high = Number.parseInt(mapped[1], 16)
      const low = Number.parseInt(mapped[2], 16)
      address = [high >> 8, high & 255, low >> 8, low & 255].join('.')
      family = 4
    }
    const endpoint = `[${address}]:${port}`
    if (endpoints.has(endpoint)) {
      throw new Error('Agents sharing an upstream endpoint must use the same upstream ID.')
    }
    let probe
    try {
      probe = typeof value.probe === 'string' ? new URL(value.probe) : null
    } catch {
      throw new Error('Upstream probe must be an absolute HTTP(S) URL.')
    }
    if (!probe || !['http:', 'https:'].includes(probe.protocol) ||
        probe.username || probe.password || probe.search || probe.hash) {
      throw new Error('Use an HTTP(S) probe URL without credentials, query or fragment.')
    }
    endpoints.add(endpoint)
    upstreams.set(id, { id, host: address, port, family, probe, key: JSON.stringify([endpoint, probe.href]) })
  }

  const resolve = (name) => {
    if (name === 'block') return null
    const upstream = upstreams.get(name)
    if (!upstream) throw new Error('Each rule must name a configured upstream or use "block".')
    return upstream
  }
  const global = resolve(config.global)
  const overrides = new Map()
  for (const [agent, rule] of Object.entries(config.agents)) {
    if (!isAgentId(agent)) throw new Error('Use the stable Orca agent ID for each override.')
    overrides.set(agent, resolve(rule))
  }
  return { global, overrides, upstreams }
}

export function selectRoute(policy, agent) {
  if (policy.overrides.has(agent)) {
    return { source: 'override', upstream: policy.overrides.get(agent) }
  }
  return { source: 'global', upstream: policy.global }
}
