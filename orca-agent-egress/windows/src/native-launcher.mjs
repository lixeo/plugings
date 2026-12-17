import { execFile, spawn } from 'node:child_process'
import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto'
import { existsSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import http from 'node:http'
import { basename, dirname, isAbsolute, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { promisify } from 'node:util'

export const BRIDGE_DIR = 'orca-agent-egress'
export const BRIDGE_FILE = 'native-bridge.json'
const ROUTE_PATH = '/native/route'
const PROXY_KEYS = new Set([
  'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'NODE_USE_ENV_PROXY',
  'DSH_TUI_DISABLE_WIN32_INPUT_MODE'
])
const botIdPattern = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/
const exec = promisify(execFile)

export function sign(key, direction, nonce, body) {
  return createHmac('sha256', key).update(direction + '\0' + nonce + '\0' + body).digest('hex')
}

export function matchesMac(actual, expected) {
  return typeof actual === 'string' && /^[a-f0-9]{64}$/.test(actual) &&
    timingSafeEqual(Buffer.from(actual, 'hex'), Buffer.from(expected, 'hex'))
}

export function selectedBot(result) {
  if (result?.ok !== true || !Array.isArray(result.result?.bots)) {
    throw new Error('无法从 Orca 确认 Bot 身份')
  }
  const self = result.result.bots.filter((bot) => bot?.self === true && !bot.server)
  if (self.length === 0) return null
  if (self.length !== 1 || typeof self[0].id !== 'string' || !botIdPattern.test(self[0].id)) {
    throw new Error('Orca 返回了无法识别的 Bot 身份')
  }
  return self[0].id
}

export const AGENT_ID_PATTERN = /^[a-z0-9][a-z0-9._-]{0,63}$/

export function resolveOrcaCli({
  env = process.env,
  execPath = process.execPath,
  platform = process.platform,
  exists = existsSync
} = {}) {
  const name = platform === 'win32' ? 'orca.exe' : 'orca'
  const runtime = execPath ? dirname(execPath) : ''
  const override = env.ORCA_CLI_COMMAND?.trim()
  const candidates = [
    override && isAbsolute(override) ? override : undefined,
    runtime ? join(runtime, 'resources', 'bin', name) : undefined,
    runtime ? join(runtime, '..', 'Resources', 'bin', name) : undefined
  ]
  return candidates.find((candidate) => candidate && exists(candidate)) ??
    (platform === 'linux' ? 'orca-ide' : name)
}

export async function currentBot(options = {}) {
  const { run = exec, ...resolverOptions } = options
  const executable = resolveOrcaCli(resolverOptions)
  const { stdout } = await run(executable, ['bot', 'list', '--environment=local', '--json'], {
    windowsHide: true, timeout: 6_000, maxBuffer: 2_000_000
  }).catch(() => { throw new Error('Orca Bot 身份查询失败或超时') })
  let parsed
  try {
    parsed = JSON.parse(stdout)
  } catch {
    throw new Error('Orca Bot 身份查询返回了无效数据')
  }
  return selectedBot(parsed)
}

async function routeRequest(profile, target) {
  const filename = join(profile, BRIDGE_DIR, BRIDGE_FILE)
  const raw = await readFile(filename, 'utf8').catch(() => {
    throw new Error('代理出口插件启动器服务未就绪，请检查插件状态')
  })
  let descriptor
  try {
    descriptor = JSON.parse(raw)
  } catch {
    throw new Error('代理出口插件启动器配置已损坏，请重启「代理出口」插件')
  }
  const { key, port, version } = descriptor ?? {}
  if (version !== 1 || !Number.isInteger(port) || port < 1 || port > 65_535 ||
      typeof key !== 'string' || !/^[a-f0-9]{64}$/.test(key)) {
    throw new Error('代理出口插件启动器版本不匹配，请刷新插件')
  }
  const body = JSON.stringify(target)
  const nonce = randomBytes(24).toString('hex')
  return new Promise((resolve, reject) => {
    const request = http.request({
      hostname: '127.0.0.1', port, path: ROUTE_PATH, method: 'POST', agent: false,
      headers: {
        'content-type': 'application/json', 'content-length': Buffer.byteLength(body),
        'x-egress-nonce': nonce, 'x-egress-mac': sign(key, 'request', nonce, body)
      }
    }, (response) => {
      let received = ''
      response.setEncoding('utf8')
      response.on('error', reject)
      response.on('data', (chunk) => {
        received += chunk
        if (received.length > 8_192) request.destroy(new Error('代理出口插件响应过长'))
      })
      response.on('end', () => {
        if (response.statusCode === 429) {
          reject(new Error('代理出口插件请求过于频繁，请稍后重试 (HTTP 429)'))
          return
        }
        if (response.statusCode === 413) {
          reject(new Error('代理出口插件请求体超过大小限制 (HTTP 413)'))
          return
        }
        if (response.statusCode === 401 || response.statusCode === 403) {
          reject(new Error('代理出口插件启动器认证失败 (HTTP ' + response.statusCode + ')'))
          return
        }
        if (response.statusCode !== 200) {
          reject(new Error('代理出口插件返回异常状态 (HTTP ' + response.statusCode + ')'))
          return
        }
        if (!matchesMac(response.headers['x-egress-mac'], sign(key, 'response', nonce, received))) {
          reject(new Error('代理出口插件响应签名校验失败'))
          return
        }
        try {
          resolve(JSON.parse(received))
        } catch {
          reject(new Error('代理出口插件返回了无效的 JSON 响应'))
        }
      })
    })
    const timer = setTimeout(() => request.destroy(new Error('代理出口规则查询超时')), 4_500)
    request.once('error', (error) => {
      const code = error && typeof error === 'object' ? error.code : undefined
      if (code === 'ECONNREFUSED' || code === 'ECONNRESET') {
        reject(new Error('代理出口插件桥接服务未就绪或已重启，请检查/重启 Orca「代理出口」插件 (' + code + ')'))
        return
      }
      reject(error)
    })
    request.once('close', () => clearTimeout(timer))
    request.end(body)
  })
}

export async function launchOverlay(profile, agent, lookupBot = currentBot) {
  let decision = await routeRequest(profile, { agent })
  if (!decision || typeof decision !== 'object') throw new Error('代理出口插件返回了无效的环境配置')
  if (decision.kind === 'identify-bot') {
    decision = await routeRequest(profile, { agent, botId: await lookupBot() })
    if (!decision || typeof decision !== 'object') throw new Error('代理出口插件返回了无效的环境配置')
  }
  if (decision.kind === 'deny') throw new Error(decision.reason)
  if (decision.kind !== 'allow' || typeof decision.env !== 'object' || decision.env === null ||
      Object.entries(decision.env).some(([key, value]) => !PROXY_KEYS.has(key.toUpperCase()) ||
        typeof value !== 'string' || /[\x00-\x1f\x7f]/.test(value))) {
    throw new Error('代理出口插件返回了无效的环境配置')
  }
  return decision.env
}

function processEnvironment(overlay) {
  const replaced = new Set(Object.keys(overlay).map((name) => name.toUpperCase()))
  const inherited = Object.fromEntries(
    Object.entries(process.env).filter(([name]) => !replaced.has(name.toUpperCase()))
  )
  return { ...inherited, ...overlay }
}

async function readHelp(executable, args, env) {
  const { stdout } = await exec(executable, args, { env, timeout: 5_000, maxBuffer: 400_000, windowsHide: true })
  return stdout
}

export function isStructuredSession(value) {
  return typeof value === 'string' && !['', '0', 'false'].includes(value.trim().toLowerCase())
}

export async function codexTerminalArgs(executable, args, env, help = readHelp) {
  // Orca adds this when it sees Codex directly. The configured Node command hides that executable.
  const entry = /^node(?:\.exe)?$/i.test(basename(executable)) &&
    typeof args[0] === 'string' && isAbsolute(args[0]) && /^codex\.js$/i.test(basename(args[0]))
    ? [args[0]] : []
  const direct = /^codex(?:\.exe)?$/i.test(basename(executable))
  if ((!direct && !entry.length) || env.ORCA_CODEX_ISOLATE === '0' ||
      args.some((arg) => ['agents', 'queue', '--remote', '--no-daemon', 'app-server'].includes(arg) ||
        arg.startsWith('--remote='))) return args

  const output = await help(executable, [...entry, '--help'], env).catch(() => '')
  return output.includes('--no-daemon') ? [...entry, '--no-daemon', ...args.slice(entry.length)] : args
}

async function main(args) {
  const [option, agent, separator, executable, ...forwarded] = args
  if (option !== '--agent' || !AGENT_ID_PATTERN.test(agent ?? '') ||
      separator !== '--' || !executable) {
    throw new Error('usage: node launcher.mjs --agent <agent-id> -- <agent-program> [args]')
  }
  if (process.platform === 'win32' && /\.(?:cmd|bat)$/i.test(executable)) {
    throw new Error('Windows 下原 Agent 命令不支持 .cmd/.bat 包装脚本，请直接使用 .exe 或 node.exe 加脚本路径')
  }
  let env = process.env
  let agentArgs = forwarded
  if (isStructuredSession(process.env.ORCA_STRUCTURED_SESSION)) {
    const profile = process.env.ORCA_USER_DATA_PATH
    if (!profile || !isAbsolute(profile) || !process.env.ORCA_AGENT_SESSION_ID) {
      throw new Error('Orca 原生会话身份或配置目录不可用')
    }
    env = processEnvironment(await launchOverlay(profile, agent))
  } else if (agent === 'codex') {
    agentArgs = await codexTerminalArgs(executable, forwarded, env)
  }

  const child = spawn(executable, agentArgs, { stdio: 'inherit', env, windowsHide: true })
  const interrupt = () => child.kill('SIGINT')
  const terminate = () => child.kill('SIGTERM')
  process.on('SIGINT', interrupt)
  process.on('SIGTERM', terminate)
  try {
    const code = await new Promise((resolve, reject) => {
      child.once('error', reject)
      child.once('exit', (code, signal) => resolve(code ?? (signal === 'SIGINT' ? 130 : 143)))
    })
    process.exitCode = code
  } finally {
    process.off('SIGINT', interrupt)
    process.off('SIGTERM', terminate)
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  void main(process.argv.slice(2)).catch((error) => {
    console.error('[Orca 代理出口] ' + (error instanceof Error ? error.message : String(error)))
    process.exitCode = 1
  })
}
