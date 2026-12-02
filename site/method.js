// Fills the "What was collected" list from data/findings.json. Text only, through textContent.
'use strict';
function item(text) { const li = document.createElement('li'); li.textContent = text; return li; }
function n(x) { return Number(x).toLocaleString('en-GB'); }
fetch('data/findings.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(f => {
  const c = f.collection;
  if (!c) throw new Error('no counts');
  const list = [
    'Updated ' + String(f.generated).slice(0, 10) + ': ' + n(c.repositories_finished) + ' of ' + n(c.repositories_chosen) + ' repositories collected.',
    n(c.pull_requests_in_history) + ' pull requests read to find each person\'s first one.',
    n(c.first_prs_judged) + ' first pull requests by people, at least 30 days old, were judged.',
    'Left out: ' + n(c.bot_pull_requests) + ' pull requests from bots and ' + n(c.deleted_accounts) + ' from deleted accounts.',
    c.partial_history
      ? n(c.partial_history) + ' repositories were too large to read in full, so only their newest pull requests were read.'
      : 'Every repository was read back to its first pull request.',
  ];
  document.getElementById('facts').replaceChildren(...list.map(item));
}).catch(() => document.getElementById('facts').replaceChildren(item('The counts could not be loaded.')));
