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
const HEADS = ['First pull requests', 'Merged within 30 days', 'Project replied within 7 days'];
const COLUMNS = 5;
const MIN_FOR_RATE = 10;
const MAX_CHIPS = 4;
const PAGE = 30;                 // organisations shown at a time
let limit = PAGE;
const open = new Set();          // organisations whose "All figures" row is showing

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
function pct(x) { return Math.round(100 * x) + '%'; }
function share(k, n) {            // "7 of 12", with a percentage only from 10 upwards
  const span = el('span');
  span.append(document.createTextNode(k + ' of ' + n));
  if (n >= MIN_FOR_RATE) span.append(document.createTextNode(' '), el('span', '(' + pct(k / n) + ')', 'pct'));
  return span;
}
function meter(k, n, kind) {      // a thin bar, drawn only where a rate may be shown
  const m = el('span', null, 'meter'); m.setAttribute('aria-hidden', 'true');
  const i = el('i', null, kind || ''); i.style.width = Math.round(100 * k / n) + '%';
  m.append(i);
  return m;
}
function cell(label, k, n, kind) {
  const td = el('td'); td.dataset.label = label;
  if (typeof k !== 'number' || typeof n !== 'number') { td.textContent = 'Not available'; return td; }
  if (n === 0) { td.textContent = 'None to count'; return td; }
  const val = el('div', null, 'val');           // one block, so the figure and its bar stay together on a phone
  val.append(share(k, n));
  if (n >= MIN_FOR_RATE) val.append(meter(k, n, kind));
  td.append(val);
  return td;
}
function orgHead(o, notes) {
  const th = el('th'); th.scope = 'row';
  th.append(el('span', o.name, 'org'));
  if (o.repo) th.append(el('small', o.repo));
  const tech = (o.tech || []).slice(0, MAX_CHIPS);
  if (tech.length) {
    const chips = el('span', null, 'chips');
    for (const t of tech) chips.append(el('span', t, 'chip'));
    th.append(chips);
  }
  for (const text of notes || []) th.append(el('span', text, 'note'));
  return th;
}
function statusRow(o, text) {
  const tr = el('tr', null, 'muted');
  tr.append(orgHead(o));
  const has = !!o.about && !!o.slug;                 // no figures, but the official links still help
  const td = el('td'); td.colSpan = has ? COLUMNS - 2 : COLUMNS - 1;
  td.append(el('span', 'No figures. ', 'nofig'), document.createTextNode(text));
  tr.append(td);
  if (!has) return [tr];
  const more = el('td', null, 'act');
  const b = el('button', open.has(o.slug) ? 'Hide' : 'Links', 'ev'); b.type = 'button';
  b.setAttribute('aria-expanded', open.has(o.slug) ? 'true' : 'false');
  b.setAttribute('aria-label', (open.has(o.slug) ? 'Hide the links for ' : 'Official links for ') + o.name);
  b.addEventListener('click', () => { if (open.has(o.slug)) open.delete(o.slug); else open.add(o.slug); render(); });
  more.append(b); tr.append(more);
  if (!open.has(o.slug)) return [tr];
  const detail = el('tr', null, 'detail'); const cell = el('td'); cell.colSpan = COLUMNS;
  cell.append(aboutBlock(o), el('h3', 'At a glance', 'dh'), factsBlock(o));
  detail.append(cell);
  return [tr, detail];
}
function githubLink(repo, number) {
  const a = el('a', '#' + number);
  a.href = 'https://github.com/' + repo.split('/').map(encodeURIComponent).join('/') + '/pull/' + encodeURIComponent(number);
  a.rel = 'noopener noreferrer'; a.target = '_blank';
  return a;
}
function ext(label, url) {         // a link out, made only from a plain web address
  let ok = false;
  try { const u = new URL(url); ok = u.protocol === 'https:' || u.protocol === 'http:'; } catch (err) { ok = false; }
  if (!ok) return null;
  const a = el('a', label); a.href = url; a.rel = 'noopener noreferrer'; a.target = '_blank';
  return a;
}
function listed(items) {           // "2024, 2025 and 2026"
  const s = items.map(String);
  return s.length < 2 ? s.join('') : s.slice(0, -1).join(', ') + ' and ' + s[s.length - 1];
}
function wait(hours) {
  if (hours < 1) return 'under an hour';
  if (hours < 48) return 'about ' + Math.round(hours) + (Math.round(hours) === 1 ? ' hour' : ' hours');
  return 'about ' + Math.round(hours / 24) + ' days';
}
function perWeek(count, weeks) { const x = count / weeks; return x >= 10 ? String(Math.round(x)) : x.toFixed(1); }
function aboutBlock(o) {           // what Google's list and the repository itself say: links, never our opinion
  const box = el('div', null, 'about');
  const a = o.about || {}; const links = a.links || {};
  if (a.tagline) box.append(el('p', a.tagline, 'tagline'));
  const repoUrl = o.repo ? 'https://github.com/' + o.repo.split('/').map(encodeURIComponent).join('/') : null;
  const items = [
    ext('GSoC ideas list', links.ideas), ext('Contributor guide', links.guide),
    ext('CONTRIBUTING file', (o.facts || {}).contributing),
    ...(links.chat || []).slice(0, 1).map(u => ext('Chat', u)), ...(links.mailing_list || []).slice(0, 1).map(u => ext('Mailing list', u)),
    repoUrl ? ext('Issues for newcomers', repoUrl + '/contribute') : null,
    ext('Past GSoC projects', 'https://summerofcode.withgoogle.com/archive/2026/organizations/' + encodeURIComponent(o.slug)),
    ext('Website', links.website),
  ].filter(Boolean);
  if (items.length) {
    const ul = el('ul', null, 'links');
    for (const item of items) { const li = el('li'); li.append(item); ul.append(li); }
    box.append(ul);
  }
  const policy = ext('AI policy', links.ai_policy);
  const p = el('p', null, 'fine');
  if (policy) p.append(policy); else p.textContent = 'AI policy: not given in Google\'s list. Check the contributor guide before you use an AI tool.';
  box.append(p);
  return box;
}
function fact(dl, term, text, small) {
  const div = el('div'); div.append(el('dt', term));
  const dd = el('dd', text); if (small) dd.append(el('small', small));
  div.append(dd); dl.append(div);
}
function factsBlock(o) {           // plain counts; a figure is withheld where fewer than 10 pull requests are behind it
  const f = o.facts; const gs = o.gsoc || {};
  const dl = el('dl', null, 'glance');
  if ((gs.years_checked || []).length) {
    const yes = gs.years_accepted || [];
    fact(dl, 'Accepted into GSoC', yes.length ? listed(yes) : 'Not in these years', yes.length + ' of the ' + gs.years_checked.length + ' years from ' + gs.years_checked[0] + ' to ' + gs.years_checked[gs.years_checked.length - 1]);
  }
  if (gs.projects_completed) {
    fact(dl, 'GSoC projects completed', Object.keys(gs.projects_completed).map(y => gs.projects_completed[y] + ' in ' + y).join(', '), 'as listed in Google\'s archive');
  }
  if (!f) return dl;
  fact(dl, 'People who merge', f.people_who_merge ? f.people_who_merge + (f.people_who_merge === 1 ? ' person' : ' people') : 'Not known',
    f.people_who_merge ? 'merged at least one pull request in the last 24 months' : 'merges here are made by a bot');
  const size = f.merged_size || {};
  fact(dl, 'Size of a merged first pull request', size.median_lines === null || size.median_lines === undefined ? 'Too few to say' : Math.round(size.median_lines) + ' lines changed',
    size.median_lines === null || size.median_lines === undefined ? size.of + ' merged, fewer than 10' : 'the middle one of ' + size.of + ' that were merged');
  const reply = f.first_reply || {};
  fact(dl, 'Wait for a first reply', reply.median_hours === null || reply.median_hours === undefined ? 'Too few to say' : wait(reply.median_hours),
    reply.replied + ' of ' + reply.of + ' got a reply from another person; this is the middle wait among those');
  const back = f.came_back;
  const dt = 'Came back with a second pull request';
  if (back) { const div = el('div'); div.append(el('dt', dt)); const dd = el('dd'); dd.append(share(back[0], back[1]), el('small', 'within ' + f.came_back_days + ' days of a merged first pull request')); div.append(dd); dl.append(div); }
  else fact(dl, dt, 'Too few to say', 'fewer than 10 merged first pull requests are old enough to tell');
  for (const year of Object.keys(f.surge || {}).sort().reverse()) {
    const s = f.surge[year];
    fact(dl, 'How busy the ' + year + ' application period got', perWeek(s.in_period, s.weeks) + ' first pull requests a week',
      'against ' + perWeek(s.before, s.weeks_before) + ' a week in the ' + s.weeks_before + ' weeks before it');
  }
  for (const year of Object.keys(o.by_year || {}).sort().reverse()) {
    const g = o.by_year[year];
    const div = el('div'); div.append(el('dt', 'Merged, of those opened in the ' + year + ' period'));
    const dd = el('dd'); if (g.first_prs) dd.append(share(g.merged, g.first_prs)); else dd.textContent = 'None opened';
    div.append(dd); dl.append(div);
  }
  return dl;
}
function detailRow(o, period) {
  const tr = el('tr', null, 'detail');
  const td = el('td'); td.colSpan = COLUMNS;
  const g = o.periods[period];
  const n = g.first_prs;
  td.append(aboutBlock(o), el('h3', 'At a glance', 'dh'), factsBlock(o), el('h3', 'Every outcome', 'dh'));
  td.append(el('p', 'Every outcome for ' + o.name + ': first pull requests ' + PERIOD_TEXT[period] + ', as they stood 30 days after each was opened.', 'fine'));
  if (n >= MIN_FOR_RATE) {         // the bar shows shares, so it appears only where a rate may be given
    const stack = el('div', null, 'stack'); stack.setAttribute('aria-hidden', 'true');
    for (const [key] of OUTCOMES) {
      if (!g[key]) continue;
      const i = el('i', null, 'k-' + key); i.style.width = (100 * g[key] / n) + '%';
      stack.append(i);
    }
    td.append(stack);
  }
  const list = el('ul', null, 'figures');
  for (const [key, label] of OUTCOMES) {
    if (key === 'closed_unknown' && !g[key]) continue;
    const li = el('li', null, 'k-' + key); li.append(document.createTextNode(label + ': '));
    if (n) li.append(share(g[key], n)); else li.append(document.createTextNode('none to count'));
    li.dataset.key = key;
    list.append(li);
  }
  const any = el('li', null, 'plain'); any.append(document.createTextNode('Reply from anyone other than the author within 7 days: '));
  if (g.reply7_anyone[1]) any.append(share(g.reply7_anyone[0], g.reply7_anyone[1])); else any.append(document.createTextNode('none to count'));
  list.append(any);
  if (g.drafts_never_ready) list.append(el('li', 'Drafts never marked ready, left out of the reply figures: ' + g.drafts_never_ready, 'plain'));
  if (g.merge_rate_range) list.append(el('li', 'Merged within 30 days, 95% range: ' + pct(g.merge_rate_range[0]) + ' to ' + pct(g.merge_rate_range[1]), 'plain'));
  td.append(list);
  if (n) {
    const b = el('button', 'Show the pull request numbers', 'ev'); b.type = 'button';
    b.addEventListener('click', () => {
      b.disabled = true; b.textContent = 'Loading the numbers';
      fetch('data/evidence/' + encodeURIComponent(o.slug) + '.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(ev => {
        for (const li of list.children) {
          const nums = (ev[period] || {})[li.dataset.key];
          if (!nums || !nums.length) continue;
          const p = el('p', null, 'nums');
          nums.forEach(num => p.append(githubLink(ev.repo, num)));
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
function hasFigures(o) { return o.status === 'scored' && !!o.periods; }
function row(o, period) {
  if (!hasFigures(o)) return statusRow(o, o.note || 'Not available');
  const g = o.periods[period];
  if (!g) return statusRow(o, 'Not available: the data could not be read');
  const n = g.first_prs;
  const notes = [];
  if (n > 0 && n < MIN_FOR_RATE) notes.push('Too few to give a rate');
  if (!o.pr_policy) notes.push('Whether outside pull requests are accepted: not known');
  if (o.partial_history) notes.push('Partial history: someone who last contributed long ago may be counted as new');
  if (period !== 'all' && !(o.accepted_years || []).length) notes.push('No accepted year on record, so nothing falls in the period');
  const tr = document.createElement('tr');
  tr.append(orgHead(o, notes));
  const count = el('td', n, 'big'); count.dataset.label = HEADS[0];
  tr.append(count);
  if (n === 0) {
    for (let i = 1; i <= 2; i++) { const td = el('td', 'None in this period'); td.dataset.label = HEADS[i]; tr.append(td); }
  } else {
    tr.append(cell(HEADS[1], g.merged, n), cell(HEADS[2], g.reply7_project[0], g.reply7_project[1], 'reply'));
  }
  const more = el('td', null, 'act');
  const b = el('button', open.has(o.slug) ? 'Hide' : 'All figures', 'ev'); b.type = 'button';
  b.setAttribute('aria-expanded', open.has(o.slug) ? 'true' : 'false');
  b.setAttribute('aria-label', (open.has(o.slug) ? 'Hide all figures for ' : 'All figures for ') + o.name);
  b.addEventListener('click', () => { if (open.has(o.slug)) open.delete(o.slug); else open.add(o.slug); render(); });
  more.append(b);
  tr.append(more);
  return open.has(o.slug) ? [tr, detailRow(o, period)] : [tr];
}
function currentPeriod() {
  const picked = document.querySelector('input[name="period"]:checked');
  return picked ? picked.value : 'all';
}
function render() {
  const q = document.getElementById('q').value.trim().toLowerCase();
  const period = currentPeriod();
  const onlyFigures = document.getElementById('withfig').checked;
  const cat = document.getElementById('cat').value;
  const matching = ORGS.filter(o => (!cat || ((o.about || {}).categories || []).includes(cat)) &&
    (!q || ((o.name || '') + ' ' + (o.repo || '') + ' ' + (o.tech || []).join(' ') + ' ' + ((o.about || {}).tagline || '')).toLowerCase().includes(q)));
  const listed = onlyFigures ? matching.filter(hasFigures) : matching;
  const out = [];
  for (const o of listed.slice(0, limit)) {
    try { out.push(...row(o, period)); } catch (err) {       // one bad entry must not blank the table
      out.push(...statusRow({ name: o && o.name ? o.name : 'Unknown entry' }, 'Not available: this entry could not be shown'));
    }
  }
  if (!out.length) {
    const tr = el('tr'); const td = el('td', onlyFigures && matching.length ? 'Nothing with figures matches that search. Untick "Only organisations with figures" to see the rest.' : 'No organisation or technology matches that search.');
    td.colSpan = COLUMNS; tr.append(td); out.push(tr);
  }
  document.getElementById('rows').replaceChildren(...out);
  document.getElementById('cap-period').textContent = PERIOD_TEXT[period];
  const shown = Math.min(limit, listed.length);
  const hidden = matching.length - matching.filter(hasFigures).length;
  let text = 'Showing ' + shown + ' of ' + listed.length + (onlyFigures ? ' organisations with figures' : ' organisations') + (q || cat ? ' matching your search' : '') + '.';
  if (onlyFigures && hidden) text += ' ' + hidden + ' more have no figures.';
  document.getElementById('count').textContent = text;
  const more = document.getElementById('more');
  more.hidden = listed.length <= limit;
  more.textContent = 'Show ' + Math.min(PAGE, listed.length - limit) + ' more';
}
function reset() { limit = PAGE; render(); }
function stat(big, small) {
  const d = el('div', null, 'stat'); d.append(el('b', big), el('span', small)); return d;
}
function pairStat(title, a, b, small) {         // two rates side by side, as bars with their figures
  const d = el('div', null, 'stat');
  d.append(el('span', title));
  const pair = el('div', null, 'pair');
  for (const [label, value, cls] of [['In the period', a, 'fill inperiod'], ['Outside it', b, 'fill']]) {
    const line = el('div'); const track = el('span', null, 'track'); track.setAttribute('aria-hidden', 'true');
    const fill = el('span', null, cls); fill.style.display = 'block'; fill.style.width = pct(value);
    track.append(fill);
    line.append(el('span', label), track, el('em', pct(value)));
    pair.append(line);
  }
  d.append(pair, el('span', small));
  return d;
}
function showFindings(f) {
  const box = document.getElementById('finding');
  const c = f.first_prs;
  if (!c || !c.with_10_or_more_in_both) { box.replaceChildren(stat('Not enough yet', 'no repository has 10 or more first pull requests both in and outside the application period')); return; }
  const cards = [
    stat(c.lower_in_period + ' of ' + c.with_10_or_more_in_both, 'repositories merged a smaller share of first pull requests opened in the application period'),
    pairStat('First pull requests merged within 30 days', c.mean_rate_in_period, c.mean_rate_outside, 'averaging those ' + c.with_10_or_more_in_both + ' repositories equally'),
  ];
  box.replaceChildren(...cards);
  document.getElementById('finding-note').textContent =
    'First pull requests opened in the application period were merged less often in most repositories. This does not show why.';
}
function fail(text) {
  const tr = el('tr'); const td = el('td', text); td.colSpan = COLUMNS; tr.append(td);
  document.getElementById('rows').replaceChildren(tr);
}
let timer = null;
document.getElementById('q').addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(reset, 250); });
document.getElementById('withfig').addEventListener('change', reset);
document.getElementById('cat').addEventListener('change', reset);
for (const radio of document.querySelectorAll('input[name="period"]')) radio.addEventListener('change', render);
document.getElementById('more').addEventListener('click', () => { limit += PAGE; render(); });

fetch('data/orgs.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(d => {
  if (d.schema !== 1 || !Array.isArray(d.organisations)) throw new Error('unexpected file');
  ORGS = d.organisations;
  const cats = [...new Set(ORGS.flatMap(o => (o.about || {}).categories || []))].sort();
  const select = document.getElementById('cat');
  for (const c of cats) { const opt = el('option', c); opt.value = c; select.append(opt); }
  document.getElementById('updated').textContent = String(d.generated || 'not known').slice(0, 10);
  render();
}).catch(() => fail('The figures could not be loaded. Nothing is shown rather than something out of date.'));
fetch('data/findings.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(showFindings)
  .catch(() => document.getElementById('finding').replaceChildren(stat('Not available', 'the comparison could not be loaded')));
