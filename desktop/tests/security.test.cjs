const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../electron/main.cjs'), 'utf8');

test('Electron wires navigation, popup and sender guards', () => {
  assert.match(source, /will-navigate/);
  assert.match(source, /setWindowOpenHandler/);
  assert.match(source, /assertTrustedSender\(event\)/);
  assert.match(source, /isAllowedExternalUrl\(url\)/);
});

test('policy rejects hostile URLs and foreign frames', () => {
  const policy = require('../electron/security.cjs');
  const opts = {distIndex: '/app/dist/index.html', devUrl: 'http://127.0.0.1:5174', packaged: false};
  assert.equal(policy.isTrustedRendererUrl('http://127.0.0.1:5174/?widget=1', opts), true);
  for (const url of ['http://127.0.0.1:5174.evil.test/', 'http://evil.test/', 'file:///etc/passwd', 'javascript:alert(1)']) {
    assert.equal(policy.isTrustedRendererUrl(url, opts), false, url);
  }
  assert.equal(policy.isTrustedRendererUrl('file:///app/dist/index.html?widget=1', opts), true);
  assert.equal(policy.isTrustedRendererUrl('http://127.0.0.1:5174/', {...opts, packaged: true}), false);
  assert.equal(policy.isAllowedExternalUrl('https://example.com/a'), true);
  for (const url of ['file:///etc/passwd', 'javascript:alert(1)', 'https://user:pass@example.com', 'http://127.0.0.1/', 'https://example.com\\@evil.com']) {
    assert.equal(policy.isAllowedExternalUrl(url), false, url);
  }
  const mainFrame = {url: 'http://127.0.0.1:5174/'};
  const contents = {mainFrame};
  assert.equal(policy.isTrustedSender({sender: contents, senderFrame: mainFrame}, [contents], opts), true);
  assert.equal(policy.isTrustedSender({sender: contents, senderFrame: {url: mainFrame.url}}, [contents], opts), false);
  assert.equal(policy.isTrustedSender({sender: {}, senderFrame: mainFrame}, [contents], opts), false);
});
