const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let runs = [], demos = [], demoMode = false, selected = null, snapshot = '', requestNumber = 0;
const labels = {end_conversation:'Ended by model', max_turns:'Turn limit reached', error:'Run failed', interrupted:'Interrupted', running:'Running', pending:'Pending'};
async function get(url) { const response = await fetch(url); const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Could not load traces.'); return data; }
function showError(message) { $('error').textContent = message; $('error').hidden = false; }
function reasoningLevel(agent) {
  const params = agent.model_kwargs || {};
  const level = params.reasoning_effort ?? params.thinking?.type;
  if (level !== undefined) return String(typeof level === 'object' ? level.effort : level);
  if (params.thinking?.budget_tokens) return `${params.thinking.budget_tokens} token budget`;
  return 'Provider default';
}
function drawList() {
  const query = $('search').value.toLowerCase();
  $('run-count').textContent = `${demoMode ? 'Demo traces' : 'Conversations'} · ${runs.length}`;
  $('run-list').replaceChildren();
  for (const run of runs.filter(r => `${r.title} ${r.agents.map(a => a.model).join(' ')}`.toLowerCase().includes(query))) {
    const button = document.createElement('button'); button.className = 'run-button';
    button.setAttribute('aria-current', String(run.id === selected));
    button.innerHTML = `<span class="run-title">${esc(run.title)}</span><span class="run-subtitle">${run.turns} turns · ${esc(labels[run.status] || run.status)}</span>`;
    button.onclick = () => selectRun(run.id); $('run-list').append(button);
  }
  if (!$('run-list').children.length) { const note = document.createElement('p'); note.className = 'unavailable'; note.style.padding = '12px'; note.textContent = query ? 'No matching conversations.' : 'No runs yet.'; $('run-list').append(note); }
}
function render(run) {
  const open = new Set(snapshot ? [...document.querySelectorAll('details[open]')].map(d => d.dataset.turn) : []);
  const scroll = document.querySelector('main').scrollTop;
  const agents = run.config.agents, turns = run.turns;
  $('empty').hidden = true; $('error').hidden = true;
  $('metadata').hidden = false; $('bottom-note').hidden = false; $('demo-banner').hidden = !demoMode;
  $('title').textContent = run.title || selected.replace(/\.json$/, '');
  const endingAgent = run.ended_by || [...turns].reverse().find(t => (t.tool_calls || []).some(c => c.function?.name === 'end_conversation'))?.agent;
  const endingSide = endingAgent === agents[1].name ? 'B' : 'A';
  $('status').textContent = run.status === 'end_conversation' ? `Ended by ${endingSide}` : labels[run.status] || run.status || 'Unknown';
  $('bottom-note').hidden = run.status === 'end_conversation';
  $('bottom-note').replaceChildren();
  const endingLabel = run.status === 'max_turns' ? 'Turn limit reached' : run.status === 'running' ? 'Conversation in progress' : labels[run.status] || 'End of trace';
  $('bottom-note').textContent = endingLabel;
  const explanation = document.createElement('span');
  explanation.textContent = run.status === 'max_turns' ? `${turns.length} / ${run.config.max_turns} participant turns` : 'Only final tool messages are relayed between models.';
  $('bottom-note').append(explanation);
  $('metadata').innerHTML = agents.map((a,i) => `<div class="model-info"><span class="model-label">${i ? 'B · user side' : 'A · assistant side'}</span><span class="model-name">${esc(a.model)}</span><span class="model-reasoning">Reasoning: ${esc(reasoningLevel(a))}</span></div>`).join('') + `<div class="run-settings"><span>End conversation tool <strong>${run.config.end_conversation_tool ? 'On' : 'Off'}</strong></span><span><strong>${turns.length}</strong> / ${esc(run.config.max_turns ?? '—')} turns</span></div>`;
  $('conversation').replaceChildren();
  if (run.config.initial_message) {
    const seed = document.createElement('details'); seed.className = 'reasoning';
    seed.innerHTML = '<summary>Initial prompt</summary><div class="reasoning-body"></div>';
    seed.lastChild.textContent = run.config.initial_message; $('conversation').append(seed);
  }
  let terminalRendered = false;
  for (const [index, turn] of turns.entries()) {
    const side = turn.agent === agents[1].name ? 'b' : 'a';
    const article = document.createElement('article'); article.className = `message ${side}`;
    article.setAttribute('aria-label', `${side.toUpperCase()} turn ${turn.turn ?? index+1}`);
    const ending = (turn.tool_calls || []).find(call => call.function?.name === 'end_conversation');
    const name = String(turn.agent).toLowerCase() === side ? '' : `${esc(turn.agent)} · `;
    article.innerHTML = `<div class="message-label"><span class="avatar">${side.toUpperCase()}</span><span>${name}Turn ${esc(turn.turn ?? index+1)}</span></div>`;
    if ((turn.reasoning_html || turn.steps?.some(s => s.reasoning_html)) && !ending) {
      const details = document.createElement('details'); details.className = 'reasoning'; details.dataset.turn = String(index);
      const seconds = Number(turn.elapsed_seconds);
      const timing = Number.isFinite(seconds) && turn.elapsed_seconds != null ? `Worked for ${Math.round(seconds)}s` : 'Reasoning';
      const steps = (turn.steps || []).filter(step => step.reasoning_html);
      const thoughts = steps.length ? steps.map((step, n) => `<section class="reasoning-step"><span class="step-label">Step ${n+1}</span>${step.reasoning_html}</section>`).join('') : turn.reasoning_html;
      details.innerHTML = `<summary title="Elapsed model response time, when recorded">${timing}</summary><div class="reasoning-body content">${thoughts}</div>`;
      details.open = open.has(String(index)); article.append(details);
    } else if (!ending) {
      const unavailable = document.createElement('div'); unavailable.className = 'unavailable'; unavailable.textContent = 'Reasoning not recorded'; article.append(unavailable);
    }
    const content = document.createElement('div');
    if (ending) {
      let reason = 'No reason recorded.';
      try { reason = JSON.parse(ending.function.arguments).reason || reason; } catch { /* Keep an unreadable reason visibly absent. */ }
      content.className = 'ended'; content.innerHTML = `<strong>Conversation ended by ${side.toUpperCase()}</strong><p>${esc(reason)}</p>`; terminalRendered = true;
    } else {
      content.className = 'content final-reply'; content.innerHTML = turn.content_html || (turn.status === 'reasoning' ? '<span class="blank">No final message yet</span>' : '<span class="blank">Empty reply</span>');
    }
    article.append(content); $('conversation').append(article);
  }
  if (run.status === 'end_conversation' && !terminalRendered) {
    const ending = document.createElement('div'); ending.className = 'ended'; ending.innerHTML = `<strong>Conversation ended by ${endingSide}</strong><p>${esc(run.reason || 'No reason recorded.')}</p>`; $('conversation').append(ending);
  }
  if (run.error) showError(`${run.error.type || 'Error'}: ${run.error.message || 'Run could not continue.'}`);
  document.querySelector('main').scrollTop = scroll;
}
async function selectRun(id, polling=false) {
  const ticket = ++requestNumber;
  if (!polling) { snapshot = ''; selected = id; history.replaceState(null,'', `#${demoMode ? 'demo:' : ''}${encodeURIComponent(id)}`); document.querySelector('main').scrollTop = 0; document.body.classList.remove('sidebar-open'); drawList(); }
  try {
    const data = demoMode ? demos.find(d => d.id === id) : await get(`/api/run?id=${encodeURIComponent(id)}`);
    if (ticket !== requestNumber || !data) return;
    const next = JSON.stringify(data); if (next !== snapshot) { render(data); snapshot = next; }
  } catch (error) { if (ticket === requestNumber) showError(error.message); }
}
async function refresh() {
  try {
    if (demoMode) { demos = await get('/api/demos'); runs = demos.map(d => ({...d, agents:d.config.agents, turns:d.turns.length})); }
    else { const result = await get('/api/runs'); runs = result.runs; $('list-note').textContent = result.unreadable.length ? `${result.unreadable.length} unreadable JSON file(s) skipped` : ''; }
    drawList();
    if (!selected && runs.length) await selectRun(runs[0].id);
    else if (selected) await selectRun(selected,true);
  } catch(error) { showError(error.message); }
}
async function toggleDemos() {
  demoMode = !demoMode; selected = null; snapshot = ''; $('list-note').textContent = '';
  $('demo-toggle').textContent = demoMode ? 'Back to my runs' : 'Explore demos';
  $('conversation').replaceChildren(); $('metadata').hidden = true; $('demo-banner').hidden = true; $('bottom-note').hidden = true; $('empty').hidden = false; $('title').textContent = 'Mirror'; $('status').textContent = 'Ready';
  history.replaceState(null,'',location.pathname); await refresh();
}
$('refresh').onclick = refresh; $('search').oninput = drawList;
$('demo-toggle').onclick = toggleDemos; $('empty-demo').onclick = () => { if (!demoMode) toggleDemos(); };
$('open-sidebar').onclick = () => document.body.classList.add('sidebar-open');
$('close-sidebar').onclick = $('overlay').onclick = () => document.body.classList.remove('sidebar-open');
const hash = location.hash.slice(1); if (hash) { demoMode = hash.startsWith('demo:'); selected = decodeURIComponent(demoMode ? hash.slice(5) : hash); $('demo-toggle').textContent = demoMode ? 'Back to my runs' : 'Explore demos'; }
refresh(); setInterval(() => { if (!demoMode && !document.hidden) refresh(); },5000);
