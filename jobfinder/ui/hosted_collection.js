'use strict';
const $ = id => document.getElementById(id);
const labels = {ok:'Completed', partial:'Partial results', failed:'Failed', interrupted:'Interrupted', running:'Running', idle:'No scan recorded'};
let checking = false, sequence = 0;
function element(tag, text) {
  const node = document.createElement(tag); node.textContent = text; return node;
}
function localTime(value) {
  const time = new Date(value);
  return value && Number.isFinite(time.getTime()) ? time.toLocaleString([], {dateStyle:'medium',timeStyle:'short'}) : '';
}
function render(data) {
  $('boards').replaceChildren(...data.boards.map(board => {
    const row = document.createElement('div'); row.className = 'board-row';
    row.append(element('strong', board.company), element('span', board.source)); return row;
  }));
  const run = data.latest_run;
  $('scan-summary').textContent = (labels[run.state] || 'Review scan') +
    (run.finished ? ` · ${run.new} added / ${run.received} distinct postings observed` : '');
  $('scan-time').textContent = run.started ? 'Started ' + localTime(run.started) +
    (run.finished ? ' · Finished ' + localTime(run.finished) : '') : 'Run the first employer check to populate this history.';
  $('receipts').replaceChildren(...run.sources.map(source => {
    const row = document.createElement('div'); row.className = 'board-row';
    row.append(element('strong', source.source), element('span', source.state === 'ok'
      ? `${source.received} postings returned` : `Failed · ${source.error || 'Source unavailable'}`));
    return row;
  }));
  $('run').disabled = checking || run.state === 'running';
}
async function refresh(clearStatus = true) {
  const current = ++sequence;
  try {
    const response = await fetch('/api/collection', {cache:'no-store'});
    if (!response.ok) throw Error('Could not load collection history. Refresh to try again.');
    const data = await response.json();
    if (current !== sequence) return;
    render(data);
    if (clearStatus && !checking) $('status').textContent = '';
  } catch (error) {
    if (current === sequence && !checking) $('status').textContent = error.message;
  }
}
$('run').onclick = async () => {
  if (checking) return;
  checking = true; $('run').disabled = true;
  $('status').textContent = 'Checking the employer boards. This can take a few minutes…';
  try {
    const response = await fetch('/api/find', {method:'POST', headers:{'X-RoleTrail':'local'}});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || data.detail || 'The check could not finish. Review its receipt before retrying.');
    $('status').textContent = 'The request finished. Review the scan result below.';
  } catch (error) {
    $('status').textContent = error.message || 'The request was interrupted. Refresh history before retrying.';
  } finally {
    checking = false; $('run').disabled = false; await refresh(false);
  }
};
$('retry').onclick = () => refresh();
const scheduled = new Date(); scheduled.setUTCHours(1, 30, 0, 0);
$('local-time').textContent = 'Configured time in your browser’s timezone: ' + scheduled.toLocaleTimeString([], {hour:'numeric',minute:'2-digit',timeZoneName:'short'}) + '.';
document.addEventListener('visibilitychange', () => {if (!document.hidden) refresh();});
setInterval(() => {if (!document.hidden) refresh();}, 30000);
refresh();
