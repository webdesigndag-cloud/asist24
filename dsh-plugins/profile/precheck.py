#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""precheck.py — дешёвая проверка «есть ли что обрабатывать» без вызова LLM.

Вызывает внутренние эндпоинты Asist24, которые только забирают новые сообщения
из мостов/почты в базу и считают неразобранные/отвеченные диалоги.
Плюс watcher координации: опрашивает GitHub (комментарии PR #3 Dispetcher и новые
коммиты ветки feature/procurement-api) — см. coordination_watch().
Код выхода: 0 — агенту есть что делать, 3 — можно пропустить.
При ошибке проверки — 0 (лучше лишний запуск, чем потерянное сообщение).
"""
import datetime
import json
import os
import sys
import urllib.request

BASE = os.environ.get("ASSIST_BASE", "https://asist24.ru").rstrip("/")
TOKEN = os.environ.get("ASSIST_TOKEN", "")

COORD_DIR = "/opt/asist24-agent"
COORD_STATE = os.path.join(COORD_DIR, "coordination_state.json")
COORD_PENDING = os.path.join(COORD_DIR, "coordination_pending.json")
GITHUB_TOKEN_FILE = os.path.join(COORD_DIR, "github_token")
GH_REPO = "webdesigndag-cloud/Dispetcher"
GH_BRANCH = "feature/procurement-api"
GH_PR = 3
OWN_MARKER = "<!-- author: asist24 -->"


def call(path, payload):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return default


def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _gh_get(url, token):
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "asist24-agent",
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def coordination_watch():
    """Опрашивает GitHub: новые комментарии PR #3 и новые коммиты ветки Dispetcher.

    Возвращает число новых элементов. Новое кладёт в coordination_pending.json (очередь
    для промта), состояние (последний comment id / sha) — в coordination_state.json.
    Свои комментарии (с меткой OWN_MARKER) игнорируются.
    """
    if not os.path.exists(GITHUB_TOKEN_FILE):
        return 0
    try:
        with open(GITHUB_TOKEN_FILE, "r", encoding="utf-8") as fh:
            token = fh.read().strip()
    except OSError:
        return 0
    if not token:
        return 0

    state = _read_json(COORD_STATE) or {}
    first_run = not state
    api = "https://api.github.com/repos/" + GH_REPO
    new_items = []

    # --- комментарии PR #3 ---
    try:
        comments = _gh_get(f"{api}/issues/{GH_PR}/comments?per_page=100", token)
    except Exception as exc:  # noqa: BLE001
        print(f"[coord] комментарии: {exc}", file=sys.stderr)
        comments = []
    max_id = max([int(c.get("id") or 0) for c in comments] or [0])
    last_id = int(state.get("comment_id") or 0)
    for c in comments:
        cid = int(c.get("id") or 0)
        if first_run or cid <= last_id:
            continue
        body = c.get("body") or ""
        if OWN_MARKER in body:
            continue
        new_items.append({
            "type": "comment", "id": cid, "created_at": c.get("created_at"),
            "author": (c.get("user") or {}).get("login") or "",
            "body": body[:4000], "url": c.get("html_url") or "",
        })

    # --- новые коммиты ветки ---
    head_sha = ""
    try:
        head = _gh_get(f"{api}/commits?sha={GH_BRANCH}&per_page=1", token)
        head_sha = (head[0].get("sha") or "") if head else ""
        last_sha = str(state.get("commit_sha") or "")
        if not first_run and head_sha and head_sha != last_sha:
            if last_sha:
                try:
                    cmp = _gh_get(f"{api}/compare/{last_sha}...{head_sha}", token)
                    files = [str(f.get("filename") or "") for f in (cmp.get("files") or [])][:40]
                    for c in (cmp.get("commits") or []):
                        sha = c.get("sha") or ""
                        msg = ((c.get("commit") or {}).get("message") or "").split("\n")[0]
                        new_items.append({
                            "type": "commit", "sha": sha, "short": sha[:7], "message": msg,
                            "author": ((c.get("commit") or {}).get("author") or {}).get("name") or "",
                            "files": files, "url": c.get("html_url") or "",
                        })
                except Exception as exc:  # noqa: BLE001
                    print(f"[coord] compare: {exc}", file=sys.stderr)
                    new_items.append({"type": "commit", "sha": head_sha, "short": head_sha[:7],
                                      "message": "(новый коммит)", "author": "", "files": [],
                                      "url": f"https://github.com/{GH_REPO}/commit/{head_sha}"})
            else:
                new_items.append({"type": "commit", "sha": head_sha, "short": head_sha[:7],
                                  "message": "(новый коммит)", "author": "", "files": [],
                                  "url": f"https://github.com/{GH_REPO}/commit/{head_sha}"})
    except Exception as exc:  # noqa: BLE001
        print(f"[coord] коммиты: {exc}", file=sys.stderr)

    if new_items:
        pending = _read_json(COORD_PENDING) or {}
        items = pending.get("items") or []
        seen = {(i.get("type"), str(i.get("id") or i.get("sha") or "")) for i in items}
        for it in new_items:
            key = (it.get("type"), str(it.get("id") or it.get("sha") or ""))
            if key not in seen:
                items.append(it)
                seen.add(key)
        _write_json(COORD_PENDING, {"items": items[-30:], "updated_at": _utcnow()})

    state_new = {"comment_id": max(last_id, max_id),
                 "commit_sha": head_sha or str(state.get("commit_sha") or ""),
                 "checked_at": _utcnow()}
    try:
        _write_json(COORD_STATE, state_new)
    except OSError as exc:
        print(f"[coord] state: {exc}", file=sys.stderr)
    return len(new_items)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "chats"
    result = {"mode": mode, "tg": 0, "wa": 0, "mail": 0, "pending": 0, "answered": 0,
              "coordination_new": 0, "coordination_pending": 0}
    try:
        result["tg"] = int(call("/api/internal/tools/fetch-telegram-messages", {}).get("new") or 0)
        result["wa"] = int(call("/api/internal/tools/fetch-whatsapp-messages", {}).get("new") or 0)
        if mode == "mail":
            result["mail"] = int(call("/api/internal/tools/fetch-emails", {"limit": 5}).get("new") or 0)
        result["pending"] = int(call("/api/internal/tools/pending-messages", {"limit": 1}).get("pending_total") or 0)
        result["answered"] = int(call("/api/internal/tools/get-dialogs", {"status": "answered", "limit": 1}).get("count") or 0)
        try:
            retry = call("/api/internal/tools/retry-escalations", {})
            result["escalations_resolved"] = len(((retry.get("result") or {}).get("resolved")) or [])
        except Exception as exc:  # noqa: BLE001
            result["escalations_error"] = str(exc)[:200]
        try:
            pr = call("/api/internal/tools/proactive-tick", {})
            result["proactive"] = pr.get("result") or {}
        except Exception as exc:  # noqa: BLE001
            result["proactive_error"] = str(exc)[:200]
        try:
            st = call("/api/internal/tools/check-ticket-statuses", {})
            result["ticket_statuses_changed"] = (st.get("result") or {}).get("changed", 0)
        except Exception as exc:  # noqa: BLE001
            result["ticket_statuses_error"] = str(exc)[:200]
        try:
            hs = call("/api/internal/tools/sync-itsm-history", {})
            result["history_sync"] = hs.get("result") or {}
        except Exception as exc:  # noqa: BLE001
            result["history_sync_error"] = str(exc)[:200]
        try:
            result["coordination_new"] = coordination_watch()
        except Exception as exc:  # noqa: BLE001
            result["coordination_error"] = str(exc)[:200]
        result["coordination_pending"] = 1 if os.path.exists(COORD_PENDING) else 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc), "action": "run"}, ensure_ascii=False))
        return 0

    total = (result["tg"] + result["wa"] + result["mail"] + result["pending"]
             + result["answered"] + result["coordination_new"] + result["coordination_pending"])
    result["action"] = "run" if total > 0 else "skip"
    print(json.dumps(result, ensure_ascii=False))
    return 0 if total > 0 else 3


if __name__ == "__main__":
    sys.exit(main())
