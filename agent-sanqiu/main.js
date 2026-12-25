const { app, BrowserWindow, ipcMain, shell, dialog } = require('electron');
const { spawn, spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const os = require('os');
const net = require('net');
const http = require('http');

const APP_NAME = '三秋';
const isWin = process.platform === 'win32';
const ROOT = __dirname;
let win = null;
let server = null;
let port = 0;

// ---------- logging ----------
const DATA_DIR = process.env.SANQIU_DATA || path.join(app.getPath('appData'), 'Sanqiu');
fs.mkdirSync(DATA_DIR, { recursive: true });
const LOG = path.join(DATA_DIR, 'sanqiu.log');
function log(s) {
  const line = `${new Date().toISOString()} ${s}\n`;
  try { fs.appendFileSync(LOG, line); } catch (e) {}
}
process.on('uncaughtException', (e) => log('UNCAUGHT ' + (e && e.stack || e)));
process.on('unhandledRejection', (e) => log('UNHANDLED ' + (e && e.stack || e)));

// ---------- 渲染开关 ----------
// 部分新 NVIDIA 驱动下 Chromium 的叠加层是 SOFTWARE（bgra8OverlaySupport=SOFTWARE），
// 走硬件合成时窗口文字被二次采样发糊。默认关掉 GPU 加速、走软件渲染，文字才清晰。
// SANQIU_GPU=1 可临时打开硬件加速做对比。
if (process.env.SANQIU_GPU !== '1') {
  app.disableHardwareAcceleration();
}

// ---------- Python discovery ----------
function pythonWorks(exe, args) {
  try {
    const r = spawnSync(exe, [...args, '-c', 'import sys;print(sys.version_info[0])'], {
      encoding: 'utf8', timeout: 8000, windowsHide: true,
    });
    return r.status === 0 && String(r.stdout).trim().startsWith('3');
  } catch (e) { return false; }
}

function findPython() {
  const cands = [];
  if (process.env.SANQIU_PYTHON) cands.push({ exe: process.env.SANQIU_PYTHON, args: [] });
  cands.push({ exe: 'python', args: [] });
  cands.push({ exe: 'py', args: ['-3'] });
  // 常见安装位置
  const local = process.env.LOCALAPPDATA || '';
  for (const v of ['314', '313', '312', '311', '310']) {
    cands.push({ exe: path.join(local, 'Programs', 'Python', `Python${v}`, 'python.exe'), args: [] });
    cands.push({ exe: `C:/Python${v}/python.exe`, args: [] });
  }
  // 兜底：扫描 Local\\Programs\\Python 与 hermes 自带 python
  try {
    const base = path.join(local, 'Programs', 'Python');
    for (const d of fs.readdirSync(base)) {
      if (/^Python3\d+$/.test(d)) cands.push({ exe: path.join(base, d, 'python.exe'), args: [] });
    }
  } catch (e) {}
  try {
    const tbase = path.join(local, 'hermes', 'tools');
    for (const d of fs.readdirSync(tbase)) {
      if (/^python-3/.test(d)) cands.push({ exe: path.join(tbase, d, 'python.exe'), args: [] });
    }
  } catch (e) {}

  const seen = new Set();
  for (const c of cands) {
    const key = c.exe + ' ' + c.args.join(' ');
    if (seen.has(key)) continue;
    seen.add(key);
    if (pythonWorks(c.exe, c.args)) { log('python: ' + key); return c; }
  }
  return null;
}

// ---------- free port + server lifecycle ----------
function freePort() {
  return new Promise((resolve) => {
    const s = net.createServer();
    s.once('error', () => resolve(0));
    s.listen(0, '127.0.0.1', () => {
      const p = s.address().port;
      s.close(() => resolve(p));
    });
  });
}

function ping(p) {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port: p, path: '/api/ping', timeout: 1200 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}

function startServer(py) {
  const env = { ...process.env, SANQIU_DATA: DATA_DIR, SANQIU_PORT: String(port), PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' };
  server = spawn(py.exe, [...py.args, path.join(ROOT, 'server.py')], {
    cwd: ROOT, env, windowsHide: true,
  });
  server.stdout.on('data', (d) => log('OUT ' + d.toString().trim()));
  server.stderr.on('data', (d) => log('ERR ' + d.toString().trim()));
  server.on('error', (e) => log('SPAWN ERR ' + e.message));
  server.on('exit', (c) => { log('server exit ' + c); server = null; });
}

function stopServer() {
  if (!server) return;
  try {
    if (isWin) spawnSync('taskkill', ['/pid', String(server.pid), '/T', '/F'], { windowsHide: true });
    else server.kill();
  } catch (e) {}
  server = null;
}

async function waitReady(ms = 15000) {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    if (await ping(port)) return true;
    await new Promise((r) => setTimeout(r, 250));
  }
  return false;
}

// ---------- 本地 ollama 自启 ----------
// 本机模型（base 指向 127.0.0.1:11434）不保证随登录一定在跑：ollama 进程挂了以后，
// 三秋打开就是「连接被拒绝」（模型列表空、聊天报错）。启动时探一下，没在跑就拉起 ollama serve。
function httpPing(url, timeout = 1200) {
  return new Promise((resolve) => {
    const req = http.get(url, { timeout }, (res) => { res.resume(); resolve(res.statusCode === 200); });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}

function findOllama() {
  const cands = [];
  if (process.env.SANQIU_OLLAMA) cands.push(process.env.SANQIU_OLLAMA);
  // 仓库布局 jarvis-brain/tools/ollama/ollama.exe（源码运行、win-unpacked 都能命中）
  for (const rel of ['../../tools/ollama/ollama.exe', '../tools/ollama/ollama.exe', 'tools/ollama/ollama.exe']) {
    cands.push(path.resolve(ROOT, rel));
  }
  try {
    const r = spawnSync('where', ['ollama'], { encoding: 'utf8', timeout: 4000, windowsHide: true });
    for (const line of String(r.stdout || '').split(/\r?\n/)) if (line.trim()) cands.push(line.trim());
  } catch (e) {}
  if (process.env.LOCALAPPDATA) cands.push(path.join(process.env.LOCALAPPDATA, 'Programs', 'Ollama', 'ollama.exe'));
  for (const c of cands) { try { if (c && fs.existsSync(c)) return c; } catch (e) {} }
  return null;
}

function wantsLocalOllama() {
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(DATA_DIR, 'config.json'), 'utf8'));
    const base = String(cfg.base || '').toLowerCase();
    return !base || base.includes('11434') || base.includes('localhost') || base.includes('127.0.0.1');
  } catch (e) { return true; }   // 没配置时默认就是本机模型
}

async function ensureOllama() {
  if (await httpPing('http://127.0.0.1:11434/api/tags', 900)) return true;
  const exe = findOllama();
  if (!exe) { log('ollama not found (local model unavailable)'); return false; }
  log('ollama not running, starting: ' + exe);
  try {
    const child = spawn(exe, ['serve'], { detached: true, stdio: 'ignore', windowsHide: true });
    child.unref();
  } catch (e) { log('ollama start failed: ' + e.message); return false; }
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 500));
    if (await httpPing('http://127.0.0.1:11434/api/tags', 900)) { log('ollama ready'); return true; }
  }
  log('ollama did not come up within 20s');
  return false;
}

// ---------- window ----------
function errorPage(title, detail) {
  const html = `<body style="font-family:'Microsoft YaHei',sans-serif;padding:36px;color:#1b2233;background:#eef3fb;height:100vh;margin:0">
  <h2 style="margin:0 0 12px">${title}</h2>
  <p style="line-height:1.7;margin:0 0 10px">${detail}</p>
  <p style="color:#667;font-size:13px;margin:0">日志：${LOG}</p></body>`;
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(html);
}

function createWindow(ok) {
  // 透明窗口在 Windows 上走分层窗口合成，文字会被重采样糊掉；默认用不透明窗口，
  // SANQIU_OPAQUE=0 可切回透明做对比。
  const opaque = process.env.SANQIU_OPAQUE !== '0';
  // 窗口底色跟已保存的主题走，避免浅色主题下加载瞬间闪黑
  let bg = '#07071a';
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(DATA_DIR, 'config.json'), 'utf8'));
    if (cfg && cfg.theme === 'light') bg = '#f3f3f7';
  } catch (e) {}
  win = new BrowserWindow({
    width: 1320, height: 840, minWidth: 980, minHeight: 620,
    frame: false, transparent: !opaque, backgroundColor: opaque ? bg : '#00000000',
    hasShadow: opaque, title: APP_NAME, show: false,
    icon: path.join(ROOT, 'icon.ico'),
    webPreferences: {
      preload: path.join(ROOT, 'preload.js'),
      nodeIntegration: false, contextIsolation: true, spellcheck: false,
    },
  });
  win.setMenuBarVisibility(false);
  win.once('ready-to-show', () => win.show());
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });

  if (!ok) {
    win.loadURL(errorPage(
      '三秋没找到可用的 Python 3',
      '请安装 Python 3（python.org 下载，安装时勾选 <b>Add python.exe to PATH</b>），装完重新打开三秋。<br>也可以在启动前设置环境变量 <code>SANQIU_PYTHON</code> 指向 python.exe 的完整路径。'));
    return;
  }
  const url = `http://127.0.0.1:${port}/`;
  let tries = 0;
  (async () => {
    const ready = await waitReady();
    log('server ready=' + ready);
    if (!ready) {
      win.loadURL(errorPage('三秋的后端没启动成功', 'Python 进程已拉起但没有响应（端口 ' + port + '）。请查看日志里的 ERR 行，常见原因：端口被安全软件拦截、Python 残缺。'));
      return;
    }
    const load = () => win.loadURL(url).catch(() => {
      if (++tries < 20) setTimeout(load, 400); else log('LOAD FAIL after retries');
    });
    load();
  })();
}

ipcMain.handle('win:action', (_e, action) => {
  if (!win) return;
  if (action === 'minimize') win.minimize();
  else if (action === 'maximize') (win.isMaximized() ? win.unmaximize() : win.maximize());
  else if (action === 'close') win.close();
});
ipcMain.handle('win:state', () => (win ? win.isMaximized() : false));
ipcMain.handle('dialog:files', async () => {
  const r = await dialog.showOpenDialog(win, {
    title: '选择要发给贾维斯的文件',
    properties: ['openFile', 'multiSelections'],
  });
  return r.canceled ? [] : r.filePaths;
});
ipcMain.handle('app:info', () => ({
  version: app.getVersion(), dataDir: DATA_DIR, logFile: LOG,
  electron: process.versions.electron, node: process.versions.node,
}));

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (win) { if (win.isMinimized()) win.restore(); win.focus(); }
  });

  app.whenReady().then(async () => {
    log('start ' + app.getVersion() + ' packaged=' + app.isPackaged);
    port = await freePort();
    log('port ' + port);
    const py = findPython();
    if (py) startServer(py);
    if (wantsLocalOllama()) ensureOllama().catch((e) => log('ensureOllama ' + e));
    createWindow(!!py);
  });

  app.on('before-quit', () => stopServer());
  app.on('window-all-closed', () => { stopServer(); app.quit(); });
}
