/* calendar.js — календарь: день / неделя / месяц, задачи и автоплан */

const CAL = { view: 'week', anchor: null, data: null, loading: false };

const KIND_LABEL = { spam: 'Спам', fyi: 'Инфо', task: 'Задача', event: 'Встреча' };
const CATEGORY_LABEL = { work: 'Работа', personal: 'Личное', finance: 'Финансы', health: 'Здоровье', other: 'Прочее' };

function isoDate(d) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function parseDate(iso) {
  const [y, m, d] = String(iso).slice(0, 10).split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

function addDays(iso, days) {
  const d = parseDate(iso);
  d.setDate(d.getDate() + days);
  return isoDate(d);
}

function startOfWeek(d) {
  const date = new Date(d);
  const day = (date.getDay() + 6) % 7; // понедельник = 0
  date.setDate(date.getDate() - day);
  return date;
}

function monthMatrix(anchorIso) {
  const first = parseDate(anchorIso);
  first.setDate(1);
  const start = startOfWeek(first);
  const cells = [];
  for (let i = 0; i < 42; i += 1) {
    const d = new Date(start);
    d.setDate(start.getDate() + i);
    cells.push({ iso: isoDate(d), day: d.getDate(), inMonth: d.getMonth() === first.getMonth(), weekend: [0, 6].includes(d.getDay()) });
  }
  return cells;
}

function calendarRange(view, anchorIso) {
  if (view === 'day') return [anchorIso, anchorIso];
  if (view === 'week') {
    const start = isoDate(startOfWeek(parseDate(anchorIso)));
    return [start, addDays(start, 6)];
  }
  const cells = monthMatrix(anchorIso);
  return [cells[0].iso, cells[cells.length - 1].iso];
}

async function loadCalendar(force = false) {
  const anchor = CAL.anchor || isoDate(new Date());
  CAL.anchor = anchor;
  const [start, end] = calendarRange(CAL.view, anchor);
  if (!force && CAL.data && CAL.data.start === start && CAL.data.end === end) return;
  CAL.loading = true;
  try {
    CAL.data = await api(`/api/calendar?start=${start}&end=${end}`);
  } catch (err) {
    toast('Не удалось загрузить календарь: ' + err.message, true);
    CAL.data = { days: [], undated: [] };
  } finally {
    CAL.loading = false;
  }
}

function tasksFor(dateIso) {
  const day = (CAL.data?.days || []).find((item) => item.date === dateIso);
  return day ? day.tasks : [];
}

function taskChip(task) {
  const prio = PRIORITY[task.priority] || PRIORITY.normal;
  const time = task.start_time ? `${esc(task.start_time)} ` : '';
  const shifted = task.shifted ? ' <span class="mini-tag">перенесено</span>' : '';
  const steps = task.steps_total
    ? ` <span class="mini-tag">${task.steps_done}/${task.steps_total}</span>` : '';
  return `<div class="cal-task p-${prio.cls}" data-task-open="${task.id}">
    <span class="cal-time">${time}</span><span class="cal-text">${esc(task.text)}</span>${steps}${shifted}
  </div>`;
}

function renderCalendar() {
  const anchor = CAL.anchor || isoDate(new Date());
  const views = `
    <div class="cal-head">
      <div class="seg">
        <button data-view="day" class="${CAL.view === 'day' ? 'on' : ''}">День</button>
        <button data-view="week" class="${CAL.view === 'week' ? 'on' : ''}">Неделя</button>
        <button data-view="month" class="${CAL.view === 'month' ? 'on' : ''}">Месяц</button>
      </div>
      <div class="cal-actions">
        <button class="icon-btn" data-cal="prev" title="Назад">‹</button>
        <button class="icon-btn" data-cal="today" title="Сегодня">•</button>
        <button class="icon-btn" data-cal="next" title="Вперёд">›</button>
      </div>
    </div>
    <div class="cal-title">${esc(calendarTitle(anchor))}</div>
    <div class="cal-toolbar">
      <button class="btn" id="cal-add">+ Задача</button>
      <button class="btn" id="cal-plan" title="Разгрузить дни с срочными задачами">Автоплан</button>
    </div>`;

  let body = '';
  if (CAL.view === 'month') body = renderMonth(anchor);
  else if (CAL.view === 'week') body = renderWeek(anchor);
  else body = renderDay(anchor);

  const undated = (CAL.data?.undated || []).length
    ? `<div class="section-title">Без даты (${CAL.data.undated.length})</div>` +
      CAL.data.undated.map((t) => taskChip(t)).join('')
    : '';

  $('#view').innerHTML = views + body + undated;
}

function calendarTitle(anchorIso) {
  const d = parseDate(anchorIso);
  const months = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
  if (CAL.view === 'month') return `${months[d.getMonth()]} ${d.getFullYear()}`;
  if (CAL.view === 'day') return `${d.getDate()} ${months[d.getMonth()]} ${d.getFullYear()}`;
  const start = startOfWeek(d);
  const end = new Date(start);
  end.setDate(start.getDate() + 6);
  return `${start.getDate()}.${String(start.getMonth() + 1).padStart(2, '0')} — ${end.getDate()}.${String(end.getMonth() + 1).padStart(2, '0')}`;
}

function renderDay(anchorIso) {
  const tasks = tasksFor(anchorIso);
  if (!tasks.length) {
    return `<div class="empty"><span class="big">🗓</span>На этот день задач нет.<br>Нажмите «+ Задача».</div>`;
  }
  return `<div class="cal-day">${tasks.map(taskChip).join('')}</div>`;
}

function renderWeek(anchorIso) {
  const start = isoDate(startOfWeek(parseDate(anchorIso)));
  const names = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  const today = isoDate(new Date());
  let html = '';
  for (let i = 0; i < 7; i += 1) {
    const date = addDays(start, i);
    const tasks = tasksFor(date);
    html += `<div class="cal-row ${date === today ? 'today' : ''}">
      <div class="cal-date"><b>${names[i]}</b><span>${parseDate(date).getDate()}</span></div>
      <div class="cal-cells">${tasks.length ? tasks.map(taskChip).join('') : '<span class="cal-empty">—</span>'}</div>
    </div>`;
  }
  return html;
}

function renderMonth(anchorIso) {
  const cells = monthMatrix(anchorIso);
  const today = isoDate(new Date());
  const names = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  let html = `<div class="month-grid">${names.map((n) => `<div class="month-head">${n}</div>`).join('')}`;
  for (const cell of cells) {
    const tasks = tasksFor(cell.iso);
    const classes = ['month-cell'];
    if (!cell.inMonth) classes.push('dim');
    if (cell.iso === today) classes.push('today');
    if (cell.weekend) classes.push('weekend');
    const items = tasks.slice(0, 2).map((t) =>
      `<span class="dot p-${(PRIORITY[t.priority] || PRIORITY.normal).cls}" title="${esc(t.text)}"></span>`).join('');
    const more = tasks.length > 2 ? `<span class="more">+${tasks.length - 2}</span>` : '';
    html += `<div class="${classes.join(' ')}" data-day="${cell.iso}">
      <div class="num">${cell.day}</div>
      <div class="dots">${items}${more}</div>
    </div>`;
  }
  html += '</div>';
  return html;
}

/* ------------------------------------------------------------- модалка задачи */
function openTaskModal(task) {
  const isNew = !task;
  const item = task || { text: '', planned_date: isoDate(new Date()), start_time: '09:00', priority: 'normal', category: 'work' };
  const priorityOptions = Object.entries(PRIORITY).map(([key, value]) =>
    `<option value="${key}" ${item.priority === key ? 'selected' : ''}>${value.label}</option>`).join('');
  const categoryOptions = Object.entries(CATEGORY_LABEL).map(([key, value]) =>
    `<option value="${key}" ${item.category === key ? 'selected' : ''}>${value}</option>`).join('');

  const html = `
    <div class="modal show" id="task-modal">
      <div class="modal-box">
        <h3>${isNew ? 'Новая задача' : 'Задача'}</h3>
        <div class="field"><label>Что сделать</label><input id="tm-text" value="${esc(item.text)}" placeholder="Отправить отчёт"></div>
        <div class="field"><label>Дата</label><input id="tm-date" type="date" value="${esc(item.planned_date || '')}"></div>
        <div class="field"><label>Время</label><input id="tm-time" type="time" value="${esc(item.start_time || '')}"></div>
        <div class="field"><label>Приоритет</label><select id="tm-priority">${priorityOptions}</select></div>
        <div class="field"><label>Категория</label><select id="tm-category">${categoryOptions}</select></div>
        <div class="modal-actions">
          ${isNew ? '' : '<button class="btn ghost" id="tm-delete">Удалить</button>'}
          ${isNew ? '' : '<button class="btn ghost" id="tm-done">Готово</button>'}
          <button class="btn primary" id="tm-save">Сохранить</button>
        </div>
      </div>
    </div>`;
  document.body.insertAdjacentHTML('beforeend', html);

  const close = () => { document.getElementById('task-modal')?.remove(); };

  document.getElementById('tm-save').onclick = async () => {
    const payload = {
      text: document.getElementById('tm-text').value.trim(),
      date: document.getElementById('tm-date').value || null,
      time: document.getElementById('tm-time').value || null,
      priority: document.getElementById('tm-priority').value,
      category: document.getElementById('tm-category').value,
    };
    if (!payload.text) return toast('Введите текст задачи', true);
    try {
      if (isNew) await api('/api/tasks/add', { method: 'POST', body: JSON.stringify(payload) });
      else await api('/api/tasks/update', { method: 'POST', body: JSON.stringify({ id: item.id, ...payload }) });
      close();
      CAL.data = null;
      await loadCalendar(true);
      render();
      toast(isNew ? 'Задача добавлена' : 'Сохранено');
    } catch (err) { toast(err.message, true); }
  };

  if (!isNew) {
    document.getElementById('tm-done').onclick = async () => {
      try {
        await api('/api/tasks/update', { method: 'POST', body: JSON.stringify({ id: item.id, done: 1 }) });
        close(); CAL.data = null; await loadCalendar(true); render(); toast('Отмечено выполненным');
      } catch (err) { toast(err.message, true); }
    };
    document.getElementById('tm-delete').onclick = async () => {
      try {
        await api('/api/tasks/delete', { method: 'POST', body: JSON.stringify({ id: item.id }) });
        close(); CAL.data = null; await loadCalendar(true); render(); toast('Удалено');
      } catch (err) { toast(err.message, true); }
    };
  }
}

function bindCalendar() {
  document.querySelectorAll('[data-view]').forEach((btn) => {
    btn.addEventListener('click', () => { CAL.view = btn.dataset.view; CAL.data = null; loadCalendar(true).then(render); });
  });
  document.querySelectorAll('[data-cal]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const step = btn.dataset.cal;
      const anchor = CAL.anchor || isoDate(new Date());
      if (step === 'today') CAL.anchor = isoDate(new Date());
      else if (step === 'prev') CAL.anchor = CAL.view === 'month' ? shiftMonth(anchor, -1) : addDays(anchor, CAL.view === 'week' ? -7 : -1);
      else CAL.anchor = CAL.view === 'month' ? shiftMonth(anchor, 1) : addDays(anchor, CAL.view === 'week' ? 7 : 1);
      CAL.data = null;
      loadCalendar(true).then(render);
    });
  });
  document.querySelectorAll('[data-day]').forEach((cell) => {
    cell.addEventListener('click', () => { CAL.view = 'day'; CAL.anchor = cell.dataset.day; CAL.data = null; loadCalendar(true).then(render); });
  });
  document.querySelectorAll('[data-task-open]').forEach((el) => {
    el.addEventListener('click', (event) => {
      event.stopPropagation();
      const id = Number(el.dataset.taskOpen);
      const all = [...(CAL.data?.days || []).flatMap((d) => d.tasks), ...(CAL.data?.undated || [])];
      const task = all.find((t) => t.id === id);
      if (task) openTaskModal(task);
    });
  });
  const addBtn = document.getElementById('cal-add');
  if (addBtn) addBtn.onclick = () => openTaskModal(null);
  const planBtn = document.getElementById('cal-plan');
  if (planBtn) planBtn.onclick = async () => {
    try {
      const result = await api('/api/tasks/auto-plan', { method: 'POST', body: '{}' });
      CAL.data = null;
      await loadCalendar(true);
      render();
      const moved = (result.moved || []).length;
      toast(moved ? `Перенесено задач: ${moved}` : 'Переносы не нужны');
    } catch (err) { toast(err.message, true); }
  };
}

function shiftMonth(iso, delta) {
  const d = parseDate(iso);
  d.setMonth(d.getMonth() + delta);
  return isoDate(d);
}

function openPasteModal() {
  const html = `
    <div class="modal show" id="paste-modal">
      <div class="modal-box">
        <h3>Вставить сообщение</h3>
        <div class="field">
          <label>Откуда</label>
          <select id="pm-source">
            <option value="telegram">Telegram</option>
            <option value="whatsapp">WhatsApp</option>
            <option value="mail">Почта</option>
            <option value="manual">Другое</option>
          </select>
        </div>
        <div class="field"><label>Отправитель</label><input id="pm-sender" placeholder="Имя / @ник"></div>
        <div class="field"><label>Текст</label><textarea id="pm-body" rows="7" placeholder="Скопируйте сообщение сюда..."></textarea></div>
        <div class="modal-actions">
          <button class="btn ghost" id="pm-cancel">Отмена</button>
          <button class="btn primary" id="pm-save">Разобрать</button>
        </div>
      </div>
    </div>`;
  document.body.insertAdjacentHTML('beforeend', html);
  const close = () => document.getElementById('paste-modal')?.remove();
  document.getElementById('pm-cancel').onclick = close;
  document.getElementById('pm-save').onclick = async () => {
    const body = document.getElementById('pm-body').value.trim();
    if (!body) return toast('Вставьте текст', true);
    try {
      const data = await api('/api/messages/add', {
        method: 'POST',
        body: JSON.stringify({
          body,
          source: document.getElementById('pm-source').value,
          sender: document.getElementById('pm-sender').value.trim() || 'вручную',
        }),
      });
      STATE.digest = data.digest;
      persist();
      close();
      CAL.data = null;
      setTab('summary');
      toast('Сообщение разобрано');
    } catch (err) { toast(err.message, true); }
  };
}
