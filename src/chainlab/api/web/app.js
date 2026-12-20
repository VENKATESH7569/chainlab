// chainlab dashboard: plain fetch calls against the local API. No build step,
// no CDN, no telemetry. Everything it shows came from a node you run.

const state = { chains: [] };

async function api(path, options) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.error ? `${payload.error.type}: ${payload.error.message}` : response.statusText);
  }
  return payload;
}

function el(tag, attrs = {}, text) {
  const node = document.createElement(tag);
  Object.assign(node, attrs);
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderChains(chains) {
  const container = document.getElementById('chains');
  container.innerHTML = '';
  const select = document.getElementById('chain-select');
  select.innerHTML = '';
  for (const chain of chains) {
    const card = el('article', { className: 'card' });
    card.append(el('h3', {}, `${chain.name} · ${chain.symbol}`));
    card.append(el('div', { className: 'kind' }, `${chain.kind} · ${chain.network}`));
    if (chain.reachable) {
      const status = chain.status || {};
      const height = status.height ?? status.slot ?? '?';
      card.append(el('div', { className: 'height' }, String(height)));
      card.append(el('div', { className: 'kind' }, chain.kind === 'bitcoin' ? 'block height' : 'height'));
      const extra = status.chain_id ? `chain id ${status.chain_id}` : (status.version ? `core ${status.version}` : '');
      if (extra) card.append(el('div', { className: 'kind' }, extra));
      card.append(el('div', { className: 'state ok' }, 'node reachable'));
    } else {
      card.append(el('div', { className: 'state down' }, 'node unreachable'));
      card.append(el('div', { className: 'kind' }, chain.error || ''));
    }
    card.append(el('div', { className: 'endpoint' }, chain.endpoint));
    container.append(card);

    const option = el('option', { value: chain.chain }, chain.name);
    select.append(option);
  }
}

async function loadChains() {
  const payload = await api('/api/chains');
  state.chains = payload.chains;
  renderChains(payload.chains);
}

async function lookup(event) {
  event.preventDefault();
  const chain = document.getElementById('chain-select').value;
  const kind = document.getElementById('kind-select').value;
  const value = document.getElementById('query-input').value.trim();
  const out = document.getElementById('result');
  out.textContent = 'asking your node…';
  try {
    let result;
    if (kind === 'balance') {
      result = await api(`/api/chains/${chain}/balance?address=${encodeURIComponent(value)}`);
    } else if (kind === 'block') {
      result = await api(`/api/chains/${chain}/block/${encodeURIComponent(value)}`);
    } else if (kind === 'tx') {
      result = await api(`/api/chains/${chain}/tx/${encodeURIComponent(value)}`);
    } else if (kind === 'history') {
      result = await api(`/api/chains/${chain}/history?address=${encodeURIComponent(value)}`);
    } else {
      result = await api(`/api/analysis/${chain}/address/${encodeURIComponent(value)}`);
    }
    out.textContent = JSON.stringify(result, null, 2);
  } catch (error) {
    out.textContent = String(error.message || error);
  }
}

async function runIndex() {
  const chain = document.getElementById('chain-select').value;
  const out = document.getElementById('index-result');
  const note = document.getElementById('index-note');
  out.textContent = 'indexing…';
  note.textContent = '';
  try {
    const report = await api(`/api/index/${chain}?limit=25`, { method: 'POST' });
    out.textContent = JSON.stringify(report, null, 2);
    note.textContent = `indexed ${report.blocks} blocks from ${chain}`;
  } catch (error) {
    out.textContent = String(error.message || error);
  }
}

async function indexStatus() {
  const chain = document.getElementById('chain-select').value;
  const out = document.getElementById('index-result');
  try {
    out.textContent = JSON.stringify(await api(`/api/index/${chain}`), null, 2);
  } catch (error) {
    out.textContent = String(error.message || error);
  }
}

async function boot() {
  try {
    const meta = await api('/api/version');
    document.getElementById('version').textContent = `v${meta.version} · ${meta.mode}`;
  } catch (error) {
    document.getElementById('version').textContent = 'api unreachable';
  }
  try {
    await loadChains();
  } catch (error) {
    // textContent, not innerHTML: the message can carry text a node sent.
    const container = document.getElementById('chains');
    container.replaceChildren(
      el('article', { className: 'card down' }, `could not reach the local API: ${error.message}`),
    );
  }
  document.getElementById('lookup').addEventListener('submit', lookup);
  document.getElementById('index-run').addEventListener('click', runIndex);
  document.getElementById('index-status').addEventListener('click', indexStatus);
  setInterval(loadChains, 15000);
}

boot();
