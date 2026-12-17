const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const docs = path.resolve(__dirname, '..', 'docs');
const read = file => fs.readFileSync(path.join(docs, file), 'utf8');
const consumption = read(path.join('cowork-billing', 'index.html'));
const catalog = read(path.join('choose-report', 'index.html'));

test('homepage Consumption navigation reaches the visible Cowork Super User guide card', () => {
  const home = read('index.html');
  const nav = home.match(/<a href="([^"]+)">Consumption &amp; Cost<\/a>/)[1];
  assert.equal(nav, 'cowork-billing/');
  const card = consumption.match(/<a class="cb-download-card" href="([^"]*cowork-super-user[^"]*)"[^>]*>([\s\S]*?)<\/a>/);
  assert.ok(card, 'Consumption must link the existing report guide');
  assert.equal(card[1], '../choose-report/cowork-super-user/?route=2');
  assert.match(card[2], /<h3>Cowork Super User \(Preview\)/);
  assert.match(card[2], /Public and in testing; modeled value is not measured or causal savings/);
  const preceding = consumption.slice(0, card.index);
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
  const canonical = JSON.parse(catalog.match(/<script id="mk-data" type="application\/json">([\s\S]*?)<\/script>/)[1])
    .TOOLS.find(r => r.id === report.id);
  assert.equal(canonical.category, 'adoption-behavior');
  assert.equal(canonical.repo, 'https://github.com/microsoft/CoworkSuperUser');
});
