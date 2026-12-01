// MergeSeason: reads data/orgs.json and data/findings.json and draws the page.
// Every piece of text reaches the page through textContent, never as HTML.
'use strict';
let ORGS = [];
const PERIOD_TEXT = { all: 'opened in the last 24 months', in: 'opened in the application period', out: 'opened outside the application period' };
const OUTCOMES = [
  ['merged', 'Merged'], ['closed_author', 'Closed by its author'], ['closed_other', 'Closed by someone else'],
  ['open_reply', 'Open, with a reply from another person'], ['open_no_reply', 'Open, with no reply from a person'],
  ['closed_unknown', 'Closed, and GitHub does not say by whom'],
];
const MIN_FOR_RATE = 10;
const open = new Set();          // organisations whose "All figures" row is showing

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
function share(k, n) {            // "7 of 12", with a percentage only from 10 upwards
  const span = el('span');
  span.append(document.createTextNode(k + ' of ' + n + ' '));
  if (n >= MIN_FOR_RATE) span.append(el('span', '(' + Math.round(100 * k / n) + '%)', 'pct'));
  return span;
}
function cell(k, n) {
  const td = el('td');
  if (typeof k !== 'number' || typeof n !== 'number') { td.textContent = 'Not available'; return td; }
  if (n === 0) { td.textContent = 'None to count'; return td; }
  td.append(share(k, n));
  return td;
}
function statusRow(tr, text) {
  for (let i = 0; i < 4; i++) tr.append(el('td', 'No figures'));
  const td = el('td'); td.append(el('span', text, 'note'));
  tr.append(td, el('td'));
}
function githubLink(repo, number) {
  const a = el('a', '#' + number);
  a.href = 'https://github.com/' + repo.split('/').map(encodeURIComponent).join('/') + '/pull/' + encodeURIComponent(number);
  a.rel = 'noopener noreferrer'; a.target = '_blank';
  return a;
}
function detailRow(o, period) {
  const tr = el('tr', null, 'detail');
  const td = el('td'); td.colSpan = 7;
  const g = o.periods[period];
  td.append(el('p', 'All figures for first pull requests ' + PERIOD_TEXT[period] + ', as they stood 30 days after each was opened.', 'fine'));
  const list = el('ul', null, 'figures');
  for (const [key, label] of OUTCOMES) {
    if (key === 'closed_unknown' && !g[key]) continue;
    const li = el('li'); li.append(document.createTextNode(label + ': '));
    if (g.first_prs) li.append(share(g[key], g.first_prs)); else li.append(document.createTextNode('none to count'));
    li.dataset.key = key;
    list.append(li);
  }
  const any = el('li'); any.append(document.createTextNode('Reply from anyone other than the author within 7 days: '));
  if (g.reply7_anyone[1]) any.append(share(g.reply7_anyone[0], g.reply7_anyone[1])); else any.append(document.createTextNode('none to count'));
  list.append(any);
  if (g.drafts_never_ready) list.append(el('li', 'Drafts never marked ready, left out of the reply figures: ' + g.drafts_never_ready));
  if (g.merge_rate_range) list.append(el('li', 'Merged by day 30, 95% range: ' + Math.round(100 * g.merge_rate_range[0]) + '% to ' + Math.round(100 * g.merge_rate_range[1]) + '%'));
  td.append(list);
  if (g.first_prs) {
    const b = el('button', 'Show the pull request numbers', 'ev'); b.type = 'button';
    b.addEventListener('click', () => {
      b.disabled = true; b.textContent = 'Loading the numbers';
      fetch('data/evidence/' + encodeURIComponent(o.slug) + '.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(ev => {
        for (const li of list.children) {
          const nums = (ev[period] || {})[li.dataset.key];
          if (!nums || !nums.length) continue;
          const p = el('p', null, 'nums');
          nums.forEach((n, i) => { if (i) p.append(document.createTextNode(' ')); p.append(githubLink(ev.repo, n)); });
          li.append(p);
        }
        b.remove();
      }).catch(() => { b.textContent = 'The numbers could not be loaded'; });
    });
    td.append(b);
  }
  tr.append(td);
  return tr;
}
function row(o, period) {
  const tr = document.createElement('tr');
  const head = el('th'); head.scope = 'row';
  head.append(document.createTextNode(o.name));
  head.append(el('small', [o.repo, (o.tech || []).join(', ')].filter(Boolean).join(' · ')));
  tr.append(head);
  if (o.status !== 'scored' || !o.periods) { statusRow(tr, o.note || 'Not available'); return [tr]; }
  const g = o.periods[period];
  if (!g) { statusRow(tr, 'Not available: the data could not be read'); return [tr]; }
  const n = g.first_prs;
  tr.append(el('td', n));
  if (n === 0) {
    for (let i = 0; i < 3; i++) tr.append(el('td', 'None in this period'));
  } else {
    tr.append(cell(g.merged, n), cell(g.reply7_project[0], g.reply7_project[1]), cell(g.open_no_reply, n));
  }
  const notes = el('td');
  if (n > 0 && n < MIN_FOR_RATE) notes.append(el('span', 'Too few to give a rate', 'note'));
  if (!o.pr_policy) notes.append(el('span', 'Whether outside pull requests are accepted: not known', 'note'));
  if (o.partial_history) notes.append(el('span', 'Partial history: someone who last contributed long ago may be counted as new', 'note'));
  if (period !== 'all' && !(o.accepted_years || []).length) notes.append(el('span', 'No accepted year on record, so nothing falls in the period', 'note'));
  tr.append(notes);
  const more = el('td');
  const b = el('button', open.has(o.slug) ? 'Hide' : 'All figures', 'ev'); b.type = 'button';
  b.setAttribute('aria-expanded', open.has(o.slug) ? 'true' : 'false');
  b.setAttribute('aria-label', (open.has(o.slug) ? 'Hide all figures for ' : 'All figures for ') + o.name);
  b.addEventListener('click', () => { if (open.has(o.slug)) open.delete(o.slug); else open.add(o.slug); render(); });
  more.append(b);
  tr.append(more);
  return open.has(o.slug) ? [tr, detailRow(o, period)] : [tr];
}
function render() {
  const q = document.getElementById('q').value.trim().toLowerCase();
  const period = document.getElementById('period').value;
  const out = [];
  let shown = 0;
  for (const o of ORGS) {
    if (q && !((o.name || '') + ' ' + (o.repo || '') + ' ' + (o.tech || []).join(' ')).toLowerCase().includes(q)) continue;
    shown++;
    try { out.push(...row(o, period)); } catch (err) {       // one bad entry must not blank the table
      const tr = document.createElement('tr'); const th = el('th', o && o.name ? o.name : 'Unknown entry'); th.scope = 'row';
      tr.append(th); statusRow(tr, 'Not available: this entry could not be shown'); out.push(tr);
    }
  }
  document.getElementById('rows').replaceChildren(...out);
  document.getElementById('cap-period').textContent = PERIOD_TEXT[period];
  const scored = ORGS.filter(o => o.status === 'scored').length;
  document.getElementById('count').textContent = shown + ' of ' + ORGS.length + ' organisations shown (' + scored + ' with figures), for first pull requests ' + PERIOD_TEXT[period] + '.';
}
function stat(big, small) {
  const d = el('div', null, 'stat'); d.append(el('b', big), el('span', small)); return d;
}
function pct(x) { return Math.round(100 * x) + '%'; }
function showFindings(f) {
  const box = document.getElementById('finding');
  const c = f.first_prs;
  if (!c || !c.with_10_or_more_in_both) { box.replaceChildren(stat('Not enough yet', 'no repository has 10 or more first pull requests both in and outside the application period')); return; }
  const cards = [
    stat(c.lower_in_period + ' of ' + c.with_10_or_more_in_both, 'repositories merged a smaller share of first pull requests opened in the application period than of those opened outside it'),
    stat(pct(c.mean_rate_in_period) + ' and ' + pct(c.mean_rate_outside), 'merged within 30 days, in and outside the period, averaging those ' + c.with_10_or_more_in_both + ' repositories equally'),
  ];
  const e = f.established_contributors;
  if (e && e.with_10_or_more_in_both) {
    cards.push(stat(pct(e.mean_rate_in_period) + ' and ' + pct(e.mean_rate_outside), 'the same comparison for established contributors (first pull request at least 180 days earlier), in ' + e.with_10_or_more_in_both + ' repositories'));
  }
  box.replaceChildren(...cards);
  document.getElementById('finding-note').textContent =
    'First pull requests opened in the application period were merged less often in most repositories. This does not show why. ' +
    'Only repositories with 10 or more first pull requests in both periods are averaged (' + c.with_10_or_more_in_both + ' of ' + c.repositories + ' collected so far).';
}
function fail(text) {
  const tr = el('tr'); const td = el('td', text); td.colSpan = 7; tr.append(td);
  document.getElementById('rows').replaceChildren(tr);
}
let timer = null;
document.getElementById('q').addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(render, 250); });
document.getElementById('period').addEventListener('change', render);

fetch('data/orgs.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(d => {
  if (d.schema !== 1 || !Array.isArray(d.organisations)) throw new Error('unexpected file');
  ORGS = d.organisations;
  document.getElementById('updated').textContent = String(d.generated || 'not known').replace('T', ' ').replace('Z', ' UTC');
  render();
}).catch(() => fail('The figures could not be loaded. Nothing is shown rather than something out of date.'));
fetch('data/findings.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(showFindings)
  .catch(() => document.getElementById('finding').replaceChildren(stat('Not available', 'the comparison could not be loaded')));
