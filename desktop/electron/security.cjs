const { pathToFileURL } = require('url');

function validDevUrl(value) {
  try {
    const u = new URL(value);
    return u.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(u.hostname) &&
      !u.username && !u.password && u.pathname === '/' && !u.search && !u.hash;
  } catch { return false; }
}

function isTrustedRendererUrl(value, {distIndex, devUrl, packaged}) {
  try {
    const u = new URL(value);
    const file = new URL(pathToFileURL(distIndex).href);
    if (u.protocol === 'file:' && u.host === file.host && u.pathname === file.pathname) return true;
    return !packaged && validDevUrl(devUrl) && u.origin === new URL(devUrl).origin && u.pathname === '/' && !u.username && !u.password;
  } catch { return false; }
}

function isAllowedExternalUrl(value) {
  if (typeof value !== 'string' || /[\\\s\x00-\x1f]/.test(value)) return false;
  try {
    const u = new URL(value);
    return ['https:', 'http:'].includes(u.protocol) && !u.username && !u.password &&
      !['localhost', '127.0.0.1', '[::1]'].includes(u.hostname);
  } catch { return false; }
}

function isTrustedSender(event, contents, options) {
  return Boolean(event && contents.includes(event.sender) && event.senderFrame &&
    event.senderFrame === event.sender.mainFrame && isTrustedRendererUrl(event.senderFrame.url, options));
}

module.exports = {validDevUrl, isTrustedRendererUrl, isAllowedExternalUrl, isTrustedSender};
