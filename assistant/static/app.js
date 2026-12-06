/* app.js — мобильный клиент ассистента */
'use strict';

const $ = (sel) => document.querySelector(sel);
const CACHE_KEY = 'assist.digest.v1';
const CFG_KEY = 'assist.cfg.v1';
const TOKEN_KEY = 'assist.token';

const STATE = { tab: 'summary', digest: null, cfg: null, busy: false, install: null };

const PRIORITY = {
  high: { label: 'Срочно', cls: 'high' },
  medium: { label: 'Важно', cls: 'medium' },
  normal: { label: 'В работе', cls: 'normal' },
  low: { label: 'Инфо', cls: 'low' },
};

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso.length === 10 ? iso + 'T00:00:00' : iso);
  if (isNaN(d)) return iso;
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fmtDay(iso) {
  if (!iso) return '';
  const d = new Date(iso.length === 10 ? iso + 'T00:00:00' : iso);
  if (isNaN(d)) return iso;
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()}`;
}

function daysLeft(iso) {
  if (!iso) return null;
  const d = new Date(iso + 'T00:00:00');
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.round((d - today) / 86400000);
}

function toast(message, isError = false) {
  const el = $('#toast');
  el.textContent = message;
  el.className = 'toast show' + (isError ? ' err' : '');
  clearTimeout(el._timer);
  el._timer = setTimeout(() => { el.className = 'toast'; }, 3200);
}

async function api(path, options = {}, retried = false) {
  const headers = { 'Content-Type': 'application/json' };
  const token = getToken();
  if (token) headers['Authorization'] = 'Bearer ' + token;
  const response = await fetch(path, { ...options, headers: { ...headers, ...(options.headers || {}) } });

  if (response.status === 401 && !retried) {
    const entered = await askToken();
    if (entered) {
      setToken(entered);
      return api(path, options, true);
    }
    throw new Error('Нужен токен доступа — введите его в Настройках');
  }

  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function getToken() {
  try { return localStorage.getItem(TOKEN_KEY) || ''; } catch (_) { return ''; }
}

function askToken() {
  return new Promise((resolve) => {
    const modal = $('#token-modal');
    const input = $('#token-input');
    if (!modal || !input) return resolve('');
    input.value = '';
    modal.classList.add('show');
    setTimeout(() => input.focus(), 60);

    const finish = (value) => {
      modal.classList.remove('show');
      $('#token-save').onclick = null;
      $('#token-cancel').onclick = null;
      input.onkeydown = null;
      resolve(value || '');
    };

    $('#token-save').onclick = () => finish(input.value.trim());
    $('#token-cancel').onclick = () => finish('');
    input.onkeydown = (event) => {
      if (event.key === 'Enter') finish(input.value.trim());
      if (event.key === 'Escape') finish('');
    };
  });
}

function setToken(value) {
  try {
    if (value) localStorage.setItem(TOKEN_KEY, value);
    else localStorage.removeItem(TOKEN_KEY);
  } catch (_) { /* приватный режим */ }
}

async function downloadFile(path, filename) {
  try {
    const headers = {};
    const token = getToken();
    if (token) headers['Authorization'] = 'Bearer ' + token;
    const response = await fetch(path, { headers });
    if (response.status === 401) {
      toast('Нужен токен доступа — введите его выше', true);
      return;
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  } catch (err) {
    toast('Не удалось скачать: ' + err.message, true);
  }
}

function downloadExport() {
  return downloadFile('/api/export.md', `digest-${new Date().toISOString().slice(0, 10)}.md`);
}

function setBusy(busy) {
  STATE.busy = busy;
  const btn = $('#btn-refresh');
  btn.classList.toggle('spin', busy);
  btn.disabled = busy;
}

/* ---------------------------------------------------------------- summary */
function taskBlock(task) {
  const prio = PRIORITY[task.priority] || PRIORITY.normal;
  const total = task.steps_total || 0;
  const doneCount = task.steps_done || 0;
  const progress = total ? `<span class="steps-progress">${doneCount}/${total}</span>` : '';
  const steps = (task.steps || []).map((step) => `
      <label class="action step ${step.done ? 'done' : ''}">
        <input type="checkbox" data-step="${step.id}" ${step.done ? 'checked' : ''}>
        <span>${esc(step.text)}</span>
      </label>`).join('');
  const marks = [];
  if (task.cal_uid) marks.push('<span class="mini-tag" title="Выгружено в календарь">📅</span>');
  if (task.tracker_key) {
    marks.push(`<a class="mini-tag" target="_blank" rel="noopener" href="https://tracker.yandex.ru/${esc(task.tracker_key)}">${esc(task.tracker_key)}</a>`);
  }
  const marksHtml = marks.length ? `<span class="task-marks">${marks.join(' ')}</span>` : '';
  const head = total
    ? `<div class="task-line">
         <span class="task-title">${esc(task.text)}</span>
         ${progress}
         ${marksHtml}
         <span class="badge ${prio.cls}">${prio.label}</span>
       </div>`
    : `<label class="action ${task.done ? 'done' : ''}">
         <input type="checkbox" data-task="${task.id}" ${task.done ? 'checked' : ''}>
         <span>${esc(task.text)}</span>
       </label>`;
  return `<div class="task-block">${head}${steps ? `<div class="steps">${steps}</div>` : ''}</div>`;
}

function messageCard(msg) {
  const a = msg.analysis || {};
  const p = PRIORITY[a.priority] || PRIORITY.normal;
  const due = a.deadline ? `<span class="badge due">до ${fmtDay(a.deadline)}</span>` : '';
  const tasksHtml = (msg.tasks || []).map(taskBlock).join('');

  const risks = (a.risks || []).length
    ? `<div class="risks">${a.risks.map(esc).join('<br>')}</div>` : '';

  const links = (a.links || []).length
    ? `<div class="hint" style="padding:0 0 8px">Ссылки: ${a.links.map((u) =>
        `<a href="${esc(u)}" target="_blank" rel="noopener" style="color:#8db4ff">${esc(u.replace(/^https?:\/\//, '').slice(0, 40))}</a>`).join(' · ')}</div>`
    : '';

  const token = getToken();
  const atts = (msg.attachments || []).length
    ? `<div class="attach-list">${msg.attachments.map((file) => {
        const suffix = token ? '&token=' + encodeURIComponent(token) : '';
        const href = `/api/attachment?id=${file.id}${suffix}${file.pii ? '&mode=text' : ''}`;
        const raw = file.pii
          ? `<a class="attach-raw" target="_blank" rel="noopener"
                href="/api/attachment?id=${file.id}${suffix}&mode=raw">оригинал</a>`
          : '';
        return `<span class="attach-wrap">
          <a class="attach" target="_blank" rel="noopener"
             title="${esc(file.note || file.filename)}" href="${href}">
            <span class="attach-icon">${file.pii ? '🔒' : attachIcon(file.filename)}</span>
            <span class="attach-name">${esc(file.filename)}</span>
            <span class="attach-size">${formatSize(file.size)}</span>
          </a>${raw}
        </span>`;
      }).join('')}</div>` : '';

  return `
  <article class="card p-${p.cls}" data-id="${msg.id}">
    <div class="card-head" data-expand>
      <h3 class="card-title">${esc(msg.subject || '(без темы)')}</h3>
      <div class="meta">
        <span><span class="source-dot"></span> ${esc(msg.sender_name || msg.sender)}</span>
        <span class="badge ${p.cls}">${p.label}</span>
        ${a.kind && KIND_LABEL[a.kind] ? `<span class="badge kind">${KIND_LABEL[a.kind]}</span>` : ''}
        ${a.category && CATEGORY_LABEL[a.category] ? `<span class="badge cat">${CATEGORY_LABEL[a.category]}</span>` : ''}
        ${due}
        <span>${fmtDate(msg.ts)}</span>
      </div>
      ${(a.theses && a.theses.length)
        ? `<ul class="theses">${a.theses.map((item) => `<li>${esc(item)}</li>`).join('')}</ul>`
        : (a.summary ? `<p class="summary">${esc(a.summary)}</p>` : '')}
    </div>
    ${risks}
    <div class="actions">
      ${tasksHtml ? `<h4>Что нужно сделать</h4>${tasksHtml}` : ''}
      ${atts}
      ${links}
    </div>
    <div class="body-full">${esc(msg.body || '(пустое письмо)')}</div>
  </article>`;
}

function attachIcon(name) {
  const lower = String(name || '').toLowerCase();
  if (lower.endsWith('.pdf')) return '📕';
  if (lower.endsWith('.doc') || lower.endsWith('.docx')) return '📘';
  if (lower.endsWith('.xls') || lower.endsWith('.xlsx') || lower.endsWith('.csv')) return '📗';
  if (/\.(zip|rar|7z)$/.test(lower)) return '🗜';
  if (/\.(png|jpg|jpeg|gif|bmp|tif|tiff)$/.test(lower)) return '🖼';
  return '📄';
}

function formatSize(bytes) {
  const size = Number(bytes) || 0;
  if (size >= 1024 * 1024) return (size / 1024 / 1024).toFixed(1) + ' МБ';
  if (size >= 1024) return Math.round(size / 1024) + ' КБ';
  return size + ' Б';
}

function renderSummary() {
  const d = STATE.digest;
  if (!d) return renderEmpty();
  const messages = d.messages || [];
  const high = messages.filter((m) => (m.analysis || {}).priority === 'high').length;

  const chips = `
    <div class="chips">
      <div class="chip"><b>${d.counts.messages}</b><span>писем</span></div>
      <div class="chip"><b>${d.counts.open_tasks}</b><span>дел открыто</span></div>
      <div class="chip"><b>${high}</b><span>срочных</span></div>
    </div>`;

  const cards = messages.length
    ? threadsToCards(d)
    : `<div class="empty"><span class="big">📭</span>Писем пока нет.<br>Нажмите ⟳, чтобы проверить почту.</div>`;

  $('#view').innerHTML = `${chips}<div id="dialogs-slot"></div>${cards}`;
  loadDialogs();
}

function threadsToCards(d) {
  const threads = d.threads && d.threads.length
    ? d.threads
    : (d.messages || []).map((msg) => ({
        key: String(msg.id),
        source: msg.source,
        title: msg.subject || msg.sender || '',
        count: 1,
        last_ts: msg.ts,
        body: msg.body,
        tasks: msg.tasks || [],
        messages: [msg],
      }));
  return threads.map(threadCard).join('');
}

function threadCard(thread) {
  const count = thread.count > 1
    ? `<span class="badge">${thread.count} сообщения</span>` : '';
  const tasksHtml = (thread.tasks || []).map(taskBlock).join('');
  const preview = String(thread.body || '').slice(0, 500);
  return `
  <article class="card" data-thread="${esc(thread.key)}">
    <div class="card-head" data-expand>
      <h3 class="card-title">${esc(thread.title || '(без темы)')}</h3>
      <div class="meta">
        <span><span class="source-dot"></span> ${esc(thread.source)}</span>
        ${count}
        <span>${fmtDate(thread.last_ts)}</span>
      </div>
      <p class="summary">${esc(preview)}</p>
    </div>
    <div class="actions">
      ${tasksHtml ? `<h4>Что нужно сделать</h4>${tasksHtml}` : ''}
    </div>
    <div class="body-full">${esc(thread.body || '(пустое сообщение)')}</div>
  </article>`;
}


function dialogsBlock(list) {
  const items = list.map((dialog) => `
    <div class="dialog-row">
      <span class="mini-tag">${dialog.messenger === 'telegram' ? 'TG' : 'WA'}</span>
      <b>${esc(dialog.chat_id)}</b>
      <div class="hint">${esc(dialog.question)}</div>
    </div>`).join('');
  return `<div class="section-title">Ждём ответа · ${list.length}</div>${items}`;
}

async function loadDialogs() {
  const slot = document.getElementById('dialogs-slot');
  if (!slot) return;
  try {
    const data = await api('/api/dialogs');
    const pending = (data.dialogs || []).filter((item) => item.status === 'pending');
    slot.innerHTML = pending.length ? dialogsBlock(pending) : '';
  } catch (err) {
    slot.innerHTML = '';
  }
}

function renderTasks() {
  const d = STATE.digest;
  const tasks = (d && d.tasks) || [];
  const rows = tasks.length
    ? tasks.map((t) => {
        const p = PRIORITY[t.priority] || PRIORITY.normal;
        const due = t.due ? ` · до ${fmtDay(t.due)}` : '';
        return `
        <div class="task-row">
          <div class="txt" style="flex:1">
            ${taskBlock(t)}
            <div class="src">${esc(t.subject || t.sender || '')}${due}</div>
          </div>
        </div>`;
      }).join('')
    : `<div class="empty"><span class="big">✅</span>Открытых задач нет.</div>`;

  $('#view').innerHTML = `
    <div class="section-title">Добавить задачу вручную</div>
    <div class="field"><input id="new-task" placeholder="Что сделать"></div>
    <div class="field"><input id="new-due" type="date"></div>
    <button class="btn" id="add-task">Добавить</button>
    <div class="section-title">Открытые дела (${tasks.length})</div>
    ${rows}`;

  $('#add-task').addEventListener('click', async () => {
    const text = $('#new-task').value.trim();
    if (!text) return toast('Введите текст задачи', true);
    try {
      const data = await api('/api/tasks/add', {
        method: 'POST',
        body: JSON.stringify({ text, due: $('#new-due').value || null }),
      });
      STATE.digest = data.digest;
      persist();
      render();
      toast('Задача добавлена');
    } catch (err) { toast(err.message, true); }
  });
}

function renderSettings() {
  const cfg = STATE.cfg || {};
  const d = STATE.digest || { counts: {} };
  const engine = ((d.messages || []).find((m) => m.analysis) || {}).analysis || {};
  const llm = cfg.llm || {};
  const hasCreds = cfg.has_credentials;

  $('#view').innerHTML = `
    <div class="section-title">Доступ к серверу</div>
    <div class="field">
      <label>Токен доступа</label>
      <input id="cfg-token" type="password" value="${esc(getToken())}" placeholder="нужен только для сервера в облаке">
      <div class="hint">Если сервер развёрнут на VPS с токеном (ASSIST_TOKEN), вставьте его здесь. Локально можно оставить пустым.</div>
    </div>
    <div class="section-title">Доступ к почте</div>
    <div class="field">
      <label>Логин Яндекс.Почты</label>
      <input id="cfg-login" value="${esc(cfg.login || '')}" placeholder="user@yandex.ru" autocomplete="username">
    </div>
    <div class="field">
      <label>Пароль приложения</label>
      <input id="cfg-password" type="password" placeholder="${hasCreds ? 'сохранён (оставьте пустым, чтобы не менять)' : 'пароль приложения'}" autocomplete="current-password">
      <div class="hint">Создаётся на id.yandex.ru → Безопасность → Пароли приложений → «Почта». Основной пароль не подойдёт.</div>
    </div>
    <div class="field">
      <label>Отправитель</label>
      <input id="cfg-sender" value="${esc(cfg.sender || '')}" placeholder="rcrmzrd@mail.ru">
    </div>
    <div class="field">
      <label>Папки (через запятую)</label>
      <input id="cfg-folders" value="${esc(cfg.folders || 'INBOX')}">
    </div>
    <div class="field">
      <label>Сколько последних писем</label>
      <input id="cfg-limit" type="number" min="1" max="500" value="${esc(cfg.limit || 20)}">
    </div>
    <div class="field">
      <label>Время утренней сводки</label>
      <input id="cfg-time" type="time" value="${esc(cfg.digest_time || '09:00')}">
    </div>
    <button class="btn primary" id="save-cfg">Сохранить и проверить почту</button>

    <div class="section-title">Анализ сообщений (DeepSeek)</div>
    <div class="field">
      <label>Ключ DeepSeek</label>
      <input id="cfg-deepseek" type="password" placeholder="${cfg.has_deepseek ? 'сохранён (оставьте пустым)' : 'sk-...'}">
      <div class="hint">platform.deepseek.com → API keys (ключ начинается с sk-). Без ключа работает встроенная эвристика.</div>
    </div>
    <button class="btn" id="llm-check">Проверить ключ</button>

    <div class="section-title">Календарь и автоплан</div>
    <div class="field">
      <label>Максимум задач в день</label>
      <input id="cfg-maxday" type="number" min="1" max="20" value="${esc(cfg.max_per_day || 4)}">
      <div class="hint">Если в день больше задач и среди них есть срочная — низкоприоритетные переносятся на свободный день.</div>
    </div>
    <div class="field">
      <label>Начало рабочего дня</label>
      <input id="cfg-daystart" type="time" value="${esc(cfg.day_start || '09:00')}">
    </div>
    <label class="check"><input type="checkbox" id="cfg-autoplan" ${cfg.auto_plan ? 'checked' : ''}> Автоплан при каждой проверке почты</label>

    <div class="section-title">Telegram</div>
    <div class="field">
      <label>Токен бота</label>
      <input id="cfg-tg-token" type="password" placeholder="${cfg.has_telegram ? 'сохранён (оставьте пустым)' : '123456:ABC-DEF...'}">
      <div class="hint">Создайте бота у @BotFather, добавьте его в нужные чаты. Сообщения будут попадать в сводку.</div>
    </div>
    <label class="check"><input type="checkbox" id="cfg-tg-on" ${cfg.telegram_enabled ? 'checked' : ''}> Забирать сообщения из Telegram</label>
    <div style="height:10px"></div>
    <button class="btn" id="tg-check">Проверить Telegram сейчас</button>

    <div class="section-title">Telegram (ваш аккаунт)</div>
    <div class="hint" id="tg-status">проверяю…</div>
    <button class="btn" id="tg-qr">Показать QR входа</button>
    <div class="qr-box" id="tg-qr-box" hidden>
      <img id="tg-qr-img" alt="QR входа в Telegram" width="260" height="260">
      <div class="hint">На телефоне: Telegram → Настройки → Устройства → Подключить устройство.</div>
    </div>
    <div class="field" id="tg-pass-field" hidden>
      <label>Пароль 2FA</label>
      <input id="tg-pass" type="password" placeholder="облачный пароль Telegram">
    </div>
    <button class="btn" id="tg-pass-send" hidden>Отправить пароль</button>
    <div style="height:10px"></div>
    <button class="btn" id="tg-check">Проверить Telegram сейчас</button>

    <div class="section-title">WhatsApp</div>
    <div class="hint" id="wa-status">проверяю состояние…</div>
    <div style="height:8px"></div>
    <label class="check"><input type="checkbox" id="cfg-wa-on" ${cfg.whatsapp_enabled ? 'checked' : ''}> Забирать сообщения из WhatsApp</label>
    <button class="btn" id="wa-qr">Показать QR для привязки</button>
    <div class="qr-box" id="wa-qr-box" hidden>
      <img id="wa-qr-img" alt="QR для привязки WhatsApp" width="260" height="260">
      <div class="hint">QR обновляется сам. На телефоне: WhatsApp → Связанные устройства → Подключить устройство.</div>
    </div>
    <div class="hint">На телефоне: WhatsApp → Связанные устройства → Подключить устройство → наведите на QR. Сессия сохраняется на сервере.</div>
    <div style="height:10px"></div>
    <button class="btn" id="wa-check">Проверить WhatsApp сейчас</button>

    <div class="section-title">Диспетчер заявок</div>
    <label class="check"><input type="checkbox" id="cfg-disp-on" ${cfg.dispatcher_enabled ? 'checked' : ''}> Отправлять заявки на ремонт и картриджи в диспетчер</label>
    <div class="field">
      <label>Адрес диспетчера</label>
      <input id="cfg-disp-url" value="${esc(cfg.dispatcher_url || '')}" placeholder="https://dispatcher.example.ru">
      <div class="hint">После переноса на другой сервер замените адрес — код менять не нужно.</div>
    </div>
    <div class="field">
      <label>Логин диспетчера</label>
      <input id="cfg-disp-login" value="${esc(cfg.dispatcher_login || '')}" placeholder="user@corp.local">
    </div>
    <div class="field">
      <label>Пароль диспетчера</label>
      <input id="cfg-disp-pass" type="password" placeholder="${cfg.dispatcher_login ? 'сохранён (оставьте пустым)' : 'пароль'}">
    </div>
    <div class="field">
      <label>Отдел по умолчанию (ID)</label>
      <input id="cfg-disp-dept" value="${esc(cfg.dispatcher_department_id || '')}" placeholder="например, 3">
      <div class="hint">Картридж выбирается из реестра диспетчера; если модели нет — заявка не создаётся.</div>
    </div>
    <div class="hint" id="disp-status">проверяю…</div>

    <div class="section-title">Яндекс.Календарь</div>
    <label class="check"><input type="checkbox" id="cfg-cal-on" ${cfg.calendar_enabled ? 'checked' : ''}> Выгружать задачи в календарь</label>
    <div class="field">
      <label>Логин Яндекс.Календаря</label>
      <input id="cfg-cal-login" value="${esc(cfg.calendar_login || cfg.login || '')}" placeholder="user@yandex.ru">
    </div>
    <div class="field">
      <label>Пароль приложения «Календарь»</label>
      <input id="cfg-cal-pass" type="password" placeholder="${cfg.calendar_enabled ? 'сохранён (оставьте пустым)' : 'пароль приложения типа «Календарь»'}">
      <div class="hint">id.yandex.ru → Пароли приложений → «Календарь». Почтовый пароль не подойдёт; новый активируется до 2–3 часов.</div>
    </div>
    <div class="hint" id="cal-status">проверяю…</div>

    <div class="section-title">Яндекс.Трекер</div>
    <label class="check"><input type="checkbox" id="cfg-trk-on" ${cfg.tracker_enabled ? 'checked' : ''}> Создавать задачи в Трекере</label>
    <div class="field">
      <label>OAuth-токен</label>
      <input id="cfg-trk-token" type="password" placeholder="${cfg.tracker_enabled ? 'сохранён (оставьте пустым)' : 'токен OAuth'}">
    </div>
    <div class="field">
      <label>ID организации (X-Org-ID)</label>
      <input id="cfg-trk-org" value="${esc(cfg.tracker_org_id || '')}" placeholder="например, 1234567">
    </div>
    <div class="field">
      <label>Очередь</label>
      <input id="cfg-trk-queue" value="${esc(cfg.tracker_queue || '')}" placeholder="TEST">
    </div>
    <label class="check"><input type="checkbox" id="cfg-trk-cloud" ${cfg.tracker_cloud ? 'checked' : ''}> Организация Yandex Cloud (X-Cloud-Org-ID)</label>
    <div class="hint" id="trk-status">проверяю…</div>
    <div style="height:10px"></div>
    <button class="btn" id="export-push">Выгрузить задачи сейчас</button>

    <div class="section-title">Вставить сообщение вручную</div>
    <button class="btn" id="paste-btn">Скопированный текст → задача</button>
    <div style="height:10px"></div>
    <button class="btn" id="demo-btn">Загрузить демо-письма</button>
    <div style="height:10px"></div>
    <button class="btn" id="export-btn">Скачать сводку .md</button>
    <div style="height:10px"></div>
    <button class="btn" id="apk-btn">Скачать приложение для Android (.apk)</button>
    ${STATE.install ? '<div style="height:10px"></div><button class="btn primary" id="install-btn">Установить на экран</button>' : ''}

    <div class="section-title">Состояние</div>
    <div class="hint">
      Писем: ${d.counts.messages || 0} · открытых задач: ${d.counts.open_tasks || 0}<br>
      Анализ: ${esc(llm.provider ? llm.provider + ' · ' + llm.model : 'эвристика (без LLM)')}<br>
      Сервер: ${location.host}
    </div>
    <div class="section-title">Как установить на Android</div>
    <div class="hint">
      1. Нажмите «Скачать приложение для Android (.apk)» выше — файл скачается на телефон.<br>
      2. Откройте его и разрешите установку из этого источника.<br>
      3. При первом запуске укажите адрес сервера (${location.host}).<br>
      Альтернатива без APK: Chrome → ⋮ → «Добавить на главный экран».
    </div>`;

  $('#save-cfg').addEventListener('click', async () => {
    const payload = {
      login: $('#cfg-login').value.trim(),
      sender: $('#cfg-sender').value.trim(),
      folders: $('#cfg-folders').value.trim(),
      limit: parseInt($('#cfg-limit').value, 10) || 20,
      digest_time: $('#cfg-time').value || '09:00',
      max_per_day: parseInt($('#cfg-maxday').value, 10) || 4,
      day_start: $('#cfg-daystart').value || '09:00',
      auto_plan: $('#cfg-autoplan').checked,
      telegram_enabled: $('#cfg-tg-on').checked,
      whatsapp_enabled: $('#cfg-wa-on').checked,
      calendar_enabled: $('#cfg-cal-on').checked,
      calendar_login: $('#cfg-cal-login').value.trim(),
      tracker_enabled: $('#cfg-trk-on').checked,
      tracker_org_id: $('#cfg-trk-org').value.trim(),
      tracker_queue: $('#cfg-trk-queue').value.trim(),
      tracker_cloud: $('#cfg-trk-cloud').checked,
      dispatcher_enabled: $('#cfg-disp-on').checked,
      dispatcher_url: $('#cfg-disp-url').value.trim(),
      dispatcher_login: $('#cfg-disp-login').value.trim(),
      dispatcher_department_id: parseInt($('#cfg-disp-dept').value, 10) || 0,
    };
    const dispPass = $('#cfg-disp-pass').value.trim();
    if (dispPass) payload.dispatcher_password = dispPass;
    const pwd = $('#cfg-password').value.trim();
    if (pwd) payload.password = pwd;
    const deepseek = $('#cfg-deepseek').value.trim();
    if (deepseek) payload.deepseek_key = deepseek;
    const tgToken = $('#cfg-tg-token').value.trim();
    if (tgToken) payload.telegram_token = tgToken;
    const calPass = $('#cfg-cal-pass').value.trim();
    if (calPass) payload.calendar_password = calPass;
    const trkToken = $('#cfg-trk-token').value.trim();
    if (trkToken) payload.tracker_token = trkToken;
    const typedToken = $('#cfg-token').value.trim();
    if (typedToken !== getToken()) setToken(typedToken);
    try {
      await api('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
      STATE.cfg = await api('/api/state');
      if (!STATE.cfg.has_credentials) {
        toast('Настройки сохранены, но нет пароля', true);
        return render();
      }
      await doRefresh(true);
    } catch (err) { toast(err.message, true); }
  });

  $('#llm-check').addEventListener('click', async () => {
    try {
      const result = await api('/api/llm/check');
      if (result.ok) toast(`Ключ рабочий: ${result.provider} · ${result.model}`);
      else toast(`Ошибка: ${result.error || result.status || 'нет доступа'}`, true);
    } catch (err) { toast(err.message, true); }
  });

  $('#tg-check').addEventListener('click', async () => {
    try {
      const data = await api('/api/telegram/poll', { method: 'POST', body: '{}' });
      STATE.digest = data.digest;
      persist();
      toast(`Telegram: новых сообщений ${data.stats.added}`);
      render();
    } catch (err) { toast(err.message, true); }
  });

  $('#wa-qr').addEventListener('click', () => {
    const box = document.getElementById('wa-qr-box');
    if (!box) return;
    box.hidden = !box.hidden;
    if (!box.hidden) refreshQr();
  });

  $('#wa-check').addEventListener('click', async () => {
    try {
      const data = await api('/api/whatsapp/poll', { method: 'POST', body: '{}' });
      STATE.digest = data.digest;
      persist();
      toast(`WhatsApp: новых сообщений ${data.stats.added}`);
      render();
    } catch (err) { toast(err.message, true); }
  });

  loadWhatsappStatus();
  $('#tg-qr').addEventListener('click', () => {
    const box = document.getElementById('tg-qr-box');
    if (!box) return;
    box.hidden = !box.hidden;
    if (!box.hidden) refreshTelegramQr();
  });

  $('#tg-pass-send').addEventListener('click', async () => {
    const value = document.getElementById('tg-pass').value.trim();
    if (!value) return toast('Введите пароль 2FA', true);
    try {
      const result = await api('/api/telegram/password', {
        method: 'POST', body: JSON.stringify({ password: value }),
      });
      if (result.ok) { toast('Вход выполнен'); loadTelegramStatus(); }
      else toast('Ошибка: ' + (result.error || 'не принят'), true);
    } catch (err) { toast(err.message, true); }
  });

  $('#tg-check').addEventListener('click', async () => {
    try {
      const data = await api('/api/telegram/bridge-poll', { method: 'POST', body: '{}' });
      STATE.digest = data.digest;
      persist();
      toast(`Telegram: новых сообщений ${data.stats.added}`);
      render();
    } catch (err) { toast(err.message, true); }
  });

  loadTelegramStatus();
  loadDispatcherStatus();

  $('#export-push').addEventListener('click', async () => {
    try {
      const data = await api('/api/export/push', { method: 'POST', body: '{}' });
      const result = data.result || {};
      if (result.errors && result.errors.length) {
        toast(`Выгружено ${result.pushed}, ошибки: ${result.errors[0]}`, true);
      } else {
        toast(`Выгружено задач: ${result.pushed}`);
      }
      loadExportStatus();
    } catch (err) { toast(err.message, true); }
  });

  loadExportStatus();


  $('#paste-btn').addEventListener('click', () => openPasteModal());

  $('#demo-btn').addEventListener('click', async () => {
    try {
      const data = await api('/api/demo', { method: 'POST', body: '{}' });
      STATE.digest = data.digest;
      persist();
      setTab('summary');
      toast(`Демо: добавлено писем ${data.added}`);
    } catch (err) { toast(err.message, true); }
  });

  if (STATE.install) {
    $('#install-btn').addEventListener('click', async () => {
      STATE.install.prompt();
      await STATE.install.userChoice;
      STATE.install = null;
    });
  }
}



let qrTimer = null;

function refreshQr() {
  const img = document.getElementById('wa-qr-img');
  if (!img) return;
  const token = getToken();
  const suffix = token ? '&token=' + encodeURIComponent(token) : '';
  img.src = `/api/whatsapp/qr?t=${Date.now()}${suffix}`;
  if (qrTimer) clearInterval(qrTimer);
  qrTimer = setInterval(() => {
    const current = document.getElementById('wa-qr-img');
    if (!current) { clearInterval(qrTimer); qrTimer = null; return; }
    current.src = `/api/whatsapp/qr?t=${Date.now()}${suffix}`;
  }, 20000);
}


async function loadExportStatus() {
  const calBox = document.getElementById('cal-status');
  const trkBox = document.getElementById('trk-status');
  if (!calBox && !trkBox) return;
  try {
    const status = await api('/api/export/status');
    if (calBox) {
      if (!status.calendar_enabled) calBox.textContent = 'выгрузка выключена';
      else if (status.calendar && status.calendar.ok) {
        calBox.textContent = `подключено, календарей: ${status.calendar.count}`;
      } else {
        calBox.textContent = 'ошибка: ' + ((status.calendar && status.calendar.error) || 'нет данных');
      }
    }
    if (trkBox) {
      if (!status.tracker_enabled) trkBox.textContent = 'выгрузка выключена';
      else if (status.tracker && status.tracker.ok) {
        trkBox.textContent = `подключено: ${status.tracker.user}, очередь ${status.tracker.queue}`;
      } else {
        trkBox.textContent = 'ошибка: ' + ((status.tracker && status.tracker.error) || 'нет данных');
      }
    }
  } catch (err) {
    if (calBox) calBox.textContent = 'не удалось проверить: ' + err.message;
  }
}


let tgQrTimer = null;

function refreshTelegramQr() {
  const img = document.getElementById('tg-qr-img');
  if (!img) return;
  const token = getToken();
  const suffix = token ? '&token=' + encodeURIComponent(token) : '';
  img.src = `/api/telegram/qr?t=${Date.now()}${suffix}`;
  if (tgQrTimer) clearInterval(tgQrTimer);
  tgQrTimer = setInterval(() => {
    const current = document.getElementById('tg-qr-img');
    if (!current) { clearInterval(tgQrTimer); tgQrTimer = null; return; }
    current.src = `/api/telegram/qr?t=${Date.now()}${suffix}`;
  }, 20000);
}

async function loadDispatcherStatus() {
  const box = document.getElementById('disp-status');
  if (!box) return;
  try {
    const data = await api('/api/dispatcher/status');
    if (!data.enabled) {
      box.textContent = 'синхронизация выключена';
    } else if (data.check && data.check.ok) {
      box.textContent = `связь есть · ${data.url} (${data.check.status})`;
    } else {
      box.textContent = `нет связи: ${(data.check && data.check.error) || data.last_error || 'ошибка'}`;
    }
  } catch (err) {
    box.textContent = 'статус недоступен: ' + err.message;
  }
}

async function loadTelegramStatus() {  const box = document.getElementById('tg-status');
  if (!box) return;
  try {
    const data = await api('/api/telegram/status');
    if (data.authorized) {
      const me = data.me || {};
      box.textContent = `подключено: ${me.name || me.username || 'аккаунт'}, в очереди ${data.buffered || 0}`;
      const qrBox = document.getElementById('tg-qr-box');
      if (qrBox) qrBox.hidden = true;
      if (tgQrTimer) { clearInterval(tgQrTimer); tgQrTimer = null; }
      document.getElementById('tg-pass-field').hidden = true;
      document.getElementById('tg-pass-send').hidden = true;
    } else if (data.needsPassword) {
      box.textContent = 'требуется пароль 2FA — введите ниже';
      document.getElementById('tg-pass-field').hidden = false;
      document.getElementById('tg-pass-send').hidden = false;
    } else if (data.qrAvailable) {
      box.textContent = 'ожидает входа — нажмите «Показать QR входа»';
    } else {
      box.textContent = 'не подключено' + (data.error || data.lastError ? ` (${data.error || data.lastError})` : '');
    }
  } catch (err) {
    box.textContent = 'мост недоступен: ' + err.message;
  }
}

async function loadWhatsappStatus() {
  const box = document.getElementById('wa-status');
  if (!box) return;
  try {
    const data = await api('/api/whatsapp/status');
    if (data.connected) {
      box.textContent = `подключено: ${data.user || 'WhatsApp'}, в очереди ${data.buffered || 0}`;
      const qrBox = document.getElementById('wa-qr-box');
      if (qrBox) qrBox.hidden = true;
      if (qrTimer) { clearInterval(qrTimer); qrTimer = null; }
    } else if (data.qrAvailable) {
      box.textContent = 'ожидает привязки — нажмите «Показать QR» и отсканируйте телефоном';
    } else {
      box.textContent = 'не подключено' + (data.lastError ? ` (${data.lastError})` : '');
    }
  } catch (err) {
    box.textContent = 'мост недоступен: ' + err.message;
  }
}

function renderEmpty() {
  $('#view').innerHTML = `<div class="empty"><span class="big">⏳</span>Нет данных.<br>Проверьте почту кнопкой ⟳.</div>`;
}

/* ------------------------------------------------------------------ state */
function persist() {
  try {
    if (STATE.digest) localStorage.setItem(CACHE_KEY, JSON.stringify(STATE.digest));
    if (STATE.cfg) localStorage.setItem(CFG_KEY, JSON.stringify(STATE.cfg));
  } catch (_) { /* переполнение хранилища не критично */ }
}

function restore() {
  try {
    const d = localStorage.getItem(CACHE_KEY);
    const c = localStorage.getItem(CFG_KEY);
    if (d) STATE.digest = JSON.parse(d);
    if (c) STATE.cfg = JSON.parse(c);
  } catch (_) { /* ignore */ }
}

function render() {
  if (STATE.tab === 'summary') renderSummary();
  else if (STATE.tab === 'tasks') renderTasks();
  else if (STATE.tab === 'calendar') {
    renderCalendar();
    bindCalendar();
    if (!CAL.data && !CAL.loading) loadCalendar(true).then(render);
  } else renderSettings();
  bindCommon();
  updateSubtitle();
}

function bindCommon() {
  document.querySelectorAll('[data-expand]').forEach((head) => {
    head.addEventListener('click', (event) => {
      if (event.target.closest('[data-task]')) return;
      head.closest('.card').classList.toggle('open');
    });
  });
  document.querySelectorAll('[data-step]').forEach((box) => {
    box.addEventListener('change', async (event) => {
      event.stopPropagation();
      const done = box.checked;
      try {
        const data = await api('/api/steps/toggle', {
          method: 'POST',
          body: JSON.stringify({ id: Number(box.dataset.step), done }),
        });
        if (data.digest) { STATE.digest = data.digest; persist(); }
        render();
        toast(done ? 'Этап выполнен' : 'Этап возвращён');
      } catch (err) { toast(err.message, true); box.checked = !done; }
    });
  });

  document.querySelectorAll('[data-task]').forEach((box) => {
    box.addEventListener('change', async (event) => {
      event.stopPropagation();
      const id = box.dataset.task;
      const done = box.checked;
      try {
        await api('/api/tasks/toggle', {
          method: 'POST',
          body: JSON.stringify({ id: Number(id), done }),
        });
        box.closest('.action').classList.toggle('done', done);
        await loadDigest();
        toast(done ? 'Отмечено выполненным' : 'Возвращено в работу');
      } catch (err) { toast(err.message, true); box.checked = !done; }
    });
  });
}

function updateSubtitle() {
  const d = STATE.digest;
  const when = d && d.generated_at ? fmtDate(d.generated_at) : '—';
  $('#subtitle').textContent = `обновлено ${when}`;
}

function setTab(tab) {
  STATE.tab = tab;
  document.querySelectorAll('nav.tabs button').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tab === tab);
  });
  render();
}

async function loadDigest() {
  try {
    STATE.digest = await api('/api/digest');
    document.body.classList.remove('is-offline');
    persist();
  } catch (err) {
    document.body.classList.add('is-offline');
    if (!STATE.digest) toast('Сервер недоступен', true);
  }
  render();
}

async function doRefresh(quiet = false) {
  if (STATE.busy) return;
  setBusy(true);
  try {
    const data = await api('/api/refresh', { method: 'POST', body: '{}' });
    STATE.digest = data.digest;
    document.body.classList.remove('is-offline');
    persist();
    render();
    const newCount = data.stats.new || 0;
    toast(quiet ? 'Готово' : `Новых писем: ${newCount}, разобрано: ${data.stats.analyzed || 0}`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    setBusy(false);
  }
}

/* ------------------------------------------------------------------- init */
async function init() {
  restore();
  const params = new URLSearchParams(location.search);
  if (params.get('tab')) STATE.tab = params.get('tab');

  document.querySelectorAll('nav.tabs button').forEach((btn) => {
    btn.addEventListener('click', () => setTab(btn.dataset.tab));
  });
  $('#btn-refresh').addEventListener('click', () => doRefresh());

  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    STATE.install = event;
    if (STATE.tab === 'settings') render();
  });

  window.addEventListener('online', () => document.body.classList.remove('is-offline'));

  render();
  try { STATE.cfg = await api('/api/state'); } catch (_) { /* offline */ }
  await loadDigest();

  if (navigator.serviceWorker) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
}

init();
