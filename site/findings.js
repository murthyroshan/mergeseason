// MergeSeason findings page: reads data/findings.json. Text reaches the page through textContent only.
'use strict';
const MIN_FOR_RATE = 10;
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
function pct(x) { return Math.round(100 * x) + '%'; }
function share(k, n) {
  if (!n) return 'none to count';
  return k + ' of ' + n + (n >= MIN_FOR_RATE ? ' (' + pct(k / n) + ')' : '');
}
function num(x, digits) { return typeof x === 'number' ? x.toFixed(digits) : 'not available'; }
function pval(p) {
  if (typeof p !== 'number') return 'not available';
  return p < 0.001 ? 'below 0.001' : p.toFixed(3);
}
function stat(big, small) { const d = el('div', null, 'stat'); d.append(el('b', big), el('span', small)); return d; }
function row(cells, head) {
  const tr = el('tr');
  cells.forEach((c, i) => { const td = el(i === 0 && head ? 'th' : 'td', c); if (i === 0 && head) td.scope = 'row'; tr.append(td); });
  return tr;
}

function pairStat(title, x, y, small) {       // two rates side by side, as bars with their figures
  const d = el('div', null, 'stat');
  d.append(el('span', title));
  const pair = el('div', null, 'pair');
  for (const [label, value, cls] of [['In the period', x, 'fill inperiod'], ['Outside it', y, 'fill']]) {
    const line = el('div'); const track = el('span', null, 'track'); track.setAttribute('aria-hidden', 'true');
    const fill = el('span', null, cls); fill.style.display = 'block'; fill.style.width = pct(value);
    track.append(fill);
    line.append(el('span', label), track, el('em', pct(value)));
    pair.append(line);
  }
  d.append(pair, el('span', small));
  return d;
}
function cards(f) {
  const c = f.first_prs, e = f.established_contributors;
  const out = [];
  const sentence = document.getElementById('sentence');
  if (!c || !c.with_10_or_more_in_both) {
    sentence.textContent = 'Not enough yet: no repository has 10 or more first pull requests both in and outside the application period.';
  } else {
    sentence.textContent = 'Yes, in most repositories. In ' + c.lower_in_period + ' of ' + c.with_10_or_more_in_both +
      ' repositories, a smaller share of first pull requests was merged within 30 days when they were opened in the application period.';
    out.push(pairStat('First pull requests', c.mean_rate_in_period, c.mean_rate_outside, 'merged within 30 days, averaging ' + c.with_10_or_more_in_both + ' repositories equally'));
    if (e && e.with_10_or_more_in_both) out.push(pairStat('Established contributors', e.mean_rate_in_period, e.mean_rate_outside, 'people whose first pull request there was at least 180 days earlier, in ' + e.with_10_or_more_in_both + ' repositories'));
  }
  document.getElementById('cards').replaceChildren(...out);
}
function checks(f) {
  const groups = [f.first_prs || {}, f.established_contributors || {}];
  const line = (label, get) => row([label, ...groups.map(g => { try { return get(g); } catch (err) { return 'not available'; } })], true);
  const rows = [
    line('Repositories compared', g => g.combined ? g.combined.tables_used + ' of ' + g.repositories : 'not available'),
    line('Odds ratio, with its 95% range', g => num(g.combined.odds_ratio, 2) + ' (' + num(g.combined.range[0], 2) + ' to ' + num(g.combined.range[1], 2) + ')'),
    line('Leaving each repository out in turn', g => num(g.leave_one_out.odds_ratio_min, 2) + ' to ' + num(g.leave_one_out.odds_ratio_max, 2)),
    line('Without the largest repository', g => num(g.without_largest.odds_ratio, 2)),
  ];
  document.getElementById('checks').replaceChildren(...rows);
}
function drop(f) {
  const d = f.drop_compared, box = document.getElementById('drop');
  if (!d) { box.textContent = 'Not enough repositories yet where both groups can be compared.'; return; }
  const answer = d.range[1] < 1 ? 'Yes. Both groups were merged less often in the period, and first pull requests dropped more.'
    : d.range[0] > 1 ? 'No. Established contributors dropped more.'
    : 'The data does not show it. Both groups were merged less often in the period, and the difference between them could be chance.';
  box.textContent = answer + ' In the ' + d.repositories + ' repositories where both can be compared, the odds ratio is ' + num(d.odds_ratio_first, 2) +
    ' for first pull requests and ' + num(d.odds_ratio_established, 2) + ' for established contributors. The ratio of the two is ' + num(d.ratio, 2) +
    ' (95% range ' + num(d.range[0], 2) + ' to ' + num(d.range[1], 2) + ').';
}
function overlap(month, periods) {         // "in", "part" or "" for a YYYY-MM month
  const start = new Date(month + '-01T00:00:00Z');
  const end = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 1));
  for (const key of Object.keys(periods || {})) {
    const p = periods[key];
    if (!p || !p.start || !p.end) continue;
    const a = new Date(p.start), b = new Date(p.end);
    if (a <= start && end <= b) return 'in';
    if (a < end && start < b) return 'part';
  }
  return '';
}
function months(f) {
  const rows = (f.by_month || []).map(m => {
    const tr = el('tr');
    const kind = overlap(m.month, f.periods);
    const th = el('th', m.month); th.scope = 'row';
    if (kind) th.append(el('small', kind === 'in' ? 'application period' : 'partly in the application period'));
    const bar = el('td'); bar.setAttribute('aria-hidden', 'true'); const track = el('div', null, 'track'); const fill = el('div', null, kind ? 'fill inperiod' : 'fill');
    if (m.first_prs >= MIN_FOR_RATE) {          // no bar where there are too few to give a rate
      fill.style.width = Math.round(100 * m.merged / m.first_prs) + '%';
      track.append(fill); bar.append(track);
    } else { bar.append(el('span', 'Too few to give a rate', 'note')); }
    tr.append(th, el('td', Number(m.first_prs).toLocaleString('en-GB')), el('td', share(m.merged, m.first_prs)), bar);
    return tr;
  });
  document.getElementById('months').replaceChildren(...(rows.length ? rows : [row(['No months to show yet', '', '', ''])]));
}
function common(f) {               // merged share by size and by speed of first reply, each repository counted equally
  const c = f.in_common || {};
  for (const [id, key] of [['bysize', 'size'], ['byreply', 'reply']]) {
    const rows = (c[key] || []).map(g => {
      const tr = el('tr');
      const th = el('th', g.label); th.scope = 'row';
      const bar = el('td'); bar.setAttribute('aria-hidden', 'true');
      const shown = typeof g.mean_rate === 'number';
      if (shown) { const track = el('div', null, 'track'); const fill = el('div', null, 'fill'); fill.style.width = pct(g.mean_rate); track.append(fill); bar.append(track); }
      tr.append(th, el('td', Number(g.first_prs).toLocaleString('en-GB')),
        el('td', shown ? pct(g.mean_rate) + ' on average, across ' + g.repositories + ' repositories' : 'Too few to give a rate'), bar);
      return tr;
    });
    document.getElementById(id).replaceChildren(...(rows.length ? rows : [row(['Not available', '', '', ''])]));
  }
}
function repos(f) {
  const list = (f.per_repository || []).slice().sort((a, b) => a.repo.toLowerCase().localeCompare(b.repo.toLowerCase()));
  const rows = list.map(r => { const t = r.table; return row([r.repo, share(t[0], t[0] + t[1]), share(t[2], t[2] + t[3])], true); });
  document.getElementById('repos').replaceChildren(...(rows.length ? rows : [row(['No repositories to show yet', '', ''])]));
}
fetch('data/findings.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(f => {
  document.getElementById('updated').textContent = String(f.generated || 'not known').slice(0, 10);
  for (const part of [cards, checks, drop, common, months, repos]) { try { part(f); } catch (err) { /* one section failing must not blank the others */ } }
}).catch(() => {
  document.getElementById('cards').replaceChildren(stat('Not available', 'the comparison could not be loaded'));
  for (const id of ['checks', 'bysize', 'byreply', 'months', 'repos']) document.getElementById(id).replaceChildren(row(['Not available']));
});
