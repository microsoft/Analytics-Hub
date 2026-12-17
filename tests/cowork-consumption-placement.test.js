const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const docs = path.resolve(__dirname, '..', 'docs');
const read = file => fs.readFileSync(path.join(docs, file), 'utf8');
const consumption = read(path.join('cowork-billing', 'index.html'));
const catalog = read(path.join('choose-report', 'index.html'));

const superUser = consumption.match(/<article class="cc-feature-card cc-feature-secondary" aria-labelledby="cowork-super-user-title">([\s\S]*?)<\/article>/);
const canonical = JSON.parse(catalog.match(/<script id="mk-data" type="application\/json">([\s\S]*?)<\/script>/)[1])
  .TOOLS.find(r => r.id === 'cowork-super-user');

test('homepage Consumption navigation reaches the visible Cowork Super User feature box', () => {
  const home = read('index.html');
  const nav = home.match(/<a href="([^"]+)">Consumption &amp; Cost<\/a>/)[1];
  assert.equal(nav, 'cowork-billing/');
  assert.ok(superUser, 'Consumption must reuse the full secondary feature layout');
  const card = superUser[1].match(/<a class="cb-btn cb-btn-primary" href="([^"]*cowork-super-user[^"]*)"[^>]*>([\s\S]*?)<\/a>/);
  assert.ok(card, 'Feature box must link the existing report guide');
  assert.equal(card[1], '../choose-report/cowork-super-user/?route=2');
  assert.match(superUser[1], /<h2 id="cowork-super-user-title">Cowork Super User \(Preview\)/);
  assert.match(superUser[1], /Public and in testing; modeled value is not measured or causal savings/);
  const preceding = consumption.slice(0, superUser.index);
  assert.equal((preceding.match(/<details\b/g) || []).length,
    (preceding.match(/<\/details>/g) || []).length, 'Report card must not be collapsed');

  const route = new URL(card[1], 'https://example.test/Analytics-Hub/' + nav);
  const alias = read(path.join('choose-report', 'cowork-super-user', 'index.html'));
  let destination;
  vm.runInNewContext(alias.match(/<script>([\s\S]*?)<\/script>/)[1], {
    URL, URLSearchParams,
    location: {
      href: route.href,
      search: route.search,
      replace: value => { destination = new URL(value); }
    }
  });
  assert.equal(destination.pathname, '/Analytics-Hub/choose-report/');
  assert.equal(destination.searchParams.get('route'), '2');
  assert.equal(destination.hash, '#r=cowork-super-user');
  assert.match(catalog, /<template id="csuHero">[\s\S]*?Cowork Super User \(Preview\)/);
  assert.match(catalog, /<template id="csuStep4">/);
});

test('Super User uses the existing feature anatomy and maintained real overview video', () => {
  assert.ok(superUser);
  for (const name of ['body', 'eyebrow', 'lede', 'points', 'caveat', 'ctas', 'video', 'videocap']) {
    assert.ok(superUser[1].includes('class="cc-feature-' + name + '"'), name);
  }
  assert.match(superUser[1], /Preview \/ Testing/);
  assert.equal((superUser[1].match(/<li>/g) || []).length, 4);
  assert.doesNotMatch(superUser[1], /cb-download-card/);
  assert.equal((consumption.match(/<article class="cc-feature-card\b/g) || []).length, 3);
  assert.doesNotMatch(consumption, /Two templates on this page/);
  const video = new URL(canonical.demoVideos[0].url);
  const id = video.searchParams.get('v');
  assert.ok(id);
  assert.ok(superUser[1].includes('https://www.youtube-nocookie.com/embed/' + id + '?rel=0&amp;enablejsapi=1'));
  assert.ok(superUser[1].includes('href="' + video.href + '"'));
  assert.ok(superUser[1].includes('href="' + canonical.repo + '"'));
  assert.match(superUser[1], /title="Cowork Super User Report Walkthrough:[^"]+" loading="lazy"/);
  assert.match(superUser[1], /referrerpolicy="strict-origin-when-cross-origin" allowfullscreen/);
  for (const link of superUser[1].matchAll(/<a\b([^>]+)>/g)) {
    assert.match(link[1], /target="_blank"/);
    assert.match(link[1], /rel="noopener"/);
  }
});

test('shared secondary feature layout stacks at the existing mobile breakpoint', () => {
  const styles = read('styles.css');
  const secondary = styles.indexOf('.cc-feature-secondary {');
  assert.match(styles.slice(secondary), /@media \(max-width: 860px\) \{\s*\.cc-feature-secondary \{ grid-template-columns: 1fr; \}/);
  assert.match(styles, /\.cc-feature-ctas a:focus-visible \{ outline: 2px solid var\(--accent\); outline-offset: 3px; \}/);
});

test('Consumption placement preserves existing report destinations and discovery categories', () => {
  for (const href of [
    'https://github.com/microsoft/ConsumptionCentral-for-Microsoft-Copilot',
    '../choose-report/cowork-billing-report/',
    '../tools/cowork-credit-forecasting/',
    './cowork-roi-model/app/index.html',
    './cowork-policy-helper/app/index.html',
    './cowork-chargeback/app/index.html',
    './multi-budget-chargeback/app/index.html',
    '../FinOps-Cowork/app/finops.html'
  ]) assert.ok(consumption.includes('href="' + href + '"'), href);

  const ranking = JSON.parse(read(path.join('data', 'report-ranking.json')));
  const report = ranking.reports.find(r => r.id === 'cowork-super-user');
  assert.deepEqual(report.goals, [
    'What does it cost?', 'What is it worth?', 'Who are my power users?'
  ]);
  assert.deepEqual(report.products, ['Cowork']);
  assert.equal(canonical.category, 'adoption-behavior');
  assert.equal(canonical.repo, 'https://github.com/microsoft/CoworkSuperUser');
});
