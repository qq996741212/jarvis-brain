const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('sanqiu', {
  desktop: true,
  platform: process.platform,
  winAction: (action) => ipcRenderer.invoke('win:action', action),
  isMaximized: () => ipcRenderer.invoke('win:state'),
  info: () => ipcRenderer.invoke('app:info'),
  // Electron 32+ 起 File.path 已移除，取真实路径必须走 webUtils
  pathForFile: (file) => { try { return webUtils.getPathForFile(file); } catch (e) { return ''; } },
  pickFiles: () => ipcRenderer.invoke('dialog:files'),
});
