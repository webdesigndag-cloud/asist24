/**
 * App launcher: opens desktop applications on this computer.
 *
 * Adds the `launch_app` tool. Processes are started directly by the Harness
 * Host, so their windows appear on the user's desktop. The `chrome-debug` alias
 * starts a separate Chrome window with remote debugging enabled and a dedicated
 * profile, which lets the agent inspect and drive that window through CDP.
 */
import { spawn } from 'node:child_process'
import { existsSync, statSync } from 'node:fs'
import { homedir } from 'node:os'
import path from 'node:path'

export const name = 'app-launcher'
export const inject = ['tools']

const ALIASES = 'chrome, chrome-debug, notepad, explorer, calculator, paint'

/**
 * Normalize an alias: case-insensitive, spaces and underscores become hyphens.
 * @param {string} input - raw alias.
 * @returns {string} normalized alias.
 */
function normalizeApp(input) {
  const key = input.trim().toLowerCase().replace(/[\s_]+/g, '-')
  return key === 'calc' ? 'calculator' : key
}

function isFile(candidate) {
  try {
    return existsSync(candidate) && statSync(candidate).isFile()
  } catch {
    return false
  }
}

function windowsDirectory() {
  return process.env.WINDIR || process.env.SystemRoot || 'C:\\Windows'
}

function resolveChrome(config) {
  if (typeof config.chromePath === 'string' && config.chromePath.trim() !== '') {
    return config.chromePath.trim()
  }
  for (const root of [process.env.ProgramFiles, process.env['ProgramFiles(x86)'], process.env.LocalAppData]) {
    if (!root) continue
    const candidate = path.join(root, 'Google', 'Chrome', 'Application', 'chrome.exe')
    if (isFile(candidate)) return candidate
  }
  return path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Google', 'Chrome', 'Application', 'chrome.exe')
}

function findOnPath(app) {
  if (app.includes('\\') || app.includes('/')) return undefined
  const extension = path.extname(app).toLowerCase()
  if (extension && extension !== '.exe' && extension !== '.com') return undefined
  const extensions = extension ? [''] : ['.exe', '.com']
  for (const dir of (process.env.PATH || '').split(';')) {
    if (!dir) continue
    for (const suffix of extensions) {
      const candidate = path.join(dir, app + suffix)
      if (isFile(candidate)) return candidate
    }
  }
  return undefined
}

function resolveApp(app, aliases) {
  const trimmed = app.trim()
  const key = normalizeApp(trimmed)
  const alias = aliases.get(key)
  if (alias) return { ...alias, key }

  if (path.isAbsolute(trimmed)) {
    const extension = path.extname(trimmed).toLowerCase()
    if (extension !== '.exe' && extension !== '.com') {
      throw new Error(`launch_app: файл "${trimmed}" не является .exe или .com; укажите исполняемый файл приложения`)
    }
    if (!isFile(trimmed)) throw new Error(`launch_app: файл приложения не найден: "${trimmed}"`)
    return { key: null, title: path.basename(trimmed), executable: trimmed, args: [] }
  }

  const fromPath = findOnPath(trimmed)
  if (fromPath) return { key: null, title: path.basename(fromPath), executable: fromPath, args: [] }

  throw new Error(`launch_app: приложение "${trimmed}" не найдено. Доступные псевдонимы: ${ALIASES}; также можно указать абсолютный путь к .exe`)
}

function launchDetached(executable, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, args, {
      detached: true,
      stdio: 'ignore',
      windowsHide: true,
    })
    const onError = (error) => reject(new Error(`launch_app: не удалось запустить "${executable}": ${error.message}`))
    child.once('error', onError)
    child.once('spawn', () => {
      child.removeListener('error', onError)
      child.unref()
      resolve(child)
    })
  })
}

async function debugVersion(port, timeoutMs = 600) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`http://127.0.0.1:${port}/json/version`, { signal: controller.signal })
    if (!response.ok) return null
    return await response.json()
  } catch {
    return null
  } finally {
    clearTimeout(timer)
  }
}

async function waitForDebugPort(port, attempts = 10, delayMs = 300) {
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    if (await debugVersion(port)) return true
    await new Promise((resolve) => setTimeout(resolve, delayMs))
  }
  return false
}

async function openDebugTab(port, target) {
  const response = await fetch(`http://127.0.0.1:${port}/json/new?${encodeURIComponent(target)}`, { method: 'PUT' })
  if (!response.ok) {
    throw new Error(`launch_app: Chrome для отладки запущен, но не удалось открыть вкладку (HTTP ${response.status})`)
  }
  await response.text().catch(() => undefined)
}

function parseArguments(input) {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) {
    throw new Error('launch_app: ожидается объект с параметрами app, target и args')
  }
  for (const key of Object.keys(input)) {
    if (key !== 'app' && key !== 'target' && key !== 'args') {
      throw new Error(`launch_app: неизвестный параметр "${key}"`)
    }
  }
  const { app, target, args } = input
  if (typeof app !== 'string' || app.trim() === '') {
    throw new Error('launch_app: параметр app обязателен — псевдоним приложения или абсолютный путь к .exe')
  }
  if (target !== undefined && typeof target !== 'string') {
    throw new Error('launch_app: target должен быть строкой')
  }
  if (args !== undefined) {
    if (!Array.isArray(args) || args.some((value) => typeof value !== 'string')) {
      throw new Error('launch_app: args должен быть массивом строк')
    }
    if (args.length > 32) {
      throw new Error('launch_app: слишком много дополнительных аргументов (максимум 32)')
    }
  }
  const normalizedTarget = typeof target === 'string' && target.trim() !== '' ? target.trim() : undefined
  return { app: app.trim(), target: normalizedTarget, args: args ?? [] }
}

export function apply(ctx, config = {}) {
  const chromePath = resolveChrome(config)
  const configuredProfile = typeof config.chromeDebugProfile === 'string' ? config.chromeDebugProfile.trim() : ''
  const debugProfile = path.resolve(
    configuredProfile || path.join(process.env.LOCALAPPDATA || homedir(), 'dsh-app-launcher', 'chrome-debug-profile'),
  )
  const configuredPort = Number(config.chromeDebugPort)
  const debugPort = Number.isInteger(configuredPort) && configuredPort > 0 && configuredPort <= 65535 ? configuredPort : 9222
  const debugArgs = [
    `--remote-debugging-port=${debugPort}`,
    '--remote-allow-origins=*',
    `--user-data-dir=${debugProfile}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--start-maximized',
  ]
  const aliases = new Map([
    ['chrome', { title: 'Google Chrome', executable: chromePath, args: [] }],
    ['chrome-debug', { title: 'Google Chrome (отладка)', executable: chromePath, args: debugArgs }],
    ['notepad', { title: 'Блокнот', executable: path.join(windowsDirectory(), 'System32', 'notepad.exe'), args: [] }],
    ['explorer', { title: 'Проводник', executable: path.join(windowsDirectory(), 'explorer.exe'), args: [] }],
    ['calculator', { title: 'Калькулятор', executable: path.join(windowsDirectory(), 'System32', 'calc.exe'), args: [] }],
    ['paint', { title: 'Paint', executable: path.join(windowsDirectory(), 'System32', 'mspaint.exe'), args: [] }],
  ])

  const launchTool = {
    name: 'launch_app',
    description:
      'Запускает приложение на этом компьютере. Используйте, когда нужно открыть приложение, файл или ссылку в приложении. ' +
      'Псевдонимы: chrome (обычный Chrome), chrome-debug (отдельное окно Chrome с удалённой отладкой и выделенным профилем), ' +
      'notepad, explorer, calculator, paint. В app также можно передать абсолютный путь к .exe. ' +
      'target — URL или путь, который передаётся приложению последним аргументом (для Chrome это стартовая страница). ' +
      'args — дополнительные аргументы командной строки. Если chrome-debug уже запущен, target открывается новой вкладкой.',
    parameters: {
      type: 'object',
      properties: {
        app: {
          type: 'string',
          description: `Псевдоним приложения (${ALIASES}) или абсолютный путь к .exe`,
        },
        target: {
          type: 'string',
          description: 'Необязательный URL или путь для открытия; для chrome/chrome-debug — адрес страницы',
        },
        args: {
          type: 'array',
          items: { type: 'string' },
          description: 'Необязательные дополнительные аргументы командной строки',
        },
      },
      required: ['app'],
      additionalProperties: false,
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          launched: { type: 'boolean' },
          app: { type: 'string' },
          executable: { type: 'string' },
          pid: { type: 'integer' },
          alreadyRunning: { type: 'boolean' },
          message: { type: 'string' },
        },
        required: ['launched', 'app', 'message'],
      },
      render: (_args, value) => [{
        type: 'text',
        text: value && typeof value.message === 'string' ? value.message : 'launch_app: готово',
      }],
    },
    host: 'independent',
    timeoutMs: 30000,
    async execute(input) {
      const { app, target, args: extraArgs } = parseArguments(input)
      const resolved = resolveApp(app, aliases)
      if (!isFile(resolved.executable)) {
        throw new Error(`launch_app: не найден исполняемый файл «${resolved.title}»: "${resolved.executable}". Проверьте путь в настройках плагина`)
      }

      const debug = resolved.key === 'chrome-debug'
      if (debug) {
        const running = await debugVersion(debugPort)
        if (running) {
          if (target) {
            await openDebugTab(debugPort, target)
            return {
              launched: false,
              app: 'chrome-debug',
              executable: resolved.executable,
              alreadyRunning: true,
              message: `Chrome для отладки уже запущен; открыта новая вкладка: ${target}`,
            }
          }
          return {
            launched: false,
            app: 'chrome-debug',
            executable: resolved.executable,
            alreadyRunning: true,
            message: `Chrome для отладки уже запущен; порт ${debugPort} отвечает.`,
          }
        }
      }

      const finalArgs = [...resolved.args, ...extraArgs]
      if (target) finalArgs.push(target)
      const child = await launchDetached(resolved.executable, finalArgs)

      if (debug) {
        const ready = await waitForDebugPort(debugPort)
        return {
          launched: true,
          app: 'chrome-debug',
          executable: resolved.executable,
          pid: child.pid,
          message: ready
            ? `Chrome для отладки запущен (PID ${child.pid}); порт ${debugPort} готов.`
            : `Chrome для отладки запущен (PID ${child.pid}), но порт ${debugPort} пока не отвечает. Подождите пару секунд.`,
        }
      }

      return {
        launched: true,
        app: resolved.key ?? resolved.title,
        executable: resolved.executable,
        pid: child.pid,
        message: `Запущено: ${resolved.title}${child.pid ? ` (PID ${child.pid})` : ''}.`,
      }
    },
  }

  ctx.effect(() => ctx.tools.register(launchTool), 'app-launcher: launch_app')
}
