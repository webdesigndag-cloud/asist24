/**
 * Read-only Git data for the "Branches and commits" review page.
 *
 * Repositories come only from the directories of registered DSH workspaces
 * (and, for a workspace that is not itself a Git checkout, its first two
 * levels of ordinary subdirectories). The browser never names a filesystem
 * path: it names one of the discovered project ids, and every Git read is
 * made against that project's already-known root.
 */

import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import fs from 'node:fs'
import path from 'node:path'

const execFileAsync = promisify(execFile)

const GIT_TIMEOUT_MS = 20_000
const DIFF_TIMEOUT_MS = 30_000
const MAX_BUFFER = 32 * 1024 * 1024
const PATCH_LIMIT = 1_200_000
const MAX_COMMITS_PER_REQUEST = 2000
const NESTED_DEPTH = 2
const NESTED_DIRECTORY_BUDGET = 240

/**
 * A failure the HTTP layer should report as a structured, expected answer.
 */
export class GitReviewError extends Error {
  /**
   * @param {string} code - machine-readable failure code.
   * @param {string} message - human-readable explanation.
   * @param {number} [status] - HTTP status for the response.
   */
  constructor(code, message, status = 400) {
    super(message)
    this.name = 'GitReviewError'
    this.code = code
    this.status = status
  }
}

const GIT_ENV = { ...process.env }
for (const name of [
  'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_OBJECT_DIRECTORY',
  'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE', 'GIT_CEILING_DIRECTORIES', 'GIT_PREFIX',
]) delete GIT_ENV[name]
GIT_ENV.GIT_TERMINAL_PROMPT = '0'
GIT_ENV.GIT_OPTIONAL_LOCKS = '0'
GIT_ENV.LC_ALL = 'C'

/** Directories that never hold a project of their own and can be very large. */
const NESTED_SKIP = new Set([
  'node_modules', '.venv', 'venv', '__pycache__', 'android-sdk', 'chrome-cdp-profile',
  '.cache', '.gradle', '.idea', '.vs', '.git', 'obj', 'bin', 'dist', 'build', 'target',
])

/**
 * Run one Git command inside a repository root.
 * @param {string} cwd - repository directory (already discovered, never a browser value).
 * @param {string[]} args - argument vector; no shell is involved.
 * @param {{timeout?: number, maxBuffer?: number}} [options] - process limits.
 * @returns {Promise<string>} standard output.
 */
async function runGit(cwd, args, options = {}) {
  const timeout = options.timeout ?? GIT_TIMEOUT_MS
  const maxBuffer = options.maxBuffer ?? MAX_BUFFER
  try {
    const { stdout } = await execFileAsync(
      'git',
      ['-C', cwd, '-c', 'core.quotePath=false', ...args],
      { encoding: 'utf8', windowsHide: true, timeout, maxBuffer, env: GIT_ENV },
    )
    return stdout
  } catch (error) {
    if (error && error.code === 'ENOENT') {
      throw new GitReviewError('git-missing', 'Git is not installed or is not on PATH.', 503)
    }
    if (error && error.code === 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER') {
      throw new GitReviewError('git-too-large', 'The Git output is too large to read.', 413)
    }
    if (error && error.killed) {
      throw new GitReviewError('git-timeout', `Git did not finish within ${Math.round(timeout / 1000)} s.`, 504)
    }
    const stderr = typeof error?.stderr === 'string' ? error.stderr.trim() : ''
    const message = stderr || (error instanceof Error ? error.message : String(error)) || 'Git failed.'
    throw new GitReviewError('git-failed', message.split(/\r?\n/).slice(0, 4).join(' '), 500)
  }
}

function isDirectory(target) {
  try { return fs.statSync(target).isDirectory() } catch { return false }
}

async function findToplevel(directory) {
  try {
    const out = await runGit(directory, ['rev-parse', '--show-toplevel'])
    const top = out.trim()
    return top === '' ? null : top
  } catch (error) {
    if (error instanceof GitReviewError && (error.code === 'git-missing' || error.code === 'git-timeout')) throw error
    return null
  }
}

/**
 * Look for Git checkouts a bounded distance below a workspace that is not
 * itself a checkout. Hidden directories are skipped. The budget keeps a big
 * workspace (an SDK, a downloads folder, a home directory) from stalling the
 * page.
 * @param {string} root - workspace directory.
 * @returns {string[]} relative paths using forward slashes.
 */
function findNestedRepositories(root) {
  const found = []
  let budget = NESTED_DIRECTORY_BUDGET
  const visit = (directory, relative, depth) => {
    if (budget <= 0) return
    let entries
    try { entries = fs.readdirSync(directory, { withFileTypes: true }) } catch { return }
    entries.sort((left, right) => left.name.localeCompare(right.name))
    for (const entry of entries) {
      if (budget <= 0) break
      if (!entry.isDirectory()) continue
      if (entry.name.startsWith('.') || NESTED_SKIP.has(entry.name)) continue
      budget -= 1
      const full = path.join(directory, entry.name)
      const childRelative = relative === '' ? entry.name : `${relative}/${entry.name}`
      if (fs.existsSync(path.join(full, '.git'))) {
        found.push(childRelative)
        continue
      }
      if (depth < NESTED_DEPTH) visit(full, childRelative, depth + 1)
    }
  }
  visit(root, '', 1)
  return found
}

/**
 * Turn the registered workspaces into the set of repositories the page may read.
 * @param {Array<{id: string, title: string, path: string}>} workspaces - current workspace registry rows.
 * @returns {Promise<{projects: Array, skipped: Array}>} projects in workspace order, plus non-Git workspaces.
 */
export async function discoverProjects(workspaces) {
  const projects = []
  const skipped = []
  const seenRoots = new Set()
  for (const workspace of workspaces) {
    const title = workspace.title || path.basename(workspace.path || '')
    if (typeof workspace.path !== 'string' || !isDirectory(workspace.path)) {
      skipped.push({ title, path: workspace.path ?? '', reason: 'missing' })
      continue
    }
    const top = await findToplevel(workspace.path)
    if (top !== null) {
      const key = path.resolve(top).toLowerCase()
      if (seenRoots.has(key)) continue
      seenRoots.add(key)
      projects.push({
        id: `w:${workspace.id}`,
        title,
        path: top,
        workspaceId: workspace.id,
        workspaceTitle: workspace.title,
        nested: false,
      })
      continue
    }
    const nested = findNestedRepositories(workspace.path)
    let added = 0
    for (const relative of nested) {
      const full = path.join(workspace.path, ...relative.split('/'))
      const key = path.resolve(full).toLowerCase()
      if (seenRoots.has(key)) continue
      seenRoots.add(key)
      added += 1
      projects.push({
        id: `w:${workspace.id}/${relative}`,
        title: `${title} / ${relative}`,
        path: full,
        workspaceId: workspace.id,
        workspaceTitle: workspace.title,
        nested: true,
      })
    }
    if (added === 0) skipped.push({ title, path: workspace.path, reason: 'not-git' })
  }
  return { projects, skipped }
}

const BRANCH_FORMAT = [
  '%(refname)',
  '%(objectname)',
  '%(objecttype)',
  '%(symref)',
  '%(committerdate:iso-strict)',
  '%(committerdate:unix)',
  '%(authorname)',
  '%(subject)',
  '%(upstream)',
  '%(HEAD)',
].join('%00')

function upstreamDisplayName(fullRef) {
  if (!fullRef) return null
  if (fullRef.startsWith('refs/remotes/')) return fullRef.slice('refs/remotes/'.length)
  if (fullRef.startsWith('refs/heads/')) return fullRef.slice('refs/heads/'.length)
  return fullRef
}

async function readBranches(root) {
  const raw = await runGit(root, [
    'for-each-ref', '--sort=-committerdate', `--format=${BRANCH_FORMAT}`, 'refs/heads', 'refs/remotes',
  ])
  const branches = []
  for (const line of raw.split('\n')) {
    if (line === '') continue
    const fields = line.split('\0')
    if (fields.length < 10) continue
    const [refname, hash, objectType, symref, date, dateUnix, author, subject, upstream, headMark] = fields
    if (!refname || !hash || objectType !== 'commit') continue
    let kind = null
    let name = ''
    if (refname.startsWith('refs/heads/')) {
      kind = 'local'
      name = refname.slice('refs/heads/'.length)
    } else if (refname.startsWith('refs/remotes/')) {
      if (symref || refname.endsWith('/HEAD')) continue
      kind = 'remote'
      name = refname.slice('refs/remotes/'.length)
    }
    if (kind === null) continue
    branches.push({
      ref: refname,
      name,
      kind,
      current: kind === 'local' && headMark === '*',
      hash,
      shortHash: hash.slice(0, 7),
      subject: subject || '',
      author: author || '',
      date: date || '',
      dateUnix: Number.isFinite(Number(dateUnix)) ? Number(dateUnix) : 0,
      upstream: upstreamDisplayName(upstream),
      ahead: null,
      behind: null,
      _upstreamRef: upstream || '',
    })
  }
  // An upstream may be a local branch too: compare each local branch with it.
  await Promise.all(branches.map(async (branch) => {
    if (branch.kind !== 'local' || branch._upstreamRef === '') return
    try {
      const counts = await runGit(root, [
        'rev-list', '--left-right', '--count', `${branch.ref}...${branch._upstreamRef}`,
      ])
      const [ahead, behind] = counts.trim().split(/\s+/).map(Number)
      if (Number.isFinite(ahead) && Number.isFinite(behind)) {
        branch.ahead = ahead
        branch.behind = behind
      }
    } catch { /* an upstream that no longer exists just leaves the counts unknown */ }
  }))
  for (const branch of branches) delete branch._upstreamRef
  return branches
}

async function readHead(root) {
  let branch = null
  try { branch = (await runGit(root, ['symbolic-ref', '--quiet', '--short', 'HEAD'])).trim() || null } catch { /* detached or unborn */ }
  if (branch !== null) return { branch, detached: null }
  try {
    return { branch: null, detached: (await runGit(root, ['rev-parse', '--short', 'HEAD'])).trim() || null }
  } catch {
    return { branch: null, detached: null }
  }
}

async function readDirtyCount(root) {
  try {
    const raw = await runGit(root, ['status', '--porcelain=v1', '--untracked-files=normal'])
    return raw.split('\n').reduce((count, line) => count + (line.trim() === '' ? 0 : 1), 0)
  } catch { return null }
}

async function inspectProject(project) {
  const branches = await readBranches(project.path)
  const head = await readHead(project.path)
  const dirty = await readDirtyCount(project.path)
  return {
    ...project,
    branch: head.branch,
    detached: head.detached,
    dirty,
    branches,
    branchCount: branches.length,
    localBranchCount: branches.filter(branch => branch.kind === 'local').length,
    remoteBranchCount: branches.filter(branch => branch.kind === 'remote').length,
  }
}

/**
 * Read every project's branches and working-tree state.
 * @param {Array<{id: string, title: string, path: string}>} workspaces - current workspace registry rows.
 * @returns {Promise<{generatedAt: string, projects: Array, skipped: Array}>}
 */
export async function readOverview(workspaces) {
  const discovery = await discoverProjects(workspaces)
  const projects = []
  for (const project of discovery.projects) {
    try {
      projects.push(await inspectProject(project))
    } catch (error) {
      projects.push({
        ...project,
        branch: null,
        detached: null,
        dirty: null,
        branches: [],
        branchCount: 0,
        localBranchCount: 0,
        remoteBranchCount: 0,
        error: error instanceof Error ? error.message : String(error),
      })
    }
  }
  return { generatedAt: new Date().toISOString(), projects, skipped: discovery.skipped }
}

/**
 * Validate a full branch ref a browser sends back from the overview.
 * @param {unknown} ref - value of the query parameter.
 * @returns {string} the validated ref.
 */
export function validateBranchRef(ref) {
  if (typeof ref !== 'string' || ref.length === 0 || ref.length > 512) {
    throw new GitReviewError('bad-ref', 'A branch ref is required.', 400)
  }
  if (!/^refs\/(?:heads|remotes)\//.test(ref) || ref.includes('..') || /[\x00-\x20~^:?*[\\]/.test(ref) || ref.endsWith('/')) {
    throw new GitReviewError('bad-ref', 'The branch ref is not a valid full ref.', 400)
  }
  return ref
}

/**
 * List commits of one branch, newest first.
 * @param {string} root - repository root.
 * @param {string} ref - full branch ref.
 * @param {{limit?: number, skip?: number}} [options] - page window.
 * @returns {Promise<{ref: string, total: number, skip: number, commits: Array, hasMore: boolean}>}
 */
export async function readCommits(root, ref, options = {}) {
  const validRef = validateBranchRef(ref)
  const limit = Math.min(MAX_COMMITS_PER_REQUEST, Math.max(1, Number.isInteger(options.limit) ? options.limit : MAX_COMMITS_PER_REQUEST))
  const skip = Math.max(0, Number.isInteger(options.skip) ? options.skip : 0)
  let total = 0
  try {
    total = Number((await runGit(root, ['rev-list', '--count', validRef])).trim())
  } catch (error) {
    if (error instanceof GitReviewError) throw new GitReviewError('branch-not-found', `Cannot read ${validRef}: ${error.message}`, 404)
    throw error
  }
  if (!Number.isFinite(total)) total = 0
  const raw = await runGit(root, [
    'log', '-z', `--max-count=${limit}`, `--skip=${skip}`,
    '--format=%H%x1f%h%x1f%s%x1f%an%x1f%cI%x1f%P', validRef, '--',
  ])
  const commits = []
  for (const record of raw.split('\0')) {
    const line = record.replace(/^\n+/, '')
    if (line === '') continue
    const fields = line.split('\x1f')
    if (fields.length < 6) continue
    const [hash, shortHash, subject, author, date, parents] = fields
    commits.push({
      hash, shortHash, subject, author, date,
      parents: parents.split(' ').filter(Boolean),
    })
  }
  return { ref: validRef, total, skip, commits, hasMore: skip + commits.length < total }
}

function parseNumstat(raw) {
  const files = []
  for (const line of raw.split('\n')) {
    if (line.trim() === '') continue
    const fields = line.split('\t')
    if (fields.length < 3) continue
    const additions = fields[0] === '-' ? null : Number(fields[0])
    const deletions = fields[1] === '-' ? null : Number(fields[1])
    files.push({
      path: fields.slice(2).join('\t'),
      additions: Number.isFinite(additions) ? additions : null,
      deletions: Number.isFinite(deletions) ? deletions : null,
      binary: fields[0] === '-',
    })
  }
  return files
}

/**
 * Read one commit with its changed files and unified patch.
 * @param {string} root - repository root.
 * @param {string} hash - hexadecimal abbreviation or full object name from the browser.
 * @returns {Promise<object>} commit metadata, file statistics, and patch text.
 */
export async function readCommit(root, hash) {
  if (typeof hash !== 'string' || !/^[0-9a-fA-F]{4,64}$/.test(hash)) {
    throw new GitReviewError('bad-commit', 'A hexadecimal commit id is required.', 400)
  }
  let full
  try {
    full = (await runGit(root, ['rev-parse', '--verify', '--quiet', `${hash}^{commit}`])).trim()
  } catch {
    throw new GitReviewError('commit-not-found', 'This commit is not in the repository.', 404)
  }
  const rawMeta = await runGit(root, [
    'show', '-s', '--format=%H%x1f%h%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%cI%x1f%s%x1f%b', full,
  ])
  const fields = rawMeta.replace(/\n$/, '').split('\x1f')
  const [fullHash, shortHash, parentsField, authorName, authorEmail, authoredAt, committedAt, subject, ...bodyParts] = fields
  const parents = (parentsField || '').split(' ').filter(Boolean)
  const isMerge = parents.length > 1
  const body = bodyParts.join('\x1f').trimEnd()

  let files = []
  try {
    const numstat = isMerge
      ? await runGit(root, ['diff', '--numstat', '-M', '--no-color', parents[0], full])
      : await runGit(root, ['show', '--numstat', '-M', '--no-color', '--format=', '--no-ext-diff', full])
    files = parseNumstat(numstat)
  } catch { /* the patch below can still be useful if the file statistics failed */ }

  let patch = ''
  let patchTruncated = false
  let patchError = null
  try {
    const rawPatch = isMerge
      ? await runGit(root, [
        'diff', '--no-color', '--patch', '--find-renames', '--unified=3', '--no-ext-diff', '--no-textconv',
        parents[0], full,
      ], { timeout: DIFF_TIMEOUT_MS })
      : await runGit(root, [
        'show', '--no-color', '--format=', '--patch', '--find-renames', '--unified=3', '--no-ext-diff', '--no-textconv', full,
      ], { timeout: DIFF_TIMEOUT_MS })
    if (rawPatch.length > PATCH_LIMIT) {
      patch = rawPatch.slice(0, PATCH_LIMIT)
      const lastNewline = patch.lastIndexOf('\n')
      if (lastNewline > 0) patch = patch.slice(0, lastNewline + 1)
      patchTruncated = true
    } else {
      patch = rawPatch
    }
  } catch (error) {
    if (error instanceof GitReviewError && (error.code === 'git-too-large' || error.code === 'git-timeout')) {
      patchTruncated = true
      patchError = error.message
    } else {
      patchError = error instanceof Error ? error.message : String(error)
    }
  }

  const additions = files.reduce((sum, file) => sum + (file.additions ?? 0), 0)
  const deletions = files.reduce((sum, file) => sum + (file.deletions ?? 0), 0)
  return {
    hash: fullHash || full,
    shortHash: shortHash || full.slice(0, 7),
    parents,
    isMerge,
    authorName: authorName || '',
    authorEmail: authorEmail || '',
    authoredAt: authoredAt || '',
    committedAt: committedAt || '',
    subject: subject || '',
    body,
    files,
    additions,
    deletions,
    patch,
    patchTruncated,
    patchError,
  }
}
