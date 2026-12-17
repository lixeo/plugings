import http from 'node:http'
import { createConnection } from 'node:net'
import { matchesMac, sign } from './native-launcher.mjs'
import { AGENT_ID, BOT_ID, type NativeDecision, type NativeTarget } from './protocol'

export const MAX_BODY_BYTES = 2_048
export const NONCE_TTL_MS = 60_000
export const DEFAULT_MAX_NONCES = 1_024
const ROUTE_PATH = '/native/route'

export type ResolveNative = (target: NativeTarget) => Promise<NativeDecision>

export function isPortListening(port: number, timeoutMs = 400): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = createConnection({ host: '127.0.0.1', port })
    let settled = false
    const done = (result: boolean) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      socket.destroy()
      resolve(result)
    }
    const timer = setTimeout(() => done(false), timeoutMs)
    timer.unref?.()
    socket.once('connect', () => done(true))
    socket.once('error', () => done(false))
  })
}

export function isLegacyBridgeAlive(port: number, timeoutMs = 400): Promise<boolean> {
  return new Promise((resolve) => {
    const body = '{}'
    let settled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const done = (result: boolean) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      request.destroy()
      resolve(result)
    }
    const request = http.request({
      hostname: '127.0.0.1', port, path: ROUTE_PATH, method: 'POST', agent: false,
      headers: {
        'content-type': 'application/json',
        'content-length': Buffer.byteLength(body),
        'x-egress-nonce': '0'.repeat(48),
        'x-egress-mac': '0'.repeat(64)
      }
    }, (response) => {
      response.resume()
      // A live at-egress bridge rejects the intentionally invalid MAC on /native/route with 403.
      done(response.statusCode === 403)
    })
    timer = setTimeout(() => done(false), timeoutMs)
    timer.unref?.()
    request.once('error', () => done(false))
    request.end(body)
  })
}

export function recordNonce(
  seenNonces: Map<string, number>, nonce: string, maxNonces: number, now = Date.now()
): 'ok' | 'replay' | 'saturated' {
  for (const [key, seenAt] of seenNonces) {
    if (now - seenAt > NONCE_TTL_MS) seenNonces.delete(key)
    else break
  }
  if (seenNonces.has(nonce)) return 'replay'
  if (seenNonces.size >= maxNonces) return 'saturated'
  seenNonces.set(nonce, now)
  return 'ok'
}

function parseTarget(json: string): NativeTarget | null {
  try {
    const value = JSON.parse(json)
    if (!value || typeof value.agent !== 'string' || !AGENT_ID.test(value.agent)) return null
    const { agent, botId } = value
    if (botId !== undefined && botId !== null &&
        (typeof botId !== 'string' || !BOT_ID.test(botId))) return null
    return { agent, botId }
  } catch {
    return null
  }
}

function readBoundedBody(
  request: http.IncomingMessage
): Promise<{ kind: 'ok'; body: string; bytes: number } | { kind: 'too-large' } | { kind: 'error' }> {
  return new Promise((resolveRead) => {
    const chunks: Buffer[] = []
    let receivedBytes = 0
    let tooLarge = false
    let settled = false
    const finish = (
      outcome: { kind: 'ok'; body: string; bytes: number } | { kind: 'too-large' } | { kind: 'error' }
    ) => {
      if (settled) return
      settled = true
      resolveRead(outcome)
    }
    request.on('data', (chunk: Buffer | string) => {
      const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
      receivedBytes += buffer.length
      if (receivedBytes > MAX_BODY_BYTES) {
        if (!tooLarge) {
          tooLarge = true
          chunks.length = 0
          finish({ kind: 'too-large' })
        }
        return
      }
      if (!tooLarge) chunks.push(buffer)
    })
    request.once('end', () => {
      if (!tooLarge) {
        const body = Buffer.concat(chunks, receivedBytes).toString('utf8')
        finish({ kind: 'ok', body, bytes: receivedBytes })
      }
    })
    request.once('error', () => finish({ kind: 'error' }))
  })
}

export function startBridgeServer(
  key: string, seenNonces: Map<string, number>, maxNonces: number, resolve: ResolveNative
): http.Server {
  return http.createServer({ requestTimeout: 4_000, headersTimeout: 2_000, keepAliveTimeout: 500 },
    (request, response) => {
      void respond(request, response, key, seenNonces, maxNonces, resolve).catch(() => {
        if (!response.headersSent && !response.destroyed) response.writeHead(500, { connection: 'close' }).end()
        else response.destroy()
      })
    })
}

async function respond(
  request: http.IncomingMessage, response: http.ServerResponse, key: string,
  seenNonces: Map<string, number>, maxNonces: number, resolve: ResolveNative
) {
  const hasContentLength = request.headers['content-length'] !== undefined
  const length = hasContentLength ? Number(request.headers['content-length']) : null
  const isChunked = request.headers['transfer-encoding'] !== undefined
  const nonce = request.headers['x-egress-nonce']
  if (request.method !== 'POST' || request.url !== ROUTE_PATH ||
      (hasContentLength && (!Number.isInteger(length) || length! < 1)) ||
      (!hasContentLength && !isChunked) ||
      typeof nonce !== 'string' || !/^[a-f0-9]{48}$/.test(nonce)) {
    response.writeHead(400, { connection: 'close' }).end()
    return
  }
  if (hasContentLength && length! > MAX_BODY_BYTES) {
    await new Promise<void>((resolveEnd) => {
      response.writeHead(413, { connection: 'close', 'content-type': 'application/json' })
      response.end(JSON.stringify({ error: 'payload-too-large' }), () => resolveEnd())
    })
    request.resume()
    return
  }
  const read = await readBoundedBody(request)
  if (read.kind === 'too-large') {
    if (!response.headersSent && !response.destroyed) {
      await new Promise<void>((resolveEnd) => {
        response.writeHead(413, { connection: 'close', 'content-type': 'application/json' })
        response.end(JSON.stringify({ error: 'payload-too-large' }), () => resolveEnd())
      })
    }
    return
  }
  if (read.kind === 'error' || read.bytes < 1 || (hasContentLength && read.bytes !== length)) {
    if (!response.headersSent && !response.destroyed) response.writeHead(400, { connection: 'close' }).end()
    return
  }
  const body = read.body
  if (!matchesMac(request.headers['x-egress-mac'], sign(key, 'request', nonce, body))) {
    response.writeHead(403, { connection: 'close' }).end()
    return
  }
  const nonceState = recordNonce(seenNonces, nonce, maxNonces)
  if (nonceState === 'replay') {
    response.writeHead(403, { connection: 'close' }).end()
    return
  }
  if (nonceState === 'saturated') {
    response.writeHead(429, { connection: 'close', 'content-type': 'application/json' })
      .end(JSON.stringify({ error: 'too-many-requests' }))
    return
  }
  const target = parseTarget(body)
  if (!target) {
    response.writeHead(400, { connection: 'close' }).end()
    return
  }
  const decision = await resolve(target)
  const json = JSON.stringify(decision)
  response.writeHead(200, { 'content-type': 'application/json', 'x-egress-mac': sign(key, 'response', nonce, json) }).end(json)
}
