import http from 'node:http'
import https from 'node:https'
import tls from 'node:tls'
import { canonicalIp } from './policy'

type Echo = { host: string; path: string; read: (text: string) => string }
const echoes: Echo[] = [
  { host: 'api.ipify.org', path: '/', read: (text) => text.trim() },
  { host: 'www.cloudflare.com', path: '/cdn-cgi/trace', read: (text) => text.match(/^ip=([^\r\n]+)$/m)?.[1]?.trim() ?? '' }
]

function echo(proxy: URL, target: Echo): Promise<string> {
  return new Promise((resolve, reject) => {
    const transport = proxy.protocol === 'https:' ? https : http
    const request = transport.request(proxy, {
      method: 'CONNECT', path: target.host + ':443',
      headers: { Host: target.host + ':443' }, agent: false
    })
    let stream: tls.TLSSocket | undefined
    let settled = false
    const timer = setTimeout(() => finish(new Error('代理探测超时')), 3_000)
    function finish(value: string | Error) {
      if (settled) return
      settled = true
      clearTimeout(timer)
      stream?.destroy()
      request.destroy()
      if (typeof value === 'string') resolve(value)
      else reject(value)
    }
    request.once('error', finish)
    request.once('connect', (response, socket, head) => {
      if (settled || response.statusCode !== 200) {
        socket.destroy()
        finish(new Error('代理拒绝 CONNECT'))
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
        if (responseText.length > 24_000) finish(new Error('探测响应超过大小限制'))
      })
      stream.once('end', () => {
        const divider = responseText.indexOf('\r\n\r\n')
        const ip = divider < 0 ? null : canonicalIp(target.read(responseText.slice(divider + 4)))
        finish(ip && /^HTTP\/1\.[01] 200\b/.test(responseText) ? ip : new Error('无法验证公网 IP'))
      })
    })
    request.end()
  })
}

export async function probeExit(proxyUrl: string): Promise<string | null> {
  const proxy = new URL(proxyUrl)
  for (const target of echoes) {
    try {
      return await echo(proxy, target)
    } catch {
      // Both providers are independent, and repeated failures still deny the configured route.
    }
  }
  return null
}
