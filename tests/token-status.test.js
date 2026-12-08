const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { describe, render } = require('../docs/pages-analytics/token-status.js');

const status = {
  expiresAt: '2026-12-14T18:59:44Z',
  checkedAt: '2026-12-08T03:09:06Z',
  apiStatus: 200,
};
const now = Date.parse('2026-12-08T16:43:05Z');

test('shows actual expiry in Central time regardless of viewer timezone', () => {
  const result = describe(status, now);
  assert.equal(result.state, 'scheduled');
  assert.match(result.message, /Mon, Dec 14, 2026.*12:59 PM CST/);
  assert.match(result.detail, /Last checked: Mon, Dec 7, 2026/);
  assert.equal(describe({
    ...status, expiresAt: '2027-07-14T18:59:44Z',
  }, now).message.includes('1:59 PM CDT'), true);
});

test('switches to due soon and overdue at exact boundaries', () => {
  const expiry = Date.parse(status.expiresAt);
  assert.equal(describe(status, expiry - 48 * 3600000).state, 'soon');
  assert.equal(describe(status, expiry - 48 * 3600000 - 1).state, 'scheduled');
  assert.match(describe(status, expiry).message, /Update overdue/);
  assert.equal(describe(status, expiry).state, 'expired');
});

test('missing or malformed dates never fabricate an update deadline', () => {
  for (const value of [null, {}, { expiresAt: 'invalid' }, { expiresAt: null }]) {
    const result = describe(value, now);
    assert.equal(result.state, 'unknown');
    assert.match(result.message, /Update date unavailable/);
    assert.doesNotMatch(result.detail, /Last checked/);
  }
});

test('failed access and stale observations are visible, not presented as healthy', () => {
  for (const apiStatus of [0, 401, 403, 500]) {
    const result = describe({ ...status, apiStatus }, now);
    assert.equal(result.state, 'error');
    assert.match(result.detail, /Traffic access check failed/);
    assert.match(result.detail, /last recorded expiry/);
  }
  assert.match(describe(status, now + 48 * 3600000).detail, /more than 36 hours old/);
  assert.match(describe({ ...status, checkedAt: null, apiStatus: null }, now).detail,
    /next snapshot will verify/);
});

test('render updates the existing box using text, with no secret or HTML injection', () => {
  const nodes = {
    'token-renewal': { dataset: {} },
    'token-renewal-due': {},
    'token-renewal-detail': {},
  };
  const doc = { getElementById: id => nodes[id] || null };
  render(status, now, doc);
  assert.equal(nodes['token-renewal'].dataset.state, 'scheduled');
  assert.match(nodes['token-renewal-due'].textContent, /Update before/);
  render({ ...status, expiresAt: '<script>bad</script>' }, now, doc);
  assert.match(nodes['token-renewal-due'].textContent, /unavailable/);
  render(status, now, { getElementById: () => null });
});

test('only the main Pages Analytics document includes the box and renderer', () => {
  const directory = path.resolve(__dirname, '../docs/pages-analytics');
  for (const name of fs.readdirSync(directory).filter(name => name.endsWith('.html'))) {
    const html = fs.readFileSync(path.join(directory, name), 'utf8');
    assert.equal(html.includes('id="token-renewal"'), name === 'index.html', name);
    assert.equal(html.includes('src="token-status.js?'), name === 'index.html', name);
  }
  const app = fs.readFileSync(path.join(directory, 'app.js'), 'utf8');
  assert.match(app, /TrafficTokenStatus\.render\(history\.trafficToken\)/);
});
