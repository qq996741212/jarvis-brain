/* 三秋 · 前端逻辑（原生 JS，无构建步骤） */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const SAN = window.sanqiu || null;

const PRESETS = [
  { name: '贾维斯本地 brain', base: 'http://127.0.0.1:11434/v1', model: 'jarvis-brain' },
  { name: 'DeepSeek', base: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  { name: 'DeepSeek R1', base: 'https://api.deepseek.com/v1', model: 'deepseek-reasoner' },
  { name: 'OpenAI', base: 'https://api.openai.com/v1', model: 'gpt-4o' },
  { name: 'OpenRouter', base: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini' },
  { name: '硅基流动', base: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3' },
];

// 本机 Ollama 里已装的 jarvis 模型（/api/models 动态取，按时间新→旧）
let localPresets = [];
function setLocalModels(models) {
  const jarvis = (models || []).filter((m) => /jarvis/i.test(m.name || ''))
    .sort((a, b) => String(b.modified || '').localeCompare(String(a.modified || '')));
  localPresets = jarvis.map((m, i) => ({
    name: (i === 0 ? '本地最新 · ' : '本地 · ') + m.name.replace(/:latest$/, ''),
    base: 'http://127.0.0.1:11434/v1', model: m.name, local: true,
  }));
}
function allPresets() {
  const localNames = new Set(localPresets.map((p) => p.model));
  return localPresets.concat(PRESETS.filter((p) => !localNames.has(p.model)));
}

let pendingFiles = [];   // 已拖入/粘贴/选择的附件路径（下一条消息带上）

const state = {
  sessions: [], cur: null,
  cfg: { base: '', model: '' }, hasKey: false,
  skills: [], memory: '', tools: [], dataDir: '', info: {},
  view: 'chat', busy: false, query: '',
};

/* ---------------------------------------------------------------- 工具函数 */
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const uid = () => Math.random().toString(36).slice(2, 10);
const fmtArgs = (a) => { try { const s = JSON.stringify(a); return s === '{}' ? '' : s; } catch (e) { return ''; } };

function toast(msg) {
  const t = $('#toast'); t.textContent = msg; t.classList.add('on');
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), 2200);
}

function mdInline(s) {
  s = esc(s);
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  s = s.replace(/(https?:\/\/[^\s<）)】]+)/g, '<a href="$1" target="_blank" rel="noreferrer">$1</a>');
  return s;
}
function renderBlocks(t) {
  const html = []; let list = null;
  const close = () => { if (list) { html.push(`</${list}>`); list = null; } };
  for (const raw of t.split('\n')) {
    const line = raw.trimEnd();
    if (!line.trim()) { close(); continue; }
    let m;
    if ((m = line.match(/^(#{1,3})\s+(.*)$/))) { close(); const n = m[1].length; html.push(`<h${n}>${mdInline(m[2])}</h${n}>`); continue; }
    if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { if (list !== 'ul') { close(); html.push('<ul>'); list = 'ul'; } html.push(`<li>${mdInline(m[1])}</li>`); continue; }
    if ((m = line.match(/^\s*\d+[.)、]\s+(.*)$/))) { if (list !== 'ol') { close(); html.push('<ol>'); list = 'ol'; } html.push(`<li>${mdInline(m[1])}</li>`); continue; }
    if ((m = line.match(/^>\s?(.*)$/))) { close(); html.push(`<blockquote>${mdInline(m[1])}</blockquote>`); continue; }
    close(); html.push(`<p>${mdInline(line)}</p>`);
  }
  close(); return html.join('');
}
function renderMd(text) {
  let t = String(text || '');
  if ((t.match(/```/g) || []).length % 2 === 1) t += '\n```'; // 流式输出时代码块还没闭合
  const out = []; const re = /```([\w+-]*)\n?([\s\S]*?)```/g; let last = 0, m;
  while ((m = re.exec(t))) {
    if (m.index > last) out.push(renderBlocks(t.slice(last, m.index)));
    out.push(`<pre><code>${esc(m[2].replace(/\n$/, ''))}</code></pre>`);
    last = m.index + m[0].length;
  }
  if (last < t.length) out.push(renderBlocks(t.slice(last)));
  return out.join('');
}

async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  return r.json();
}

/* ---------------------------------------------------------------- 主题 */
// 主题存 config.json（服务端）而不是 localStorage：端口每次启动都变，localStorage 的 origin 跟着变，存不住
function themePref() {
  return (state.cfg && state.cfg.theme) || localStorage.getItem('sanqiu.theme') || 'dark';
}
function applyTheme() {
  const pref = themePref();
  let t = pref;
  if (pref === 'system') t = window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  document.documentElement.dataset.theme = t;
  $$('#themeSeg button').forEach((b) => b.classList.toggle('on', b.dataset.theme === pref));
}
function setTheme(pref) {
  localStorage.setItem('sanqiu.theme', pref);
  state.cfg.theme = pref;
  applyTheme();
  api('/api/config', { theme: pref }).catch(() => {});
}
window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { if (themePref() === 'system') applyTheme(); });

/* ---------------------------------------------------------------- 会话 */
function newSession() {
  const s = { id: uid(), title: '新对话', createdAt: Date.now(), updatedAt: Date.now(), messages: [] };
  state.sessions.unshift(s); state.cur = s;
  if (state.view !== 'chat') switchView('chat');
  renderSidebar(); renderChat(); saveSessions();
  $('#input').focus();
  return s;
}
function openSession(id) {
  const s = state.sessions.find((x) => x.id === id); if (!s) return;
  state.cur = s;
  if (state.view !== 'chat') switchView('chat');
  renderSidebar(); renderChat();
}
function delSession(id) {
  const i = state.sessions.findIndex((x) => x.id === id); if (i < 0) return;
  const [gone] = state.sessions.splice(i, 1);
  if (state.cur === gone) { state.cur = state.sessions[0] || null; if (!state.cur) newSession(); }
  renderSidebar(); renderChat(); saveSessions();
}
let saveTimer = null;
function saveSessions() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    const slim = state.sessions.map((s) => ({
      id: s.id, title: s.title, createdAt: s.createdAt || Date.now(), updatedAt: s.updatedAt || Date.now(),
      messages: (s.messages || []).filter((m) => m.role !== 'confirm').map((m) => ({
        role: m.role, content: m.content, err: m.err || undefined,
        tools: m.tools && m.tools.length ? m.tools.map((t) => ({ id: t.id, name: t.name, args: t.args, state: t.state, output: t.output, open: t.open })) : undefined,
      })),
    }));
    api('/api/sessions', { sessions: slim }).catch(() => {});
  }, 350);
}

function groupLabel(ts) {
  const d = new Date(ts), now = new Date();
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = (day(now) - day(d)) / 86400000;
  if (diff <= 0) return '今天';
  if (diff === 1) return '昨天';
  if (diff < 7) return '最近 7 天';
  return '更早';
}
function renderSidebar() {
  const list = $('#sessionList');
  const q = state.query.trim().toLowerCase();
  const items = state.sessions.filter((s) => !q || (s.title || '').toLowerCase().includes(q));
  if (!items.length) {
    list.innerHTML = `<div class="sess-empty">${q ? '没有匹配的对话' : '还没有对话，点上面「新对话」开始。'}</div>`;
    return;
  }
  const sorted = items.slice().sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
  const groups = new Map();
  for (const s of sorted) {
    const g = groupLabel(s.updatedAt || Date.now());
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(s);
  }
  let html = '';
  for (const [g, arr] of groups) {
    html += `<div class="sgroup">${g}</div>`;
    for (const s of arr) {
      html += `<div class="sess ${state.cur && s.id === state.cur.id ? 'on' : ''}" data-id="${s.id}">
        <span class="t">${esc(s.title || '新对话')}</span>
        <span class="x" data-del="${s.id}" title="删除">✕</span></div>`;
    }
  }
  list.innerHTML = html;
  list.querySelectorAll('.sess').forEach((el) => {
    el.addEventListener('click', (e) => {
      const d = e.target.dataset.del;
      if (d) { e.stopPropagation(); delSession(d); return; }
      openSession(el.dataset.id);
    });
  });
}

/* ---------------------------------------------------------------- 渲染对话 */
function toolCard(t) {
  const label = { running: '运行中', ok: '完成', err: '失败', wait: '待确认' }[t.state] || '';
  const out = t.output || '';
  return `<details class="tool ${t.state}" data-tid="${esc(t.id || '')}" ${t.open ? 'open' : ''}>
    <summary><span class="tname">${esc(t.name)}</span><span class="targs">${esc(fmtArgs(t.args))}</span><span class="tstate">${label}</span></summary>
    ${out ? `<pre class="tpre">${esc(out)}</pre>` : ''}
  </details>`;
}

function renderChat(scrollBottom = true) {
  const box = $('#chat'); const cur = state.cur;
  $('#chatTitle').textContent = cur ? (cur.title || '新对话') : '新对话';
  $('#tbTitle').textContent = cur && cur.title !== '新对话' ? cur.title : '';
  if (!cur || !cur.messages.length) {
    box.innerHTML = `<div class="welcome">
      <div class="big">先生好，我是贾维斯</div>
      <div class="sub">三秋的桌面管家。可以让我运行命令、读写文件、抓网页、截屏、看窗口控件并点击，<br>或者把一条事实「记住」。先在设置里填好接口和 Key。</div>
      <div class="sugg">
        <button data-say="看看现在电脑上开着什么窗口">看看现在开着什么窗口</button>
        <button data-say="截个屏我看看">截个屏我看看</button>
        <button data-say="记住：先生习惯晚上干活">记住：我习惯晚上干活</button>
        <button data-say="列一下桌面上有什么文件">列一下桌面上的文件</button>
      </div></div>`;
    box.querySelectorAll('[data-say]').forEach((b) => b.onclick = () => { $('#input').value = b.dataset.say; autosize(); send(); });
    return;
  }
  box.innerHTML = cur.messages.map((m, idx) => {
    if (m.role === 'user') return `<div class="msg user"><div class="bubble">${esc(m.content)}</div></div>`;
    if (m.role === 'confirm') {
      return `<div class="confirm-card"><div class="ct">⚠ 需要先生确认</div><div>${esc(m.prompt)}</div>
        <div class="row"><button class="ok" data-cok="${idx}">允许执行</button><button class="no" data-cno="${idx}">取消</button></div></div>`;
    }
    const tools = (m.tools || []).map(toolCard).join('');
    const typing = m.streaming && !m.content ? '<span class="typing"><i></i><i></i><i></i></span>' : '';
    return `<div class="msg assistant">
      <div class="head"><img class="avatar" src="logo.png" alt=""><span>贾维斯</span></div>
      ${tools ? `<div class="tools">${tools}</div>` : ''}
      <div class="content">${renderMd(m.content)}${typing}</div>
      ${m.err ? `<div class="err-card">${esc(m.err)}</div>` : ''}
    </div>`;
  }).join('');

  box.querySelectorAll('details.tool').forEach((d) => {
    d.addEventListener('toggle', () => {
      const msg = findToolOwner(cur, d.dataset.tid); if (msg) { const t = msg.tools.find((x) => (x.id || '') === d.dataset.tid); if (t) t.open = d.open; }
    });
  });
  box.querySelectorAll('[data-cok]').forEach((b) => b.onclick = () => resolveConfirm(+b.dataset.cok, true));
  box.querySelectorAll('[data-cno]').forEach((b) => b.onclick = () => resolveConfirm(+b.dataset.cno, false));

  if (scrollBottom) { const sc = $('#chatScroll'); sc.scrollTop = sc.scrollHeight; }
}
function findToolOwner(sess, tid) {
  if (!tid) return null;
  for (let i = sess.messages.length - 1; i >= 0; i--) {
    const m = sess.messages[i];
    if (m.tools && m.tools.some((t) => (t.id || '') === tid)) return m;
  }
  return null;
}

let rafPending = false;
function scheduleRender() {
  if (rafPending) return;
  rafPending = true;
  requestAnimationFrame(() => { rafPending = false; renderChat(true); });
}

/* ---------------------------------------------------------------- 流式对话 */
function lastAssistant(sess) {
  for (let i = sess.messages.length - 1; i >= 0; i--) if (sess.messages[i].role === 'assistant') return sess.messages[i];
  return null;
}
function apiMessages(sess) {
  return sess.messages
    .filter((m) => (m.role === 'user' || m.role === 'assistant') && m.content && m.content.trim())
    .map((m) => ({ role: m.role, content: m.content }));
}

function setBusy(b) {
  state.busy = b;
  $('#send').disabled = b;
  $('#input').disabled = false;
}

function handleEvent(ev, target) {
  const sess = state.cur;
  if (ev.type === 'delta') { target.content += ev.text; scheduleRender(); return; }
  if (ev.type === 'delta_reset') { target.content = ''; scheduleRender(); return; }
  if (ev.type === 'tool') {
    let t = (target.tools || []).find((x) => ev.id && x.id === ev.id);
    if (t) { t.state = 'running'; t.name = ev.name; t.args = ev.args; }
    else { target.tools = target.tools || []; target.tools.push({ id: ev.id, name: ev.name, args: ev.args, state: 'running', output: '' }); }
    scheduleRender(); return;
  }
  if (ev.type === 'tool_result') {
    const t = (target.tools || []).find((x) => x.id === ev.id);
    if (t) { t.state = ev.confirm ? 'wait' : (ev.ok ? 'ok' : 'err'); t.output = ev.output || ''; }
    scheduleRender(); return;
  }
  if (ev.type === 'confirm') {
    sess.messages.push({ role: 'confirm', prompt: ev.prompt, confirm_id: ev.confirm_id });
    scheduleRender(); return;
  }
  if (ev.type === 'done') {
    // done 带回来的 history 是服务端规整过的最终文本（去掉 <tool_call>、折叠重复句），以它为准
    if (ev.history) { const last = ev.history.filter((m) => m.role === 'assistant').pop(); if (last && last.content) target.content = last.content; }
    if (ev.note) target.content = (target.content ? target.content + '\n\n' : '') + ev.note;
    target.streaming = false; scheduleRender(); return;
  }
  if (ev.type === 'error') { target.streaming = false; target.err = ev.error || '未知错误'; scheduleRender(); }
}

async function streamTurn(payload, target) {
  try {
    const res = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    const ct = (res.headers.get('content-type') || '').toLowerCase();
    if (!ct.includes('event-stream')) {
      const j = await res.json().catch(() => ({}));
      throw new Error(j.error || ('HTTP ' + res.status));
    }
    const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        for (const line of chunk.split('\n')) {
          if (!line.startsWith('data:')) continue;
          try { handleEvent(JSON.parse(line.slice(5).trim()), target); } catch (e) {}
        }
      }
    }
  } catch (e) {
    target.streaming = false;
    target.err = (e && e.message) || String(e);
  }
  target.streaming = false;
}

/* ---------------------------------------------------------------- 附件（拖入 / 粘贴 / 选择） */
function renderAttach() {
  const row = $('#attachRow');
  if (!row) return;
  row.innerHTML = pendingFiles.map((p, i) => {
    const name = p.split(/[\\/]/).pop();
    return `<span class="attach-chip" title="${esc(p)}">📎 ${esc(name)}<button data-rm="${i}" title="移除">✕</button></span>`;
  }).join('');
  row.style.display = pendingFiles.length ? 'flex' : 'none';
  row.querySelectorAll('[data-rm]').forEach((b) => b.onclick = () => { pendingFiles.splice(+b.dataset.rm, 1); renderAttach(); });
}
function addFiles(paths) {
  let added = 0;
  for (const p of paths || []) {
    if (p && !pendingFiles.includes(p)) { pendingFiles.push(p); added++; }
  }
  if (added) { renderAttach(); autosize(); toast('已添加 ' + added + ' 个文件'); }
}
function pathOfFile(f) {
  if (SAN && SAN.pathForFile) { try { const p = SAN.pathForFile(f); if (p) return p; } catch (e) {} }
  return (f && f.path) || '';
}

async function send() {
  if (state.busy) return;
  const input = $('#input');
  const text = input.value.trim();
  const files = pendingFiles.slice();
  if (!text && !files.length) return;
  if (text.startsWith('/')) { handleSlash(text); input.value = ''; autosize(); return; }
  if (!state.hasKey) { openSettings(); return toast('先在设置里填 API Key'); }
  let fullText = text;
  if (files.length) {
    fullText = (text || '看看这些文件') + '\n\n【附带文件】\n' + files.map((f) => '- ' + f).join('\n')
      + '\n（这些是本机文件，需要时用 read_file / list_dir 读取，不要编内容）';
  }
  const sess = state.cur || newSession();
  if (!sess.messages.length || sess.title === '新对话') sess.title = (text || files[0].split(/[\\/]/).pop()).replace(/\s+/g, ' ').slice(0, 24);
  pendingFiles = []; renderAttach();
  sess.messages.push({ role: 'user', content: fullText });
  sess.updatedAt = Date.now();
  input.value = ''; autosize();
  const target = { role: 'assistant', content: '', tools: [], streaming: true };
  sess.messages.push(target);
  renderSidebar(); renderChat(); saveSessions();
  setBusy(true);
  await streamTurn({ messages: apiMessages(sess) }, target);
  setBusy(false); renderChat(); saveSessions();
}

async function resolveConfirm(idx, ok) {
  if (state.busy) return;
  const sess = state.cur; const m = sess.messages[idx];
  if (!m || m.role !== 'confirm') return;
  sess.messages.splice(idx, 1);
  const target = lastAssistant(sess);
  if (!ok) {
    const wait = target.tools && target.tools.find((t) => t.state === 'wait');
    if (wait) { wait.state = 'err'; wait.output = '先生取消了：' + m.prompt; }
    renderChat(); saveSessions(); return;
  }
  const wait = target.tools && target.tools.find((t) => t.state === 'wait');
  if (wait) wait.state = 'running';
  m.decided = true;
  renderChat();
  setBusy(true);
  target.streaming = true;
  await streamTurn({ confirm: true, confirm_id: m.confirm_id }, target);
  setBusy(false); renderChat(); saveSessions();
}

/* ---------------------------------------------------------------- 输入框 / 斜杠命令 */
function autosize() {
  const t = $('#input'); t.style.height = 'auto'; t.style.height = Math.min(190, Math.max(24, t.scrollHeight)) + 'px';
}
function handleSlash(text) {
  const cmd = text.split(/\s+/)[0].toLowerCase();
  if (cmd === '/new') return newSession();
  if (cmd === '/clear') { if (state.cur) { state.cur.messages = []; renderChat(); saveSessions(); } return toast('已清空当前对话'); }
  if (cmd === '/model') { openModelMenu($('#modelBtn')); return; }
  if (cmd === '/theme') { setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'); return; }
  if (cmd === '/memory') { switchView('memory'); return; }
  if (cmd === '/settings') { openSettings(); return; }
  if (cmd === '/help') {
    const sess = state.cur || newSession();
    sess.messages.push({ role: 'assistant', content: '可用命令：\n- `/new` 新对话\n- `/clear` 清空当前对话\n- `/model` 切换模型\n- `/theme` 切换深浅色\n- `/memory` 打开记忆\n- `/settings` 打开设置\n\n工具：' + state.tools.map((t) => '`' + t.name + '`').join('、') });
    renderChat(); return;
  }
  toast('未知命令：' + cmd + '（/help 看列表）');
}

/* ---------------------------------------------------------------- 视图 / 面板 */
function switchView(v) {
  state.view = v;
  $$('.rail-btn[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === v));
  if (v === 'chat') { $('#chatView').classList.add('on'); $('#panelView').classList.remove('on'); return; }
  $('#chatView').classList.remove('on'); $('#panelView').classList.add('on');
  renderPanel();
}
function renderPanel() {
  const v = state.view; const p = $('#panel');
  if (v === 'agents') {
    p.innerHTML = `<h2>智能体</h2><div class="sub">本机只跑一个智能体「贾维斯」，它由三秋的工具层驱动。</div>
      <div class="cards">
        <div class="card"><h3>贾维斯</h3><p>模型：${esc(state.cfg.model || '—')}<br>接口：${esc(state.cfg.base || '—')}<br>Key：${state.hasKey ? '已配置' : '未配置'}</p>
          <div class="chips"><span class="chip plain" id="pGoSet" style="cursor:pointer">去设置</span></div></div>
        <div class="card"><h3>系统提示</h3><p>中文短答，先结论后解释；危险操作先请先生确认；不编造，没验证不说做好了。</p></div>
        <div class="card"><h3>工具</h3><div class="chips">${state.tools.map((t) => `<span class="chip" title="${esc(t.desc)}">${esc(t.name)}</span>`).join('')}</div></div>
      </div>`;
    const go = p.querySelector('#pGoSet'); if (go) go.onclick = openSettings;
    return;
  }
  if (v === 'memory') {
    p.innerHTML = `<h2>记忆</h2><div class="sub">长期记忆存在本机 memory.md，每轮对话都会读给模型。</div>
      <div class="prebox">${esc(state.memory || '（还没有记忆。跟贾维斯说「记住：……」就会写进来）')}</div>`;
    return;
  }
  if (v === 'library') {
    p.innerHTML = `<h2>资源库</h2><div class="sub">技能和工具清单，都随本机程序走。</div>
      <div class="cards">
        <div class="card"><h3>技能（${state.skills.length}）</h3><p>skills 目录下的 .md，每轮注入系统提示。</p>
          <div class="chips">${state.skills.map((s) => `<span class="chip">${esc(s.name)}</span>`).join('') || '<span class="chip plain">暂无</span>'}</div></div>
        <div class="card"><h3>数据目录</h3><p class="mono">${esc(state.dataDir)}</p></div>
      </div>
      ${state.skills.map((s) => `<h3 style="margin:18px 0 0;font-size:14px">${esc(s.name)}</h3><div class="prebox">${esc(s.text)}</div>`).join('')}
      <div class="card" style="margin-top:14px"><h3>工具清单</h3>
        ${state.tools.map((t) => `<div class="toolrow"><b>${esc(t.name)}</b><span>${esc(t.desc)}</span></div>`).join('')}</div>`;
    return;
  }
  if (v === 'routines') {
    p.innerHTML = `<h2>例行任务</h2><div class="sub">定时任务还没接入。</div>
      <div class="card"><h3>打算做什么</h3><p>以后可以在这里建「每天 8:00 总结待办」「每小时检查一次某个网页」这类任务。<br>现在可以让贾维斯手动跑，或者先记一条长期记忆。</p></div>`;
    return;
  }
  p.innerHTML = `<h2>${esc(v)}</h2>`;
}

/* ---------------------------------------------------------------- 命令面板 */
const ACTIONS = () => [
  { title: '新对话', key: 'Ctrl N', run: newSession },
  { title: '打开设置', key: 'Ctrl ,', run: openSettings },
  { title: '切换深浅色', run: () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark') },
  { title: '切换模型', run: () => openModelMenu($('#modelBtn')) },
  { title: '查看记忆', run: () => switchView('memory') },
  { title: '查看资源库', run: () => switchView('library') },
];
let palSel = 0, palItems = [];
function openPalette() {
  $('#palette').classList.add('on'); const inp = $('#paletteInput'); inp.value = ''; renderPalette(); setTimeout(() => inp.focus(), 20);
}
function closePalette() { $('#palette').classList.remove('on'); }
function renderPalette() {
  const q = $('#paletteInput').value.trim().toLowerCase();
  palItems = [];
  const acts = ACTIONS().filter((a) => !q || a.title.toLowerCase().includes(q)).map((a) => ({ kind: 'act', ...a }));
  const sess = state.sessions.filter((s) => q && (s.title || '').toLowerCase().includes(q)).slice(0, 6).map((s) => ({ kind: 'sess', title: s.title, run: () => openSession(s.id) }));
  palItems = acts.concat(sess);
  palSel = Math.min(palSel, Math.max(0, palItems.length - 1));
  const html = palItems.map((it, i) => `<div class="pal-item ${i === palSel ? 'on' : ''}" data-i="${i}">
    <span class="ic">${it.kind === 'sess' ? '💬' : '›'}</span><span>${esc(it.title)}</span>${it.key ? `<span class="k">${it.key}</span>` : ''}</div>`).join('')
    || '<div class="sess-empty">没有匹配</div>';
  $('#paletteList').innerHTML = (acts.length ? '<div class="pal-group">操作</div>' : '') + html;
  $$('#paletteList .pal-item').forEach((el) => el.onclick = () => { closePalette(); palItems[+el.dataset.i].run(); });
}
function runPaletteSel() {
  if (palItems[palSel]) { closePalette(); palItems[palSel].run(); }
}

/* ---------------------------------------------------------------- 设置 */
function openSettings() {
  api('/api/models').then((r) => { setLocalModels(r && r.models); renderPresets(); }).catch(() => {});
  loadVoice();
  $('#cfgBase').value = state.cfg.base || '';
  $('#cfgModel').value = state.cfg.model || '';
  $('#cfgKey').value = '';
  $('#cfgKey').placeholder = state.hasKey ? '已保存（留空不改）' : 'sk-…';
  $('#testRes').textContent = ''; $('#testRes').className = 'testRes';
  $('#aboutVer').textContent = state.info.version || '—';
  $('#aboutData').textContent = state.dataDir || '—';
  $('#aboutLog').textContent = state.info.logFile || '—';
  renderPresets();
  $('#settings').classList.add('on');
}
function closeSettings() { $('#settings').classList.remove('on'); }
function renderPresets() {
  const list = allPresets();
  $('#presets').innerHTML = list.map((p, i) => `<button data-i="${i}">${esc(p.name)}</button>`).join('');
  $$('#presets button').forEach((b) => {
    const p = list[+b.dataset.i];
    b.classList.toggle('on', p.base === state.cfg.base && p.model === state.cfg.model);
    b.onclick = () => { $('#cfgBase').value = p.base; $('#cfgModel').value = p.model; renderPresets(); };
  });
}
async function saveConfig() {
  const body = { base: $('#cfgBase').value.trim(), model: $('#cfgModel').value.trim() };
  const k = $('#cfgKey').value.trim(); if (k) body.key = k;
  if (!body.base || !body.model) return toast('接口和模型不能为空');
  const r = await api('/api/config', body);
  if (!r.ok) return toast('保存失败');
  state.cfg = { base: body.base, model: body.model };
  if (k) state.hasKey = true;
  $('#modelName').textContent = body.model;
  closeSettings(); toast('已保存');
}

/* ---- 语音：贾维斯播报音量 / 我的麦克风灵敏度（写进 jarvis-skydive/config.json） */
function voiceLabels() {
  $('#volJarvisVal').textContent = $('#volJarvis').value + '%';
  $('#volMeVal').textContent = $('#volMe').value + '%';
}
async function loadVoice() {
  const res = $('#voiceRes');
  try {
    const r = await api('/api/voice');
    if (!r.ok) { res.textContent = '✗ ' + (r.error || '读不到贾维斯语音配置'); res.className = 'testRes err'; return; }
    $('#volJarvis').value = r.jarvis; $('#volMe').value = r.me;
    voiceLabels();
    res.textContent = r.path || ''; res.className = 'testRes';
  } catch (e) { res.textContent = '✗ ' + e.message; res.className = 'testRes err'; }
}
async function saveVoice() {
  const res = $('#voiceRes');
  res.textContent = '保存中…'; res.className = 'testRes';
  try {
    const r = await api('/api/voice', { jarvis: +$('#volJarvis').value, me: +$('#volMe').value });
    if (!r.ok) { res.textContent = '✗ ' + (r.error || '保存失败'); res.className = 'testRes err'; return; }
    res.textContent = '✓ 已保存：贾维斯 ' + r.jarvis + '% · 我 ' + r.me + '%（他 1 秒内生效）';
    res.className = 'testRes ok';
  } catch (e) { res.textContent = '✗ ' + e.message; res.className = 'testRes err'; }
}

/* ---------------------------------------------------------------- 模型菜单 */
function openModelMenu(anchor) {
  const menu = $('#modelMenu');
  const cur = state.cfg;
  menu.innerHTML = allPresets().map((p) => `<button class="menu-item ${p.base === cur.base && p.model === cur.model ? 'on' : ''}" data-base="${esc(p.base)}" data-model="${esc(p.model)}">
      <span>${esc(p.name)}</span><span class="tag">${esc(p.model)}</span></button>`).join('')
    + '<div class="menu-sep"></div>' + '<button class="menu-item" id="mmSettings"><span>自定义…</span><span class="tag">设置</span></button>';
  const r = anchor.getBoundingClientRect();
  menu.style.left = Math.min(window.innerWidth - 250, r.left) + 'px';
  menu.style.top = (r.bottom + 6) + 'px';
  menu.classList.add('on');
  menu.querySelectorAll('.menu-item[data-base]').forEach((b) => b.onclick = async () => {
    menu.classList.remove('on');
    await api('/api/config', { base: b.dataset.base, model: b.dataset.model });
    state.cfg = { base: b.dataset.base, model: b.dataset.model };
    $('#modelName').textContent = b.dataset.model;
    toast('已切换：' + b.dataset.model + (state.hasKey ? '' : '（还没填 Key）'));
  });
  menu.querySelector('#mmSettings').onclick = () => { menu.classList.remove('on'); openSettings(); };
}

/* ---------------------------------------------------------------- 事件绑定 */
function bind() {
  $('#newBtn').onclick = newSession;
  $('#searchInput').addEventListener('input', (e) => { state.query = e.target.value; renderSidebar(); });
  $('#send').onclick = send;
  $('#attachBtn').onclick = async () => {
    if (SAN && SAN.pickFiles) { const ps = await SAN.pickFiles(); addFiles(ps || []); }
    else toast('选择文件只在桌面版可用');
  };
  $('#input').addEventListener('paste', (e) => {
    const fs = e.clipboardData && e.clipboardData.files;
    if (fs && fs.length) {
      const ps = Array.from(fs).map(pathOfFile).filter(Boolean);
      if (ps.length) { e.preventDefault(); addFiles(ps); return; }
      toast('剪贴板里是图片/内容，不是本机文件路径，没法附加');
    }
  });
  // 拖文件进窗口
  const chatView = $('#chatView');
  ['dragenter', 'dragover'].forEach((ev) => chatView.addEventListener(ev, (e) => {
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) { e.preventDefault(); chatView.classList.add('dragging'); }
  }));
  chatView.addEventListener('dragleave', (e) => { if (!chatView.contains(e.relatedTarget)) chatView.classList.remove('dragging'); });
  chatView.addEventListener('drop', (e) => {
    chatView.classList.remove('dragging');
    const fs = e.dataTransfer && e.dataTransfer.files;
    if (!fs || !fs.length) return;
    e.preventDefault();
    const ps = Array.from(fs).map(pathOfFile).filter(Boolean);
    if (ps.length) addFiles(ps); else toast('没拿到文件路径，请用 ＋ 按钮选择');
  });
  // 防止文件拖到窗口其它地方时 Electron 直接把整个窗口导航到该文件
  document.addEventListener('dragover', (e) => { if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) e.preventDefault(); });
  document.addEventListener('drop', (e) => {
    if (e.target && e.target.closest && e.target.closest('#chatView')) return;  // 交给 chatView 处理
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) e.preventDefault();
  });
  renderAttach();
  $('#input').addEventListener('input', autosize);
  $('#input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  $$('.rail-btn[data-view]').forEach((b) => b.onclick = () => switchView(b.dataset.view));
  $('#openSettings').onclick = openSettings;
  $('#setClose').onclick = closeSettings;
  $('#settings').addEventListener('mousedown', (e) => { if (e.target.id === 'settings') closeSettings(); });
  $('#saveCfg').onclick = saveConfig;
  $('#testCfg').onclick = async () => {
    const res = $('#testRes'); res.textContent = '测试中…'; res.className = 'testRes';
    const body = { base: $('#cfgBase').value.trim(), model: $('#cfgModel').value.trim() };
    const k = $('#cfgKey').value.trim(); if (k) body.key = k;
    try {
      const r = await api('/api/test', body);
      res.textContent = r.ok ? '✓ 连接成功：' + (r.reply || 'pong') : '✗ ' + (r.error || '失败');
      res.className = 'testRes ' + (r.ok ? 'ok' : 'err');
    } catch (e) { res.textContent = '✗ ' + e.message; res.className = 'testRes err'; }
  };
  $$('.set-tabs button').forEach((b) => b.onclick = () => {
    $$('.set-tabs button').forEach((x) => x.classList.toggle('on', x === b));
    $$('.set-body .tab').forEach((t) => t.classList.toggle('on', t.dataset.tab === b.dataset.tab));
  });
  $$('#themeSeg button').forEach((b) => b.onclick = () => setTheme(b.dataset.theme));
  ['#volJarvis', '#volMe'].forEach((id) => $(id).addEventListener('input', voiceLabels));
  $('#saveVoice').onclick = saveVoice;
  $('#reloadVoice').onclick = loadVoice;
  $('#modelBtn').onclick = (e) => { e.stopPropagation(); openModelMenu($('#modelBtn')); };
  $('#paletteBtn').onclick = openPalette;
  $('#themeBtn').onclick = () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  $('#palette').addEventListener('mousedown', (e) => { if (e.target.id === 'palette') closePalette(); });
  $('#paletteInput').addEventListener('input', () => { palSel = 0; renderPalette(); });
  $('#paletteInput').addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); palSel = Math.min(palItems.length - 1, palSel + 1); renderPalette(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); palSel = Math.max(0, palSel - 1); renderPalette(); }
    else if (e.key === 'Enter') { e.preventDefault(); runPaletteSel(); }
    else if (e.key === 'Escape') closePalette();
  });
  document.addEventListener('mousedown', (e) => {
    const menu = $('#modelMenu');
    if (menu.classList.contains('on') && !menu.contains(e.target) && e.target.id !== 'modelBtn') menu.classList.remove('on');
  });
  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'n') { e.preventDefault(); newSession(); }
    else if (e.ctrlKey && e.key === ',') { e.preventDefault(); openSettings(); }
    else if (e.ctrlKey && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); }
    else if (e.key === 'Escape') { closeSettings(); closePalette(); $('#modelMenu').classList.remove('on'); }
  });

  if (SAN && SAN.desktop) {
    $('#wincontrols').style.display = 'flex';
    $$('#wincontrols button').forEach((b) => b.onclick = () => SAN.winAction(b.dataset.act));
  }
}

/* ---------------------------------------------------------------- 启动 */
async function boot() {
  applyTheme();
  bind();
  api('/api/models').then((r) => { setLocalModels(r && r.models); }).catch(() => {});
  if (SAN && SAN.info) state.info = await SAN.info().catch(() => ({}));
  $('#verText').textContent = state.info.version ? 'v' + state.info.version : '';
  try {
    const s = await api('/api/state');
    state.cfg = s.cfg || state.cfg;
    applyTheme();   // 服务端拿到的主题偏好（端口每次都变，localStorage 靠不住）
    state.hasKey = !!s.has_key;
    state.skills = s.skills || [];
    state.memory = s.memory || '';
    state.tools = s.tools || [];
    state.dataDir = s.data_dir || '';
    state.sessions = (s.sessions || []).map((x) => ({ id: x.id || uid(), title: x.title || '新对话', createdAt: x.createdAt || Date.now(), updatedAt: x.updatedAt || Date.now(), messages: x.messages || [] }));
    $('#connDot').className = 'dot green';
    $('#connText').textContent = '工具层在线';
    $('#modelName').textContent = state.cfg.model || '未配置';
    if (!state.sessions.length) newSession();
    else { state.cur = state.sessions[0]; renderSidebar(); renderChat(); }
    if (!state.hasKey) setTimeout(() => toast('还没填 API Key，点左下角「设置」'), 700);
  } catch (e) {
    $('#connDot').className = 'dot red';
    $('#connText').textContent = '工具层离线';
    $('#chat').innerHTML = `<div class="err-card">连不上本机工具层 server.py：${esc(e.message)}<br>重开三秋，或查看日志。</div>`;
  }
}
boot();
