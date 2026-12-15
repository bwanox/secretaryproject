const fs = require("fs");
const path = require("path");
const readline = require("readline");
const { spawn } = require("child_process");
const { app, BrowserWindow, dialog, ipcMain, shell, screen } = require("electron");
const { validDevUrl, isTrustedRendererUrl, isAllowedExternalUrl, isTrustedSender } = require("./security.cjs");

const rendererOptions = {
  distIndex: path.resolve(__dirname, "..", "dist", "index.html"),
  devUrl: !app.isPackaged && validDevUrl(process.env.ELECTRON_RENDERER_URL) ? process.env.ELECTRON_RENDERER_URL : null,
  packaged: app.isPackaged,
};

app.disableHardwareAcceleration();
app.commandLine.appendSwitch("disable-gpu");
app.commandLine.appendSwitch("enable-logging");

let mainWindow = null;
let widgetWindow = null;
let bridgeProcess = null;
let bridgeExited = false;
let requestCounter = 0;
const pendingRequests = new Map();

function getProjectRoot() {
  return path.resolve(__dirname, "..", "..");
}

function resolvePythonExecutable() {
  const explicit = process.env.SECRETARY_PYTHON;
  if (explicit) {
    return path.isAbsolute(explicit) ? explicit : path.join(getProjectRoot(), explicit);
  }

  const venv = process.env.VIRTUAL_ENV;
  if (venv) {
    const candidate = process.platform === "win32" ? path.join(venv, "Scripts", "python.exe") : path.join(venv, "bin", "python");
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }

  return process.platform === "win32" ? "python" : "python3";
}

function resolveBundledBridge() {
  if (!app.isPackaged) {
    return null;
  }
  const bridgeName = process.platform === "win32" ? "secretary-bridge.exe" : "secretary-bridge";
  const candidate = path.join(process.resourcesPath, "bridge", bridgeName);
  if (fs.existsSync(candidate)) {
    return candidate;
  }
  return null;
}

function resolveBridgeCommand() {
  const bundled = resolveBundledBridge();
  if (bundled) {
    return {
      command: bundled,
      args: [],
      cwd: app.getPath("userData"),
    };
  }
  return {
    command: resolvePythonExecutable(),
    args: ["-m", "app.gui.secretary_bridge"],
    cwd: getProjectRoot(),
  };
}

function broadcastBridgeEvent(event, data) {
  for (const window of [mainWindow, widgetWindow]) {
    if (window && !window.isDestroyed() && isTrustedRendererUrl(window.webContents.getURL(), rendererOptions)) {
      window.webContents.send("secretary:event", { event, data });
    }
  }
}

function rejectPendingRequests(errorText) {
  for (const [id, pending] of pendingRequests.entries()) {
    clearTimeout(pending.timeout);
    pending.reject(new Error(errorText));
    pendingRequests.delete(id);
  }
}

function isBridgeRunning() {
  return Boolean(bridgeProcess && !bridgeExited && bridgeProcess.stdin && !bridgeProcess.stdin.destroyed);
}

function startBridgeProcess() {
  if (isBridgeRunning()) {
    return;
  }

  const resolved = resolveBridgeCommand();
  bridgeExited = false;
  bridgeProcess = spawn(resolved.command, resolved.args, {
    cwd: resolved.cwd,
    stdio: ["pipe", "pipe", "pipe"],
    env: {
      ...process.env,
      PYTHONUNBUFFERED: "1",
    },
  });

  bridgeProcess.on("error", (err) => {
    bridgeExited = true;
    rejectPendingRequests(`Bridge process failed to start: ${err.message}`);
    broadcastBridgeEvent("bridge_error", { error: err.message });
    bridgeProcess = null;
  });

  bridgeProcess.on("exit", (code, signal) => {
    bridgeExited = true;
    rejectPendingRequests(`Bridge process exited (code=${code}, signal=${signal})`);
    broadcastBridgeEvent("bridge_exit", { code, signal });
    bridgeProcess = null;
  });

  if (bridgeProcess.stderr) {
    bridgeProcess.stderr.on("data", (chunk) => {
      const text = chunk.toString().trim();
      if (!text) {
        return;
      }
      console.error(`[secretary_bridge] ${text}`);
      broadcastBridgeEvent("bridge_stderr", { message: text });
    });
  }

  const lineReader = readline.createInterface({
    input: bridgeProcess.stdout,
    crlfDelay: Infinity,
  });

  lineReader.on("line", (line) => {
    const raw = line.trim();
    if (!raw) {
      return;
    }

    let payload;
    try {
      if (!raw.startsWith("{")) {
        return;
      }
      payload = JSON.parse(raw);
    } catch (err) {
      console.error(`[secretary_bridge] Failed to parse stdout JSON: ${raw}`);
      return;
    }

    if (payload.type === "event") {
      broadcastBridgeEvent(payload.event, payload.data || {});
      return;
    }

    if (payload.type !== "response") {
      return;
    }

    const requestId = String(payload.id || "");
    const pending = pendingRequests.get(requestId);
    if (!pending) {
      return;
    }

    clearTimeout(pending.timeout);
    pendingRequests.delete(requestId);

    if (payload.ok) {
      pending.resolve(payload.result);
    } else {
      pending.reject(new Error(payload.error || "Bridge request failed."));
    }
  });
}

function sendBridgeRequest(method, params = {}) {
  if (!isBridgeRunning()) {
    throw new Error("Bridge process is not running.");
  }

  const activeBridge = bridgeProcess;

  const id = String(++requestCounter);
  const request = {
    id,
    method,
    params,
  };

  return new Promise((resolve, reject) => {
    // Large generation tasks can take a long time (e.g. 20-page essay).
    // We set a very generous timeout for bridge requests.
    const timeoutMs = method === "ask_secretary" || method.includes("agent_run") 
      ? 60 * 60 * 1000 // 1 hour
      : 15 * 60 * 1000; // 15 minutes for everything else

    const timeout = setTimeout(() => {
      pendingRequests.delete(id);
      reject(new Error(`Bridge request timed out: ${method}`));
    }, timeoutMs);

    pendingRequests.set(id, { resolve, reject, timeout });

    try {
      activeBridge.stdin.write(JSON.stringify(request) + "\n");
    } catch (err) {
      clearTimeout(timeout);
      pendingRequests.delete(id);
      reject(err);
    }
  });
}

async function invokeBridge(method, params = {}, attempt = 0) {
  if (!isBridgeRunning()) {
    startBridgeProcess();
  }
  if (!isBridgeRunning()) {
    throw new Error("Bridge process is not running.");
  }

  try {
    return await sendBridgeRequest(method, params);
  } catch (err) {
    const message = String(err?.message || err || "");
    const shouldRetry =
      attempt === 0 &&
      method !== "shutdown" &&
      (
        bridgeExited ||
        !isBridgeRunning() ||
        message.includes("Bridge process exited") ||
        message.includes("Bridge process is not running") ||
        message.includes("EPIPE") ||
        message.includes("ERR_STREAM_DESTROYED")
      );

    if (!shouldRetry) {
      throw err;
    }

    broadcastBridgeEvent("bridge_recovering", {
      method,
      reason: message || "bridge unavailable",
    });
    startBridgeProcess();
    return invokeBridge(method, params, attempt + 1);
  }
}

async function stopBridgeProcess() {
  if (!isBridgeRunning()) {
    return;
  }

  try {
    await invokeBridge("shutdown", {});
  } catch (_err) {
    // If shutdown RPC fails, fall through to SIGTERM.
  }

  if (bridgeProcess && !bridgeProcess.killed) {
    bridgeProcess.kill("SIGTERM");
  }
}

function loadRenderer(window, query = "") {
  const devServerUrl = rendererOptions.devUrl;
  const distIndex = rendererOptions.distIndex;
  window.webContents.on("will-navigate", (event, url) => {
    if (!isTrustedRendererUrl(url, rendererOptions)) event.preventDefault();
  });
  window.webContents.on("will-redirect", (event, url) => {
    if (!isTrustedRendererUrl(url, rendererOptions)) event.preventDefault();
  });
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  const search = query ? `?${query}` : "";

  window.webContents.on("did-fail-load", (_event, errorCode, errorDesc, _validatedURL) => {
    const message = `Renderer failed to load (${errorCode}): ${errorDesc}`;
    console.error(message);
    if (fs.existsSync(distIndex)) {
      window.loadFile(distIndex, { search: query });
    } else {
      window.loadURL(
        "data:text/html;charset=utf-8," +
          encodeURIComponent(
            `<html><body style="background:#061322;color:#dbe8ff;font-family:monospace;padding:20px;">
              <h3>Renderer failed to load</h3>
              <p>${message}</p>
              <p>Dev URL: ${devServerUrl || "none"} | Query: ${search}</p>
            </body></html>`
          )
      );
    }
  });

  if (devServerUrl) {
    try {
      window.loadURL(`${devServerUrl}${search}`);
      if (!app.isPackaged) {
        window.webContents.openDevTools({ mode: "detach" });
      }
      return;
    } catch (err) {
      console.error(`Failed to load dev server URL: ${err && err.message ? err.message : String(err)}`);
      // fall through to dist index / data URL via did-fail-load handler
    }
  }

  if (fs.existsSync(distIndex)) {
    window.loadFile(distIndex, { search: query });
    return;
  }

  console.error("No built renderer or valid local development URL is available.");
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 940,
    minWidth: 1200,
    minHeight: 780,
    backgroundColor: "#061322",
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: path.join(__dirname, "preload.cjs"),
    },
  });
  loadRenderer(mainWindow);
}

function createWidgetWindow() {
  if (widgetWindow && !widgetWindow.isDestroyed()) {
    widgetWindow.show();
    widgetWindow.focus();
    return widgetWindow;
  }
  widgetWindow = new BrowserWindow({
    width: 420,
    height: 560,
    resizable: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    backgroundColor: "#00000000",
    transparent: true,
    frame: false,
    vibrancy: process.platform === "darwin" ? "hud" : undefined,
    visualEffectState: process.platform === "darwin" ? "active" : undefined,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: path.join(__dirname, "preload.cjs"),
    },
  });
  widgetWindow.setAlwaysOnTop(true, "screen-saver");
  widgetWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  widgetWindow.setFullScreenable(false);
  widgetWindow.on("closed", () => {
    widgetWindow = null;
  });
  loadRenderer(widgetWindow, "widget=1");
  return widgetWindow;
}

function positionWidgetWindow() {
  if (!widgetWindow || widgetWindow.isDestroyed()) {
    return;
  }
  const point = screen.getCursorScreenPoint();
  const display = screen.getDisplayNearestPoint(point);
  const { x: workX, y: workY, width: workWidth, height: workHeight } = display.workArea;
  const { width, height } = widgetWindow.getBounds();
  let left = Math.round(point.x - width / 2);
  let top = Math.round(point.y - height / 2);
  left = Math.min(Math.max(left, workX), workX + workWidth - width);
  top = Math.min(Math.max(top, workY), workY + workHeight - height);
  widgetWindow.setPosition(left, top, false);
}

function secureHandle(channel, handler) {
  ipcMain.handle(channel, (event, ...args) => {
    assertTrustedSender(event);
    return handler(event, ...args);
  });
}

function assertTrustedSender(event) {
  const contents = [mainWindow, widgetWindow]
    .filter((window) => window && !window.isDestroyed())
    .map((window) => window.webContents);
  if (!isTrustedSender(event, contents, rendererOptions)) {
    throw new Error("Untrusted IPC sender");
  }
}

secureHandle("secretary:invoke", async (_event, payload) => {
  const method = payload?.method;
  const params = payload?.params || {};
  if (!method || typeof method !== "string") {
    throw new Error("Method is required.");
  }
  return invokeBridge(method, params);
});

secureHandle("secretary:openExternal", async (_event, payload) => {
  const url = String(payload?.url || "").trim();
  if (!url) {
    throw new Error("url is required");
  }
  if (!isAllowedExternalUrl(url)) {
    throw new Error("External URL must be an allowed HTTP(S) URL");
  }
  await shell.openExternal(url);
  return { opened: true };
});

secureHandle("secretary:pickLocalPath", async (event, payload) => {
  const kind = String(payload?.kind || "file").trim().toLowerCase();
  const properties = [];
  if (kind === "directory" || kind === "dir" || kind === "folder") {
    properties.push("openDirectory");
  } else {
    properties.push("openFile");
  }

  const browserWindow = BrowserWindow.fromWebContents(event.sender) || mainWindow || undefined;
  const result = await dialog.showOpenDialog(browserWindow, {
    title: kind === "directory" || kind === "dir" || kind === "folder" ? "Select folder" : "Select file",
    properties,
  });

  return {
    canceled: Boolean(result.canceled),
    path: Array.isArray(result.filePaths) && result.filePaths.length > 0 ? result.filePaths[0] : "",
    paths: Array.isArray(result.filePaths) ? result.filePaths : [],
  };
});

secureHandle("secretary:isAppFocused", async () => {
  const focused = BrowserWindow.getFocusedWindow();
  if (!focused) {
    return { focused: false };
  }
  return { focused: focused.id === (mainWindow && !mainWindow.isDestroyed() ? mainWindow.id : focused.id) };
});

secureHandle("secretary:openWidget", async () => {
  createWidgetWindow();
  positionWidgetWindow();
  return { opened: true };
});

secureHandle("secretary:closeWidget", async () => {
  if (widgetWindow && !widgetWindow.isDestroyed()) {
    widgetWindow.close();
  }
  return { closed: true };
});

secureHandle("secretary:showMainWindow", async () => {
  if (!mainWindow || mainWindow.isDestroyed()) {
    createWindow();
  }
  if (mainWindow) {
    mainWindow.show();
    mainWindow.focus();
  }
  return { shown: true };
});

app.whenReady().then(() => {
  startBridgeProcess();
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("before-quit", () => {
  stopBridgeProcess();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
