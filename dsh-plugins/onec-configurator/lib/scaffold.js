/**
 * XML source generation and small, safe edits for 1C configuration extensions.
 *
 * 1C loads an extension from the XML dump produced by Configurator. The
 * functions here create the smallest valid scaffold, add a native common
 * module, and create an adopted common module from a base-config dump.
 */
import { randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { decodeXmlText, isDirectory, isFile, stripBom } from './onec.js'

const CONTAINED_CLASS_IDS = [
  '9cd510cd-abfc-11d4-9434-004095e12fc7',
  '9fcd25a0-4822-11d4-9414-008048da11f9',
  'e3687481-0a87-462c-a166-9f34594f9bba',
  '9de14907-ec23-4a07-96f0-85521cb6b53b',
  '51f2d5d8-ea4d-4064-8892-82951750031e',
  'e68182ea-4237-4383-967f-90c1e3370bc7',
  'fb282519-d103-4dd3-bc12-cb271d631dfc',
]

/** Metadata child-object order from Configuration.xml. Only order matters, not exhaustiveness. */
const CHILD_OBJECT_ORDER = [
  'Language', 'Subsystem', 'StyleItem', 'CommonPicture', 'Interface', 'SessionParameter', 'Role',
  'CommonTemplate', 'FilterCriterion', 'CommonModule', 'CommonAttribute', 'ExchangePlan', 'XDTOPackage',
  'WebService', 'HTTPService', 'WSReference', 'IntegrationService', 'EventSubscription', 'ScheduledJob',
  'SettingsStorage', 'FunctionalOption', 'FunctionalOptionsParameter', 'DefinedType', 'CommonCommand',
  'CommandGroup', 'Constant', 'CommonForm', 'Catalog', 'Document', 'DocumentJournal', 'Enum', 'Report',
  'DataProcessor', 'InformationRegister', 'AccumulationRegister', 'AccountingRegister', 'CalculationRegister',
  'ChartOfAccounts', 'ChartOfCharacteristicTypes', 'ChartOfCalculationTypes', 'BusinessProcess', 'Task',
  'ExternalDataSource', 'Sequence', 'DocumentNumerator',
]

const COMMON_MODULE_PURPOSES = new Set(['Patch', 'Customization', 'AddOn'])

function escapeXmlText(value) {
  return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function escapeXmlAttribute(value) {
  return escapeXmlText(value).replace(/"/g, '&quot;')
}

function formatRank(version) {
  const match = /^(\d+)\.(\d+)$/.exec(String(version))
  return match ? Number(match[1]) * 100 + Number(match[2]) : 0
}

function propertyXml(propertiesXml, tag) {
  const match = new RegExp(`<${tag}(?:\\s[^>]*)?>([\\s\\S]*?)<\\/${tag}>`).exec(propertiesXml)
  return match ? match[1] : ''
}

function findProperties(text) {
  const match = /<Configuration\b[^>]*>[\s\S]*?<Properties>([\s\S]*?)<\/Properties>/.exec(text)
  if (!match) throw new Error('В Configuration.xml не найден блок Configuration/Properties.')
  return match[1]
}

function prefixLines(lines) {
  return lines.join('\r\n')
}

/**
 * Validate an identifier accepted by 1C metadata names.
 * @param {string} value - candidate name.
 * @param {string} label - human-readable parameter name for the error.
 */
export function validateMetadataName(value, label = 'Имя') {
  if (typeof value !== 'string' || !/^[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]*$/u.test(value)) {
    throw new Error(
      `${label} «${String(value)}» недопустимо: используйте буквы, цифры и подчёркивание, ` +
      'первый символ не должен быть цифрой.',
    )
  }
}

/**
 * Read the fields of an extension source tree needed for local edits.
 * @param {string} sourceDir - directory with Configuration.xml.
 * @returns {object} parsed extension metadata and raw text.
 */
export function readExtensionSource(sourceDir) {
  const configPath = path.join(sourceDir, 'Configuration.xml')
  if (!isFile(configPath)) {
    throw new Error(`В каталоге "${sourceDir}" нет Configuration.xml — это не исходники расширения 1С.`)
  }
  const text = stripBom(readFileSync(configPath, 'utf8'))
  if (!/<Configuration\b[^>]*>/.test(text)) {
    throw new Error('Configuration.xml не содержит корневой объект Configuration.')
  }
  const openTag = /<MetaDataObject\b[^>]*>/.exec(text)?.[0]
  if (!openTag) throw new Error('Не удалось разобрать заголовок Configuration.xml.')
  const formatMatch = /\bversion="([^"]+)"/.exec(openTag)
  const properties = findProperties(text)
  const name = decodeXmlText(propertyXml(properties, 'Name').trim())
  if (!name) throw new Error('В Configuration.xml не указано имя расширения.')
  const namePrefix = decodeXmlText(propertyXml(properties, 'NamePrefix').trim())
  const purpose = decodeXmlText(propertyXml(properties, 'ConfigurationExtensionPurpose').trim())
  const version = decodeXmlText(propertyXml(properties, 'Version').trim())
  const languageCode = /<v8:lang>([^<]+)<\/v8:lang>/.exec(properties)?.[1]?.trim() || 'ru'
  return {
    configPath,
    text,
    rootOpenTag: openTag,
    formatVersion: formatMatch?.[1] || '2.17',
    name,
    namePrefix,
    purpose,
    version,
    languageCode,
  }
}

function xmlDeclaration() {
  return '<?xml version="1.0" encoding="UTF-8"?>'
}

function localString(tag, value, languageCode) {
  if (value === undefined || value === null || value === '') return `<${tag}/>`
  return `<${tag}><v8:item><v8:lang>${escapeXmlText(languageCode)}</v8:lang>` +
    `<v8:content>${escapeXmlText(value)}</v8:content></v8:item></${tag}>`
}

/**
 * Build Configuration.xml for a brand-new empty extension.
 * The scaffold intentionally does not adopt the base configuration's language:
 * a language-less extension still applies cleanly, and this avoids dangling
 * ExtendedConfigurationObject UUIDs when the base was dumped beforehand.
 * @param {object} baseInfo - result of readConfigurationInfo.
 * @param {object} options - name, synonym, prefix, purpose, version, vendor, comment.
 * @returns {string} Configuration.xml text.
 */
export function buildExtensionConfigurationXml(baseInfo, options) {
  const {
    name, synonym = name, prefix = `${name}_`, purpose = 'Customization',
    version = '', vendor = '', comment = '',
  } = options
  validateMetadataName(name, 'Имя расширения')
  validateMetadataName(prefix, 'Префикс имён')
  if (!COMMON_MODULE_PURPOSES.has(purpose)) {
    throw new Error('Назначение расширения должно быть Patch, Customization или AddOn.')
  }
  const languageCode = baseInfo.languageCode || 'ru'
  const rank = formatRank(baseInfo.formatVersion)
  const compat = baseInfo.compatibilityMode || 'Version8_3_24'
  const iface = baseInfo.interfaceCompatibilityMode || 'Taxi'
  const scriptVariant = baseInfo.scriptVariant || 'Russian'
  const captions = rank >= 221 ? ['<Caption/>', '<ShortCaption/>'] : []
  const contained = CONTAINED_CLASS_IDS.flatMap(classId => [
    '<xr:ContainedObject>',
    `<xr:ClassId>${classId}</xr:ClassId>`,
    `<xr:ObjectId>${randomUUID()}</xr:ObjectId>`,
    '</xr:ContainedObject>',
  ])
  const lines = [
    xmlDeclaration(),
    baseInfo.rootOpenTag,
    `<Configuration uuid="${randomUUID()}">`,
    '<InternalInfo>', ...contained, '</InternalInfo>',
    '<Properties>',
    '<ObjectBelonging>Adopted</ObjectBelonging>',
    `<Name>${escapeXmlText(name)}</Name>`,
    localString('Synonym', synonym, languageCode),
    comment ? `<Comment>${escapeXmlText(comment)}</Comment>` : '<Comment/>',
    `<ConfigurationExtensionPurpose>${purpose}</ConfigurationExtensionPurpose>`,
    '<KeepMappingToExtendedConfigurationObjectsByIDs>true</KeepMappingToExtendedConfigurationObjectsByIDs>',
    `<NamePrefix>${escapeXmlText(prefix)}</NamePrefix>`,
    `<ConfigurationExtensionCompatibilityMode>${escapeXmlText(compat)}</ConfigurationExtensionCompatibilityMode>`,
    '<DefaultRunMode>ManagedApplication</DefaultRunMode>',
    '<UsePurposes><v8:Value xsi:type="app:ApplicationUsePurpose">PlatformApplication</v8:Value></UsePurposes>',
    `<ScriptVariant>${escapeXmlText(scriptVariant)}</ScriptVariant>`,
    '<DefaultRoles/>',
    vendor ? `<Vendor>${escapeXmlText(vendor)}</Vendor>` : '<Vendor/>',
    version ? `<Version>${escapeXmlText(version)}</Version>` : '<Version/>',
    ...captions,
    '<BriefInformation/>',
    '<DetailedInformation/>',
    '<Copyright/>',
    '<VendorInformationAddress/>',
    '<ConfigurationInformationAddress/>',
    `<InterfaceCompatibilityMode>${escapeXmlText(iface)}</InterfaceCompatibilityMode>`,
    '</Properties>',
    '<ChildObjects/>',
    '</Configuration>',
    '</MetaDataObject>',
  ]
  return prefixLines(lines)
}

function writeXmlFile(file, text, bom = true) {
  mkdirSync(path.dirname(file), { recursive: true })
  const normalized = text.replace(/\r?\n/g, '\r\n').replace(/\s+$/, '')
  writeFileSync(file, `${bom ? '\uFEFF' : ''}${normalized}\r\n`, 'utf8')
}

function writeTextFile(file, text, bom = true) {
  mkdirSync(path.dirname(file), { recursive: true })
  const normalized = text.replace(/\r?\n/g, '\r\n')
  writeFileSync(file, `${bom ? '\uFEFF' : ''}${normalized}${normalized.endsWith('\r\n') ? '' : '\r\n'}`, 'utf8')
}

/**
 * Create the source directory for a new empty extension. Refuses to overwrite.
 * @param {string} outputDir - absolute target directory.
 * @param {object} baseInfo - configuration info.
 * @param {object} options - scaffold options.
 * @returns {{file: string, files: string[]}} created files.
 */
export function createExtensionScaffold(outputDir, baseInfo, options) {
  if (existsSync(outputDir)) {
    if (!isDirectory(outputDir)) throw new Error(`Путь "${outputDir}" занят файлом; выберите другой каталог для исходников.`)
    if (readdirSync(outputDir).length > 0) {
      throw new Error(`Каталог "${outputDir}" уже не пуст. Выберите новый каталог или удалите старое содержимое.`)
    }
  }
  mkdirSync(outputDir, { recursive: true })
  const configPath = path.join(outputDir, 'Configuration.xml')
  writeXmlFile(configPath, buildExtensionConfigurationXml(baseInfo, options))
  return { file: configPath, files: [configPath] }
}

function containsChildObject(text, type, name) {
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return new RegExp(`<${type}>\\s*${escaped}\\s*</${type}>`).test(text)
}

/**
 * Insert a direct child object into Configuration.xml in the correct type order.
 * @param {string} text - Configuration.xml text.
 * @param {string} type - metadata type, e.g. CommonModule.
 * @param {string} name - object name.
 * @returns {{text: string, changed: boolean}} updated XML.
 */
export function insertChildObject(text, type, name) {
  if (containsChildObject(text, type, name)) return { text, changed: false }
  const rank = CHILD_OBJECT_ORDER.indexOf(type)
  if (rank < 0) throw new Error(`Неизвестный тип объекта метаданных: ${type}.`)

  const selfClosing = /<ChildObjects\s*\/>/.exec(text)
  if (selfClosing) {
    const replacement = `<ChildObjects>\r\n\t\t\t<${type}>${escapeXmlText(name)}</${type}>\r\n\t\t</ChildObjects>`
    return { text: text.slice(0, selfClosing.index) + replacement + text.slice(selfClosing.index + selfClosing[0].length), changed: true }
  }
  const blockMatch = /<ChildObjects>([\s\S]*?)<\/ChildObjects>/.exec(text)
  if (!blockMatch) throw new Error('В Configuration.xml не найден блок ChildObjects.')
  const block = blockMatch[1]
  let insertionAt = -1
  for (const successor of CHILD_OBJECT_ORDER.slice(rank + 1)) {
    const found = new RegExp(`<${successor}\\b`).exec(block)
    if (found && (insertionAt < 0 || found.index < insertionAt)) insertionAt = found.index
  }
  const blockStart = blockMatch.index + '<ChildObjects>'.length
  if (insertionAt < 0) {
    const closeIndex = blockMatch.index + blockMatch[0].lastIndexOf('</ChildObjects>')
    const before = text.slice(0, closeIndex).replace(/\s+$/, '')
    const updatedBlock = text.slice(blockStart, closeIndex)
    const indent = /\n([\t ]*)[^\n]*$/.exec(updatedBlock)?.[1] || '\t\t\t'
    const insertion = `\r\n${indent}<${type}>${escapeXmlText(name)}</${type}>\r\n\t\t`
    return { text: before + insertion + text.slice(closeIndex), changed: true }
  }
  const absolute = blockStart + insertionAt
  const lineStart = text.lastIndexOf('\n', absolute - 1) + 1
  const indent = text.slice(lineStart, absolute).match(/^[\t ]*/)?.[0] || '\t\t\t'
  const insertion = `<${type}>${escapeXmlText(name)}</${type}>\r\n${indent}`
  return { text: text.slice(0, lineStart) + insertion + text.slice(lineStart), changed: true }
}

function parseBoolean(value, fallback) {
  return typeof value === 'boolean' ? value : fallback
}

/**
 * Add a native (own) common module to an extension source tree.
 * Only local files are changed; reflect the changes with onec_extension_load.
 * @param {string} sourceDir - extension source directory.
 * @param {object} options - name, synonym, flags, code.
 * @returns {object} created file paths and flags.
 */
export function addCommonModuleToSource(sourceDir, options) {
  const parsed = readExtensionSource(sourceDir)
  const name = options.name
  validateMetadataName(name, 'Имя общего модуля')
  if (parsed.namePrefix && !name.startsWith(parsed.namePrefix)) {
    throw new Error(
      `Имя общего модуля должно начинаться с префикса расширения «${parsed.namePrefix}»: ` +
      `например, ${parsed.namePrefix}МойМодуль.`,
    )
  }
  if (containsChildObject(parsed.text, 'CommonModule', name)) {
    throw new Error(`Общий модуль «${name}» уже включён в Configuration.xml.`)
  }
  const moduleFile = path.join(sourceDir, 'CommonModules', name, 'Ext', 'Module.bsl')
  const metadataFile = path.join(sourceDir, 'CommonModules', `${name}.xml`)
  if (existsSync(metadataFile) || existsSync(moduleFile)) {
    throw new Error(`Файлы общего модуля «${name}» уже существуют в каталоге исходников.`)
  }
  const flags = {
    global: parseBoolean(options.global, false),
    client: parseBoolean(options.client, false),
    server: parseBoolean(options.server, true),
    externalConnection: parseBoolean(options.externalConnection, false),
    clientOrdinaryApplication: parseBoolean(options.clientOrdinaryApplication, false),
    serverCall: parseBoolean(options.serverCall, false),
    privileged: parseBoolean(options.privileged, false),
  }
  if (!flags.client && !flags.server && !flags.externalConnection && !flags.clientOrdinaryApplication) {
    throw new Error('У общего модуля должен быть включён хотя бы один контекст: Сервер, Клиент, Внешнее соединение или Обычное приложение.')
  }
  if (flags.serverCall && !flags.server) {
    throw new Error('Флаг «Вызов сервера» (serverCall) имеет смысл только вместе с серверным модулем (server: true).')
  }
  const languageCode = options.languageCode || parsed.languageCode || 'ru'
  const synonym = options.synonym === undefined ? '' : options.synonym
  const xml = prefixLines([
    xmlDeclaration(),
    parsed.rootOpenTag,
    `<CommonModule uuid="${randomUUID()}">`,
    '<Properties>',
    `<Name>${escapeXmlText(name)}</Name>`,
    localString('Synonym', synonym, languageCode),
    '<Comment/>',
    `<Global>${flags.global}</Global>`,
    `<ClientManagedApplication>${flags.client}</ClientManagedApplication>`,
    `<Server>${flags.server}</Server>`,
    `<ExternalConnection>${flags.externalConnection}</ExternalConnection>`,
    `<ClientOrdinaryApplication>${flags.clientOrdinaryApplication}</ClientOrdinaryApplication>`,
    `<ServerCall>${flags.serverCall}</ServerCall>`,
    `<Privileged>${flags.privileged}</Privileged>`,
    '<ReturnValuesReuse>DontUse</ReturnValuesReuse>',
    '</Properties>',
    '</CommonModule>',
    '</MetaDataObject>',
  ])
  writeXmlFile(metadataFile, xml)
  const defaultCode = `// Общий модуль расширения ${parsed.name}.\n// Добавлен через плагин DSH «Конфигуратор 1С».\n`
  writeTextFile(moduleFile, typeof options.code === 'string' && options.code !== '' ? options.code : defaultCode)
  const updated = insertChildObject(parsed.text, 'CommonModule', name)
  if (!updated.changed) throw new Error(`Не удалось добавить общий модуль «${name}» в ChildObjects.`)
  writeXmlFile(parsed.configPath, updated.text)
  return { metadataFile, moduleFile, configPath: parsed.configPath, flags }
}

/**
 * Build an adopted common-module metadata file from the matching object in
 * the base-configuration dump.
 * @param {string} sourceDir - extension source directory.
 * @param {string} moduleName - name of an existing base common module.
 * @param {string} baseObjectXml - raw CommonModules/<name>.xml from the base.
 * @param {string} baseSource - original base module text (may be empty).
 * @returns {object} created paths and base UUID.
 */
export function adoptCommonModuleInSource(sourceDir, moduleName, baseObjectXml, baseSource) {
  const parsed = readExtensionSource(sourceDir)
  validateMetadataName(moduleName, 'Имя общего модуля')
  const baseXml = stripBom(baseObjectXml)
  const baseUuid = /<CommonModule\b[^>]*\buuid="([^"]+)"/.exec(baseXml)?.[1]
  if (!baseUuid) {
    throw new Error(`В выгрузке основного модуля «${moduleName}» не найден UUID.`)
  }
  if (containsChildObject(parsed.text, 'CommonModule', moduleName)) {
    throw new Error(`Общий модуль «${moduleName}» уже включён в расширение.`)
  }
  const metadataFile = path.join(sourceDir, 'CommonModules', `${moduleName}.xml`)
  const moduleFile = path.join(sourceDir, 'CommonModules', moduleName, 'Ext', 'Module.bsl')
  if (existsSync(metadataFile) || existsSync(moduleFile)) {
    throw new Error(`Файлы общего модуля «${moduleName}» уже существуют в каталоге исходников.`)
  }
  const state = formatRank(parsed.formatVersion) >= 219
    ? ['<InternalInfo>', '<xr:PropertyState>', '<xr:Property>Module</xr:Property>', '<xr:State>Extended</xr:State>', '</xr:PropertyState>', '</InternalInfo>']
    : []
  const xml = prefixLines([
    xmlDeclaration(),
    parsed.rootOpenTag,
    `<CommonModule uuid="${randomUUID()}">`,
    ...state,
    '<Properties>',
    '<ObjectBelonging>Adopted</ObjectBelonging>',
    `<Name>${escapeXmlText(moduleName)}</Name>`,
    '<Comment/>',
    `<ExtendedConfigurationObject>${escapeXmlText(baseUuid)}</ExtendedConfigurationObject>`,
    '</Properties>',
    '</CommonModule>',
    '</MetaDataObject>',
  ])
  writeXmlFile(metadataFile, xml)
  const placeholder = [
    `// Модуль расширения общего модуля «${moduleName}».`,
    '// Добавьте сюда методы с декораторами &Перед / &После / &Вместо / &ИзменениеИКонтроль.',
    '',
  ].join('\n')
  writeTextFile(moduleFile, placeholder)
  const updated = insertChildObject(parsed.text, 'CommonModule', moduleName)
  if (!updated.changed) throw new Error(`Не удалось добавить общий модуль «${moduleName}» в ChildObjects.`)
  writeXmlFile(parsed.configPath, updated.text)
  return { metadataFile, moduleFile, configPath: parsed.configPath, baseUuid, baseSource: baseSource || '' }
}

/**
 * Pull declaration headers of procedures and functions out of a BSL module.
 * It is a heuristic helper for showing the developer what can be intercepted.
 * @param {string} source - BSL source.
 * @returns {Array<{name: string, kind: string, signature: string}>}
 */
export function extractMethodSignatures(source) {
  const text = stripBom(source || '')
  const lines = text.split(/\r?\n/)
  const methods = []
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]
    if (/^\s*\/\//.test(line)) continue
    const start = /^\s*(Процедура|Функция|Procedure|Function)\s+([A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]*)\s*\(/.exec(line)
    if (!start) continue
    let signature = line.trim()
    let balance = (line.match(/\(/g) || []).length - (line.match(/\)/g) || []).length
    let cursor = index
    while (balance > 0 && cursor + 1 < lines.length) {
      cursor += 1
      signature += ` ${lines[cursor].trim()}`
      balance += (lines[cursor].match(/\(/g) || []).length - (lines[cursor].match(/\)/g) || []).length
    }
    methods.push({ kind: start[1], name: start[2], signature: signature.replace(/\s+/g, ' ') })
    index = cursor
  }
  return methods
}

/** Count files and total bytes in a directory. */
export function directoryStats(directory) {
  let files = 0
  let bytes = 0
  const walk = dir => {
    let entries
    try { entries = readdirSync(dir, { withFileTypes: true }) } catch { return }
    for (const entry of entries) {
      const full = path.join(dir, entry.name)
      if (entry.isDirectory()) walk(full)
      else if (entry.isFile()) {
        files += 1
        try { bytes += statSync(full).size } catch { /* file vanished */ }
      }
    }
  }
  walk(directory)
  return { files, bytes }
}

export { formatRank }
