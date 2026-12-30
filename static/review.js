'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
} [c]));
const usd = v => v == null ? 'Unknown' : Number(v).toLocaleString('en-US', {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 2
});
const fmt = v => esc(v == null || v === '' ? '—' : v);
const labels = {
  queue: 'Pending',
  holds: 'Investigate',
  matches: 'Matched',
  history: 'Decisions'
};
const types = {
  CHOW: 'CHOW',
  Correct: 'Correct fields',
  Reparent: 'Change parent',
  Duplicate: 'Duplicate',
  Unlisted: 'Not listed',
  Create: 'New account',
  Hold: 'Investigate',
  Match: 'Matched'
};

let data, view = 'queue',
  key = '',
  active, busy = false,
  intent = '',
  confirmedKey = '';
const entry = r => r.item || r;
const title = x => (x.kind === 'Duplicate' ? x.before : x.site || x.before).name;
const address = a => fmt([a.street, a.city, a.state, a.zip].filter(Boolean).join(', '));
const pill = (kind, label) => '<span class="chip ' + kind + '">' + esc(label || types[kind]) + '</span>';
const paths = {
  map: '<path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.7"/>',
  phone: '<path d="M5 3h4l1 5-3 2q2 5 7 7l2-3 5 1v4q0 2-3 2A17 17 0 0 1 3 6q0-3 2-3Z"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a6 6 0 0 1 6-5h4a6 6 0 0 1 6 5v2"/>',
  care: '<path d="M12 21 4 13C-2 6 7 0 12 6c5-6 14 0 8 7Z"/>',
  site: '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
  db: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 4 16 4 16 0V5M4 12c0 4 16 4 16 0"/>',
  ok: '<path d="m5 12 4 4L19 6"/>',
  warn: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 3v.5"/>'
};
const icon = k => '<svg viewBox="0 0 24 24" aria-hidden="true">' + paths[k] + '</svg>';
const line = (key, label, value) => '<div class="info">' + icon(key) + '<span class="sr">' + label + ' </span>' + value + '</div>';

function siteCard(s) {
  if (!s) {
    const directory = data.mode === 'Demo' ? 'Synthetic directory' :
      '<a target="_blank" rel="noreferrer" href="https://analyst-assessment-production.up.railway.app/communities">Open directory ↗</a>';
    return '<div class="card"><span class="label">Website</span><strong>Absent from the full census</strong>' + directory + '</div>';
  }
  const source = s.source === 'Demo' ? 'Synthetic data' :
    '<a target="_blank" rel="noreferrer" href="' + esc(s.url) + '">' + esc(s.source) + ' ↗</a>';
  return `<div class="card">
        <div class="source"><span class="label">${icon('site')} Published location</span><small>${source}</small></div>
        <strong>${fmt(s.name)}</strong>
        ${line('map','Address',address(s))}
        ${line('care','Care',fmt(s.care.join(' · ')))}
        ${line('phone','Phone',fmt(s.phone))}
        ${line('user','Administrator',fmt(s.admin))}
    </div>`;
}

function accountCard(a, x, label = 'CRM account') {
  if (!a) return '<div class="card"><span class="label">CRM account</span><strong>' +
    (x.kind === 'Hold' ? 'No verified survivor' : 'No matching account') + '</strong>Compare the evidence before proceeding.</div>';
  return `<div class="card">
        <div class="source"><span class="label">${icon('db')} ${esc(label)}</span><small>${fmt(a.status)} · ${fmt(a.id)}</small></div>
        <strong>${fmt(a.name)}</strong>
        ${line('map','Address',address(a))}
        ${line('care','Care',fmt(a.care_type))}
        ${line('phone','Phone',fmt(a.phone))}
        ${line('user','Administrator',fmt(a.admins.join(', ')))}
        ${a.note?'<p>'+esc(a.note)+'</p>':''}
    </div>`;
}

function billingCard(a, x) {
  if (!a) return '';
  return `<div class="billing">
        <div><span class="label">Current parent</span>${fmt(x.labels[a.id].replace(/ \(Parent Account\)$/, ''))}</div>
        <div><span class="label">Lifetime revenue</span>${usd(a.lifetime_revenue)}</div>
        <div><span class="label">Outstanding AR</span>${usd(a.outstanding_ar)}</div>
    </div>`;
}

function evidence(x) {
  const flags = Object.entries(x.signals || {});
  if (!flags.length) return '';
  const fields = rows => rows.map(([k]) => k === 'ZIP' ? k : k[0].toUpperCase() + k.slice(1)).join(', ');
  const agree = fields(flags.filter(([, v]) => v));
  const other = fields(flags.filter(([, v]) => !v));
  return `<div class="signals">
        <span>${icon('ok')}<b>Matches</b> ${esc(agree||'None')}</span>
        ${other ? '<span class="diff">'+icon('warn')+'<b>Different or missing</b> '+esc(other)+'</span>' : ''}
    </div>`;
}

function changes(x) {
  const creating = ['CHOW', 'Create'].includes(x.kind);
  let rows = Object.entries(x.change).map(([k, v]) => {
    let next = k === 'parent_id' ? 'Bellhaven Senior Living · ' + v : v;
    let old = creating ? '—' : k === 'parent_id' ? x.labels[x.before.id] : x.before[k];
    return `<tr><td>${esc(k.replaceAll('_',' ').replace(/^./, c=>c.toUpperCase()))}</td><td>${fmt(old)}</td><td>${fmt(next)}</td></tr>`;
  }).join('');
  if (!rows) return '';
  if (x.kind === 'CHOW') rows += '<tr><td>Old account · chow_current_account</td><td>—</td><td>ID returned by create</td></tr>';
  return `<h3>${creating?'New account values':'Proposed changes'}</h3><table><thead><tr><th>Field</th><th>Before</th><th>After</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function detail(r) {
  if (!r) {
    $('detail').innerHTML = '<div class="blank">' + (data[view].length ? 'No results. Clear the search or action filter.' : view === 'queue' ? '<strong>Queue cleared</strong>Open Decisions for past reviews or Investigate for unresolved matches.' : 'No records in this view.') + '</div>';
    return;
  }
  const x = entry(r),
    money = x.kind === 'CHOW',
    ro = data.mode === 'Read only';
  const links = x.related.map((a, i) => '<div>' + accountCard(a, x, x.kind === 'Duplicate' ? 'Surviving account' : 'Other account ' + (i + 1)) + billingCard(a, x) + '</div>').join('');
  const retry = ['Sending', 'Created'].includes(r.state);
  const actions = view === 'queue' && !ro ? `<div class="bar"><small>${data.mode!=='Live'?'Local simulation only':'Approval writes to the sandbox'}</small><button class="danger" data-action="reject">Reject</button><button class="primary" data-action="approve">${icon('ok')}Approve</button></div>` :
    retry && !ro ? '<div class="bar"><button data-action="recover">Verify &amp; resume</button></div>' : '';
  $('detail').innerHTML = `<div class="headline"><div>${pill(x.kind)}<span class="sub confidence">${esc(x.confidence)} confidence</span></div><span class="sub status">${fmt(r.state||labels[view])}</span></div>
 <h2>${esc(title(x))}</h2><div class="${x.confidence==='High'?'reason':'alert'}">${esc(x.reason)}${evidence(x)}</div>
 <div class="duo">${siteCard(x.site)}${accountCard(x.before,x)}</div>${billingCard(x.before,x)}
 ${links?'<h3>Comparison evidence</h3><div class="duo">'+links+'</div>':''}
 ${money?'<div class="alert">Keep the old parent, billing and status intact. Only the link is updated on the historical record.</div>':''}
 ${changes(x)}${r.stamp?'<p>Decision · '+esc(r.stamp)+' '+esc(r.reason||'')+'</p>':''}
 ${r.new_id?'<p>Created ID · <code>'+fmt(r.new_id)+'</code></p>':''}
 ${retry?'<div class="alert">Incomplete. Verify the CRM before resuming. Recovery never repeats a create.</div>':''}${actions}`;
}

function render(reset = false) {
  $('mode').dataset.mode = data.mode;
  $('mode').textContent = ({
    Live: 'Live · sandbox writes',
    Practice: 'Practice · local copy',
    Demo: 'Demo · offline',
    'Read only': 'Read only'
  })[data.mode];
  $('stamp').textContent =
    data.count + ' locations' + (data.homepage ? ' (' + data.directory + ' in directory + ' + data.homepage + ' on homepage only)' : '') + '  ·  ' + data.accounts + ' CRM accounts  ·  ' + new Date(data.stamp).toLocaleString('en-US', {
      dateStyle: 'medium',
      timeStyle: 'short'
    });
  $('scanLabel').textContent = data.mode === 'Practice' ? 'Recheck local copy' : 'Refresh sources';
  $('views').innerHTML = Object.keys(labels).map(k => `<button class="${k===view?'on':''}" aria-pressed="${k===view}" data-view="${k}">${labels[k]}<b>${data[k].length}</b></button>`).join('');
  if (reset) {
    $('filter').innerHTML = '<option value="">All actions</option>' + Array.from(new Set(data[view].map(r => entry(r).kind))).map(k => `<option value="${k}">${types[k]}</option>`).join('');
    $('search').value = '';
    $('list').scrollTop = 0;
  }
  const q = $('search').value.trim().toLowerCase(),
    k = $('filter').value;
  const rows = data[view].filter(r => (!k || entry(r).kind === k) && JSON.stringify([entry(r).site, entry(r).before, entry(r).related, r.new_id, r.reason]).toLowerCase().includes(q));
  active = rows.find(r => entry(r).key === key) || rows[0];
  key = active ? entry(active).key : '';
  $('list').innerHTML = rows.map(r => {
    const x = entry(r),
      geo = x.site || x.before;
    return `<button class="row ${x.key===key?'on':''}" data-key="${x.key}" aria-pressed="${x.key===key}"><strong>${esc(title(x))}</strong><small>${pill(x.kind,r.state)} ${esc(geo.city)}, ${esc(geo.state)}</small></button>`;
  }).join('') || '<div class="blank">No records</div>';
  detail(active);
}

function tell(s, error = false) {
  $('banner').innerHTML = '<div role="status" class="' + (error ? 'alert' : 'notice') + '">' + esc(s) + '</div>';
}
async function request(action, token, reason) {
  if (busy) return;
  busy = true;
  $('scan').disabled = true;
  if (action) tell('Checking sources and saving the decision…');
  try {
    const response = await fetch(action ? '/action' : '/state', action ? {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Review': document.querySelector('meta[name=review]').content
      },
      body: JSON.stringify({
        action,
        key: token,
        reason
      })
    } : {});
    const json = await response.json();
    if (!response.ok) throw Error(json.error || 'Request failed');
    data = json;
    if (action) tell((data.mode === 'Practice' ? 'Practice only · ' : '') + ({
      scan: 'Sources refreshed.',
      approve: 'Approved and verified. See Decisions for the record.',
      reject: 'Rejected locally. No CRM write.',
      recover: 'Verified and completed.'
    })[action]);
    else if (data.mode === 'Practice') tell('Practice only. Changes stay on this computer. Restart the practice server to reset.');
    else if (data.mode === 'Read only') tell('Read-only session. Start live mode to review and write changes.');
    if (data.history.some(r => ['Sending', 'Created'].includes(r.state))) tell('An action needs verification. Check Decisions before continuing.', true);
    render(!action || action === 'scan');
  } catch (e) {
    tell(e.message + ' Check Decisions before retrying.', true);
    if (action) {
      data = await (await fetch('/state')).json();
      render();
    }
  } finally {
    busy = false;
    $('scan').disabled = false;
  }
}
$('views').onclick = e => {
  const el = e.target.closest('[data-view]');
  if (el && !busy) {
    view = el.dataset.view;
    key = '';
    render(true);
  }
};
$('search').oninput = () => render();
$('filter').onchange = () => render();
$('list').onclick = e => {
  const el = e.target.closest('[data-key]');
  if (el && !busy) {
    key = el.dataset.key;
    render();
  }
};
$('scan').onclick = () => request('scan');
$('detail').onclick = e => {
  const a = e.target.dataset.action;
  if (!a || busy) return;
  intent = a;
  confirmedKey = key;
  $('title').textContent = {
    approve: 'Approve change?',
    reject: 'Reject proposal?',
    recover: 'Verify & resume?'
  } [a];
  $('message').textContent = title(entry(active)) + ' · ' + (a === 'reject' ? 'This records a local decision only.' : data.mode !== 'Live' ? 'Changes stay in this local simulation.' : a === 'recover' ? 'This may complete a pending CHOW link. No new account will be posted.' : 'This writes the displayed changes to your CRM sandbox.');
  $('note').value = '';
  $('note').parentElement.hidden = a === 'recover';
  $('confirm').returnValue = '';
  $('confirm').showModal();
};
$('confirm').onclose = () => {
  if ($('confirm').returnValue === 'send') request(intent, confirmedKey, $('note').value);
};
request();
