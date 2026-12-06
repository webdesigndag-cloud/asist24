/**
 * Asist24 — мост WhatsApp.
 *
 * Работает как «связанное устройство» (как WhatsApp Web): держит сессию,
 * показывает QR для привязки, буферизует входящие сообщения и отдаёт их
 * серверу ассистента по HTTP. Ничего не отправляет.
 */

'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');
const QRCode = require('qrcode');
const pino = require('pino');

const baileys = require('@whiskeysockets/baileys');
const makeWASocket = baileys.default;
const { useMultiFileAuthState, DisconnectReason, fetchLatestBaileysVersion, Browsers, downloadMediaMessage } = baileys;

const DATA_DIR = process.env.DATA_DIR || '/data';
const PORT = Number(process.env.PORT || 3001);
const AUTH_DIR = path.join(DATA_DIR, 'auth');
const MESSAGES_FILE = path.join(DATA_DIR, 'messages.json');
const MEDIA_DIR = path.join(DATA_DIR, 'media');
const MAX_MESSAGES = 2000;

const logger = pino({ level: 'warn' });

const state = {
  connected: false,
  user: null,
  qrPng: null,
  qrUpdatedAt: null,
  lastError: null,
  startedAt: new Date().toISOString(),
  messages: [],
  seq: 0,
  sock: null,
};

// ---------------------------------------------------------------- хранилище
fs.mkdirSync(AUTH_DIR, { recursive: true });
fs.mkdirSync(MEDIA_DIR, { recursive: true });

function loadMessages() {
  try {
    if (fs.existsSync(MESSAGES_FILE)) {
      const raw = JSON.parse(fs.readFileSync(MESSAGES_FILE, 'utf8'));
      const loaded = Array.isArray(raw.messages) ? raw.messages.slice(-MAX_MESSAGES) : [];
      state.messages = loaded.filter((item) => !item.isGroup);
      state.seq = Number(raw.seq || state.messages.length);
    }
  } catch (error) {
    console.error('не удалось прочитать буфер сообщений:', error.message);
  }
}

let saveTimer = null;
function saveMessages() {
  if (saveTimer) return;
  saveTimer = setTimeout(() => {
    saveTimer = null;
    try {
      fs.writeFileSync(MESSAGES_FILE, JSON.stringify({
        seq: state.seq,
        messages: state.messages.slice(-MAX_MESSAGES),
      }));
    } catch (error) {
      console.error('не удалось сохранить буфер:', error.message);
    }
  }, 1000);
}

// ---------------------------------------------------------------- сообщения
const groupCache = new Map();

async function chatTitle(jid) {
  if (!jid) return 'WhatsApp';
  if (!jid.endsWith('@g.us')) return jid.replace('@s.whatsapp.net', '');
  if (groupCache.has(jid)) return groupCache.get(jid);
  try {
    const meta = await state.sock.groupMetadata(jid);
    const title = meta && meta.subject ? meta.subject : 'Группа';
    groupCache.set(jid, title);
    return title;
  } catch (error) {
    return 'Группа';
  }
}

function extractText(message) {
  if (!message) return '';
  if (message.conversation) return message.conversation;
  if (message.extendedTextMessage && message.extendedTextMessage.text) {
    return message.extendedTextMessage.text;
  }
  if (message.imageMessage && message.imageMessage.caption) return message.imageMessage.caption;
  if (message.videoMessage && message.videoMessage.caption) return message.videoMessage.caption;
  if (message.documentMessage && message.documentMessage.caption) return message.documentMessage.caption;
  return '';
}

async function handleMessage(msg) {
  try {
    const key = msg.key || {};
    if (key.fromMe) return;
    if (!key.remoteJid || key.remoteJid === 'status@broadcast') return;
    if (msg.message && (msg.message.protocolMessage || msg.message.reactionMessage)) return;

    let text = extractText(msg.message).trim();
    const attachments = [];
    const media = msg.message && (msg.message.imageMessage || msg.message.documentMessage);
    if (media) {
      try {
        const buffer = await downloadMediaMessage(msg, 'buffer', {},
          { logger, reuploadRequest: state.sock.updateMediaMessage });
        const doc = msg.message.documentMessage;
        const original = doc && doc.fileName ? String(doc.fileName) : '';
        const safe = original.replace(/[\\/:*?"<>|]+/g, '_').slice(0, 120);
        const filename = safe || `${key.id || Date.now()}.jpg`;
        fs.writeFileSync(path.join(MEDIA_DIR, filename), buffer);
        attachments.push({ filename, mime: (doc && doc.mimetype) || 'application/octet-stream' });
      } catch (error) {
        console.error('медиа не скачано:', error.message);
      }
    }
    if (!text && !attachments.length) return;
    if (!text) text = '[фото]';

    const jid = key.remoteJid;
    const isGroup = jid.endsWith('@g.us');
    if (isGroup || jid.endsWith('@broadcast') || jid.endsWith('@newsletter')) return;
    const chat = await chatTitle(jid);
    const senderName = msg.pushName || (isGroup ? 'участник' : chat);
    const timestamp = Number(msg.messageTimestamp || 0) * 1000 || Date.now();

    state.seq += 1;
    state.messages.push({
      seq: state.seq,
      id: key.id || `local-${state.seq}`,
      chat,
      chatId: jid,
      isGroup,
      sender: senderName,
      text: text.slice(0, 4000),
      attachments,
      ts: new Date(timestamp).toISOString(),
    });
    if (state.messages.length > MAX_MESSAGES) {
      state.messages = state.messages.slice(-MAX_MESSAGES);
    }
    saveMessages();
    console.log(`[wa] ${chat} / ${senderName}: ${text.slice(0, 60)}`);
  } catch (error) {
    console.error('ошибка обработки сообщения:', error.message);
  }
}

// ---------------------------------------------------------------- WhatsApp
async function startSocket() {
  const { state: authState, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  let version = null;
  try {
    const latest = await fetchLatestBaileysVersion();
    version = latest.version;
  } catch (error) {
    console.error('версия WhatsApp не получена:', error.message);
  }

  const sock = makeWASocket({
    version,
    auth: authState,
    logger,
    browser: Browsers.ubuntu('Chrome'),
    markOnlineOnConnect: false,
    syncFullHistory: false,
    generateHighQualityLinkPreview: false,
  });
  state.sock = sock;

  sock.ev.on('creds.update', saveCreds);

  sock.ev.on('connection.update', async (update) => {
    const { connection, lastDisconnect, qr } = update;

    if (qr) {
      try {
        state.qrPng = await QRCode.toBuffer(qr, { width: 512, margin: 1 });
        state.qrUpdatedAt = new Date().toISOString();
        console.log('[wa] получен QR, откройте /qr.png');
      } catch (error) {
        console.error('QR не сформирован:', error.message);
      }
    }

    if (connection === 'open') {
      state.connected = true;
      state.qrPng = null;
      state.user = sock.user ? (sock.user.id || sock.user.name) : null;
      state.lastError = null;
      console.log('[wa] подключено как', state.user);
    }

    if (connection === 'close') {
      state.connected = false;
      const code = lastDisconnect && lastDisconnect.error
        ? lastDisconnect.error.output && lastDisconnect.error.output.statusCode
        : null;
      state.lastError = `закрыто (${code || 'unknown'})`;
      console.log('[wa] соединение закрыто:', state.lastError);
      const loggedOut = code === DisconnectReason.loggedOut;
      if (loggedOut) {
        console.log('[wa] сессия отвязана, нужен новый QR');
        try {
          fs.rmSync(AUTH_DIR, { recursive: true, force: true });
        } catch (error) {
          console.error(error.message);
        }
        fs.mkdirSync(AUTH_DIR, { recursive: true });
      }
      setTimeout(startSocket, loggedOut ? 3000 : 5000);
    }
  });

  sock.ev.on('messages.upsert', async (payload) => {
    const messages = payload.messages || [];
    for (const message of messages) {
      await handleMessage(message);
    }
  });
}

// ---------------------------------------------------------------- HTTP
function json(res, code, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': Buffer.byteLength(body) });
  res.end(body);
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');

  if (url.pathname === '/health') {
    return json(res, 200, { ok: true, connected: state.connected });
  }

  if (url.pathname === '/status') {
    return json(res, 200, {
      connected: state.connected,
      user: state.user,
      qrAvailable: Boolean(state.qrPng),
      qrUpdatedAt: state.qrUpdatedAt,
      lastError: state.lastError,
      startedAt: state.startedAt,
      seq: state.seq,
      buffered: state.messages.length,
    });
  }

  if (url.pathname === '/qr.png') {
    if (!state.qrPng) {
      return json(res, 404, { error: state.connected ? 'уже подключено' : 'QR ещё не готов' });
    }
    res.writeHead(200, { 'Content-Type': 'image/png', 'Cache-Control': 'no-store' });
    return res.end(state.qrPng);
  }


  if (url.pathname === '/send' && req.method === 'POST') {
    let raw = '';
    req.on('data', (chunk) => { raw += chunk; });
    req.on('end', async () => {
      try {
        const payload = JSON.parse(raw || '{}');
        const jid = String(payload.chat_id || '').trim();
        const text = String(payload.text || '').trim();
        if (!jid || !text) return json(res, 400, { ok: false, error: 'нужны chat_id и text' });
        if (!state.connected || !state.sock) {
          return json(res, 503, { ok: false, error: 'WhatsApp не подключён (нет сессии)' });
        }
        const sent = await state.sock.sendMessage(jid, { text });
        return json(res, 200, { ok: true, id: sent && sent.key ? sent.key.id : null });
      } catch (error) {
        return json(res, 502, { ok: false, error: error.message });
      }
    });
    return;
  }

  if (url.pathname.startsWith('/media/')) {
    const name = path.basename(url.pathname);
    const file = path.join(MEDIA_DIR, name);
    if (!fs.existsSync(file)) return json(res, 404, { error: 'нет файла' });
    const ext = name.split('.').pop().toLowerCase();
    const types = { jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', webp: 'image/webp' };
    res.writeHead(200, { 'Content-Type': types[ext] || 'application/octet-stream' });
    return res.end(fs.readFileSync(file));
  }

  if (url.pathname === '/messages') {
    const since = Number(url.searchParams.get('since') || 0);
    const limit = Math.min(Number(url.searchParams.get('limit') || 100), 500);
    const items = state.messages.filter((item) => item.seq > since).slice(0, limit);
    return json(res, 200, { messages: items, seq: state.seq });
  }

  if (url.pathname === '/logout' && req.method === 'POST') {
    state.connected = false;
    try {
      if (state.sock) await_logout(state.sock);
    } catch (error) {
      console.error(error.message);
    }
    return json(res, 200, { ok: true });
  }

  return json(res, 404, { error: 'not found' });
});

function await_logout(sock) {
  sock.logout().catch(() => {});
}

loadMessages();
startSocket().catch((error) => {
  console.error('не удалось запустить WhatsApp:', error.message);
  state.lastError = error.message;
  setTimeout(startSocket, 10000);
});

server.listen(PORT, '0.0.0.0', () => {
  console.log(`[wa] мост слушает :${PORT}, данные в ${DATA_DIR}`);
});
