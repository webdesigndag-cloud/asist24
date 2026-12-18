/**
 * Расширения 1С через Конфигуратор: подключение к информационной базе,
 * создание/выгрузка/загрузка исходников, проверка модулей и применение к БД.
 *
 * Все операции идут через штатный пакетный режим 1cv8.exe DESIGNER.
 */
import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import {
  existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'

import {
  DEFAULT_TIMEOUT_MS, batch, configuredProfiles, discoverPlatforms, failure, isDirectory, isFile,
  listExtensions, maskSecrets, parseConnectionSpec, readConfigurationInfo, readInfobaseList, readOneCText,
  resolvePlatform, resolveTarget, resolveUserPath,
} from './lib/onec.js'
import {
  addCommonModuleToSource, adoptCommonModuleInSource, createExtensionScaffold, directoryStats,
  extractMethodSignatures, readExtensionSource, validateMetadataName,
} from './lib/scaffold.js'

export const name = 'onec-configurator'
export const inject = ['tools']

const TOOL_TIMEOUT_MS = 30 * 60 * 1000
const TOOL_LOG_LIMIT = 12000

const TEXT_OUTPUT = {
  schema: {
    type: 'object',
    properties: { text: { type: 'string' } },
    required: ['text'],
    additionalProperties: false,
  },
  render: (_args, value) => [{ type: 'text', text: typeof value?.text === 'string' ? value.text : '' }],
}

const CONNECTION_DESCRIPTION =
  'ID или имя из onec_connections, путь к каталогу файловой базы, server/ref или строка соединения 1С ' +
  '(File="..."; или Srvr="...";Ref="...";).'
const PLATFORM_DESCRIPTION =
  'Необязательно: версия платформы (например, 8.3.27.1688) или путь к 1cv8.exe / каталогу bin. ' +
  'По умолчанию берётся platformPath из конфигурации плагина, иначе новейший установленный 1cv8.exe.'
const USER_DESCRIPTION = 'Необязательно: имя пользователя 1С. Если не задано, берётся из сохранённого профиля или строки соединения.'
const PASSWORD_ENV_DESCRIPTION =
  'Необязательно: ИМЯ переменной окружения с паролем 1С. Сам пароль не передавайте в аргументах.'

function connectionProperties() {
  return {
    connection: { type: 'string', description: CONNECTION_DESCRIPTION },
    platform: { type: 'string', description: PLATFORM_DESCRIPTION },
    user: { type: 'string', description: USER_DESCRIPTION },
    passwordEnv: { type: 'string', description: PASSWORD_ENV_DESCRIPTION },
  }
}

function optionsOf(exec) {
  return { signal: exec?.signal, timeoutMs: DEFAULT_TIMEOUT_MS }
}

function trimForTool(text, limit = TOOL_LOG_LIMIT) {
  const value = String(text ?? '').trim()
  if (value.length <= limit) return value
  return `${value.slice(0, limit)}\n… выведено ${limit} из ${value.length} символов; полный текст операции недоступен.`
}

function workdirOf(ctx, exec) {
  try {
    const service = ctx.get('workingDirectory')
    const session = exec?.agent?.session
    const directory = session && service?.get ? service.get(session) : undefined
    if (typeof directory === 'string' && directory !== '') return directory
  } catch {
    // Fall back to the host process directory in non-standard embeddings.
  }
  return process.cwd()
}

function requireString(value, label) {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new Error(`Параметр ${label} обязателен и должен быть непустой строкой.`)
  }
  return value.trim()
}

function summarizeConnection(connect) {
  try {
    const parsed = parseConnectionSpec(connect)
    if (parsed.kind === 'file') return `файловая база: ${parsed.path}`
    return `серверная база: ${parsed.server}/${parsed.ref}`
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    if (/ws=|веб-сервис/i.test(message)) return 'веб-подключение (пакетный Конфигуратор его не использует)'
    return `подключение: ${maskSecrets(String(connect)).slice(0, 180)}`
  }
}

function relativePosix(base, file) {
  return path.relative(base, file).split(path.sep).join('/')
}

/**
 * Create the tools and register them with the Host tool registry.
 * @param {object} ctx - Cordis Host context.
 * @param {object} config - plugin row config (`platformPath`, `connections`).
 */
export function apply(ctx, config = {}) {
  const register = (definition) => {
    ctx.effect(() => ctx.tools.register({
      ...definition,
      output: TEXT_OUTPUT,
      host: 'independent',
      timeoutMs: TOOL_TIMEOUT_MS,
    }), `onec-configurator: ${definition.name}`)
  }

  register({
    name: 'onec_connections',
    description:
      'Показывает установленные платформы 1С (с 1cv8.exe), информационные базы из списка запуска 1С ' +
      'и сохранённые в конфигурации плагина подключения. Вызывай первым, если не знаешь connection или platform. ' +
      'Пароли в выводе маскируются.',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    async execute(_args, exec) {
      const platforms = discoverPlatforms()
      const { path: listPath, entries } = readInfobaseList()
      const profiles = configuredProfiles(config)
      let defaultPlatform = null
      let platformError = ''
      try {
        defaultPlatform = resolvePlatform(undefined, config)
      } catch (error) {
        platformError = error instanceof Error ? error.message : String(error)
      }
      const lines = ['Платформы 1С в стандартных каталогах:']
      if (platforms.length === 0) {
        lines.push('  — 1cv8.exe не найден в стандартных каталогах.')
      } else {
        for (const platform of platforms) lines.push(`  - ${platform.version} — ${platform.exe}`)
      }
      lines.push('', defaultPlatform
        ? `Платформа по умолчанию: ${defaultPlatform.version} — ${defaultPlatform.exe}` +
          `${config.platformPath ? ' (используется platformPath из конфигурации плагина)' : ''}`
        : `Платформа по умолчанию не определена: ${platformError || '1cv8.exe не найден'}`)
      lines.push('', 'Информационные базы из списка запуска 1С:')
      if (entries.length === 0) lines.push(`  — список не найден или пуст (${listPath})`)
      for (const entry of entries) {
        const id = entry.id ? ` [id: ${entry.id}]` : ''
        lines.push(`  - «${entry.name}» — ${summarizeConnection(entry.connect)}${id}`)
      }
      lines.push('', 'Сохранённые подключения плагина (config.connections):')
      if (profiles.length === 0) lines.push('  — нет')
      for (const profile of profiles) {
        const display = summarizeConnection(profile.connection)
        const details = []
        if (profile.platformPath) details.push(`platform: ${profile.platformPath}`)
        if (profile.user) details.push(`user: ${profile.user}`)
        if (profile.passwordEnv) {
          details.push(`passwordEnv: ${profile.passwordEnv} (${process.env[profile.passwordEnv] === undefined ? 'переменная не задана' : 'переменная задана'})`)
        }
        lines.push(
          `  - ${profile.id}${profile.name !== profile.id ? ` («${profile.name}»)` : ''} — ${display}` +
          `${details.length ? `; ${details.join('; ')}` : ''}`,
        )
      }
      lines.push(
        '',
        'Дальше: onec_connect с параметром connection (id, имя из списка, путь к каталогу базы или server/ref). ' +
        'Необязательный platform — версия или путь к 1cv8.exe.',
      )
      return { text: lines.join('\n') }
    },
  })

  register({
    name: 'onec_connect',
    description:
      'Проверяет подключение к Конфигуратору 1С в пакетном режиме: возвращает платформу, свойства основной ' +
      'конфигурации и имена расширений в конфигурации информационной базы. Окно Конфигуратора не открывается ' +
      'и конфигурация не изменяется. Для входа используй user и passwordEnv (имя переменной окружения).',
    parameters: {
      type: 'object',
      properties: connectionProperties(),
      required: ['connection'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const options = optionsOf(exec)
      const extensions = await listExtensions(target, options)
      let info = null
      let warning = ''
      try {
        info = await readConfigurationInfo(target, options)
      } catch (error) {
        warning = error instanceof Error ? error.message : String(error)
      }
      const lines = [
        'Подключение к Конфигуратору 1С установлено.',
        `Платформа: ${target.platform.version} — ${target.platform.exe}`,
        `Информационная база: ${target.label}`,
      ]
      if (info) {
        const synonym = info.synonym && info.synonym !== info.name ? ` (${info.synonym})` : ''
        lines.push(`Конфигурация: «${info.name}»${synonym}`)
        lines.push(
          `Версия: ${info.version || '—'}; совместимость: ${info.compatibilityMode || '—'}; ` +
          `совместимость расширений: ${info.extensionCompatibilityMode || '—'}; основной язык: ${info.defaultLanguage || '—'}.`,
        )
      } else {
        lines.push(`Свойства конфигурации прочитать не удалось: ${trimForTool(warning, 800).replace(/\s+/g, ' ')}`)
      }
      lines.push(`Расширения в конфигурации ИБ (${extensions.length}): ${extensions.length ? extensions.join(', ') : 'нет'}`)
      lines.push('', 'Дальше: onec_extension_create — создать расширение; onec_extension_dump — выгрузить его исходники.')
      return { text: lines.join('\n') }
    },
  })

  register({
    name: 'onec_extension_create',
    description:
      'Создаёт новое пустое расширение конфигурации: генерирует XML-исходники в outputDir, загружает их в ' +
      'конфигурацию информационной базы через Конфигуратор и по умолчанию сразу применяет к БД. ' +
      'Если расширение с таким именем уже есть или каталог исходников не пуст, ничего не перезаписывает и сообщает об ошибке. ' +
      'Для пустого расширения язык основной конфигурации не заимствуется — это допустимо и не создаёт висячих ссылок.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        name: { type: 'string', description: 'Имя расширения: буквы, цифры, подчёркивание; не начинать с цифры.' },
        synonym: { type: 'string', description: 'Синоним расширения; по умолчанию совпадает с name.' },
        prefix: { type: 'string', description: 'Префикс имён собственных объектов; по умолчанию <name>_.' },
        purpose: {
          type: 'string', enum: ['Patch', 'Customization', 'AddOn'],
          description: 'Назначение: Patch — исправление, Customization — адаптация (по умолчанию), AddOn — дополнение.',
        },
        version: { type: 'string', description: 'Необязательная версия расширения, например 1.0.0.' },
        vendor: { type: 'string', description: 'Необязательный поставщик расширения.' },
        comment: { type: 'string', description: 'Необязательный комментарий к расширению.' },
        outputDir: { type: 'string', description: 'Каталог XML-исходников; по умолчанию onec-extensions/<name> в рабочем каталоге сессии.' },
        applyDb: {
          type: 'boolean',
          description: 'Применить новое расширение к БД сразу после загрузки (по умолчанию true; false — оставить только в конфигурации ИБ).',
        },
      },
      required: ['connection', 'name'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const options = optionsOf(exec)
      const extension = requireString(args.name, 'name')
      validateMetadataName(extension, 'Имя расширения')
      const existing = await listExtensions(target, options)
      if (existing.some(value => value.toLowerCase() === extension.toLowerCase())) {
        throw new Error(
          `Расширение «${extension}» уже есть в конфигурации ИБ. Создание отменено, чтобы не перезаписать его. ` +
          'Для правки используй onec_extension_dump и onec_extension_load.',
        )
      }
      const baseInfo = await readConfigurationInfo(target, options)
      const workdir = workdirOf(ctx, exec)
      const outputDir = resolveUserPath(args.outputDir || path.join('onec-extensions', extension), workdir)
      const scaffold = createExtensionScaffold(outputDir, baseInfo, {
        name: extension,
        synonym: args.synonym === undefined ? extension : args.synonym,
        prefix: args.prefix === undefined ? `${extension}_` : args.prefix,
        purpose: args.purpose || 'Customization',
        version: args.version || '',
        vendor: args.vendor || '',
        comment: args.comment || '',
      })
      const loaded = await batch(target, ['/LoadConfigFromFiles', outputDir, '-Extension', extension], options)
      if (!loaded.ok) {
        throw failure(
          `Исходники созданы в ${outputDir}, но загрузить расширение в Конфигуратор не удалось. ` +
          `Исправь причину и повтори onec_extension_load с тем же connection, extension: "${extension}" и sourceDir: "${outputDir}"`,
          loaded,
        )
      }
      let applied = false
      if (args.applyDb !== false) {
        const updated = await batch(target, ['/UpdateDBCfg', '-Extension', extension], options)
        if (!updated.ok) {
          throw failure(
            `Расширение «${extension}» загружено в конфигурацию ИБ, но применить его к БД не удалось; ` +
            'исправь причину и повтори onec_extension_apply',
            updated,
          )
        }
        applied = true
      }
      const nextStep = applied
        ? 'Дальше: onec_extension_add_common_module или onec_extension_adopt_common_module — добавить код. ' +
          'После новых правок: onec_extension_load → onec_extension_check → onec_extension_apply ' +
          '(пустое расширение уже применено, повторное применение нужно для изменений).'
        : 'Дальше: onec_extension_add_common_module или onec_extension_adopt_common_module — добавить код, ' +
          'затем onec_extension_load → onec_extension_check → onec_extension_apply.'
      const lines = [
        `Расширение «${extension}» создано в конфигурации ИБ.`,
        `Исходники: ${scaffold.file}`,
        `Назначение: ${args.purpose || 'Customization'}; префикс: ${args.prefix === undefined ? `${extension}_` : args.prefix}; ` +
        `совместимость: ${baseInfo.compatibilityMode || '—'}.`,
        applied
          ? 'Конфигурация БД обновлена: расширение применено.'
          : 'К БД расширение не применялось (applyDb: false).',
        '',
        nextStep,
      ]
      return { text: lines.join('\n') }
    },
  })

  register({
    name: 'onec_extension_dump',
    description:
      'Выгружает XML-исходники расширения из конфигурации ИБ в каталог outputDir. ' +
      'Каталог с исходниками должен быть пуст или отсутствовать; overwrite: true заменяет его содержимое ' +
      '(в каталоге должен быть Configuration.xml), а прежняя версия каталога сохраняется рядом как резервная копия ' +
      '.dsh-backup-…, включая локальные правки. Не изменяет информационную базу. ' +
      'Выгруженные файлы можно читать и править обычными файловыми инструментами, затем загрузить через onec_extension_load.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        extension: { type: 'string', description: 'Имя расширения в конфигурации ИБ.' },
        outputDir: { type: 'string', description: 'Каталог для XML-исходников; по умолчанию onec-extensions/<extension>.' },
        overwrite: {
          type: 'boolean',
          description: 'Заменить существующую непустую выгрузку (по умолчанию false); старый каталог сохраняется рядом как .dsh-backup-…',
        },
      },
      required: ['connection', 'extension'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const options = optionsOf(exec)
      const extension = requireString(args.extension, 'extension')
      const workdir = workdirOf(ctx, exec)
      const outputDir = resolveUserPath(args.outputDir || path.join('onec-extensions', extension), workdir)
      if (outputDir === path.parse(outputDir).root) {
        throw new Error('Нельзя выгружать исходники в корень диска; выбери отдельный каталог.')
      }
      if (existsSync(outputDir)) {
        if (!isDirectory(outputDir)) throw new Error(`Путь "${outputDir}" занят файлом; выбери другой каталог.`)
        const entries = readdirSync(outputDir)
        if (entries.length > 0) {
          if (args.overwrite !== true) {
            throw new Error(
              `Каталог "${outputDir}" уже не пуст. Укажи overwrite: true для замены или другой outputDir.`,
            )
          }
          if (!isFile(path.join(outputDir, 'Configuration.xml'))) {
            throw new Error(
              `Отказываюсь заменять "${outputDir}": в нём нет Configuration.xml, это не похоже на выгрузку расширения.`,
            )
          }
        }
      }
      mkdirSync(path.dirname(outputDir), { recursive: true })
      const tempDir = `${outputDir}.dsh-tmp-${randomUUID().slice(0, 8)}`
      let completed = false
      let backupDir = null
      try {
        const result = await batch(target, ['/DumpConfigToFiles', tempDir, '-Extension', extension], options)
        if (!result.ok) throw failure(`Не удалось выгрузить расширение «${extension}»`, result)
        if (existsSync(outputDir)) {
          if (readdirSync(outputDir).length > 0) {
            const stamp = new Date().toISOString().replace(/\D/g, '').slice(0, 14)
            backupDir = `${outputDir}.dsh-backup-${stamp}-${randomUUID().slice(0, 6)}`
            renameSync(outputDir, backupDir)
          } else {
            rmSync(outputDir, { recursive: true, force: true })
          }
        }
        try {
          renameSync(tempDir, outputDir)
        } catch (error) {
          if (backupDir) {
            try { renameSync(backupDir, outputDir); backupDir = null } catch { /* restoration failed; keep backup */ }
          }
          throw error
        }
        completed = true
        const stats = directoryStats(outputDir)
        const lines = [
          `Исходники расширения «${extension}» выгружены в ${outputDir}.`,
          `Файлов: ${stats.files}; размер: ${stats.bytes} байт.`,
        ]
        if (backupDir) lines.push(
          `Прежняя версия каталога (включая локальные правки) сохранена как резервная копия: ${backupDir}.`,
        )
        lines.push('Дальше: читай/правь файлы, затем onec_extension_load, onec_extension_check и onec_extension_apply.')
        return {
          text: lines.join('\n'),
        }
      } finally {
        if (!completed) {
          try { rmSync(tempDir, { recursive: true, force: true }) } catch { /* best-effort cleanup */ }
        }
      }
    },
  })

  register({
    name: 'onec_extension_load',
    description:
      'Загружает XML-исходники расширения в конфигурацию ИБ через Конфигуратор (это ещё НЕ обновляет БД). ' +
      'Без files выполняется полная загрузка: расширение заменяется, а отсутствующее — создаётся. ' +
      'С files выполняется частичная загрузка только перечисленных файлов (например, Module.bsl или XML объекта). ' +
      'Загрузка не компилирует модули: после неё вызови onec_extension_check, а затем onec_extension_apply.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        extension: { type: 'string', description: 'Имя расширения в конфигурации ИБ (должно совпадать с Name в Configuration.xml).' },
        sourceDir: { type: 'string', description: 'Каталог XML-исходников с Configuration.xml.' },
        files: {
          type: 'array', items: { type: 'string' },
          description: 'Необязательный список файлов относительно sourceDir для частичной загрузки. Пустой список недопустим.',
        },
      },
      required: ['connection', 'extension', 'sourceDir'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const options = optionsOf(exec)
      const extension = requireString(args.extension, 'extension')
      const workdir = workdirOf(ctx, exec)
      const sourceDir = resolveUserPath(requireString(args.sourceDir, 'sourceDir'), workdir)
      const source = readExtensionSource(sourceDir)
      if (source.name !== extension) {
        throw new Error(
          `Имя в Configuration.xml («${source.name}») не совпадает с extension («${extension}»). ` +
          'Загрузка отменена, чтобы не загрузить исходники не в то расширение.',
        )
      }
      let files = null
      if (args.files !== undefined) {
        if (!Array.isArray(args.files) || args.files.length === 0) {
          throw new Error('files должен быть непустым массивом относительных путей; опусти параметр для полной загрузки.')
        }
        files = args.files.map((value, index) => {
          if (typeof value !== 'string' || value.trim() === '') {
            throw new Error(`files[${index}] должен быть непустой строкой.`)
          }
          const absolute = path.resolve(sourceDir, value.replace(/[\\/]+/g, path.sep))
          const relative = path.relative(sourceDir, absolute)
          if (relative.startsWith('..') || path.isAbsolute(relative)) {
            throw new Error(`Файл "${value}" выходит за пределы sourceDir; передавай пути относительно каталога исходников.`)
          }
          if (!isFile(absolute)) throw new Error(`Файл для загрузки не найден: "${absolute}".`)
          return relative.split(path.sep).join('/')
        })
      }
      const tmp = mkdtempSync(path.join(tmpdir(), 'dsh-onec-load-'))
      try {
        let operation
        if (files) {
          const listFile = path.join(tmp, 'files.txt')
          writeFileSync(listFile, `\uFEFF${files.join('\r\n')}\r\n`, 'utf8')
          operation = [
            '/LoadConfigFromFiles', sourceDir, '-Extension', extension,
            '-listFile', listFile, '-Format', 'Hierarchical', '-partial', '-updateConfigDumpInfo',
          ]
        } else {
          operation = ['/LoadConfigFromFiles', sourceDir, '-Extension', extension]
        }
        const result = await batch(target, operation, options)
        if (!result.ok) {
          throw failure(
            files
              ? `Не удалось частично загрузить исходники расширения «${extension}»`
              : `Не удалось загрузить исходники расширения «${extension}»`,
            result,
          )
        }
        const log = result.log.trim()
        const lines = [
          files
            ? `Частично загружено файлов: ${files.length} в расширение «${extension}».`
            : `Исходники расширения «${extension}» полностью загружены в конфигурацию ИБ.`,
        ]
        if (files) lines.push(...files.slice(0, 12).map(item => `  - ${item}`))
        if (files && files.length > 12) lines.push(`  … ещё ${files.length - 12}`)
        if (log) lines.push('', log)
        lines.push('', `Дальше: onec_extension_check({connection, extension: "${extension}"}), затем onec_extension_apply.`)
        return { text: lines.join('\n') }
      } finally {
        try { rmSync(tmp, { recursive: true, force: true }) } catch { /* best-effort cleanup */ }
      }
    },
  })

  register({
    name: 'onec_extension_check',
    description:
      'Проверяет модули расширения компилятором Конфигуратора 1С. По умолчанию проверяются контексты Сервер, ' +
      'Тонкий клиент, Веб-клиент, Внешнее соединение и Обычное приложение — это ловит и серверные, и клиентские ' +
      'синтаксические ошибки. Ничего не изменяет. При ошибках инструмент завершается ошибкой с сообщениями и ' +
      'координатами; полный журнал проверки сохраняется в рабочем каталоге в .dsh-onec/logs/.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        extension: { type: 'string', description: 'Имя расширения для проверки.' },
        contexts: {
          type: 'array',
          items: {
            type: 'string',
            enum: ['Server', 'ThinClient', 'WebClient', 'ExternalConnection', 'ThickClientOrdinaryApplication'],
          },
          description: 'Необязательный список контекстов проверки. По умолчанию — все пять.',
        },
      },
      required: ['connection', 'extension'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const options = optionsOf(exec)
      const extension = requireString(args.extension, 'extension')
      const supported = ['Server', 'ThinClient', 'WebClient', 'ExternalConnection', 'ThickClientOrdinaryApplication']
      const contexts = args.contexts === undefined ? supported : args.contexts
      if (!Array.isArray(contexts) || contexts.length === 0 || contexts.some(value => !supported.includes(value))) {
        throw new Error(`contexts должен быть непустым массивом из: ${supported.join(', ')}.`)
      }
      const labels = {
        Server: 'Сервер', ThinClient: 'Тонкий клиент', WebClient: 'Веб-клиент',
        ExternalConnection: 'Внешнее соединение', ThickClientOrdinaryApplication: 'Обычное приложение',
      }
      const result = await batch(
        target,
        ['/CheckModules', ...contexts.map(value => `-${value}`), '-Extension', extension],
        options,
      )
      const rawLog = String(result.log || result.stderr || '').trim()
      const failedCheck = result.exitCode === 101 || result.resultCode === 101
      if (!result.ok && !failedCheck) {
        throw failure(`Проверка модулей расширения «${extension}» не выполнена`, result)
      }
      const workdir = workdirOf(ctx, exec)
      const safeExtension = extension.replace(/[^A-Za-zА-Яа-яЁё0-9_.-]/gu, '_')
      let logFile = path.join(workdir, '.dsh-onec', 'logs', `${safeExtension}-check.log`)
      try {
        mkdirSync(path.dirname(logFile), { recursive: true })
        writeFileSync(logFile, `${rawLog}\n`, 'utf8')
      } catch {
        logFile = ''
      }
      let log = rawLog
      if (rawLog.length > TOOL_LOG_LIMIT) {
        log = `${rawLog.slice(0, TOOL_LOG_LIMIT)}\n… показаны первые ${TOOL_LOG_LIMIT} из ${rawLog.length} символов; полный журнал — в файле ниже.`
      }
      if (log === '') log = '(журнал Конфигуратора пуст)'
      const heading = failedCheck || !result.ok
        ? `Проверка модулей расширения «${extension}»: НАЙДЕНЫ ОШИБКИ (код 101).`
        : `Проверка модулей расширения «${extension}»: синтаксических ошибок не найдено.`
      const body = [
        heading,
        `Контексты: ${contexts.map(value => labels[value]).join(', ')}.`,
        '', log,
      ]
      if (logFile) body.push('', `Полный журнал: ${logFile}`)
      const text = body.join('\n')
      if (failedCheck || !result.ok) throw new Error(text)
      return {
        text,
      }
    },
  })

  register({
    name: 'onec_extension_apply',
    description:
      'Применяет конфигурацию расширения к информационной базе: Конфигуратор выполняет обновление конфигурации БД ' +
      'для указанного расширения. Вызывай после успешной загрузки (onec_extension_load) и проверки (onec_extension_check). ' +
      'Операция может изменить структуру данных и требует подходящих прав; при ошибке возвращается журнал 1С.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        extension: { type: 'string', description: 'Имя применяемого расширения.' },
      },
      required: ['connection', 'extension'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const extension = requireString(args.extension, 'extension')
      const result = await batch(target, ['/UpdateDBCfg', '-Extension', extension], optionsOf(exec))
      if (!result.ok) throw failure(`Не удалось применить расширение «${extension}» к БД`, result)
      const log = result.log.trim()
      return {
        text: [
          `Конфигурация БД для расширения «${extension}» обновлена (UpdateDBCfg).`,
          ...(log ? ['', log] : []),
        ].join('\n'),
      }
    },
  })

  register({
    name: 'onec_extension_delete',
    description:
      'Удаляет расширение конфигурации из информационной базы через Конфигуратор (/DeleteCfg -Extension). ' +
      'Это необратимая операция для расширения в базе; локальные исходники не затрагиваются. ' +
      'Для защиты confirm должен точно совпадать с именем extension.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        extension: { type: 'string', description: 'Имя удаляемого расширения.' },
        confirm: { type: 'string', description: 'Точная копия extension — подтверждение удаления.' },
      },
      required: ['connection', 'extension', 'confirm'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const extension = requireString(args.extension, 'extension')
      if (args.confirm !== extension) {
        throw new Error('Удаление не подтверждено: confirm должен точно совпадать с extension.')
      }
      const result = await batch(target, ['/DeleteCfg', '-Extension', extension], optionsOf(exec))
      if (!result.ok) throw failure(`Не удалось удалить расширение «${extension}» из информационной базы`, result)
      const log = result.log.trim()
      return {
        text: [
          `Расширение «${extension}» удалено из информационной базы.`,
          ...(log ? ['', log] : []),
        ].join('\n'),
      }
    },
  })

  register({
    name: 'onec_extension_add_common_module',
    description:
      'Создаёт в XML-исходниках расширения собственный общий модуль (CommonModule): файл метаданных, Module.bsl ' +
      'и запись в Configuration.xml. Работает только с локальными файлами; ничего не загружает в базу. ' +
      'Имя модуля должно начинаться с NamePrefix расширения. После вызова загрузи перечисленные files через ' +
      'onec_extension_load, затем проверь onec_extension_check.',
    parameters: {
      type: 'object',
      properties: {
        sourceDir: { type: 'string', description: 'Каталог XML-исходников расширения с Configuration.xml.' },
        name: { type: 'string', description: 'Имя нового общего модуля, с префиксом расширения.' },
        synonym: { type: 'string', description: 'Необязательный синоним модуля.' },
        server: { type: 'boolean', description: 'Серверный контекст; по умолчанию true.' },
        client: { type: 'boolean', description: 'Контекст управляемого клиента; по умолчанию false.' },
        externalConnection: { type: 'boolean', description: 'Контекст внешнего соединения; по умолчанию false.' },
        clientOrdinaryApplication: { type: 'boolean', description: 'Контекст обычного клиента; по умолчанию false.' },
        serverCall: { type: 'boolean', description: 'Вызов сервера (только при server: true); по умолчанию false.' },
        privileged: { type: 'boolean', description: 'Привилегированный режим; по умолчанию false.' },
        global: { type: 'boolean', description: 'Глобальный модуль; по умолчанию false.' },
        code: { type: 'string', description: 'Начальный текст Module.bsl; если не задан — короткий комментарий-заготовка.' },
      },
      required: ['sourceDir', 'name'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const workdir = workdirOf(ctx, exec)
      const sourceDir = resolveUserPath(requireString(args.sourceDir, 'sourceDir'), workdir)
      const created = addCommonModuleToSource(sourceDir, args)
      const files = [
        'Configuration.xml',
        relativePosix(sourceDir, created.metadataFile),
        relativePosix(sourceDir, created.moduleFile),
      ]
      return {
        text: [
          `Собственный общий модуль «${args.name}» добавлен в исходники ${sourceDir}.`,
          `Файлы: ${created.metadataFile}; ${created.moduleFile}.`,
          'Флаги: ' + Object.entries(created.flags).filter(([, value]) => value).map(([key]) => key).join(', ') + '.',
          '',
          'Загрузи изменения: onec_extension_load({connection, extension, sourceDir, files: ' +
          JSON.stringify(files) + '}). После загрузки — onec_extension_check и onec_extension_apply.',
        ].join('\n'),
      }
    },
  })

  register({
    name: 'onec_extension_adopt_common_module',
    description:
      'Заимствует существующий общий модуль из основной конфигурации в локальные XML-исходники расширения: ' +
      'читает его UUID и исходный модуль через Конфигуратор, создаёт минимальный XML заимствованного CommonModule ' +
      'и Module.bsl для перехватчиков, добавляет объект в Configuration.xml. В базу ничего не загружает. ' +
      'Возвращает сигнатуры методов базового модуля и путь к сохранённой копии его исходника. ' +
      'После правки модуля загрузи files через onec_extension_load, затем onec_extension_check и onec_extension_apply.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        sourceDir: { type: 'string', description: 'Каталог XML-исходников расширения с Configuration.xml.' },
        name: { type: 'string', description: 'Имя общего модуля в основной конфигурации (без префикса расширения).' },
      },
      required: ['connection', 'sourceDir', 'name'],
      additionalProperties: false,
    },
    async execute(args, exec) {
      const target = resolveTarget(args, config)
      const options = optionsOf(exec)
      const workdir = workdirOf(ctx, exec)
      const sourceDir = resolveUserPath(requireString(args.sourceDir, 'sourceDir'), workdir)
      const source = readExtensionSource(sourceDir)
      const moduleName = requireString(args.name, 'name')
      validateMetadataName(moduleName, 'Имя общего модуля')
      const tmp = mkdtempSync(path.join(tmpdir(), 'dsh-onec-adopt-'))
      try {
        const listFile = path.join(tmp, 'objects.txt')
        writeFileSync(listFile, `\uFEFFCommonModule.${moduleName}\r\n`, 'utf8')
        const dumpDir = path.join(tmp, 'dump')
        const result = await batch(
          target,
          ['/DumpConfigToFiles', dumpDir, '-listFile', listFile],
          options,
        )
        if (!result.ok) throw failure(`Не удалось получить общий модуль «${moduleName}» из основной конфигурации`, result)
        const baseXmlFile = path.join(dumpDir, 'CommonModules', `${moduleName}.xml`)
        if (!isFile(baseXmlFile)) {
          throw new Error(
            `Общий модуль «${moduleName}» не найден в основной конфигурации. ` +
            'Проверь имя (это должно быть имя из основной конфигурации, а не из расширения).',
          )
        }
        const baseSourceFile = path.join(dumpDir, 'CommonModules', moduleName, 'Ext', 'Module.bsl')
        const baseSource = readOneCText(baseSourceFile)
        const created = adoptCommonModuleInSource(
          sourceDir,
          moduleName,
          readFileSync(baseXmlFile, 'utf8'),
          baseSource,
        )
        const cacheDir = path.join(workdir, '.dsh-onec', 'base', source.name)
        mkdirSync(cacheDir, { recursive: true })
        const cachedSource = path.join(cacheDir, `${moduleName}.bsl`)
        writeFileSync(cachedSource, baseSource, 'utf8')
        const methods = extractMethodSignatures(baseSource)
        const shown = methods.slice(0, 30)
        const filePaths = [
          'Configuration.xml',
          relativePosix(sourceDir, created.metadataFile),
          relativePosix(sourceDir, created.moduleFile),
        ]
        const lines = [
          `Общий модуль «${moduleName}» заимствован в исходники расширения «${source.name}».`,
          `UUID объекта основной конфигурации: ${created.baseUuid}`,
          `Метаданные: ${created.metadataFile}`,
          `Модуль расширения: ${created.moduleFile}`,
          `Исходник базового модуля сохранён: ${cachedSource}`,
          '',
          `Методы базового модуля (${methods.length}):`,
        ]
        if (shown.length === 0) lines.push('  — методы не найдены (возможно, модуль пуст или не содержит процедур/функций).')
        for (const method of shown) lines.push(`  - ${method.signature}`)
        if (methods.length > shown.length) lines.push(`  … и ещё ${methods.length - shown.length}; полный список — в исходнике базового модуля.`)
        lines.push(
          '',
          'Дальше: допиши перехватчик в Module.bsl и вызови onec_extension_load с тем же connection/platform: ' +
          JSON.stringify({ extension: source.name, sourceDir, files: filePaths }) +
          '. Затем onec_extension_check и onec_extension_apply.',
        )
        return { text: lines.join('\n') }
      } finally {
        try { rmSync(tmp, { recursive: true, force: true }) } catch { /* best-effort cleanup */ }
      }
    },
  })

  register({
    name: 'onec_launch',
    description:
      'Открывает интерактивное окно 1С для указанной информационной базы: Конфигуратор (DESIGNER, по умолчанию) ' +
      'или Предприятие (ENTERPRISE). Процесс запускается отдельно и остаётся работать после завершения вызова. ' +
      'Для пакетной разработки расширений используй onec_connect и инструменты onec_extension_*; ' +
      'этот инструмент нужен, когда пользователю нужно само окно Конфигуратора.',
    parameters: {
      type: 'object',
      properties: {
        ...connectionProperties(),
        mode: {
          type: 'string', enum: ['designer', 'enterprise'],
          description: 'designer — Конфигуратор (по умолчанию), enterprise — 1С:Предприятие.',
        },
      },
      required: ['connection'],
      additionalProperties: false,
    },
    async execute(args) {
      const target = resolveTarget(args, config)
      const mode = args.mode || 'designer'
      const file = target.platform.exe
      const commandArgs = [mode === 'enterprise' ? 'ENTERPRISE' : 'DESIGNER', ...target.connectionArgs]
      const child = await new Promise((resolve, reject) => {
        let childProcess
        try {
          childProcess = spawn(file, commandArgs, { detached: true, stdio: 'ignore', windowsHide: false })
        } catch (error) {
          reject(new Error(`Не удалось запустить Конфигуратор: ${error instanceof Error ? error.message : String(error)}`))
          return
        }
        let spawned = false
        childProcess.once('error', error => {
          if (!spawned) reject(new Error(`Не удалось запустить ${file}: ${error.message}`))
        })
        childProcess.once('spawn', () => { spawned = true; resolve(childProcess) })
      })
      child.unref()
      return {
        text: [
          `${mode === 'enterprise' ? '1С:Предприятие' : 'Конфигуратор 1С'} запущен для базы ${target.label}.`,
          `Исполняемый файл: ${file}; PID: ${child.pid ?? 'неизвестен'}.`,
          'Процесс не закрывается плагином. Для пакетных операций используй инструменты onec_* без открытия окна.',
        ].join('\n'),
      }
    },
  })
}
