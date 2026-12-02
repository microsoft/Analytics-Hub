const assert = require('node:assert/strict');
const test = require('node:test');
const analytics = require('../docs/pages-analytics/subapp-analytics.js');
const base = 'https://microsoft.github.io/Analytics-Hub/';
const appUrl = base + 'tools/cowork-credit-forecasting/';
const families = [{ label: 'Forecasting', needle: '/tools/cowork-credit-forecasting' }];
const capture = (sessions, url = appUrl) => [
  { metricName: 'Traffic', information: [{ Url: url, totalSessionCount: sessions }] },
];
function siteWithHistory(dailyCount = 0) {
  const site = { snapshotsByUrl: {}, dailySnapshotsByUrl: {} };
  for (let i = 0; i < 65; i++) {
    const day = analytics.shift('2026-12-02', -i);
    site.snapshotsByUrl[day] = capture(30);
    if (i < dailyCount) site.dailySnapshotsByUrl[day] = capture(10);
  }
  return site;
}
function assertDisjoint(selection) {
  const represented = selection.blocks.flatMap(block =>
    Array.from({ length: block.span }, (_, i) => analytics.shift(block.date, -i)));
  assert.equal(new Set(represented).size, represented.length);
  assert.equal(represented.length, selection.covered);
  assert.ok(represented.every(day => day >= selection.start && day <= selection.latest));
  assert.equal(selection.covered + selection.missing.length, selection.requested);
}

test('all four historical windows avoid overlap and disclose 7/14-day coverage gaps', () => {
  const site = siteWithHistory();
  for (const [days, covered, sessions] of [[3, 3, 30], [7, 6, 60], [14, 12, 120], [30, 30, 300]]) {
    const selection = analytics.selectWindow(site, days);
    assertDisjoint(selection);
    assert.equal(selection.covered, covered);
    assert.equal(selection.blocks.at(-1).date, '2026-12-02',
      'partial selections must prefer the newest available captures');
    assert.equal(analytics.aggregate(site, families, selection)[0].sessions, sessions);
  }
});

test('one new daily capture completes 7 days without reusing any day', () => {
  const site = siteWithHistory(1);
  const selection = analytics.selectWindow(site, 7);
  assertDisjoint(selection);
  assert.equal(selection.covered, 7);
  assert.equal(selection.dailyDays, 1);
  assert.equal(analytics.aggregate(site, families, selection)[0].sessions, 70);
  assert.equal(analytics.selectWindow(site, 14).covered, 13);
});

test('two daily captures complete 14 days; complete daily history is preferred', () => {
  const site = siteWithHistory(2);
  assert.equal(analytics.selectWindow(site, 14).covered, 14);
  const daily = siteWithHistory(30);
  for (const days of analytics.windows) {
    const selection = analytics.selectWindow(daily, days);
    assertDisjoint(selection);
    assert.equal(selection.covered, days);
    assert.ok(selection.blocks.every(block => block.span === 1));
    assert.equal(analytics.aggregate(daily, families, selection)[0].sessions, days * 10);
  }
});

test('one- and two-day exports fill both longer windows immediately without estimated traffic', () => {
  const site = siteWithHistory(1);
  site.twoDaySnapshotsByUrl = { '2026-12-02': capture(20) };
  for (const days of analytics.windows) {
    const selection = analytics.selectWindow(site, days);
    assertDisjoint(selection);
    assert.equal(selection.covered, days);
    assert.equal(analytics.aggregate(site, families, selection)[0].sessions, days * 10);
  }
});

test('missing snapshot dates are not treated as adjacent days or extended outside the selection', () => {
  const site = { snapshotsByUrl: {
    '2026-12-02': capture(3), '2026-12-01': capture(3),
    '2026-11-27': capture(3), '2026-11-20': capture(3),
  } };
  for (const days of analytics.windows) {
    const selection = analytics.selectWindow(site, days);
    assertDisjoint(selection);
  }
  assert.equal(analytics.selectWindow(site, 7).covered, 3);
});

test('session totals come from Traffic once; friction pagesViews are never used as page views', () => {
  const groups = [
    { metricName: 'Traffic', information: [
      { Url: appUrl, totalSessionCount: 5 },
      { Url: appUrl, totalSessionCount: 5 },
    ] },
    { metricName: 'DeadClickCount', information: [{ Url: appUrl, sessionsCount: 5, pagesViews: 900 }] },
    { metricName: 'ScrollDepth', information: [{ Url: appUrl, averageScrollDepth: 60 }] },
    { metricName: 'EngagementTime', information: [{ Url: appUrl, activeTime: 90 }] },
  ];
  const site = { snapshotsByUrl: { '2026-12-02': groups } };
  const row = analytics.aggregate(site, families, analytics.selectWindow(site, 3))[0];
  assert.equal(row.sessions, 5);
  assert.equal(row.pageViews, null);
  assert.equal(row.scroll, 60);
  assert.equal(row.activeTime, 90);
});

test('forecasting excludes guides, local/staging hosts and misleading external URL matches', () => {
  const urls = [appUrl, base + 'choose-report/#r=cowork-credit-forecasting',
    'http://127.0.0.1/tools/cowork-credit-forecasting/',
    'https://preview.azurewebsites.net/tools/cowork-credit-forecasting/',
    'https://example.com/Analytics-Hub/tools/cowork-credit-forecasting/',
    'https://microsoft.github.io/Other/tools/cowork-credit-forecasting/'];
  const site = { snapshotsByUrl: { '2026-12-02': [{
    metricName: 'Traffic', information: urls.map(Url => ({ Url, totalSessionCount: 9 })),
  }] } };
  const row = analytics.aggregate(site, families, analytics.selectWindow(site, 3))[0];
  assert.equal(row.sessions, 9);
  assert.equal(row.urls.length, 1);
});

test('unobserved is distinct from a recorded zero, and prior windows end before the current window', () => {
  const site = siteWithHistory();
  site.snapshotsByUrl['2026-12-02'] = capture(0);
  const selected = analytics.selectWindow(site, 3);
  assert.equal(analytics.aggregate(site, families, selected)[0].observed, true);
  assert.equal(analytics.aggregate(site, families, selected)[0].sessions, 0);
  const missing = analytics.aggregate(site, [{ label: 'Other', needle: '/untracked/' }], selected)[0];
  assert.equal(missing.observed, false);
  assert.equal(missing.pageViews, null);
  const prior = analytics.selectWindow(site, 3, analytics.shift(selected.latest, -3));
  assert.ok(prior.latest < selected.start);
});

test('empty or invalid exports are not counted as coverage', () => {
  const site = { snapshotsByUrl: { '2026-12-02': [], '2026-12-01': [{}], 'invalid': capture(4) } };
  const selection = analytics.selectWindow(site, 7);
  assert.equal(selection.covered, 0);
  assert.equal(selection.latest, null);
  assert.throws(() => analytics.selectWindow(site, 4), RangeError);
});
