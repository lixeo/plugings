import http from 'node:http'
import tls from 'node:tls'
import { isIP } from 'node:net'

const HOP_HEADERS = [
  'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'proxy-connection',
  'te', 'trailer', 'transfer-encoding', 'upgrade', 'expect',
]

export class ProxyFailure extends Error {
  constructor(reason) { super(reason) }
}

export function hopHeaders(headers) {
  const connectionValues = Object.entries(headers)
    .filter(([name]) => name.toLowerCase() === 'connection')
    .flatMap(([, value]) => (Array.isArray(value) ? value : typeof value === 'string' ? [value] : []))
  const excluded = new Set([
    ...HOP_HEADERS,
    ...connectionValues.join(',').split(',').map((name) => name.trim().toLowerCase()).filter(Boolean),
  ])
  return Object.fromEntries(
    Object.entries(headers).filter(([name]) => !excluded.has(name.toLowerCase())),
  )
}

export function proxyError(status) {
  return new ProxyFailure(status === 407 ? 'proxy-authentication' : 'proxy-rejected')
}

export function proxyRequest(upstream, options) {
  return http.request({
    ...options, host: upstream.host, port: upstream.port, family: upstream.family, agent: false,
  })
}

export function openTunnel(upstream, authority, signal) {
  return new Promise((resolve, reject) => {
    const request = proxyRequest(upstream, {
      method: 'CONNECT', path: authority, headers: { host: authority }, signal,
    })
    request.once('error', reject)
    request.once('connect', (response, socket, head) => {
      if (response.statusCode !== 200) {
        socket.destroy()
        reject(proxyError(response.statusCode))
        return
      }
      if (head.length) socket.unshift(head)
      resolve(socket)
    })
    request.end()
  })
}

export async function verifyProxy(upstream, signal) {
  const { probe } = upstream
  const encrypted = probe.protocol === 'https:'
  const name = probe.hostname.replace(/^\[|\]$/g, '')
  const authority = `${probe.hostname}:${probe.port || (encrypted ? 443 : 80)}`
  const tunnel = await openTunnel(upstream, authority, signal)
  let channel = tunnel
  try {
    if (encrypted) {
      channel = tls.connect({ socket: tunnel, host: name, servername: isIP(name) ? undefined : name })
    }
    const status = await new Promise((resolve, reject) => {
      const request = http.request({
        method: 'GET', path: probe.pathname, headers: { host: probe.host, connection: 'close' },
        createConnection: () => channel, signal,
      })
      request.once('error', reject)
      request.once('response', (response) => {
        response.resume()
        resolve(response.statusCode)
      })
      request.end()
    })
    if (status !== 204) throw new ProxyFailure('probe-status')
  } finally {
    channel.destroy()
    tunnel.destroy()
  }
}

export function failureReason(error) {
  if (error instanceof ProxyFailure) return error.message
  if (error?.name === 'AbortError' || error?.name === 'TimeoutError') return 'proxy-timeout'
  return 'proxy-unreachable'
}
