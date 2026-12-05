import assert from 'node:assert/strict'
import { once } from 'node:events'
import http from 'node:http'
import net from 'node:net'

export const hostAddress = { direct: '127.0.0.1', shared: '127.0.0.2', dedicated: '127.0.0.3' }

export function at(server, host, port = 0) {
  server.listen(port, host)
  return once(server, 'listening').then(() => server.address().port)
}

export function trackedServer(server) {
  const sockets = new Set()
  server.on('connection', (socket) => {
    sockets.add(socket)
    socket.on('error', () => socket.destroy())
    socket.on('close', () => sockets.delete(socket))
  })
  return {
    server,
    disconnect() { for (const socket of sockets) socket.destroy() },
    async stop() {
      if (!server.listening) return
      const closed = once(server, 'close')
      server.close()
      this.disconnect()
      await closed
    },
  }
}

export async function target(host, observed, probeFails) {
  const origin = trackedServer(http.createServer((req, res) => {
    const via = req.socket.remoteAddress
    const record = { via, path: req.url, fixture: req.headers['x-fixture-proxy'], open: true }
    observed.push(record)
    res.on('close', () => { record.open = false })
    if (req.url === '/health') {
      res.writeHead(probeFails.has(via) ? 503 : 204).end()
    } else if (req.url.startsWith('/hold')) {
      res.writeHead(200, { 'content-type': 'text/plain' })
      res.write('stream open\n')
    } else {
      res.end('fixture origin')
    }
  }))
  origin.port = await at(origin.server, host)
  return origin
}

export async function fixtureProxy(label, listenHost, origin4, origin6) {
  const proxy = { deny: false, seen: [], label }
  function dial(target) {
    const { hostname, port } = target
    if (['127.0.0.1', 'fixture.test', 'health.test'].includes(hostname) && Number(port) === origin4.port) {
      return { host: '127.0.0.1', port: origin4.port, localAddress: hostAddress[label] }
    }
    assert.equal(hostname, '[::1]', 'the fixture connects only to its own loopback origin')
    assert.equal(Number(port), origin6.port, 'the fixture connects only to its own origin port')
    return { host: '::1', port: origin6.port, localAddress: '::1' }
  }

  const tracked = trackedServer(http.createServer((req, res) => {
    proxy.seen.push({ path: req.url, authorization: req.headers['proxy-authorization'] })
    if (proxy.deny) {
      res.writeHead(407, { connection: 'close', 'proxy-authenticate': 'Basic realm="fixture"' }).end()
      return
    }
    try {
      const target = new URL(req.url)
      const outgoing = http.request({
        ...dial(target), path: target.pathname + target.search, method: req.method, agent: false,
        headers: { 'x-fixture-proxy': label },
      }, (reply) => {
        res.writeHead(reply.statusCode)
        reply.pipe(res)
      })
      outgoing.once('error', () => res.destroy())
      req.pipe(outgoing)
    } catch {
      res.writeHead(403).end()
    }
  }))
  tracked.server.on('connect', (req, peer, head) => {
    proxy.seen.push({ path: req.url, authorization: req.headers['proxy-authorization'] })
    if (proxy.deny) {
      peer.end('HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n')
      return
    }
    try {
      const origin = net.connect(dial(new URL(`http://${req.url}`)), () => {
        peer.write('HTTP/1.1 200 Connection Established\r\n\r\n')
        if (head.length) origin.write(head)
        peer.pipe(origin).pipe(peer)
      })
      origin.on('error', () => peer.destroy())
      peer.on('close', () => origin.destroy())
    } catch {
      peer.end('HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
    }
  })
  proxy.port = await at(tracked.server, listenHost)
  proxy.stop = () => tracked.stop()
  proxy.start = () => at(tracked.server, listenHost, proxy.port)
  return proxy
}
