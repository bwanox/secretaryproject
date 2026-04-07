const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("secretaryApi", {
  invoke(method, params = {}) {
    return ipcRenderer.invoke("secretary:invoke", { method, params });
  },
  pickLocalPath(options = {}) {
    return ipcRenderer.invoke("secretary:pickLocalPath", options);
  },
  openExternal(url) {
    return ipcRenderer.invoke("secretary:openExternal", { url });
  },
  openWidget() {
    return ipcRenderer.invoke("secretary:openWidget", {});
  },
  closeWidget() {
    return ipcRenderer.invoke("secretary:closeWidget", {});
  },
  showMainWindow() {
    return ipcRenderer.invoke("secretary:showMainWindow", {});
  },
  isAppFocused() {
    return ipcRenderer.invoke("secretary:isAppFocused", {});
  },
  onEvent(callback) {
    if (typeof callback !== "function") {
      return () => {};
    }
    const listener = (_event, payload) => {
      callback(payload);
    };
    ipcRenderer.on("secretary:event", listener);
    return () => ipcRenderer.removeListener("secretary:event", listener);
  },
});
