/* URL-attributed app traffic. Never add overlapping rolling captures. */
const SubAppAnalytics = (() => {
  const windows = [3, 7, 14, 30];
  const cache = new WeakMap();
  const shift = (day, offset) => {
    const date = new Date(day + "T00:00:00Z");
    date.setUTCDate(date.getUTCDate() + offset);
    return date.toISOString().slice(0, 10);
  };
  const number = value => value == null || value === "" || !Number.isFinite(Number(value))
    ? null : Math.max(0, Number(value));
  const valid = groups => Array.isArray(groups) && groups.some(group =>
    group?.metricName === "Traffic" && Array.isArray(group.information));

  function readRows(groups) {
    if (!valid(groups)) return [];
    if (cache.has(groups)) return cache.get(groups);
    const rows = new Map();
    for (const group of groups) {
      for (const item of group?.information || []) {
        const raw = item.Url || item.url;
        if (!raw) continue;
        let url;
        try { url = new URL(raw); } catch (_) { continue; }
        if (url.protocol !== "https:" || url.hostname.toLowerCase() !== "microsoft.github.io"
          || !url.pathname.toLowerCase().startsWith("/analytics-hub/")) continue;
        const row = rows.get(raw) || {
          url: raw, sessions: null, pageViews: null, scroll: null, activeTime: null,
        };
        if (group.metricName === "Traffic") {
          const sessions = number(item.totalSessionCount ?? item.sessionsCount);
          if (sessions != null) row.sessions = Math.max(row.sessions ?? 0, sessions);
          const views = number(item.pageViews ?? item.pagesViews);
          if (views != null) row.pageViews = Math.max(row.pageViews ?? 0, views);
        }
        if (group.metricName === "ScrollDepth") row.scroll = number(item.averageScrollDepth);
        if (group.metricName === "EngagementTime") row.activeTime = number(item.activeTime);
        rows.set(raw, row);
      }
    }
    const result = [...rows.values()].filter(row => row.sessions != null);
    cache.set(groups, result);
    return result;
  }

  function captures(site, key) {
    return Object.fromEntries(Object.entries(site?.[key] || {}).filter(([day, groups]) =>
      /^\d{4}-\d{2}-\d{2}$/.test(day) && Number.isFinite(Date.parse(day)) && valid(groups)));
  }

  function selectWindow(site, requested, anchor) {
    if (!windows.includes(requested)) throw new RangeError("Unsupported app analytics window");
    const daily = captures(site, "dailySnapshotsByUrl");
    const twoDay = captures(site, "twoDaySnapshotsByUrl");
    const rolling = captures(site, "snapshotsByUrl");
    const latest = anchor || [...Object.keys(daily), ...Object.keys(twoDay), ...Object.keys(rolling)].sort().pop();
    if (!latest) return { requested, covered: 0, blocks: [], missing: [], latest: null, start: null };
    const start = shift(latest, 1 - requested);
    const plans = [{ covered: 0, recency: 0, dailyDays: 0, blocks: [] }];
    // Maximize represented days, then recency, then prefer daily exports. This can combine
    // one new daily capture with two older 3-day captures for a 7-day selection.
    for (let count = 1; count <= requested; count++) {
      const day = shift(start, count - 1);
      let best = plans[count - 1];
      for (const [span, source] of [[1, daily], [2, twoDay], [3, rolling]]) {
        if (count < span || !source[day]) continue;
        const prior = plans[count - span];
        const candidate = {
          covered: prior.covered + span,
          recency: prior.recency + span * (2 * count - span + 1) / 2,
          dailyDays: prior.dailyDays + (span === 1 ? 1 : 0),
          blocks: [...prior.blocks, { date: day, span, groups: source[day] }],
        };
        if (candidate.covered > best.covered
          || (candidate.covered === best.covered && candidate.recency > best.recency)
          || (candidate.covered === best.covered && candidate.recency === best.recency
            && candidate.dailyDays > best.dailyDays)) {
          best = candidate;
        }
      }
      plans.push(best);
    }
    const result = plans[requested];
    const represented = new Set(result.blocks.flatMap(block =>
      Array.from({ length: block.span }, (_, i) => shift(block.date, -i))));
    const missing = Array.from({ length: requested }, (_, i) => shift(start, i))
      .filter(day => !represented.has(day));
    return { ...result, requested, latest, start, missing };
  }

  function matchFamily(url, families) {
    const lower = url.toLowerCase();
    return families.find(family => lower.includes(family.needle));
  }

  function aggregate(site, families, selection) {
    const result = families.map(family => ({
      ...family, sessions: 0, pageViews: 0, viewsComplete: true,
      scrollSum: 0, scrollWeight: 0, activeSum: 0, activeWeight: 0,
      urls: new Map(), blocks: [], firstObserved: null,
    }));
    for (const block of selection.blocks) {
      const blockTotals = new Map();
      for (const row of readRows(block.groups)) {
        const family = matchFamily(row.url, result);
        if (!family) continue;
        family.sessions += row.sessions;
        if (row.pageViews == null) family.viewsComplete = false;
        else family.pageViews += row.pageViews;
        if (row.scroll != null) {
          family.scrollSum += row.scroll * row.sessions;
          family.scrollWeight += row.sessions;
        }
        if (row.activeTime != null) {
          family.activeSum += row.activeTime * row.sessions;
          family.activeWeight += row.sessions;
        }
        const entry = family.urls.get(row.url) || { url: row.url, sessions: 0 };
        entry.sessions += row.sessions;
        family.urls.set(row.url, entry);
        blockTotals.set(family.needle, (blockTotals.get(family.needle) || 0) + row.sessions);
      }
      for (const family of result) {
        family.blocks.push({
          date: block.date, span: block.span,
          sessions: blockTotals.has(family.needle) ? blockTotals.get(family.needle) : null,
        });
      }
    }
    const history = [...Object.entries(captures(site, "snapshotsByUrl")),
      ...Object.entries(captures(site, "twoDaySnapshotsByUrl")),
      ...Object.entries(captures(site, "dailySnapshotsByUrl"))].sort(([a], [b]) => a.localeCompare(b));
    for (const [day, groups] of history) {
      for (const row of readRows(groups)) {
        const family = matchFamily(row.url, result);
        if (family && !family.firstObserved) family.firstObserved = day;
      }
    }
    return result.map(family => ({
      ...family,
      observed: family.urls.size > 0,
      pageViews: family.urls.size && family.viewsComplete ? family.pageViews : null,
      scroll: family.scrollWeight ? family.scrollSum / family.scrollWeight : null,
      activeTime: family.activeWeight ? family.activeSum / family.activeWeight : null,
      urls: [...family.urls.values()].sort((a, b) => b.sessions - a.sessions),
    })).sort((a, b) => b.sessions - a.sessions || a.label.localeCompare(b.label));
  }

  return { windows, shift, readRows, selectWindow, aggregate };
})();

if (typeof module !== "undefined" && module.exports) module.exports = SubAppAnalytics;
