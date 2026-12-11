import { randomBytes } from 'node:crypto'
import { copyFile, mkdir, rename, rm, writeFile } from 'node:fs/promises'
import http from 'node:http'
import { isAbsolute, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { BRIDGE_DIR, BRIDGE_FILE, matchesMac, sign } from './native-launcher.mjs'
import { AGENT_ID, BOT_ID, type NativeDecision, type NativeTarget } from './protocol'

type ResolveNative = (target: NativeTarget) => Promise<NativeDecision>
type Bridge = { launcher: string; close: () => void }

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

async function respond(
  request: http.IncomingMessage, response: http.ServerResponse, key: string, resolve: ResolveNative
) {
  const length = Number(request.headers['content-length'])
  const nonce = request.headers['x-egress-nonce']
  if (request.method !== 'POST' || request.url !== '/native/route' || !Number.isInteger(length) ||
      length < 1 || length > 2_048 || typeof nonce !== 'string' || !/^[a-f0-9]{48}$/.test(nonce)) {
    response.writeHead(400, { connection: 'close' }).end()
    return
  }
  let body = ''
  request.setEncoding('utf8')
  for await (const chunk of request) {
    body += chunk
    if (body.length > 2_048) {
      request.destroy()
      return
    }
  }
  if (!matchesMac(request.headers['x-egress-mac'], sign(key, 'request', nonce, body))) {
    response.writeHead(403).end()
    return
  }
  const target = parseTarget(body)
  if (!target) {
    response.writeHead(400).end()
    return
  }
  const decision = await resolve(target)
  const json = JSON.stringify(decision)
  response.writeHead(200, {
    'content-type': 'application/json',
    'x-egress-mac': sign(key, 'response', nonce, json)
  }).end(json)
}

export async function startNativeBridge(profile: string, resolve: ResolveNative): Promise<Bridge> {
  if (!isAbsolute(profile)) throw new Error('Orca profile path must be absolute')
  const dir = join(profile, BRIDGE_DIR)
  const descriptor = join(dir, BRIDGE_FILE)
  const launcher = join(dir, 'launcher.mjs')
  const key = randomBytes(32).toString('hex')
  const staged = join(dir, 'native-' + key.slice(0, 16))
  const server = http.createServer({ requestTimeout: 4_000, headersTimeout: 2_000, keepAliveTimeout: 500 },
    (request, response) => {
      void respond(request, response, key, resolve).catch(() => {
        if (!response.headersSent && !response.destroyed) response.writeHead(500).end()
        else response.destroy()
      })
    })
  server.maxConnections = 32
  server.setTimeout(4_000, (socket) => socket.destroy())
  await mkdir(dir, { recursive: true, mode: 0o700 })
  try {
    await copyFile(fileURLToPath(new URL('./native-launcher.mjs', import.meta.url)), staged + '.mjs')
    await rename(staged + '.mjs', launcher)
    await new Promise<void>((resolve, reject) => {
      server.once('error', reject)
      server.listen(0, '127.0.0.1', () => {
        server.off('error', reject)
        resolve()
      })
    })
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('代理出口监听失败')
    await writeFile(staged, JSON.stringify({ version: 1, port: address.port, key }), { mode: 0o600, flag: 'wx' })
    await rename(staged, descriptor)
  } catch (error) {
    server.close()
    await Promise.all([rm(staged, { force: true }), rm(staged + '.mjs', { force: true })])
    throw error
  }
  server.unref()
  return {
    launcher,
    close: () => {
      // Keep the descriptor until the next worker replaces it. A closed port cannot sign a reply.
      server.close()
      server.closeAllConnections()
    }
  }
}
