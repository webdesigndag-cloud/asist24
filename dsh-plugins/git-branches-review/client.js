window.__ModuleLoader__.load({
  id: '@local/dsh-local-git-review',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useState, useEffect, useMemo, useCallback } = React

    const NS = 'localGitReview'
    const PANEL_ID = 'local-git-review'
    const API_PATH = '/local-git-review'
    const PAGE_SIZE = 100
    const MAX_LOADED = 2000

    const en = {
      'nav.label': 'Branches and commits',
      'page.title': 'Branches and commits',
      'page.subtitle': 'Local Git repositories',
      'page.refresh': 'Refresh',
      'page.searchBranches': 'Filter project branches…',
      'projects.title': 'Projects',
      'projects.branchCount': 'Branches: {count}',
      'projects.errorTitle': 'Could not read this project',
      'branches.title': 'Branches',
      'branches.local': 'Local',
      'branches.remote': 'Remote',
      'branches.remoteBadge': 'remote',
      'branches.current': 'current',
      'branches.currentGroup': 'Current branch',
      'branches.ahead': '{count} ahead',
      'branches.behind': '{count} behind',
      'branches.noMatch': 'No branches match.',
      'branches.empty': 'This repository has no branches yet.',
      'branches.detached': 'Detached HEAD at {hash}',
      'branches.dirty': '{count} changed files',
      'commits.title': 'Commits',
      'commits.total': 'Total: {count}',
      'commits.loading': 'Loading commits…',
      'commits.empty': 'This branch has no commits yet.',
      'commits.loadFailed': 'Could not load the commits',
      'commits.loadMore': 'Show more ({count} remaining)',
      'commits.capped': 'Showing the first {count} commits.',
      'commit.select': 'Select a commit to review its changes',
      'commit.selectHint': 'The commit list is on the left.',
      'commit.detailTitle': 'Commit',
      'commit.loading': 'Loading commit…',
      'commit.loadFailed': 'Could not load the commit',
      'commit.back': 'Back to commits',
      'commit.files': 'Files: {count}',
      'commit.noChanges': 'This commit has no changes.',
      'commit.merge': 'Merge commit: the diff is against the first parent.',
      'commit.patchTruncated': 'The patch is shortened: showing its first {size} KB.',
      'commit.patchFailed': 'Could not read the diff: {message}',
      'commit.binary': 'binary',
      'commit.fileAdded': 'added',
      'commit.fileDeleted': 'deleted',
      'commit.fileRenamed': 'renamed',
      'commit.fileMode': 'mode change',
      'commit.expandAll': 'Expand all',
      'commit.collapseAll': 'Collapse all',
      'common.loading': 'Loading…',
      'common.retry': 'Retry',
      'common.noProjects': 'No Git repositories found in your workspaces',
      'common.noProjectsHint': 'Add a workspace with a Git project, then refresh.',
      'common.overviewFailed': 'Could not read your workspaces',
      'common.projectFailed': 'Could not read this project: {message}',
      'common.skipped': 'Not Git: {names}',
      'common.updated': 'Updated {time}',
      'common.unknown': 'Unknown error',
    }

    const ru = {
      'nav.label': 'Ветки и коммиты',
      'page.title': 'Ветки и коммиты',
      'page.subtitle': 'Локальные Git-репозитории',
      'page.refresh': 'Обновить',
      'page.searchBranches': 'Фильтр веток проекта…',
      'projects.title': 'Проекты',
      'projects.branchCount': 'Веток: {count}',
      'projects.errorTitle': 'Не удалось прочитать проект',
      'branches.title': 'Ветки',
      'branches.local': 'Локальные',
      'branches.remote': 'Удалённые',
      'branches.remoteBadge': 'удалённая',
      'branches.current': 'текущая',
      'branches.currentGroup': 'Текущая ветка',
      'branches.ahead': 'Впереди: {count}',
      'branches.behind': 'Позади: {count}',
      'branches.noMatch': 'Ветки не найдены.',
      'branches.empty': 'В этом репозитории пока нет веток.',
      'branches.detached': 'Отсоединённый HEAD: {hash}',
      'branches.dirty': 'Изменено файлов: {count}',
      'commits.title': 'Коммиты',
      'commits.total': 'Всего: {count}',
      'commits.loading': 'Загружаем коммиты…',
      'commits.empty': 'В этой ветке пока нет коммитов.',
      'commits.loadFailed': 'Не удалось загрузить коммиты',
      'commits.loadMore': 'Показать ещё (осталось {count})',
      'commits.capped': 'Показаны первые {count} коммитов.',
      'commit.select': 'Выберите коммит, чтобы посмотреть изменения',
      'commit.selectHint': 'Список коммитов — слева.',
      'commit.detailTitle': 'Коммит',
      'commit.loading': 'Загружаем коммит…',
      'commit.loadFailed': 'Не удалось загрузить коммит',
      'commit.back': 'К коммитам',
      'commit.files': 'Файлов: {count}',
      'commit.noChanges': 'В этом коммите нет изменений.',
      'commit.merge': 'Коммит слияния: diff показан относительно первого родителя.',
      'commit.patchTruncated': 'Патч сокращён: показаны первые {size} КБ.',
      'commit.patchFailed': 'Не удалось прочитать diff: {message}',
      'commit.binary': 'двоичный',
      'commit.fileAdded': 'добавлен',
      'commit.fileDeleted': 'удалён',
      'commit.fileRenamed': 'переименован',
      'commit.fileMode': 'права доступа',
      'commit.expandAll': 'Развернуть все',
      'commit.collapseAll': 'Свернуть все',
      'common.loading': 'Загрузка…',
      'common.retry': 'Повторить',
      'common.noProjects': 'В рабочих областях не найдено Git-репозиториев',
      'common.noProjectsHint': 'Добавьте рабочую область с Git-проектом и нажмите «Обновить».',
      'common.overviewFailed': 'Не удалось прочитать рабочие области',
      'common.projectFailed': 'Не удалось прочитать проект: {message}',
      'common.skipped': 'Без Git: {names}',
      'common.updated': 'Обновлено: {time}',
      'common.unknown': 'Неизвестная ошибка',
    }

    const zh = {
      'nav.label': '分支与提交',
      'page.title': '分支与提交',
      'page.subtitle': '本地 Git 仓库',
      'page.refresh': '刷新',
      'page.searchBranches': '筛选项目分支…',
      'projects.title': '项目',
      'projects.branchCount': '分支：{count}',
      'projects.errorTitle': '无法读取此项目',
      'branches.title': '分支',
      'branches.local': '本地',
      'branches.remote': '远程',
      'branches.remoteBadge': '远程',
      'branches.current': '当前',
      'branches.currentGroup': '当前分支',
      'branches.ahead': '领先 {count}',
      'branches.behind': '落后 {count}',
      'branches.noMatch': '没有匹配的分支。',
      'branches.empty': '该仓库还没有分支。',
      'branches.detached': '分离的 HEAD：{hash}',
      'branches.dirty': '已更改文件：{count}',
      'commits.title': '提交',
      'commits.total': '共 {count} 个',
      'commits.loading': '正在加载提交…',
      'commits.empty': '该分支还没有提交。',
      'commits.loadFailed': '无法加载提交',
      'commits.loadMore': '显示更多（还剩 {count} 个）',
      'commits.capped': '仅显示前 {count} 个提交。',
      'commit.select': '选择一个提交以查看更改',
      'commit.selectHint': '提交列表在左侧。',
      'commit.detailTitle': '提交',
      'commit.loading': '正在加载提交…',
      'commit.loadFailed': '无法加载该提交',
      'commit.back': '返回提交列表',
      'commit.files': '文件：{count}',
      'commit.noChanges': '该提交没有更改。',
      'commit.merge': '合并提交：diff 相对于第一个父提交。',
      'commit.patchTruncated': '补丁已截断：仅显示前 {size} KB。',
      'commit.patchFailed': '无法读取 diff：{message}',
      'commit.binary': '二进制',
      'commit.fileAdded': '新增',
      'commit.fileDeleted': '已删除',
      'commit.fileRenamed': '重命名',
      'commit.fileMode': '模式变更',
      'commit.expandAll': '全部展开',
      'commit.collapseAll': '全部收起',
      'common.loading': '加载中…',
      'common.retry': '重试',
      'common.noProjects': '工作区中没有找到 Git 仓库',
      'common.noProjectsHint': '添加包含 Git 项目的工作区，然后点击“刷新”。',
      'common.overviewFailed': '无法读取工作区',
      'common.projectFailed': '无法读取此项目：{message}',
      'common.skipped': '非 Git：{names}',
      'common.updated': '更新时间：{time}',
      'common.unknown': '未知错误',
    }

    const STYLES = `
.lgr-root { container: lgr / inline-size; block-size: 100%; min-block-size: 0; color: var(--dsw-alias-label-primary); background: var(--dsw-alias-bg-base); font-size: var(--dsh-content-font-size-secondary, 13px); line-height: 20px; }
.lgr-root *, .lgr-root *::before, .lgr-root *::after { box-sizing: border-box; }
.lgr-root button { font: inherit; }
.lgr-root button:focus-visible, .lgr-root input:focus-visible { outline: 2px solid var(--dsw-alias-brand-primary); outline-offset: 1px; }
.lgr-page { display: grid; grid-template-columns: minmax(270px, 320px) minmax(0, 1fr); block-size: 100%; min-block-size: 0; }
.lgr-side { display: flex; flex-direction: column; min-inline-size: 0; min-block-size: 0; border-inline-end: 0.5px solid var(--dsw-alias-border-l1); }
.lgr-sideHead { display: flex; align-items: center; gap: 4px; padding: 14px 12px 10px 16px; }
.lgr-sideTitle { flex: 1; min-inline-size: 0; display: flex; flex-direction: column; gap: 1px; }
.lgr-title { margin: 0; font-size: 15px; line-height: 22px; font-weight: 600; }
.lgr-subtitle { margin: 0; color: var(--dsw-alias-label-secondary); font-size: 11.5px; line-height: 16px; }
.lgr-iconBtn { display: inline-flex; flex: none; align-items: center; justify-content: center; inline-size: 28px; block-size: 28px; padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--dsw-alias-label-secondary); cursor: pointer; }
.lgr-iconBtn:hover:not(:disabled) { background: var(--dsw-alias-bg-layer-2); color: var(--dsw-alias-label-primary); }
.lgr-iconBtn:disabled { opacity: 0.55; cursor: default; }
.lgr-spin { animation: lgr-spin 0.9s linear infinite; }
@keyframes lgr-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .lgr-spin { animation: none; } }
.lgr-search { padding: 2px 0 6px; }
.lgr-searchInput { inline-size: 100%; block-size: 32px; padding: 0 10px; border: 0.5px solid var(--dsw-alias-border-l1); border-radius: 8px; background: var(--dsw-alias-bg-layer-1); color: var(--dsw-alias-label-primary); font: inherit; line-height: 18px; }
.lgr-searchInput::placeholder { color: var(--dsw-alias-label-secondary); }
.lgr-searchInput:focus { outline: 2px solid var(--dsw-alias-brand-primary); outline-offset: -1px; border-color: transparent; }
.lgr-sideBody { flex: 1; min-block-size: 0; overflow-y: auto; padding: 0 8px 16px; }
.lgr-sectionTitle { display: flex; align-items: baseline; gap: 6px; margin: 10px 8px 4px; font-size: 12px; font-weight: 600; color: var(--dsw-alias-label-secondary); }
.lgr-sectionCount { font-weight: 400; opacity: 0.8; }
.lgr-project { display: flex; align-items: center; gap: 10px; inline-size: 100%; padding: 8px; border: 0; border-radius: 8px; background: transparent; color: inherit; text-align: left; cursor: pointer; }
.lgr-project:hover { background: var(--dsw-alias-bg-layer-1); }
.lgr-project[aria-pressed="true"] { background: var(--dsw-alias-bg-layer-2); }
.lgr-projectBody { display: flex; flex: 1; flex-direction: column; gap: 1px; min-inline-size: 0; }
.lgr-projectTitle { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lgr-projectPath { color: var(--dsw-alias-label-secondary); font-size: 11px; line-height: 16px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lgr-projectCount { flex: none; color: var(--dsw-alias-label-secondary); font-size: 11px; line-height: 16px; white-space: nowrap; }
.lgr-groupTitle { display: flex; align-items: baseline; gap: 6px; margin: 10px 8px 2px; font-size: 11px; font-weight: 600; color: var(--dsw-alias-label-secondary); }
.lgr-branch { display: flex; flex-direction: column; gap: 1px; inline-size: 100%; padding: 7px 8px; border: 0; border-radius: 8px; background: transparent; color: inherit; text-align: left; cursor: pointer; }
.lgr-branch:hover { background: var(--dsw-alias-bg-layer-1); }
.lgr-branch[aria-current="true"] { background: var(--dsw-alias-bg-layer-2); box-shadow: inset 2px 0 0 var(--dsw-alias-brand-primary); }
.lgr-branchTop { display: flex; align-items: center; gap: 6px; min-inline-size: 0; }
.lgr-branchName { flex: 1; min-inline-size: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--dsw-alias-label-primary); font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 12px; font-weight: 600; line-height: 18px; }
.lgr-branchDate { flex: none; color: var(--dsw-alias-label-secondary); font-size: 11px; }
.lgr-branchSubject { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--dsw-alias-label-secondary); font-size: 12px; line-height: 17px; }
.lgr-branchMeta { display: flex; align-items: center; flex-wrap: wrap; gap: 2px 6px; font-size: 11px; line-height: 15px; color: var(--dsw-alias-label-secondary); }
.lgr-badge { display: inline-flex; align-items: center; block-size: 17px; padding: 0 6px; border: 0.5px solid var(--dsw-alias-border-l2); border-radius: 999px; color: var(--dsw-alias-label-secondary); font-size: 10.5px; line-height: 15px; white-space: nowrap; }
.lgr-currentDot { flex: none; inline-size: 6px; block-size: 6px; border-radius: 50%; background: var(--dsw-alias-brand-primary); }
.lgr-trackChip { font-variant-numeric: tabular-nums; }
.lgr-sr { position: absolute; inline-size: 1px; block-size: 1px; margin: -1px; padding: 0; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
.lgr-errorBox { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; margin: 8px 8px 0; padding: 10px 12px; border: 0.5px solid var(--dsw-alias-border-l2); border-radius: 8px; background: var(--dsw-alias-bg-layer-1); }
.lgr-errorTitle { font-weight: 600; }
.lgr-errorText { color: var(--dsw-alias-label-secondary); font-size: 12px; overflow-wrap: anywhere; }
.lgr-button { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border: 0.5px solid var(--dsw-alias-border-l2); border-radius: 6px; background: var(--dsw-alias-bg-layer-2); color: var(--dsw-alias-label-primary); font-size: 12px; line-height: 18px; cursor: pointer; }
.lgr-button:hover { background: var(--dsw-alias-bg-overlay); }
.lgr-button:disabled { opacity: 0.55; cursor: default; }
.lgr-main { display: flex; flex-direction: column; min-inline-size: 0; min-block-size: 0; }
.lgr-mainHead { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; padding: 14px 20px 10px; border-block-end: 0.5px solid var(--dsw-alias-border-l1); }
.lgr-branchTitle { margin: 0; font-size: 17px; line-height: 24px; font-weight: 600; overflow-wrap: anywhere; font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; }
.lgr-mainHeadMeta { color: var(--dsw-alias-label-secondary); font-size: 12px; }
.lgr-mainHeadProject { margin-inline-start: auto; max-inline-size: 46%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--dsw-alias-label-secondary); font-size: 12px; }
.lgr-mainBody { flex: 1; min-block-size: 0; display: grid; grid-template-columns: minmax(260px, 340px) minmax(0, 1fr); overflow: hidden; }
.lgr-commits { display: flex; flex-direction: column; min-inline-size: 0; min-block-size: 0; border-inline-end: 0.5px solid var(--dsw-alias-border-l1); }
.lgr-commitsHead { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding: 10px 16px 4px; }
.lgr-commitsTitle { font-size: 12px; font-weight: 600; color: var(--dsw-alias-label-secondary); }
.lgr-commitsTotal { color: var(--dsw-alias-label-secondary); font-size: 11.5px; }
.lgr-commitsBody { flex: 1; min-block-size: 0; overflow-y: auto; padding: 0 8px 16px; }
.lgr-commit { display: flex; flex-direction: column; gap: 3px; inline-size: 100%; padding: 8px 10px; border: 0; border-radius: 8px; background: transparent; color: inherit; text-align: left; cursor: pointer; }
.lgr-commit:hover { background: var(--dsw-alias-bg-layer-1); }
.lgr-commit[aria-current="true"] { background: var(--dsw-alias-bg-layer-2); box-shadow: inset 2px 0 0 var(--dsw-alias-brand-primary); }
.lgr-commitSubject { font-weight: 500; line-height: 19px; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere; }
.lgr-commitMeta { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 6px; color: var(--dsw-alias-label-secondary); font-size: 11px; line-height: 16px; }
.lgr-shortHash { font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 11px; }
.lgr-detail { min-inline-size: 0; min-block-size: 0; overflow-y: auto; padding: 16px 20px 28px; }
.lgr-detailContent { display: flex; flex-direction: column; gap: 10px; min-inline-size: 0; }
.lgr-commitTitle { margin: 0; font-size: 17px; line-height: 24px; font-weight: 600; overflow-wrap: anywhere; }
.lgr-detailMeta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; color: var(--dsw-alias-label-secondary); font-size: 12px; }
.lgr-hash { font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 11.5px; padding: 1px 6px; border-radius: 5px; background: var(--dsw-alias-bg-layer-2); color: var(--dsw-alias-label-primary); }
.lgr-commitBody { margin: 0; padding: 10px 12px; border-radius: 8px; background: var(--dsw-alias-bg-layer-1); white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; font-size: 12.5px; line-height: 18px; color: var(--dsw-alias-label-secondary); max-block-size: 220px; overflow: auto; }
.lgr-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; color: var(--dsw-alias-label-secondary); font-size: 12px; }
.lgr-addText { color: var(--dsw-alias-state-success-primary); }
.lgr-delText { color: var(--dsw-alias-state-error-primary); }
.lgr-fileList { display: flex; flex-wrap: wrap; gap: 4px; margin: 0; padding: 0; list-style: none; }
.lgr-fileChip { max-inline-size: 100%; padding: 1px 6px; border-radius: 5px; background: var(--dsw-alias-bg-layer-1); font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 11.5px; overflow-wrap: anywhere; }
.lgr-fileChipButton { border: 0; color: inherit; text-align: left; cursor: pointer; }
.lgr-fileChipButton:hover { background: var(--dsw-alias-bg-layer-2); color: var(--dsw-alias-brand-primary); text-decoration: underline; }
.lgr-patchTools { display: flex; align-items: center; justify-content: flex-end; gap: 6px; margin-block-start: -4px; }
.lgr-note { margin: 0; padding: 8px 10px; border-radius: 8px; background: var(--dsw-alias-bg-layer-1); color: var(--dsw-alias-label-secondary); font-size: 12px; overflow-wrap: anywhere; }
.lgr-file { border: 0.5px solid var(--dsw-alias-border-l1); border-radius: 8px; background: var(--dsw-alias-bg-layer-1); overflow: hidden; }
.lgr-file + .lgr-file { margin-block-start: 8px; }
.lgr-file > summary { display: flex; align-items: center; gap: 8px; padding: 7px 10px; cursor: pointer; list-style: none; background: var(--dsw-alias-bg-layer-2); font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 12px; }
.lgr-file > summary::-webkit-details-marker { display: none; }
.lgr-file > summary::before { content: '▸'; color: var(--dsw-alias-label-secondary); font-size: 10px; }
.lgr-file[open] > summary::before { content: '▾'; }
.lgr-filePath { flex: 1; min-inline-size: 0; overflow-wrap: anywhere; }
.lgr-fileStats { flex: none; display: flex; gap: 5px; font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 11px; color: var(--dsw-alias-label-secondary); }
.lgr-lines { margin: 0; padding: 6px 0; overflow-x: auto; font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 11.5px; line-height: 17px; tab-size: 4; }
.lgr-line { display: grid; grid-template-columns: 40px 40px minmax(0, 1fr); inline-size: max-content; min-inline-size: 100%; min-block-size: 17px; white-space: pre; }
.lgr-no { padding: 0 6px 0 4px; color: var(--dsw-alias-label-secondary); text-align: right; opacity: 0.65; user-select: none; font-variant-numeric: tabular-nums; }
.lgr-code { padding: 0 14px 0 10px; }
.lgr-codeFull { grid-column: 1 / -1; padding-inline: 12px; }
.lgr-lineAdd { background: var(--dsw-alias-bg-layer-2); background: color-mix(in srgb, var(--dsw-alias-state-success-primary) 12%, transparent); }
.lgr-lineDel { background: var(--dsw-alias-bg-layer-2); background: color-mix(in srgb, var(--dsw-alias-state-error-primary) 12%, transparent); }
.lgr-lineHunk { background: var(--dsw-alias-bg-layer-2); color: var(--dsw-alias-label-secondary); }
.lgr-lineMeta { color: var(--dsw-alias-label-secondary); }
.lgr-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; padding: 32px 24px; text-align: center; color: var(--dsw-alias-label-secondary); min-block-size: 180px; block-size: 100%; }
.lgr-emptyTitle { color: var(--dsw-alias-label-primary); font-size: 14px; font-weight: 600; }
.lgr-emptyHint { max-inline-size: 360px; font-size: 12px; }
.lgr-loading { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 24px 16px; color: var(--dsw-alias-label-secondary); }
.lgr-spinner { display: inline-block; flex: none; inline-size: 16px; block-size: 16px; border: 2px solid var(--dsw-alias-border-l2); border-block-start-color: var(--dsw-alias-brand-primary); border-radius: 50%; animation: lgr-spin 0.9s linear infinite; }
.lgr-back { display: none; align-self: flex-start; }
.lgr-loadMore { align-self: center; margin: 8px 0; }
.lgr-skipped { margin: 10px 8px 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--dsw-alias-label-secondary); font-size: 11px; line-height: 16px; }
.lgr-updated { margin: 4px 8px 0; color: var(--dsw-alias-label-secondary); font-size: 11px; line-height: 16px; }
@container lgr (max-width: 1020px) {
  .lgr-mainBody { grid-template-columns: minmax(0, 1fr); }
  .lgr-commits { border-inline-end: 0; }
  .lgr-detail { display: none; }
  .lgr-mainBody[data-detail="true"] .lgr-commits { display: none; }
  .lgr-mainBody[data-detail="true"] .lgr-detail { display: block; }
  .lgr-back { display: inline-flex; }
}
@container lgr (max-width: 720px) {
  .lgr-root { overflow-y: auto; }
  .lgr-page { display: block; block-size: auto; }
  .lgr-side { border-inline-end: 0; border-block-end: 0.5px solid var(--dsw-alias-border-l1); max-block-size: 50vh; }
  .lgr-mainBody { display: block; overflow: visible; }
  .lgr-mainBody[data-detail="true"] .lgr-commits { display: block; }
  .lgr-mainBody[data-detail="false"] .lgr-detail { display: none; }
  .lgr-mainBody[data-detail="true"] .lgr-detail { display: block; }
  .lgr-commits { border-inline-end: 0; max-block-size: 50vh; }
  .lgr-detail { overflow: visible; }
  .lgr-back { display: none; }
}
`

    function formatDate(value, locale, options) {
      const date = new Date(value)
      if (Number.isNaN(date.getTime())) return value || ''
      try { return new Intl.DateTimeFormat(locale || undefined, options).format(date) } catch { return value || '' }
    }

    function errorMessage(error, t) {
      if (error && typeof error.message === 'string' && error.message.trim() !== '') return error.message
      return t('common.unknown')
    }

    async function request(action, params, signal) {
      const url = new URL(API_PATH, window.location.href)
      url.searchParams.set('action', action)
      for (const [key, value] of Object.entries(params || {})) {
        if (value !== undefined && value !== null) url.searchParams.set(key, String(value))
      }
      let response
      try {
        response = await fetch(url.toString(), {
          method: 'GET',
          credentials: 'same-origin',
          cache: 'no-store',
          headers: { accept: 'application/json' },
          signal,
        })
      } catch (error) {
        if (error && error.name === 'AbortError') throw error
        throw new Error(error && error.message ? error.message : 'Network error')
      }
      let body = null
      try { body = await response.json() } catch { /* fall through to the HTTP error */ }
      if (!response.ok || body === null || body.ok !== true) {
        const message = body && body.error && body.error.message ? body.error.message : `HTTP ${response.status}`
        const error = new Error(message)
        error.code = body && body.error && body.error.code ? body.error.code : 'http-error'
        throw error
      }
      return body.data
    }

    function RefreshIcon({ spinning }) {
      return h('svg', {
        width: 16, height: 16, viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor',
        strokeWidth: 1.4, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true,
        className: spinning ? 'lgr-spin' : undefined,
      },
        h('path', { d: 'M13.2 6.4A5.6 5.6 0 1 0 13.5 9.6' }),
        h('path', { d: 'M13.2 2.8v3.6H9.6' }),
      )
    }

    function NavIcon({ size }) {
      const s = size || 16
      return h('svg', {
        width: s, height: s, viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor',
        strokeWidth: 1.3, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true,
      },
        h('circle', { cx: 4, cy: 3.5, r: 1.6 }),
        h('circle', { cx: 4, cy: 12.5, r: 1.6 }),
        h('circle', { cx: 12, cy: 8, r: 1.6 }),
        h('path', { d: 'M4 5.1v5.8M4 5.1c0 3.1 2.3 4.6 6.4 4.1' }),
      )
    }

    function Loading({ t, label }) {
      return h('div', { className: 'lgr-loading', role: 'status' },
        h('span', { className: 'lgr-spinner', 'aria-hidden': true }),
        h('span', null, label || t('common.loading')),
      )
    }

    function ErrorBox({ title, error, t, onRetry }) {
      return h('div', { className: 'lgr-errorBox', role: 'alert' },
        h('div', { className: 'lgr-errorTitle' }, title),
        h('div', { className: 'lgr-errorText' }, errorMessage(error, t)),
        onRetry ? h('button', { type: 'button', className: 'lgr-button', onClick: onRetry }, t('common.retry')) : null,
      )
    }

    function EmptyState({ title, hint, t }) {
      return h('div', { className: 'lgr-empty' },
        h('div', { className: 'lgr-emptyTitle' }, title),
        hint ? h('div', { className: 'lgr-emptyHint' }, hint) : null,
      )
    }

    function cleanPatchPath(value) {
      let text = value
      if (text.startsWith('"') && text.endsWith('"') && text.length >= 2) {
        try { text = JSON.parse(text) } catch { text = text.slice(1, -1) }
      }
      return text
    }

    function lineClass(line) {
      if (line.startsWith('diff ') || line.startsWith('index ') || line.startsWith('--- ') || line.startsWith('+++ ')
        || line.startsWith('new file') || line.startsWith('deleted file') || line.startsWith('similarity ')
        || line.startsWith('rename ') || line.startsWith('Binary files ') || line.startsWith('GIT binary patch')
        || line.startsWith('\\ No newline')) return 'lgr-lineMeta'
      return ''
    }

    /**
     * Add old/new line numbers to the lines of one diff file. A hunk header
     * resets both counters; context advances both, additions only the new side,
     * and deletions only the old side.
     */
    function annotatePatchLines(lines) {
      let oldLine = 0
      let newLine = 0
      let inHunk = false
      return lines.map((line) => {
        const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line)
        if (hunk !== null) {
          oldLine = Number(hunk[1])
          newLine = Number(hunk[2])
          inHunk = true
          return { text: line, kind: 'lgr-lineHunk', oldNo: null, newNo: null }
        }
        if (inHunk) {
          if (line.startsWith('+')) return { text: line, kind: 'lgr-lineAdd', oldNo: null, newNo: newLine++ }
          if (line.startsWith('-')) return { text: line, kind: 'lgr-lineDel', oldNo: oldLine++, newNo: null }
          if (line.startsWith('\\')) return { text: line, kind: 'lgr-lineMeta', oldNo: null, newNo: null }
          if (line.startsWith(' ') || line === '') {
            const oldNo = oldLine++
            const newNo = newLine++
            return { text: line, kind: '', oldNo, newNo }
          }
        }
        return { text: line, kind: lineClass(line), oldNo: null, newNo: null }
      })
    }

    function patchFileStatus(lines) {
      if (lines.some(line => line.startsWith('new file mode'))) return 'added'
      if (lines.some(line => line.startsWith('deleted file mode'))) return 'deleted'
      if (lines.some(line => line.startsWith('rename from'))) return 'renamed'
      if (lines.some(line => line.startsWith('old mode') || line.startsWith('new mode'))) return 'mode'
      return ''
    }

    /**
     * Split a unified patch into per-file sections, keep the file status
     * (added, deleted, renamed, mode change), and annotate line numbers and
     * the kind of each displayed line.
     */
    function splitPatch(patch) {
      if (typeof patch !== 'string' || patch === '') return []
      const all = patch.replace(/\r\n/g, '\n').split('\n')
      if (all.length > 0 && all[all.length - 1] === '') all.pop()
      const sections = []
      let current = null
      for (const line of all) {
        if (line.startsWith('diff --git ')) {
          current = { rawLines: [], path: '', additions: 0, deletions: 0, status: '', lines: [] }
          sections.push(current)
          continue
        }
        if (current === null) continue
        current.rawLines.push(line)
        if (line.startsWith('rename to ')) {
          current.path = cleanPatchPath(line.slice(10))
        } else if (line.startsWith('+++ ')) {
          const value = line.slice(4)
          if (value !== '/dev/null') current.path = cleanPatchPath(value.startsWith('b/') ? value.slice(2) : value)
        } else if (line.startsWith('--- ') && current.path === '') {
          const value = line.slice(4)
          if (value !== '/dev/null') current.path = cleanPatchPath(value.startsWith('a/') ? value.slice(2) : value)
        }
      }
      for (const section of sections) {
        section.status = patchFileStatus(section.rawLines)
        const firstHunk = section.rawLines.findIndex(line => line.startsWith('@@'))
        const visible = firstHunk >= 0 ? section.rawLines.slice(firstHunk) : section.rawLines
        section.lines = annotatePatchLines(visible)
        for (const line of section.lines) {
          if (line.kind === 'lgr-lineAdd') section.additions += 1
          else if (line.kind === 'lgr-lineDel') section.deletions += 1
        }
        delete section.rawLines
      }
      return sections
    }

    function renderPatchLine(line, index) {
      if (line.oldNo === null || line.newNo === null) {
        if (line.kind === 'lgr-lineHunk' || line.kind === 'lgr-lineMeta'
          || (line.oldNo === null && line.newNo === null && line.kind !== 'lgr-lineAdd' && line.kind !== 'lgr-lineDel')) {
          return h('span', { key: index, className: 'lgr-line ' + line.kind },
            h('span', { className: 'lgr-code lgr-codeFull' }, line.text === '' ? ' ' : line.text))
        }
      }
      return h('span', { key: index, className: 'lgr-line ' + line.kind },
        h('span', { className: 'lgr-no', 'aria-hidden': true }, line.oldNo === null ? '' : String(line.oldNo)),
        h('span', { className: 'lgr-no', 'aria-hidden': true }, line.newNo === null ? '' : String(line.newNo)),
        h('span', { className: 'lgr-code' }, line.text === '' ? ' ' : line.text),
      )
    }

    function PatchFiles({ data, t }) {
      const sections = useMemo(() => splitPatch(data.patch || ''), [data.patch])
      const [openSections, setOpenSections] = useState(() => new Set(
        sections.length > 1 ? [0] : sections.map((_, index) => index),
      ))
      const fallbackFiles = (data.files || []).map(file => ({
        path: file.path, additions: file.additions || 0, deletions: file.deletions || 0, status: '', lines: [],
      }))
      const list = sections.length > 0 ? sections : fallbackFiles
      const patchEmpty = !data.patch || data.patch === ''
      const fileDomId = index => 'lgr-file-' + data.shortHash + '-' + index
      const setSectionOpen = (index, open) => {
        setOpenSections(previous => {
          if (previous.has(index) === open) return previous
          const next = new Set(previous)
          if (open) next.add(index)
          else next.delete(index)
          return next
        })
      }
      const jumpToFile = (index) => {
        setSectionOpen(index, true)
        window.requestAnimationFrame(() => {
          const node = document.getElementById(fileDomId(index))
          if (node !== null) node.scrollIntoView({ block: 'start' })
        })
      }
      const allOpen = sections.length > 0 && openSections.size >= sections.length
      const statusLabel = (status) => {
        if (status === 'added') return t('commit.fileAdded')
        if (status === 'deleted') return t('commit.fileDeleted')
        if (status === 'renamed') return t('commit.fileRenamed')
        if (status === 'mode') return t('commit.fileMode')
        return null
      }
      return h(React.Fragment, null,
        list.length > 0 ? h('div', { className: 'lgr-fileList' },
          list.map((section, index) => sections.length > 0
            ? h('button', {
              key: index, type: 'button', className: 'lgr-fileChip lgr-fileChipButton',
              title: section.path, onClick: () => jumpToFile(index),
            }, section.path || '.')
            : h('span', { key: index, className: 'lgr-fileChip', title: section.path }, section.path || '.')),
        ) : null,
        sections.length > 1 ? h('div', { className: 'lgr-patchTools' },
          h('button', {
            type: 'button', className: 'lgr-button', disabled: allOpen,
            onClick: () => setOpenSections(new Set(sections.map((_, index) => index))),
          }, t('commit.expandAll')),
          h('button', {
            type: 'button', className: 'lgr-button', disabled: openSections.size === 0,
            onClick: () => setOpenSections(new Set()),
          }, t('commit.collapseAll')),
        ) : null,
        data.patchTruncated ? h('p', { className: 'lgr-note' },
          t('commit.patchTruncated', { size: Math.max(1, Math.round((data.patch || '').length / 1024)) })) : null,
        data.patchError ? h('p', { className: 'lgr-note' }, t('commit.patchFailed', { message: data.patchError })) : null,
        patchEmpty && !data.patchTruncated && !data.patchError
          ? h('p', { className: 'lgr-note' }, t('commit.noChanges')) : null,
        sections.length === 0 && !patchEmpty
          ? h('pre', { className: 'lgr-lines', 'aria-label': data.shortHash },
            data.patch.split('\n').map((line, index) => h('span', {
              key: index, className: 'lgr-line ' + lineClass(line),
            }, line === '' ? ' ' : line))) : null,
        sections.length > 0 ? h('div', null,
          sections.map((section, index) => {
            const status = statusLabel(section.status)
            return h('details', {
              key: index + ':' + section.path, id: fileDomId(index), className: 'lgr-file',
              open: openSections.has(index),
              onToggle: event => setSectionOpen(index, event.currentTarget.open),
            },
              h('summary', null,
                h('span', { className: 'lgr-filePath' }, section.path || '.'),
                status !== null ? h('span', { className: 'lgr-badge' }, status) : null,
                h('span', { className: 'lgr-fileStats' },
                  h('span', { className: 'lgr-addText' }, '+' + section.additions),
                  h('span', { className: 'lgr-delText' }, '−' + section.deletions),
                ),
              ),
              h('pre', { className: 'lgr-lines' }, section.lines.map(renderPatchLine)),
            )
          }),
        ) : null,
      )
    }

    function CommitDetail({ data, t, locale }) {
      if (data === null) return null
      return h('div', { className: 'lgr-detailContent' },
        h('h3', { className: 'lgr-commitTitle' }, data.subject || data.shortHash),
        h('div', { className: 'lgr-detailMeta' },
          h('span', { className: 'lgr-hash', title: data.hash }, data.shortHash),
          data.authorName ? h('span', null, data.authorName) : null,
          data.committedAt ? h('span', null, formatDate(data.committedAt, locale, { year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' })) : null,
        ),
        data.body ? h('pre', { className: 'lgr-commitBody' }, data.body) : null,
        data.isMerge ? h('p', { className: 'lgr-note' }, t('commit.merge')) : null,
        h('div', { className: 'lgr-summary' },
          h('span', null, t('commit.files', { count: Array.isArray(data.files) ? data.files.length : 0 })),
          h('span', { className: 'lgr-addText' }, '+' + (data.additions || 0)),
          h('span', { className: 'lgr-delText' }, '−' + (data.deletions || 0)),
        ),
        h(PatchFiles, { key: data.hash, data, t }),
      )
    }

    function CommitColumn({ state, selectedHash, onSelect, t, locale, onRetry, onLoadMore, canLoadMore }) {
      if (state.loading) return h(Loading, { t, label: t('commits.loading') })
      if (state.error) {
        return h('div', { className: 'lgr-errorBox', role: 'alert' },
          h('div', { className: 'lgr-errorTitle' }, t('commits.loadFailed')),
          h('div', { className: 'lgr-errorText' }, errorMessage(state.error, t)),
          h('button', { type: 'button', className: 'lgr-button', onClick: onRetry }, t('common.retry')),
        )
      }
      const data = state.data
      if (data === null || data.commits.length === 0) {
        return h(EmptyState, { t, title: t('commits.empty') })
      }
      return h(React.Fragment, null,
        data.commits.map(commit => h('button', {
          key: commit.hash, type: 'button', className: 'lgr-commit',
          'aria-current': selectedHash === commit.hash ? 'true' : undefined,
          'aria-pressed': selectedHash === commit.hash ? 'true' : 'false',
          onClick: () => onSelect(commit.hash),
        },
          h('span', { className: 'lgr-commitSubject' }, commit.subject || commit.shortHash),
          h('span', { className: 'lgr-commitMeta' },
            h('span', { className: 'lgr-shortHash' }, commit.shortHash),
            commit.author ? h('span', null, commit.author) : null,
            commit.date ? h('span', null, formatDate(commit.date, locale, { day: 'numeric', month: 'short', year: 'numeric' })) : null,
          ),
        )),
        data.hasMore && canLoadMore ? h('button', {
          type: 'button', className: 'lgr-button lgr-loadMore', onClick: onLoadMore,
        }, t('commits.loadMore', { count: Math.max(0, data.total - data.commits.length) })) : null,
        data.hasMore && !canLoadMore ? h('p', { className: 'lgr-note' }, t('commits.capped', { count: data.commits.length })) : null,
      )
    }

    function GitReviewPage(props) {
      const t = props.t
      const locale = typeof props.useLocale === 'function' ? props.useLocale(value => value) : 'ru'

      const [overview, setOverview] = useState(null)
      const [overviewError, setOverviewError] = useState(null)
      const [overviewLoading, setOverviewLoading] = useState(true)
      const [reloadKey, setReloadKey] = useState(0)
      const [projectId, setProjectId] = useState(null)
      const [branchRef, setBranchRef] = useState(null)
      const [branchFilter, setBranchFilter] = useState('')
      const [selectedHash, setSelectedHash] = useState(null)
      const [commitLimit, setCommitLimit] = useState(PAGE_SIZE)
      const [commitState, setCommitState] = useState({ loading: false, error: null, data: null })
      const [detailState, setDetailState] = useState({ loading: false, error: null, data: null })

      const reload = useCallback(() => setReloadKey(value => value + 1), [])

      useEffect(() => {
        let active = true
        const controller = new AbortController()
        setOverviewLoading(true)
        setOverviewError(null)
        request('overview', {}, controller.signal).then(data => {
          if (!active) return
          setOverview(data)
          setProjectId(previous => (
            previous !== null && data.projects.some(project => project.id === previous) ? previous : (data.projects[0]?.id ?? null)
          ))
          setOverviewLoading(false)
        }, error => {
          if (!active || (error && error.name === 'AbortError')) return
          setOverviewError(error)
          setOverviewLoading(false)
        })
        return () => { active = false; controller.abort() }
      }, [reloadKey])

      const projects = overview ? overview.projects : []
      const project = projects.find(candidate => candidate.id === projectId) ?? projects[0] ?? null
      const allBranches = project ? project.branches : []
      const branch = allBranches.find(candidate => candidate.ref === branchRef)
        ?? allBranches.find(candidate => candidate.current)
        ?? allBranches[0] ?? null

      // Changing the project or branch invalidates the chosen commit and the
      // loaded page of commits. The chosen branch is the one currently shown.
      useEffect(() => {
        setSelectedHash(null)
        setCommitLimit(PAGE_SIZE)
      }, [project ? project.id : null, branch ? branch.ref : null])

      useEffect(() => {
        if (project === null || branch === null) {
          setCommitState({ loading: false, error: null, data: null })
          return
        }
        let active = true
        const controller = new AbortController()
        setCommitState({ loading: true, error: null, data: null })
        request('commits', { project: project.id, ref: branch.ref, limit: commitLimit }, controller.signal).then(data => {
          if (!active) return
          setCommitState({ loading: false, error: null, data })
        }, error => {
          if (!active || (error && error.name === 'AbortError')) return
          setCommitState({ loading: false, error, data: null })
        })
        return () => { active = false; controller.abort() }
      }, [project ? project.id : null, branch ? branch.ref : null, commitLimit, reloadKey])

      useEffect(() => {
        if (project === null || selectedHash === null) {
          setDetailState({ loading: false, error: null, data: null })
          return
        }
        let active = true
        const controller = new AbortController()
        setDetailState({ loading: true, error: null, data: null })
        request('commit', { project: project.id, hash: selectedHash }, controller.signal).then(data => {
          if (!active) return
          setDetailState({ loading: false, error: null, data })
        }, error => {
          if (!active || (error && error.name === 'AbortError')) return
          setDetailState({ loading: false, error, data: null })
        })
        return () => { active = false; controller.abort() }
      }, [project ? project.id : null, selectedHash, reloadKey])

      const filtered = useMemo(() => {
        const query = branchFilter.trim().toLowerCase()
        if (query === '') return allBranches
        return allBranches.filter(item => (
          item.name.toLowerCase().includes(query) || (item.subject || '').toLowerCase().includes(query)
        ))
      }, [allBranches, branchFilter])
      const currentBranch = filtered.find(item => item.current)
      const localBranches = filtered.filter(item => item.kind === 'local' && !item.current)
      const remoteBranches = filtered.filter(item => item.kind === 'remote')
      const visibleCount = filtered.length

      const selectProject = (id) => {
        if (id === (project ? project.id : null)) return
        setProjectId(id)
        setBranchRef(null)
        setBranchFilter('')
        setSelectedHash(null)
        setCommitLimit(PAGE_SIZE)
      }
      const selectBranch = (ref) => {
        if (branch && ref === branch.ref) return
        setBranchRef(ref)
        setSelectedHash(null)
        setCommitLimit(PAGE_SIZE)
      }

      const retry = reload
      const loadMore = () => setCommitLimit(value => Math.min(MAX_LOADED, value + PAGE_SIZE))
      const detailData = detailState.data && detailState.data.hash === selectedHash ? detailState.data : null
      const detailLoading = selectedHash !== null && (detailState.loading || (detailData === null && detailState.error === null))
      const commitTotal = commitState.data ? commitState.data.total : null

      const branchGroups = [
        { key: 'current', label: t('branches.currentGroup'), items: currentBranch ? [currentBranch] : [] },
        { key: 'local', label: t('branches.local'), items: localBranches },
        { key: 'remote', label: t('branches.remote'), items: remoteBranches },
      ].filter(group => group.items.length > 0)

      const renderBranch = item => h('button', {
        key: item.ref, type: 'button', className: 'lgr-branch',
        'aria-current': branch && branch.ref === item.ref ? 'true' : undefined,
        'aria-pressed': branch && branch.ref === item.ref ? 'true' : 'false',
        onClick: () => selectBranch(item.ref),
        title: item.name,
      },
        h('span', { className: 'lgr-branchTop' },
          item.current ? h('span', { className: 'lgr-currentDot', 'aria-hidden': true }) : null,
          h('span', { className: 'lgr-branchName' }, item.name),
          h('span', { className: 'lgr-branchDate' }, item.date ? formatDate(item.date, locale, { day: 'numeric', month: 'short' }) : ''),
        ),
        h('span', { className: 'lgr-branchSubject' }, item.subject || ''),
        (item.ahead !== null || item.behind !== null || item.current) ? h('span', { className: 'lgr-branchMeta' },
          item.ahead !== null && item.ahead > 0 ? h('span', { className: 'lgr-trackChip', title: t('branches.ahead', { count: item.ahead }) },
            h('span', { 'aria-hidden': true }, '↑' + item.ahead),
            h('span', { className: 'lgr-sr' }, t('branches.ahead', { count: item.ahead })),
          ) : null,
          item.behind !== null && item.behind > 0 ? h('span', { className: 'lgr-trackChip', title: t('branches.behind', { count: item.behind }) },
            h('span', { 'aria-hidden': true }, '↓' + item.behind),
            h('span', { className: 'lgr-sr' }, t('branches.behind', { count: item.behind })),
          ) : null,
          item.current ? h('span', { className: 'lgr-badge' }, t('branches.current')) : null,
        ) : null,
      )

      const sidebarContent = []
      if (overviewError !== null) {
        sidebarContent.push(h(ErrorBox, {
          key: 'overview-error', t, title: t('common.overviewFailed'), error: overviewError, onRetry: retry,
        }))
      }
      if (overview !== null) {
        sidebarContent.push(h('div', { key: 'projects', className: 'lgr-projects' },
          h('div', { className: 'lgr-sectionTitle' }, t('projects.title')),
          projects.length === 0 ? h('p', { className: 'lgr-emptyHint', style: { padding: '0 8px', margin: 0 } }, t('common.noProjectsHint')) : null,
          projects.map(item => h('button', {
            key: item.id, type: 'button', className: 'lgr-project',
            'aria-pressed': project && item.id === project.id ? 'true' : 'false',
            title: item.path, onClick: () => selectProject(item.id),
          },
            h('span', { className: 'lgr-projectBody' },
              h('span', { className: 'lgr-projectTitle' }, item.title),
              h('span', { className: 'lgr-projectPath' },
                item.path + (item.dirty !== null && item.dirty > 0 ? ' · ' + t('branches.dirty', { count: item.dirty }) : '')),
            ),
            h('span', { className: 'lgr-projectCount' }, t('projects.branchCount', { count: item.branchCount })),
          )),
        ))

        if (project && project.error) {
          sidebarContent.push(h('div', { key: 'project-error', className: 'lgr-errorBox', role: 'alert' },
            h('div', { className: 'lgr-errorTitle' }, t('projects.errorTitle')),
            h('div', { className: 'lgr-errorText' }, String(project.error)),
          ))
        } else if (project && allBranches.length > 0) {
          sidebarContent.push(h('div', { key: 'branches', className: 'lgr-branches' },
            h('div', { className: 'lgr-sectionTitle' },
              t('branches.title'),
              h('span', { className: 'lgr-sectionCount' }, visibleCount === allBranches.length ? String(allBranches.length) : `${visibleCount} / ${allBranches.length}`),
            ),
            h('div', { className: 'lgr-search' },
              h('input', {
                type: 'search', className: 'lgr-searchInput', value: branchFilter,
                placeholder: t('page.searchBranches'), 'aria-label': t('page.searchBranches'),
                spellCheck: false, onChange: event => setBranchFilter(event.target.value),
              }),
            ),
            visibleCount === 0 ? h('p', { className: 'lgr-emptyHint', style: { padding: '0 8px', margin: 0 } }, t('branches.noMatch')) : null,
            branchGroups.map(group => h('div', { key: group.key, className: 'lgr-branchGroup' },
              h('div', { className: 'lgr-groupTitle' }, group.label, h('span', { className: 'lgr-sectionCount' }, String(group.items.length))),
              group.items.map(renderBranch),
            )),
          ))
        } else if (project) {
          sidebarContent.push(h('p', { key: 'no-branches', className: 'lgr-emptyHint', style: { padding: '8px', margin: 0 } }, t('branches.empty')))
        }

        if (project && project.detached) {
          sidebarContent.push(h('p', { key: 'detached', className: 'lgr-updated' }, t('branches.detached', { hash: project.detached })))
        }
        if (overview.skipped && overview.skipped.length > 0) {
          sidebarContent.push(h('p', {
            key: 'skipped', className: 'lgr-skipped',
            title: overview.skipped.map(item => item.path).join('\n'),
          }, t('common.skipped', { names: overview.skipped.map(item => item.title).join(', ') })))
        }
        if (overview.generatedAt) {
          sidebarContent.push(h('p', { key: 'updated', className: 'lgr-updated' }, t('common.updated', {
            time: formatDate(overview.generatedAt, locale, { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
          })))
        }
      }

      let mainContent = null
      if (overview === null) {
        if (overviewError !== null && !overviewLoading) {
          mainContent = h('div', { className: 'lgr-empty' },
            h(ErrorBox, { t, title: t('common.overviewFailed'), error: overviewError, onRetry: retry }),
          )
        } else {
          mainContent = h(Loading, { t })
        }
      } else if (projects.length === 0) {
        mainContent = h(EmptyState, { t, title: t('common.noProjects'), hint: t('common.noProjectsHint') })
      } else if (project === null || branch === null) {
        mainContent = h(EmptyState, { t, title: branch === null ? t('branches.empty') : t('commit.select'), hint: t('commit.selectHint') })
      } else {
        const ahead = branch.ahead
        const behind = branch.behind
        mainContent = h(React.Fragment, null,
          h('header', { className: 'lgr-mainHead' },
            h('h2', { className: 'lgr-branchTitle' }, branch.name),
            branch.current ? h('span', { className: 'lgr-badge' }, t('branches.current')) : null,
            !branch.current && branch.kind === 'remote' ? h('span', { className: 'lgr-badge' }, t('branches.remoteBadge')) : null,
            ahead !== null && ahead > 0 ? h('span', { className: 'lgr-mainHeadMeta', title: t('branches.ahead', { count: ahead }) },
              h('span', { 'aria-hidden': true }, '↑' + ahead),
              h('span', { className: 'lgr-sr' }, t('branches.ahead', { count: ahead })),
            ) : null,
            behind !== null && behind > 0 ? h('span', { className: 'lgr-mainHeadMeta', title: t('branches.behind', { count: behind }) },
              h('span', { 'aria-hidden': true }, '↓' + behind),
              h('span', { className: 'lgr-sr' }, t('branches.behind', { count: behind })),
            ) : null,
            h('span', { className: 'lgr-mainHeadProject', title: project.path }, project.title),
          ),
          h('div', { className: 'lgr-mainBody', 'data-detail': selectedHash !== null ? 'true' : 'false' },
            h('section', { className: 'lgr-commits', 'aria-label': t('commits.title') },
              h('div', { className: 'lgr-commitsHead' },
                h('span', { className: 'lgr-commitsTitle' }, t('commits.title')),
                commitTotal !== null ? h('span', { className: 'lgr-commitsTotal' }, t('commits.total', { count: commitTotal })) : null,
              ),
              h('div', { className: 'lgr-commitsBody' },
                h(CommitColumn, {
                  state: commitState, selectedHash, onSelect: setSelectedHash, t, locale,
                  onRetry: retry, onLoadMore: loadMore, canLoadMore: commitLimit < MAX_LOADED,
                }),
              ),
            ),
            h('section', { className: 'lgr-detail', 'aria-label': t('commit.detailTitle') },
              selectedHash === null
                ? h(EmptyState, { t, title: t('commit.select'), hint: t('commit.selectHint') })
                : h(React.Fragment, null,
                  h('button', { type: 'button', className: 'lgr-button lgr-back', onClick: () => setSelectedHash(null) }, '← ' + t('commit.back')),
                  detailState.error !== null && !detailState.loading
                    ? h('div', { role: 'alert' },
                      h('div', { className: 'lgr-errorBox' },
                        h('div', { className: 'lgr-errorTitle' }, t('commit.loadFailed')),
                        h('div', { className: 'lgr-errorText' }, errorMessage(detailState.error, t)),
                        h('button', { type: 'button', className: 'lgr-button', onClick: retry }, t('common.retry')),
                      ),
                    )
                    : detailLoading
                      ? h(Loading, { t, label: t('commit.loading') })
                      : detailData !== null
                        ? h(CommitDetail, { data: detailData, t, locale })
                        : h(Loading, { t, label: t('commit.loading') }),
                ),
            ),
          ),
        )
      }

      return h('div', { className: 'lgr-root', 'data-local-git-review': '' },
        h('style', null, STYLES),
        h('div', { className: 'lgr-page' },
          h('aside', { className: 'lgr-side', 'aria-label': t('page.title') },
            h('div', { className: 'lgr-sideHead' },
              h('div', { className: 'lgr-sideTitle' },
                h('h1', { className: 'lgr-title' }, t('page.title')),
                h('p', { className: 'lgr-subtitle' }, t('page.subtitle')),
              ),
              h('button', {
                type: 'button', className: 'lgr-iconBtn', disabled: overviewLoading,
                'aria-label': t('page.refresh'), title: t('page.refresh'), onClick: reload,
              }, h(RefreshIcon, { spinning: overviewLoading })),
            ),
            h('div', { className: 'lgr-sideBody' },
              overview === null && overviewLoading ? h(Loading, { t }) : sidebarContent,
            ),
          ),
          h('main', { className: 'lgr-main' }, mainContent),
        ),
      )
    }

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en, ru }), 'local-git-review: dictionaries')
        const t = ctx.locale.bind(NS)

        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist', id: PANEL_ID, order: 24, locale: NS, label: () => t('nav.label'),
        }, NavIcon))

        ctx.slots.inject('main', () => ctx.slots.register({
          name: 'main', key: PANEL_ID, locale: NS,
        }, GitReviewPage))
      },
    }
  },
})
