/**
 * Discovery, connection resolution and batch-mode execution for 1C:Enterprise.
 *
 * The plugin talks to the installed 1C Configurator (1cv8.exe) through its
 * documented batch interface. It never drives the GUI and does not need a COM
 * registration of the automation server.
 */
import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import {
  mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'

export const DEFAULT_TIMEOUT_MS = 10 * 60 * 1000
const MIN_TIMEOUT_MS = 1000
const MAX_TIMEOUT_MS = 60 * 60 * 1000
const MAX_STDERR = 32 * 1024

/** A single FIFO for Configurator invocations: concurrent edits otherwise hit 1C's config lock. */
let queueTail = Promise.resolve()

/**
 * Queue one operation behind all earlier Configurator invocations.
 * @template T
 * @param {() => Promise<T>} task - work to run when the queue is free.
 * @returns {Promise<T>} task result.
 */
export function enqueue(task) {
  const current = queueTail.then(task)
  queueTail = current.then(() => undefined, () => undefined)
  return current
}

function isFile(candidate) {
  try {
    return statSync(candidate).isFile()
  } catch {
    return false
  }
}

function isDirectory(candidate) {
  try {
    return statSync(candidate).isDirectory()
  } catch {
    return false
  }
}

function nonEmptyString(value) {
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : ''
}

function versionParts(version) {
  const parts = String(version).split('.').map(Number)
  return parts.length > 0 && parts.every(Number.isFinite) ? parts : [0]
}

/** Compare dotted numeric versions, newest first is produced by sort descending. */
function compareVersions(a, b) {
  const left = versionParts(a)
  const right = versionParts(b)
  const count = Math.max(left.length, right.length)
  for (let index = 0; index < count; index += 1) {
    const diff = (left[index] ?? 0) - (right[index] ?? 0)
    if (diff !== 0) return diff
  }
  return 0
}

function guessVersionFromPath(candidate) {
  for (const part of path.normalize(candidate).split(path.sep)) {
    if (/^\d+\.\d+\.\d+\.\d+$/.test(part)) return part
  }
  return 'неизвестно'
}

/** Directories that can contain 1C platform version folders. */
function platformSearchRoots() {
  const roots = new Set()
  for (const key of ['ProgramFiles', 'ProgramFiles(x86)']) {
    if (process.env[key]) roots.add(path.join(process.env[key], '1cv8'))
  }
  if (process.env.LOCALAPPDATA) {
    const programs = path.join(process.env.LOCALAPPDATA, 'Programs')
    if (isDirectory(programs)) {
      try {
        for (const entry of readdirSync(programs, { withFileTypes: true })) {
          if (entry.isDirectory() && entry.name.toLowerCase().startsWith('1cv8')) {
            roots.add(path.join(programs, entry.name))
          }
        }
      } catch {
        // An unreadable search root simply contributes no platforms.
      }
    }
  }
  return [...roots]
}

/**
 * Find installed x64/x86 thick clients (1cv8.exe) that provide the Configurator.
 * Only platforms that contain 1cv8.exe are returned; thin clients alone are not
 * enough for batch operations.
 * @returns {Array<{version: string, exe: string, binDir: string, installDir: string}>}
 */
export function discoverPlatforms() {
  const found = []
  const seen = new Set()
  for (const root of platformSearchRoots()) {
    if (!isDirectory(root)) continue
    let entries = []
    try {
      entries = readdirSync(root, { withFileTypes: true })
    } catch {
      continue
    }
    for (const entry of entries) {
      if (!entry.isDirectory()) continue
      const installDir = path.join(root, entry.name)
      const candidates = [
        path.join(installDir, 'bin', '1cv8.exe'),
        path.join(installDir, '1cv8.exe'),
      ]
      for (const exe of candidates) {
        if (!isFile(exe)) continue
        const key = exe.toLowerCase()
        if (seen.has(key)) break
        seen.add(key)
        found.push({
          version: /^\d+(?:\.\d+)+$/.test(entry.name) ? entry.name : guessVersionFromPath(installDir),
          exe,
          binDir: path.dirname(exe),
          installDir,
        })
        break
      }
    }
  }
  found.sort((a, b) => compareVersions(b.version, a.version))
  return found
}

/**
 * Resolve a platform from an explicit version/path or the configured/auto default.
 * @param {string | undefined} requested - version, bin dir, install dir or 1cv8.exe path.
 * @param {object} config - plugin config; `platformPath` is the configured default.
 * @returns {{version: string, exe: string, binDir: string, installDir: string}}
 */
export function resolvePlatform(requested, config = {}) {
  if (process.platform !== 'win32') {
    throw new Error('Плагин работает только на Windows: нужен установленный 1cv8.exe (Конфигуратор 1С).')
  }
  const platforms = discoverPlatforms()
  const raw = nonEmptyString(requested) || nonEmptyString(config.platformPath)
  if (!raw) {
    if (platforms.length === 0) {
      throw new Error(
        'Конфигуратор 1С (1cv8.exe) не найден. Установите 1С:Предприятие 8.3 (толстый клиент) ' +
        'или укажите platform в вызове / platformPath в конфигурации плагина.',
      )
    }
    return platforms[0]
  }

  const byVersion = platforms.find(item => item.version === raw)
  if (byVersion) return byVersion
  if (/^\d+(?:\.\d+)*$/.test(raw)) {
    const partial = platforms.find(item => item.version.startsWith(raw))
    if (partial) return partial
  }

  const resolved = path.resolve(raw)
  if (isFile(resolved)) {
    if (path.basename(resolved).toLowerCase() !== '1cv8.exe') {
      throw new Error(`Платформа 1С: ожидается 1cv8.exe (Конфигуратор), а не "${resolved}".`)
    }
    return {
      exe: resolved,
      version: guessVersionFromPath(resolved),
      binDir: path.dirname(resolved),
      installDir: path.dirname(path.dirname(resolved)),
    }
  }
  if (isDirectory(resolved)) {
    for (const candidate of [path.join(resolved, 'bin', '1cv8.exe'), path.join(resolved, '1cv8.exe')]) {
      if (isFile(candidate)) {
        return {
          exe: candidate,
          version: guessVersionFromPath(candidate),
          binDir: path.dirname(candidate),
          installDir: path.dirname(path.dirname(candidate)),
        }
      }
    }
    throw new Error(`В каталоге "${resolved}" не найден bin\\1cv8.exe. Укажите каталог bin или версию, например 8.3.27.1688.`)
  }

  const variants = platforms.length > 0 ? platforms.map(item => item.version).join(', ') : 'ни одной'
  throw new Error(`Платформа 1С "${raw}" не найдена. Доступные версии: ${variants}. Также можно указать путь к 1cv8.exe.`)
}

function stripBom(text) {
  return text.charCodeAt(0) === 0xFEFF ? text.slice(1) : text
}

/**
 * Parse the user-facing 1C launch list (ibases.v8i).
 * @returns {{path: string, entries: Array<{name: string, id: string, connect: string, defaultVersion: string}>}}
 */
export function readInfobaseList() {
  const file = path.join(process.env.APPDATA || '', '1C', '1CEStart', 'ibases.v8i')
  if (!isFile(file)) return { path: file, entries: [] }
  let text
  try {
    text = stripBom(readFileSync(file, 'utf8'))
  } catch {
    return { path: file, entries: [] }
  }
  const entries = []
  let current = null
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim()
    const section = /^\[(.*)]$/.exec(line)
    if (section) {
      current = { name: section[1], id: '', connect: '', defaultVersion: '' }
      entries.push(current)
      continue
    }
    if (!current) continue
    const equals = line.indexOf('=')
    if (equals <= 0) continue
    const key = line.slice(0, equals).trim().toLowerCase()
    const value = line.slice(equals + 1).trim()
    if (key === 'connect') current.connect = value
    else if (key === 'id') current.id = value
    else if (key === 'defaultversion') current.defaultVersion = value
  }
  return { path: file, entries: entries.filter(entry => entry.connect !== '') }
}

/**
 * Normalize config.connections, accepting an array or an id-keyed object.
 * @param {object} config - plugin configuration.
 * @returns {Array<{id: string, name: string, connection: string, platformPath: string, user: string, passwordEnv: string}>}
 */
export function configuredProfiles(config = {}) {
  const source = config.connections
  const items = []
  if (Array.isArray(source)) {
    source.forEach((item, index) => items.push([String(item?.id ?? item?.name ?? `connection-${index + 1}`), item]))
  } else if (source && typeof source === 'object') {
    for (const [id, item] of Object.entries(source)) items.push([id, item])
  }
  return items.flatMap(([id, item]) => {
    if (typeof item === 'string') {
      const connection = nonEmptyString(item)
      return connection ? [{ id, name: id, connection, platformPath: '', user: '', passwordEnv: '' }] : []
    }
    if (!item || typeof item !== 'object') return []
    const connection = nonEmptyString(item.connection ?? item.connect ?? item.path)
    if (!connection) return []
    return [{
      id,
      name: nonEmptyString(item.name) || id,
      connection,
      platformPath: nonEmptyString(item.platformPath ?? item.platform),
      user: nonEmptyString(item.user),
      passwordEnv: nonEmptyString(item.passwordEnv ?? item.passwordEnvName),
    }]
  })
}

/**
 * Replace inline password values before showing a connection string to the model.
 * @param {string} value - connection string or free text.
 * @returns {string} value with password fields masked.
 */
export function maskSecrets(value) {
  return String(value).replace(/(\b(?:pwd|password)\s*=\s*)(?:"(?:[^"]|"")*"|[^;\s]*)/gi, '$1***')
}

/**
 * Parse a 1C connection string such as File="C:\\Base";Usr="Admin";Pwd="...".
 * @param {string} text - connection string.
 * @returns {Record<string, string>} lowercase keys to decoded values.
 */
export function parseConnectionString(text) {
  const result = {}
  let index = 0
  while (index < text.length) {
    while (index < text.length && /[;\s]/.test(text[index])) index += 1
    if (index >= text.length) break
    const keyStart = index
    while (index < text.length && text[index] !== '=' && text[index] !== ';') index += 1
    const key = text.slice(keyStart, index).trim().toLowerCase()
    if (index >= text.length || text[index] === ';') {
      index += 1
      continue
    }
    index += 1
    while (index < text.length && /\s/.test(text[index])) index += 1
    let value = ''
    if (text[index] === '"') {
      index += 1
      while (index < text.length) {
        if (text[index] === '"') {
          if (text[index + 1] === '"') {
            value += '"'
            index += 2
          } else {
            index += 1
            break
          }
        } else {
          value += text[index]
          index += 1
        }
      }
    } else {
      const valueStart = index
      while (index < text.length && text[index] !== ';') index += 1
      value = text.slice(valueStart, index).trim()
    }
    if (key) result[key] = value
  }
  return result
}

/**
 * Interpret one connection specification as a file or server infobase.
 * Credentials are returned separately and never included in labels.
 * @param {string} spec - path, server/ref or 1C connection string.
 * @returns {{kind: 'file', path: string, inlineUser?: string, inlinePassword?: string}
 *   | {kind: 'server', server: string, ref: string, inlineUser?: string, inlinePassword?: string}}
 */
export function parseConnectionSpec(spec) {
  const raw = nonEmptyString(spec)
  if (!raw) throw new Error('Не задано подключение к информационной базе 1С.')

  if (/^[A-Za-z]:[\\/]/.test(raw) || raw.startsWith('\\\\') || raw.startsWith('/')) {
    const resolved = path.resolve(raw)
    if (!isDirectory(resolved)) {
      throw new Error(`Каталог файловой информационной базы не найден: "${resolved}".`)
    }
    return { kind: 'file', path: resolved }
  }

  if (isDirectory(raw)) {
    return { kind: 'file', path: path.resolve(raw) }
  }

  if (raw.includes('=')) {
    const pairs = parseConnectionString(raw)
    const file = pairs.file
    if (file) {
      const resolved = path.resolve(file)
      if (!isDirectory(resolved)) {
        throw new Error(`Каталог файловой информационной базы из строки соединения не найден: "${resolved}".`)
      }
      return {
        kind: 'file', path: resolved,
        inlineUser: pairs.usr || undefined,
        inlinePassword: pairs.pwd || undefined,
      }
    }
    if (pairs.srvr || pairs.ref) {
      if (!pairs.srvr || !pairs.ref) {
        throw new Error('В строке соединения должны быть указаны оба параметра: Srvr и Ref.')
      }
      return {
        kind: 'server', server: pairs.srvr, ref: pairs.ref,
        inlineUser: pairs.usr || undefined,
        inlinePassword: pairs.pwd || undefined,
      }
    }
    if (pairs.ws || /^ws\s*=/i.test(raw)) {
      throw new Error(
        'Подключение через ws= (веб-сервис) не поддерживается пакетным Конфигуратором. ' +
        'Укажите файловую базу (путь к каталогу) или серверную базу в формате server/ref.',
      )
    }
    throw new Error(
      'Строка соединения не распознана. Нужны File="..." либо Srvr="...";Ref="...". ' +
      'Также можно передать путь к каталогу файловой базы или server/ref.',
    )
  }

  const server = /^([^\\/]+)\/(.+)$/.exec(raw)
  if (server) return { kind: 'server', server: server[1], ref: server[2] }

  throw new Error(
    `Не удалось распознать подключение "${maskSecrets(raw)}". Укажите id/имя из onec_connections, ` +
    'путь к каталогу файловой базы, server/ref или строку соединения 1С.',
  )
}

function describeSpec(spec) {
  return spec.kind === 'file' ? spec.path : `${spec.server}/${spec.ref}`
}

function lookupDiscovered(value, list) {
  const key = value.trim().toLowerCase()
  return list.find(entry => entry.id.toLowerCase() === key)
    || list.find(entry => entry.name.toLowerCase() === key)
    || null
}

/**
 * Resolve all arguments needed for a Configurator invocation.
 *
 * Credentials precedence: explicit tool arguments, saved profile, connection string.
 * `passwordEnv` names an environment variable; the password itself is never
 * included in labels or error messages.
 * @param {{connection?: string, platform?: string, user?: string, passwordEnv?: string}} args - selector.
 * @param {object} config - plugin configuration.
 * @returns {{platform: object, connectionArgs: string[], label: string, kind: string, hasCredentials: boolean}}
 */
export function resolveTarget(args, config = {}) {
  const requested = nonEmptyString(args.connection)
  if (!requested) {
    throw new Error('Не задан параметр connection. Список доступных подключений даёт onec_connections.')
  }
  const profiles = configuredProfiles(config)
  const list = readInfobaseList().entries
  const key = requested.toLowerCase()
  const profile = profiles.find(item => item.id.toLowerCase() === key)
    || profiles.find(item => item.name.toLowerCase() === key)
    || null
  let ibase = lookupDiscovered(requested, list)
  let specText = requested
  let preferredPlatform = nonEmptyString(args.platform) || profile?.platformPath || ''
  let baseUser = profile?.user || ''
  let envName = nonEmptyString(args.passwordEnv) || profile?.passwordEnv || ''

  if (profile) {
    specText = profile.connection
    const byProfileConnection = lookupDiscovered(specText, list)
    if (byProfileConnection) {
      ibase = byProfileConnection
      specText = byProfileConnection.connect
    }
  } else if (ibase) {
    specText = ibase.connect
  }

  const spec = parseConnectionSpec(specText)
  const platform = resolvePlatform(preferredPlatform, config)
  const user = nonEmptyString(args.user) || baseUser || spec.inlineUser || ''
  let password = spec.inlinePassword || ''
  if (envName) {
    if (process.env[envName] === undefined) {
      throw new Error(`Переменная окружения ${envName} с паролем 1С не задана.`)
    }
    password = process.env[envName]
  }

  const connectionArgs = spec.kind === 'file' ? ['/F', spec.path] : ['/S', `${spec.server}/${spec.ref}`]
  if (user || password !== '') connectionArgs.push('/WA-')
  if (user) connectionArgs.push(`/N${user}`)
  if (password !== '') connectionArgs.push(`/P${password}`)

  return {
    platform,
    connectionArgs,
    label: describeSpec(spec),
    kind: spec.kind,
    hasCredentials: Boolean(user || password !== ''),
  }
}

/** Convert a user-supplied path to an absolute path relative to the session workspace. */
export function resolveUserPath(value, workdir) {
  const raw = nonEmptyString(value)
  if (!raw) return ''
  return path.isAbsolute(raw) ? path.normalize(raw) : path.resolve(workdir, raw)
}

/**
 * Read a text file that 1C wrote, deciding between UTF-8 and UTF-16LE by BOM.
 * @param {string} file - path.
 * @returns {string} decoded text without BOM.
 */
export function readOneCText(file) {
  if (!isFile(file)) return ''
  const bytes = readFileSync(file)
  if (bytes.length >= 2 && bytes[0] === 0xFF && bytes[1] === 0xFE) {
    return bytes.subarray(2).toString('utf16le')
  }
  return stripBom(bytes.toString('utf8'))
}

function decodeOneCLog(bytes) {
  if (bytes.length >= 2 && bytes[0] === 0xFF && bytes[1] === 0xFE) {
    return bytes.subarray(2).toString('utf16le')
  }
  return stripBom(bytes.toString('utf8'))
}

/**
 * Run 1cv8.exe and collect /Out, /DumpResult and stderr. The caller owns queueing.
 * @param {string} exe - path to 1cv8.exe.
 * @param {string[]} args - complete argument list.
 * @param {{signal?: AbortSignal, timeoutMs?: number}} options - cancellation and deadline.
 * @returns {Promise<{ok: boolean, exitCode: number|null, resultCode: number|null, log: string, stderr: string, timedOut: boolean, aborted: boolean}>}
 */
async function invoke1C(exe, args, { signal, timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  const tmp = mkdtempSync(path.join(tmpdir(), 'dsh-onec-'))
  const outFile = path.join(tmp, 'out.txt')
  const resultFile = path.join(tmp, 'result.txt')
  const effectiveTimeout = Math.max(MIN_TIMEOUT_MS, Math.min(Number(timeoutMs) || DEFAULT_TIMEOUT_MS, MAX_TIMEOUT_MS))
  try {
    if (signal?.aborted) {
      return { ok: false, exitCode: null, resultCode: null, log: '', stderr: '', timedOut: false, aborted: true }
    }
    const fullArgs = [
      'DESIGNER',
      ...args,
      '/Out', outFile,
      '/DumpResult', resultFile,
    ]
    const outcome = await new Promise((resolve) => {
      let stderr = ''
      let spawnError = null
      let timedOut = false
      let aborted = false
      let killTimer = null
      let finished = false
      let child
      try {
        child = spawn(exe, fullArgs, { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
      } catch (error) {
        resolve({ exitCode: null, timedOut: false, aborted: false, stderr: '', spawnError: error })
        return
      }
      const stop = () => {
        try { child.kill() } catch { /* already gone */ }
        if (!killTimer) {
          killTimer = setTimeout(() => {
            try { child.kill('SIGKILL') } catch { /* already gone */ }
          }, 4000)
          killTimer.unref?.()
        }
      }
      const timer = setTimeout(() => { timedOut = true; stop() }, effectiveTimeout)
      timer.unref?.()
      const onAbort = () => { aborted = true; stop() }
      if (signal) {
        if (signal.aborted) onAbort()
        else signal.addEventListener('abort', onAbort, { once: true })
      }
      child.stderr.on('data', (chunk) => {
        if (stderr.length < MAX_STDERR) stderr += chunk.toString('utf8')
      })
      child.on('error', (error) => { spawnError = error })
      child.on('close', (code) => {
        if (finished) return
        finished = true
        clearTimeout(timer)
        if (killTimer) clearTimeout(killTimer)
        signal?.removeEventListener('abort', onAbort)
        resolve({ exitCode: code, timedOut, aborted, stderr, spawnError })
      })
    })
    if (outcome.spawnError) throw outcome.spawnError
    const log = readOneCText(outFile)
    const resultText = readOneCText(resultFile).trim()
    const resultCode = /^\d+$/.test(resultText) ? Number(resultText) : null
    return {
      ok: outcome.exitCode === 0 && !outcome.timedOut && !outcome.aborted,
      exitCode: outcome.exitCode,
      resultCode,
      log,
      stderr: (outcome.stderr || '').trim(),
      timedOut: outcome.timedOut,
      aborted: outcome.aborted,
    }
  } finally {
    try { rmSync(tmp, { recursive: true, force: true }) } catch { /* best-effort temp cleanup */ }
  }
}

/**
 * Execute one Configurator batch operation, serialized with other plugin calls.
 * Adds the mandatory Designer switches and `DESIGNER` mode.
 * @param {{platform: {exe: string}, connectionArgs: string[]}} target - resolved target.
 * @param {string[]} operationArgs - batch command arguments, e.g. ['/CheckModules', '-Server', ...].
 * @param {{signal?: AbortSignal, timeoutMs?: number}} options - cancellation and deadline.
 * @returns {Promise<object>} invocation result from invoke1C.
 */
export async function batch(target, operationArgs, options = {}) {
  return enqueue(async () => {
    const args = [
      ...target.connectionArgs,
      '/DisableStartupDialogs',
      '/DisableStartupMessages',
      ...operationArgs,
    ]
    try {
      return await invoke1C(target.platform.exe, args, options)
    } catch (error) {
      if (error && typeof error === 'object' && error.code === 'ENOENT') {
        throw new Error(`Не найден исполняемый файл Конфигуратора 1С: "${target.platform.exe}".`)
      }
      throw error
    }
  })
}

/**
 * Turn a failed invocation into a readable Error.
 * @param {string} title - what was being done.
 * @param {object} result - invoke1C result.
 * @returns {Error} error with the 1C log in its message.
 */
export function failure(title, result) {
  let detail = (result.log || result.stderr || '').trim()
  if (result.aborted) detail = 'операция отменена'
  else if (result.timedOut) detail = `превышен таймаут выполнения${detail ? `\n${detail}` : ''}`
  else if (!detail) detail = `код выхода ${result.exitCode ?? 'неизвестен'}${result.resultCode !== null ? `, /DumpResult ${result.resultCode}` : ''}`
  return new Error(`${title}: ${detail}`)
}

/** Extract the names printed by /DumpDBCfgList -AllExtensions. */
export function parseExtensionNames(log) {
  return stripBom(log)
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(line => line !== '')
}

/**
 * Ask the Configurator for the list of extensions in the infobase configuration.
 * @param {object} target - resolved target.
 * @param {{signal?: AbortSignal, timeoutMs?: number}} options - cancellation and deadline.
 * @returns {Promise<string[]>} extension names.
 */
export async function listExtensions(target, options = {}) {
  const result = await batch(target, ['/DumpDBCfgList', '-AllExtensions'], options)
  if (!result.ok) throw failure('Не удалось получить список расширений', result)
  return parseExtensionNames(result.log)
}

/** Extract a property's inner XML from the Configuration/Properties element. */
function propertyXml(propertiesXml, tag) {
  const match = new RegExp(`<${tag}(?:\\s[^>]*)?>([\\s\\S]*?)<\\/${tag}>`).exec(propertiesXml)
  return match ? match[1] : ''
}

function firstContent(xml) {
  const match = /<v8:content>([\s\S]*?)<\/v8:content>/.exec(xml)
  return match ? decodeXmlText(match[1]).trim() : ''
}

function decodeXmlText(text) {
  return String(text)
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, '&')
}

/**
 * Read the properties of the main configuration and the dump format version.
 * @param {string} source - text of Configuration.xml.
 * @returns {object} configuration summary.
 */
export function parseConfigurationInfo(source) {
  const text = stripBom(source)
  const versionMatch = /<MetaDataObject\b[^>]*\bversion="([^"]+)"/.exec(text)
  const configMatch = /<Configuration\b[^>]*>[\s\S]*?<Properties>([\s\S]*?)<\/Properties>/.exec(text)
  if (!configMatch) throw new Error('В XML-выгрузке нет Configuration/Properties.')
  const properties = configMatch[1]
  const name = decodeXmlText(propertyXml(properties, 'Name').trim())
  const defaultLanguage = decodeXmlText(propertyXml(properties, 'DefaultLanguage').trim()).replace(/^Language\./, '')
  return {
    formatVersion: versionMatch?.[1] || '2.17',
    name,
    synonym: firstContent(propertyXml(properties, 'Synonym')),
    version: decodeXmlText(propertyXml(properties, 'Version').trim()),
    compatibilityMode: decodeXmlText(propertyXml(properties, 'CompatibilityMode').trim()),
    extensionCompatibilityMode: decodeXmlText(propertyXml(properties, 'ConfigurationExtensionCompatibilityMode').trim()),
    defaultLanguage,
    scriptVariant: decodeXmlText(propertyXml(properties, 'ScriptVariant').trim()) || 'Russian',
    interfaceCompatibilityMode: decodeXmlText(propertyXml(properties, 'InterfaceCompatibilityMode').trim()) || 'Taxi',
    vendor: decodeXmlText(propertyXml(properties, 'Vendor').trim()),
  }
}

/**
 * Dump only the root Configuration object to a temp directory and read its properties.
 * This is a lightweight alternative to dumping an entire configuration.
 * @param {object} target - resolved target.
 * @param {{signal?: AbortSignal, timeoutMs?: number}} options - cancellation and deadline.
 * @returns {Promise<object>} configuration summary plus root open tag and language code.
 */
export async function readConfigurationInfo(target, options = {}) {
  const tmp = mkdtempSync(path.join(tmpdir(), 'dsh-onec-info-'))
  try {
    const listFile = path.join(tmp, 'objects.txt')
    writeFileSync(listFile, `\uFEFFConfiguration\r\n`, 'utf8')
    const dumpDir = path.join(tmp, 'dump')
    const result = await batch(
      target,
      ['/DumpConfigToFiles', dumpDir, '-listFile', listFile],
      options,
    )
    if (!result.ok) throw failure('Не удалось прочитать свойства конфигурации', result)
    const configFile = path.join(dumpDir, 'Configuration.xml')
    if (!isFile(configFile)) {
      throw new Error('Конфигуратор не создал Configuration.xml при чтении свойств конфигурации.')
    }
    const xml = stripBom(readFileSync(configFile, 'utf8'))
    const info = parseConfigurationInfo(xml)
    const openTag = /<MetaDataObject\b[^>]*>/.exec(xml)?.[0]
    if (!openTag) throw new Error('Не удалось разобрать заголовок Configuration.xml.')
    const languageCode = /рус|russian/i.test(info.defaultLanguage)
      ? 'ru'
      : (/англ|english/i.test(info.defaultLanguage) ? 'en' : 'ru')
    return { ...info, rootOpenTag: openTag, languageCode, rawPropertiesXml: /<Configuration\b[^>]*>[\s\S]*?<Properties>([\s\S]*?)<\/Properties>/.exec(xml)?.[1] || '' }
  } finally {
    try { rmSync(tmp, { recursive: true, force: true }) } catch { /* best-effort temp cleanup */ }
  }
}

export { isFile, isDirectory, nonEmptyString, stripBom, decodeXmlText, guessVersionFromPath }
