import http from 'node:http'
import https from 'node:https'
import tls from 'node:tls'
import { canonicalIp } from './policy'

type Echo = { host: string; path: string; read: (text: string) => string }
const echoes: Echo[] = [
  { host: 'api.ipify.org', path: '/', read: (text) => text.trim() },
  { host: 'www.cloudflare.com', path: '/cdn-cgi/trace', read: (text) => text.match(/^ip=([^\r\n]+)$/m)?.[1]?.trim() ?? '' }
]

export type ProbeOutcome = {
  ip: string | null
  reason: 'ok' | 'invalid-proxy' | 'auth-required' | 'connect-rejected' | 'timeout' | 'tls-error' | 'unreachable'
}

function classifyError(error: unknown): ProbeOutcome['reason'] {
  if (!(error instanceof Error)) return 'unreachable'
  const code = (error as NodeJS.ErrnoException).code ?? ''
  if (error.message === 'auth-required') return 'auth-required'
  if (error.message === 'connect-rejected') return 'connect-rejected'
  if (error.message === 'timeout') return 'timeout'
  if (code.startsWith('ERR_TLS_') || code.includes('CERT') || code === 'DEPTH_ZERO_SELF_SIGNED_CERT') {
    return 'tls-error'
  }
  return 'unreachable'
}

function echo(proxy: URL, target: Echo, signal?: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new Error('timeout'))
      return
    }
    const transport = proxy.protocol === 'https:' ? https : http
    const request = transport.request(proxy, {
      method: 'CONNECT', path: target.host + ':443',
      headers: { Host: target.host + ':443' }, agent: false
    })
    let stream: tls.TLSSocket | undefined
    let settled = false
    const onAbort = () => finish(new Error('timeout'))
    signal?.addEventListener('abort', onAbort, { once: true })
    const timer = setTimeout(() => finish(new Error('timeout')), PROBE_TIMEOUT_MS)
    timer.unref?.()
    function finish(value: string | Error) {
      if (settled) return
      settled = true
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
      stream?.destroy()
      request.destroy()
      if (typeof value === 'string') resolve(value)
      else reject(value)
    }
    request.once('error', finish)
    request.once('response', (response) => {
      response.destroy()
      finish(new Error(response.statusCode === 407 ? 'auth-required' : 'connect-rejected'))
    })
    request.once('connect', (response, socket, head) => {
      if (settled || response.statusCode !== 200) {
        socket.destroy()
        finish(new Error(response.statusCode === 407 ? 'auth-required' : 'connect-rejected'))
        return
      }
      if (head.length) socket.unshift(head)
      stream = tls.connect({ socket, servername: target.host, rejectUnauthorized: true })
      stream.once('error', finish)
      stream.once('secureConnect', () => {
        stream?.write('GET ' + target.path + ' HTTP/1.0\r\nHost: ' + target.host + '\r\nConnection: close\r\n\r\n')
      })
      let responseText = ''
      stream.setEncoding('utf8')
      stream.on('data', (chunk: string) => {
        responseText += chunk
        if (responseText.length > 24_000) finish(new Error('unreachable'))
      })
      stream.once('end', () => {
        const divider = responseText.indexOf('\r\n\r\n')
        const ip = divider < 0 ? null : canonicalIp(target.read(responseText.slice(divider + 4)))
        finish(ip && /^HTTP\/1\.[01] 200\b/.test(responseText) ? ip : new Error('unreachable'))
      })
    })
    request.end()
  })
}

export type EchoRunner = (proxy: URL, target: Echo, signal?: AbortSignal) => Promise<string>
export const PROBE_TIMEOUT_MS = 3_000

export async function probeExitDetailed(proxyUrl: string, runEcho: EchoRunner = echo): Promise<ProbeOutcome> {
  const proxy = URL.parse(proxyUrl)
  if (!proxy || !['http:', 'https:'].includes(proxy.protocol) || proxy.username || proxy.password) {
    return { ip: null, reason: 'invalid-proxy' }
  }
  const controller = new AbortController()
  try {
    const ip = await Promise.any(echoes.map((target) => runEcho(proxy, target, controller.signal)))
    return { ip, reason: 'ok' }
  } catch (error) {
    const errors = error instanceof AggregateError ? error.errors : [error]
    const reasons = errors.map(classifyError)
    const preferred = reasons.find((r) => r === 'auth-required' || r === 'tls-error' || r === 'connect-rejected')
      ?? reasons[0] ?? 'unreachable'
    return { ip: null, reason: preferred }
  } finally {
    controller.abort()
  }
}

export async function probeExit(proxyUrl: string, runEcho: EchoRunner = echo): Promise<string | null> {
  const { ip } = await probeExitDetailed(proxyUrl, runEcho)
  return ip
}
