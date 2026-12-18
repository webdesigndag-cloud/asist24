/**
 * Host half of "Branches and commits": one authenticated, read-only route
 * that the browser page calls for workspace repositories, branches, and
 * commit diffs.
 */

import {
  GitReviewError,
  discoverProjects,
  readCommit,
  readCommits,
  readOverview,
} from './git-data.js'

/** Exact HTTP path the Client page reads; it needs the ordinary DSH browser session. */
export const ROUTE_PATH = '/local-git-review'

export const inject = ['webServer', 'workspaceRegistry']

/**
 * @param {number} status - HTTP status.
 * @param {object} body - JSON body.
 * @returns {Response} JSON response with no caching.
 */
function json(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
    },
  })
}

/**
 * Build the answer for one page request.
 * @param {object} ctx - Host plugin context.
 * @param {Request} request - admitted browser request.
 * @returns {Promise<Response>} JSON answer.
 */
async function answer(ctx, request) {
  const url = new URL(request.url, 'http://localhost')
  const query = url.searchParams
  const action = query.get('action') ?? 'overview'

  /** @returns {Array<{id: string, title: string, path: string}>} */
  const workspaces = () => ctx.workspaceRegistry.list().map(workspace => ({
    id: workspace.id, title: workspace.title, path: workspace.path,
  }))

  try {
    if (action === 'overview') {
      return json(200, { ok: true, data: await readOverview(workspaces()) })
    }

    if (action === 'commits' || action === 'commit') {
      const projectId = query.get('project') ?? ''
      const { projects } = await discoverProjects(workspaces())
      const project = projects.find(candidate => candidate.id === projectId)
      if (project === undefined) {
        throw new GitReviewError('project-not-found', 'This project is not among the current workspace repositories.', 404)
      }
      if (action === 'commits') {
        const ref = query.get('ref') ?? ''
        const rawLimit = Number(query.get('limit') ?? 100)
        const rawSkip = Number(query.get('skip') ?? 0)
        const limit = Number.isFinite(rawLimit) ? Math.trunc(rawLimit) : 100
        const skip = Number.isFinite(rawSkip) ? Math.trunc(rawSkip) : 0
        const data = await readCommits(project.path, ref, { limit, skip })
        return json(200, { ok: true, data: { projectId: project.id, ...data } })
      }
      const data = await readCommit(project.path, query.get('hash') ?? '')
      return json(200, { ok: true, data: { projectId: project.id, ...data } })
    }

    throw new GitReviewError('unknown-action', 'Unknown action.', 400)
  } catch (error) {
    if (error instanceof GitReviewError) {
      return json(error.status ?? 400, { ok: false, error: { code: error.code, message: error.message } })
    }
    console.warn('[local-git-review] request failed:', error)
    return json(500, {
      ok: false,
      error: { code: 'internal', message: error instanceof Error ? error.message : String(error) },
    })
  }
}

/**
 * @param {object} ctx - Host plugin context.
 */
export function apply(ctx) {
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: ROUTE_PATH,
    resource: request => answer(ctx, request),
  }), 'local-git-review: HTTP route')
}
