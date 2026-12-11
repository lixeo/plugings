import { randomUUID } from 'node:crypto'
import { chmodSync, mkdtempSync, rmSync } from 'node:fs'
import http from 'node:http'
import { isIP } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { selectRoute } from './policy.mjs'
import { ProxyFailure, failureReason, hopHeaders, openTunnel, proxyError, proxyRequest, verifyProxy } from './upstream.mjs'

const ATTACH_PATH = '/_orca_egress_attach'
const MAX_SESSIONS = 128
const MAX_SUN_PATH_BYTES = 107

export function selectSocketBaseDir(candidateTmpDir = tmpdir()) {
  const samplePath = join(candidateTmpDir, 'orca-egress-XXXXXX', 'cli-9999999999999999.sock')
  return Buffer.byteLength(samplePath, 'utf8') <= MAX_SUN_PATH_BYTES ? candidateTmpDir : '/tmp'
}

export function assertValidSocketPath(socketPath) {
  if (Buffer.byteLength(socketPath, 'utf8') > MAX_SUN_PATH_BYTES) {
    throw new Error('The egress broker socket path exceeds the Unix domain socket limit.')
  }
  return socketPath
}

function unavailable(response) {
  response.writeHead(503, { connection: 'close', 'content-type': 'text/plain' })
  response.end('Agent egress is blocked. Open Agent egress status in Orca.\n')
}

function endTunnel(socket, status) {
  socket.end(`HTTP/1.1 ${status}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`)
}

function validAuthority(authority) {
  const match = /^(\[[a-fA-F0-9:.]+\]|[a-zA-Z0-9_.-]+):([1-9]\d{0,4})$/.exec(authority)
  return match && Number(match[2]) <= 65535 &&
    (!match[1].startsWith('[') || isIP(match[1].slice(1, -1)) === 6)
}

export class EgressBroker {
  #directory
  #directories = new Set()
  #sessions = new Map()
  #routes = new Map()
  #nextSession = 0
  #policy = null
  #blocked = 'strict-disabled'
  #updating = false
  #closed = false
  #changed
  #probeTimeoutMs
  #retryMs
  #healthIntervalMs

  constructor({ changed = () => {}, probeTimeoutMs = 4000, retryMs = 3000, healthIntervalMs = 30000 } = {}) {
    this.#changed = changed
    this.#probeTimeoutMs = probeTimeoutMs
    this.#retryMs = retryMs
    this.#healthIntervalMs = healthIntervalMs
  }

  pause() {
    this.#updating = true
    this.#changed()
  }

  apply(policy, blocked = 'invalid-policy') {
    this.#policy = policy
    this.#blocked = blocked
    this.#updating = false
    const previous = this.#routes
    this.#routes = new Map()
    for (const upstream of policy?.upstreams.values() ?? []) {
      const route = previous.get(upstream.key) ?? { state: 'unchecked', reason: null }
      route.upstream = upstream
      this.#routes.set(upstream.key, route)
    }
    for (const session of this.#sessions.values()) this.#assign(session)
    for (const [key, route] of previous) {
      if (!this.#routes.has(key) || !this.#used(route)) this.#reset(route)
    }
    for (const route of this.#routes.values()) {
      if (route.state === 'ready' || route.state === 'blocked') this.#scheduleCheck(route)
    }
    this.#changed()
  }

  snapshot() {
    return {
      updating: this.#updating,
      upstreams: [...this.#routes.values()].map(({ upstream, state, reason }) => ({
        id: upstream.id, state, reason,
      })),
      sessions: [...this.#sessions.values()].map((session) => ({
        id: session.id,
        ...session.identity,
        binding: session.control ? 'enforced' : 'awaiting-runtime',
        source: session.selection?.source ?? null,
        upstream: session.selection?.upstream?.id ?? null,
        egress: this.#egress(session),
      })),
    }
  }

  inspect(bindingId) {
    const session = this.#sessions.get(bindingId)
    return session ? (session.control ? 'enforced' : 'pending') : 'missing'
  }

  release(bindingId) {
    const session = this.#sessions.get(bindingId)
    if (session) this.#closeSession(session)
  }

  async prepare(identity, onClose) {
    if (this.#closed || this.#sessions.size >= MAX_SESSIONS) {
      throw new Error('The egress broker cannot accept another session.')
    }
    const socketBase = selectSocketBaseDir(tmpdir())
    if (!this.#directory) {
      this.#directory = mkdtempSync(join(socketBase, 'orca-egress-'))
      this.#directories.add(this.#directory)
    }
    const id = `cli-${++this.#nextSession}`
    const bindingId = randomUUID()
    let path = join(this.#directory, `${id}.sock`)
    if (Buffer.byteLength(path, 'utf8') > MAX_SUN_PATH_BYTES && !this.#directory.startsWith('/tmp/')) {
      this.#directory = mkdtempSync(join('/tmp', 'orca-egress-'))
      this.#directories.add(this.#directory)
      path = join(this.#directory, `${id}.sock`)
    }
    assertValidSocketPath(path)
    const server = http.createServer({ headersTimeout: 5000, requestTimeout: 30000 })
    server.maxConnections = 66
    const session = { id, bindingId, identity, onClose, server, connections: new Set(), transfers: new Set() }
    this.#sessions.set(bindingId, session)
    this.#assign(session)

    server.on('connection', (socket) => {
      session.connections.add(socket)
      socket.once('close', () => session.connections.delete(socket))
      socket.on('error', () => socket.destroy())
    })
    server.on('request', (request, response) => {
      if (request.url === ATTACH_PATH && request.method === 'GET') {
        this.#attach(session, response)
        return
      }
      void this.#forwardHttp(session, request, response).catch(() => response.destroy())
    })
    server.on('connect', (request, socket, head) => {
      void this.#forwardConnect(session, request, socket, head).catch(() => socket.destroy())
    })

    try {
      await new Promise((resolve, reject) => {
        server.once('error', reject)
        server.listen(path, resolve)
      })
      if (this.#closed) throw new Error('The egress broker is stopping.')
      chmodSync(path, 0o600)
    } catch (error) {
      this.#closeSession(session)
      throw error
    }
    session.deadline = setTimeout(() => this.#closeSession(session), 30000)
    session.deadline.unref()
    this.#changed()
    return { path, bindingId, cancel: () => this.#closeSession(session) }
  }

  close() {
    this.#closed = true
    for (const session of this.#sessions.values()) this.#closeSession(session)
    for (const route of this.#routes.values()) this.#reset(route)
    for (const dir of this.#directories) rmSync(dir, { recursive: true, force: true })
    this.#directories.clear()
  }

  #assign(session) {
    const selection = this.#policy && selectRoute(this.#policy, session.identity.agent)
    const route = selection?.upstream ? this.#routes.get(selection.upstream.key) : null
    if (route !== session.route) this.#disconnect(session)
    session.selection = selection
    session.route = route
  }

  #egress(session) {
    if (this.#updating) return 'configuration-pending'
    if (!this.#policy) return this.#blocked
    if (!session.control) return 'awaiting-runtime'
    if (!session.route) return 'policy-block'
    if (session.route.state === 'ready') return 'proxy-ready'
    return session.route.reason ?? 'awaiting-probe'
  }

  #attach(session, response) {
    if (session.control || this.#closed || !this.#sessions.has(session.bindingId)) {
      unavailable(response)
      return
    }
    clearTimeout(session.deadline)
    session.control = response
    response.once('close', () => this.#closeSession(session))
    response.writeHead(200, { connection: 'close', 'content-type': 'application/octet-stream' })
    response.flushHeaders()
    this.#changed()
  }

  #disconnect(session) {
    for (const transfer of session.transfers) {
      transfer.controller.abort()
      transfer.peer?.destroy()
      transfer.client.destroy()
    }
    session.transfers.clear()
  }

  #closeSession(session) {
    if (!this.#sessions.delete(session.bindingId)) return
    clearTimeout(session.deadline)
    this.#disconnect(session)
    session.server.close()
    for (const socket of session.connections) socket.destroy()
    if (session.route && !this.#used(session.route)) this.#reset(session.route)
    session.onClose?.()
    this.#changed()
  }

  #used(route) {
    return [...this.#sessions.values()].some((session) => session.control && session.route === route)
  }

  #reset(route) {
    clearTimeout(route.timer)
    route.timer = null
    route.check?.controller.abort()
    route.check = null
    route.state = 'unchecked'
    route.reason = null
  }

  #trip(route, reason) {
    this.#reset(route)
    route.state = 'blocked'
    route.reason = reason
    for (const session of this.#sessions.values()) {
      if (session.route === route) this.#disconnect(session)
    }
    this.#scheduleCheck(route)
    this.#changed()
  }

  #scheduleCheck(route) {
    if (route.timer || route.check || this.#closed || this.#updating || !this.#used(route)) return
    const interval = route.state === 'ready' ? this.#healthIntervalMs : this.#retryMs
    route.timer = setTimeout(() => {
      route.timer = null
      if (!this.#closed && !this.#updating && this.#used(route)) void this.#check(route)
    }, interval)
    route.timer.unref()
  }

  #check(route, { background = false } = {}) {
    if (route.check) return route.check.result
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(this.#probeTimeoutMs)])
    const wasReady = route.state === 'ready'
    if (!wasReady) route.state = 'checking'
    const result = verifyProxy(route.upstream, signal).then(
      () => {
        if (controller.signal.aborted) return false
        route.check = null
        route.state = 'ready'
        route.reason = null
        this.#scheduleCheck(route)
        if (!wasReady) this.#changed()
        return true
      },
      (error) => {
        if (!controller.signal.aborted) this.#trip(route, failureReason(error))
        return false
      },
    )
    route.check = { controller, result, background }
    if (!wasReady) this.#changed()
    return result
  }

  async #authorize(session) {
    const { route } = session
    if (this.#updating || !session.control || !route || !this.#sessions.has(session.bindingId)) return null
    if (route.state === 'ready' && (!route.check || route.check.background)) return route
    if (route.state === 'blocked') return null
    return await this.#check(route) ? route : null
  }

  #canForward(session, route) {
    return route?.state === 'ready' && !this.#updating && route === session.route &&
      this.#sessions.has(session.bindingId)
  }

  #transfer(session, route, client) {
    const controller = new AbortController()
    const transfer = { controller, client, peer: null }
    session.transfers.add(transfer)
    const close = () => {
      controller.abort()
      transfer.peer?.destroy()
      session.transfers.delete(transfer)
    }
    const fail = (error) => {
      if (!controller.signal.aborted) this.#trip(route, failureReason(error))
      close()
    }
    return { transfer, close, fail }
  }

  async #forwardHttp(session, request, response) {
    let target
    try {
      target = new URL(request.url)
      if (target.protocol !== 'http:' || target.username || target.password || target.hash) throw new Error()
    } catch {
      response.writeHead(400, { connection: 'close' }).end()
      return
    }
    const route = await this.#authorize(session)
    if (response.destroyed) return
    if (!this.#canForward(session, route)) {
      unavailable(response)
      return
    }

    const { transfer, close, fail } = this.#transfer(session, route, request.socket)
    response.once('close', close)
    request.once('error', close)
    let responseStarted = false
    const abortResponseAndVerify = () => {
      if (transfer.controller.signal.aborted) return
      close()
      if (!response.destroyed) response.destroy()
      if (!route.check) void this.#check(route, { background: true })
    }
    const outgoing = proxyRequest(route.upstream, {
      method: request.method, path: target.href, signal: transfer.controller.signal,
      headers: { ...hopHeaders(request.headers), host: target.host, connection: 'close' },
    })
    outgoing.once('error', (error) => {
      if (responseStarted) abortResponseAndVerify()
      else fail(error)
    })
    const deadline = setTimeout(() => {
      close()
      if (!response.headersSent && !response.destroyed) {
        response.writeHead(504, { connection: 'close', 'content-type': 'text/plain' })
        response.end('Upstream HTTP response timed out.\n')
      } else {
        response.destroy()
      }
      if (!route.check) void this.#check(route, { background: true })
    }, this.#probeTimeoutMs)
    deadline.unref()
    outgoing.once('close', () => clearTimeout(deadline))
    outgoing.once('response', (incoming) => {
      clearTimeout(deadline)
      if (incoming.statusCode === 407) {
        fail(proxyError(incoming.statusCode))
        incoming.destroy()
        return
      }
      responseStarted = true
      incoming.once('error', abortResponseAndVerify)
      if ([502, 503, 504].includes(incoming.statusCode) && !route.check) {
        void this.#check(route, { background: true })
      }
      response.writeHead(incoming.statusCode, { ...hopHeaders(incoming.headers), connection: 'close' })
      incoming.pipe(response)
    })
    request.pipe(outgoing)
  }

  async #forwardConnect(session, request, socket, head) {
    if (!validAuthority(request.url)) {
      endTunnel(socket, '400 Bad Request')
      return
    }
    const route = await this.#authorize(session)
    if (socket.destroyed) return
    if (!this.#canForward(session, route)) {
      endTunnel(socket, '503 Agent Egress Blocked')
      return
    }

    const { transfer, close, fail } = this.#transfer(session, route, socket)
    socket.once('close', close)
    socket.setTimeout(0)
    try {
      const signal = AbortSignal.any([transfer.controller.signal, AbortSignal.timeout(this.#probeTimeoutMs)])
      const peer = await openTunnel(route.upstream, request.url, signal)
      if (transfer.controller.signal.aborted || socket.destroyed) {
        peer.destroy()
        return
      }
      transfer.peer = peer
      let replied = false
      let clientEnded = false
      peer.once('data', () => { replied = true })
      socket.once('end', () => { clientEnded = true })
      const abortTunnelAndVerify = () => {
        if (transfer.controller.signal.aborted) return
        close()
        if (!socket.destroyed) socket.destroy()
        if (!route.check) void this.#check(route, { background: true })
      }
      peer.once('error', abortTunnelAndVerify)
      peer.once('close', () => {
        if (!replied && !clientEnded && !socket.destroyed && !transfer.controller.signal.aborted) {
          abortTunnelAndVerify()
          return
        }
        socket.end()
      })
      socket.write('HTTP/1.1 200 Connection Established\r\n\r\n')
      if (head.length) peer.write(head)
      socket.pipe(peer).pipe(socket)
    } catch (error) {
      fail(error)
    }
  }
}
