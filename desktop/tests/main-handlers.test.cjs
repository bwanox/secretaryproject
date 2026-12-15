const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createRequire} = require('node:module');

test('registered IPC handlers and window guards enforce trust', async () => {
  const file = path.resolve(__dirname, '../electron/main.cjs');
  const handlers = {};
  const opened = [];
  const windows = [];
  class Window {
    constructor() {
      this.events = {};
      const frame = {url: 'http://127.0.0.1:5174/'};
      this.webContents = {mainFrame: frame, on: (name, fn) => this.events[name] = fn,
        setWindowOpenHandler: (fn) => this.openHandler = fn,
        openDevTools: () => {}, getURL: () => frame.url};
      windows.push(this);
    }
    loadURL() {}
    loadFile() {}
    isDestroyed() { return false; }
  }
  const electron = {app: {isPackaged: false, disableHardwareAcceleration() {}, commandLine: {appendSwitch() {}},
      whenReady: () => ({then() {}}), on() {}}, BrowserWindow: Window,
    ipcMain: {handle: (name, fn) => handlers[name] = fn},
    shell: {openExternal: async (url) => opened.push(url)}, dialog: {}, screen: {}};
  const realRequire = createRequire(file);
  const sandbox = {require: (name) => name === 'electron' ? electron : realRequire(name),
    __dirname: path.dirname(file), process: {...process, env: {ELECTRON_RENDERER_URL: 'http://127.0.0.1:5174'}},
    console, URL, setTimeout, clearTimeout};
  vm.runInNewContext(fs.readFileSync(file, 'utf8') + '\ncreateWindow();', sandbox);
  const win = windows[0];
  const event = {sender: win.webContents, senderFrame: win.webContents.mainFrame};
  for (const handler of Object.values(handlers)) {
    assert.throws(() => handler({sender: {}, senderFrame: event.senderFrame}, {}), /Untrusted IPC sender/);
  }
  let blocked = false;
  win.events['will-navigate']({preventDefault() { blocked = true; }}, 'https://evil.example/');
  assert.equal(blocked, true);
  assert.equal(win.openHandler().action, 'deny');
  await assert.rejects(handlers['secretary:openExternal'](event, {url: 'file:///etc/passwd'}));
  await handlers['secretary:openExternal'](event, {url: 'https://example.com/'});
  assert.deepEqual(opened, ['https://example.com/']);
});
