const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const root = path.resolve(__dirname, '..');
const dir = path.join(root, 'docs', 'youtube-analytics');
const pages = ['index.html', 'privacy.html', 'terms.html'];
const read = file => fs.readFileSync(path.join(dir, file), 'utf8');

for (const file of pages) {
  test(`${file} is readable without scripts and all local links resolve`, () => {
    const html = read(file);
    assert.match(html, /<html lang="en">/);
    assert.match(html, /<main id="content">/);
    assert.equal((html.match(/<h1>/g) || []).length, 1);
    assert.match(html, /aria-current="page"/);
    assert.doesNotMatch(html, /<script|<iframe|<form|clarity\.ms\/tag|oauth2\.googleapis\.com/);
    for (const match of html.matchAll(/(?:href|src)="([^"]+)"/g)) {
      const href = match[1];
      if (/^https:\/\//.test(href) || href.startsWith('#')) continue;
      const target = path.resolve(dir, href);
      assert.ok(fs.existsSync(target), `${file}: missing ${href}`);
    }
    const suffix = file === 'index.html' ? '' : file;
    assert.ok(html.includes(`href="https://microsoft.github.io/Analytics-Hub/youtube-analytics/${suffix}"`));
  });
}

test('homepage explains both scopes, public reporting, privacy and support', () => {
  const html = read('index.html');
  for (const text of ['yt-analytics.readonly', 'youtube.readonly', 'privacy.html',
    'terms.html', 'public Analytics-Hub GitHub repository', '../feedback/',
    'UC5vdN46PuzU-kYdZQAEO_BA']) {
    assert.ok(html.includes(text), text);
  }
});

test('privacy notice discloses actual storage, retention, access and revocation limits', () => {
  const html = read('privacy.html');
  for (const text of ['youtube-analytics.json', 'youtube-analytics.sqlite',
    'GitHub Actions secrets', 'Git history', 'no automatic expiration',
    'non-public uploads', 'does not automatically delete',
    'myaccount.google.com/connections', 'Limited Use']) {
    assert.ok(html.includes(text), text);
  }
  assert.doesNotMatch(html, /verified by Google|never expires|guaranteed deletion/i);
});
