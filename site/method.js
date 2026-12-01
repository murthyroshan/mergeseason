// Fills the "What was collected" list from data/findings.json. Text only, through textContent.
'use strict';
function item(text) { const li = document.createElement('li'); li.textContent = text; return li; }
function n(x) { return Number(x).toLocaleString('en-GB'); }
fetch('data/findings.json').then(r => { if (!r.ok) throw new Error('missing'); return r.json(); }).then(f => {
  const c = f.collection;
  if (!c) throw new Error('no counts');
  const list = [
    'Last updated: ' + String(f.generated).replace('T', ' ').replace('Z', ' UTC') + '.',
    n(c.repositories_finished) + ' of ' + n(c.repositories_chosen) + ' repositories collected.',
    n(c.pull_requests_in_history) + ' pull requests read to find each person\'s first one.',
    n(c.first_prs_judged) + ' first pull requests by people, opened in the 24 months and at least 30 days old.',
    n(c.deleted_accounts) + ' pull requests from deleted accounts, left out of every figure.',
    n(c.bot_pull_requests) + ' pull requests from automated accounts, left out of every figure.',
    n(c.drafts_never_ready) + ' first pull requests were drafts never marked ready, left out of the reply figures.',
    n(c.closer_not_known) + ' first pull requests were closed without GitHub saying by whom.',
    n(c.no_longer_exist) + ' first pull requests no longer exist on GitHub and could not be read.',
    n(c.partial_history) + ' repositories have more than 60,000 pull requests, so only their newest 60,000 were read.',
    n(c.project_members) + ' people counted as project members because they merged a pull request.',
  ];
  document.getElementById('facts').replaceChildren(...list.map(item));
}).catch(() => document.getElementById('facts').replaceChildren(item('The counts could not be loaded.')));
