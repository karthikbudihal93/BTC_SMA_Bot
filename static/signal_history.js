/* Read-only rolling signal journal. Order controls are deliberately absent. */
(() => {
  const root = document.getElementById('tradeSignalHistory');
  if (!root) return;
  const body = root.querySelector('[data-history-rows]');
  const status = root.querySelector('[data-history-status]');
  const strategy = root.querySelector('[data-history-strategy]');
  const side = root.querySelector('[data-history-side]');
  const previous = root.querySelector('[data-history-previous]');
  const next = root.querySelector('[data-history-next]');
  let page = 1, pages = 1, busy = false, serial = 0, queued = false;
  let lastSymbol = null;
  const escape = value => String(value ?? '--').replace(/[&<>"']/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const time = value => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '--' : new Intl.DateTimeFormat('en-GB', {
      timeZone:'Asia/Kolkata', year:'numeric', month:'short', day:'2-digit',
      hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false
    }).format(date);
  };
  const symbol = () => typeof currentViewSymbol !== 'undefined' ? currentViewSymbol : '';
  const visible = () => !document.hidden && document.getElementById('signals')?.classList.contains('active');

  async function refresh(force = false) {
    if (!force && !visible()) return;
    const currentSymbol = symbol() || '';
    if (currentSymbol !== lastSymbol) { page = 1; lastSymbol = currentSymbol; serial++; }
    if (busy) { queued = true; return; }
    busy = true;
    const token = serial;
    previous.disabled = next.disabled = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    const query = new URLSearchParams({page:String(page), page_size:'50',
      symbol:currentSymbol, strategy:strategy.value, side:side.value});
    try {
      const response = await fetch('/api/signal_history?' + query, {cache:'no-store', signal:controller.signal});
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || 'Signal history unavailable');
      if (token !== serial || currentSymbol !== (symbol() || '')) { queued = true; return; }
      const selected = strategy.value;
      const options = new Map((data.strategies || []).map(item => [item.strategy,item.strategy_label]));
      if (selected && !options.has(selected)) options.set(selected, selected);
      strategy.innerHTML = '<option value="">All strategies</option>' +
        [...options].map(([value,label]) => '<option value="' + escape(value) + '">' + escape(label) + '</option>').join('');
      strategy.value = selected;
      page = Number(data.page) || 1;
      pages = Number(data.pages) || 1;
      const items = (data.items || []).filter(row => row.side === 'BUY' || row.side === 'SELL');
      body.innerHTML = items.length ? items.map(row =>
        '<tr><td>' + escape(time(row.observed_at)) + '</td><td>' + escape(row.symbol) +
        '</td><td>' + escape(row.strategy_label) + '</td><td>' + escape(row.timeframe) +
        '</td><td><strong class="' + (row.side === 'BUY' ? 'signal-history-buy' : 'signal-history-sell') +
        '">' + row.side + '</strong></td><td>' + escape(row.candle_time) +
        '</td><td>' + escape(row.price == null ? '--' : Number(row.price).toLocaleString('en-US', {maximumFractionDigits:8})) +
        '</td><td>' + escape(row.mode) + '</td></tr>').join('') :
        '<tr><td colspan="8" class="sub">No trade signals recorded</td></tr>';
      status.textContent = String(data.total || 0) + ' signals | Page ' + page + ' of ' + pages +
        (data.logging_error ? ' | ' + data.logging_error : '');
      status.dataset.error = String(Boolean(data.logging_error));
    } catch (error) {
      if (token === serial) {
        status.textContent = error.name === 'AbortError' ? 'Signal history request timed out' : (error.message || 'Signal history unavailable');
        status.dataset.error = 'true';
      }
    } finally {
      clearTimeout(timeout);
      busy = false;
      previous.disabled = page <= 1;
      next.disabled = page >= pages;
      if (queued) { queued = false; refresh(force); }
    }
  }
  function filterChanged() { page = 1; serial++; refresh(true); }
  strategy.addEventListener('change', filterChanged);
  side.addEventListener('change', filterChanged);
  previous.addEventListener('click', () => { if (page > 1) { page--; serial++; refresh(true); } });
  next.addEventListener('click', () => { if (page < pages) { page++; serial++; refresh(true); } });
  root.querySelector('[data-history-refresh]').addEventListener('click', () => refresh(true));
  document.addEventListener('visibilitychange', () => { if (visible()) refresh(); });
  window.tradeSignalHistory = {refresh};
  setInterval(() => refresh(), 10000);
  refresh();
})();
