const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {chromium} = require('C:/Users/Admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'templates/index.html'), 'utf8');
const css = source.match(/<style>[\s\S]*?<\/style>/)[0];
const section = source.match(/<section id="signals" class="panel">[\s\S]*?<\/section>/)[0]
  .replace('class="panel"', 'class="panel active"')
  .replace(/\{\{\s*url_for\('static', filename='([^']+)'[^}]*\}\}/g, '/static/$1');
const symbols = root.includes('Lucid') ? 'MGC' : root.includes('Vantage Gold') ? 'XAUUSD' : 'BTCUSD';
const records = Array.from({length:54}, (_,i) => ({
  id:54-i, observed_at:'2026-10-22T08:00:00+00:00', candle_time:'2026-10-22T13:27:00+05:30',
  symbol:symbols, strategy:i % 2 ? 'liquidity_sweep' : 'codex_liquidity_sweep',
  strategy_label:i % 2 ? 'Liquidity Sweep' : 'Codex Liquidity Sweep', timeframe:'M3',
  side:i % 2 ? 'SELL' : 'BUY', price:4100 + i, mode:'paper'
}));
const screenshots = fs.mkdtempSync(path.join(os.tmpdir(), 'signal-history-ui-'));
(async () => {
  const browser = await chromium.launch({headless:true, channel:'msedge'});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:950}});
    const errors = [], forbidden = [], requests = [];
    let fail = false, slow = false;
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== 'http://signal-history.test' || req.method() !== 'GET') {
        forbidden.push(req.url()); return route.abort();
      }
      if (url.pathname.startsWith('/static/')) return route.fulfill({path:path.join(root, 'static', url.pathname.slice(8))});
      if (url.pathname === '/api/signal_history') {
        requests.push(url.search);
        if (slow) await new Promise(resolve => setTimeout(resolve, 100));
        if (fail) return route.fulfill({status:503, contentType:'application/json',body:'{"ok":false,"error":"Disk unavailable"}'});
        const strategy = url.searchParams.get('strategy'), side = url.searchParams.get('side');
        const filtered = records.filter(row => (!strategy || row.strategy === strategy) && (!side || row.side === side));
        const p = Math.max(1,Math.min(Number(url.searchParams.get('page')), Math.ceil(filtered.length/50) || 1));
        return route.fulfill({contentType:'application/json',body:JSON.stringify({ok:true,
          items:filtered.slice((p-1)*50,p*50),total:filtered.length,page:p,pages:Math.max(1,Math.ceil(filtered.length/50)),
          strategies:[{strategy:'liquidity_sweep',strategy_label:'Liquidity Sweep'},{strategy:'codex_liquidity_sweep',strategy_label:'Codex Liquidity Sweep'}]})});
      }
      return route.fulfill({contentType:'text/html',body:'<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">'+css+
        '</head><body><main>'+section+'</main><script>let currentViewSymbol='+JSON.stringify(symbols)+
        ';window.setInterval=(fn)=>{window.historyPoll=fn;return 1;};</script><script src="/static/signal_history.js"></script></body></html>'});
    });
    await page.goto('http://signal-history.test/');
    await page.waitForFunction(() => document.querySelector('[data-history-status]').textContent.includes('54 signals'));
    assert.equal(await page.locator('[data-history-rows] tr').count(),50);
    assert.match(await page.locator('[data-history-rows] tr').first().innerText(),/13:30:00/);
    assert.equal(await page.locator('[data-history-previous]').isDisabled(),true);
    await page.locator('[data-history-next]').click();
    await page.waitForFunction(() => document.querySelector('[data-history-status]').textContent.includes('Page 2'));
    assert.equal(await page.locator('[data-history-rows] tr').count(),4);
    await page.locator('[data-history-strategy]').selectOption('codex_liquidity_sweep');
    await page.waitForFunction(() => document.querySelector('[data-history-status]').textContent.includes('27 signals'));
    assert.equal(await page.locator('[data-history-rows]').innerText().then(text=>text.includes('SELL')),false);
    await page.locator('[data-history-side]').selectOption('SELL');
    await page.waitForFunction(() => document.querySelector('[data-history-status]').textContent.includes('0 signals'));
    assert.match(await page.locator('[data-history-rows]').innerText(),/No trade signals/);
    await page.locator('[data-history-strategy]').selectOption('');
    await page.waitForFunction(() => document.querySelector('[data-history-rows]').textContent.includes('SELL'));
    assert.equal(await page.locator('[data-history-rows]').innerText().then(text=>text.includes('BUY')),false);
    const before = requests.length;
    await page.evaluate(() => window.historyPoll());
    await page.waitForFunction(() => document.querySelector('[data-history-status]').textContent.includes('27 signals'));
    await page.waitForTimeout(150);
    assert(requests.length > before);
    fail = true;
    await page.locator('[data-history-refresh]').click();
    await page.waitForFunction(() => document.querySelector('[data-history-status]').textContent.includes('Disk unavailable'));
    assert.equal(await page.locator('[data-history-rows] tr').count(),27);
    fail = false; slow = true;
    await page.locator('[data-history-side]').selectOption('BUY');
    await page.locator('[data-history-side]').selectOption('SELL');
    await page.waitForFunction(() => document.querySelector('[data-history-status]').dataset.error === 'false');
    await page.waitForTimeout(350);
    assert.equal(await page.locator('[data-history-rows]').innerText().then(text=>text.includes('BUY')),false);
    await page.screenshot({path:path.join(screenshots,'desktop.png'),fullPage:true});
    await page.setViewportSize({width:390,height:844});
    await page.screenshot({path:path.join(screenshots,'mobile.png'),fullPage:true});
    const overflow = await page.locator('.signal-history-scroll').evaluate(el => el.getBoundingClientRect().right > innerWidth + 1);
    assert.equal(overflow,false);
    assert.deepEqual(errors,[]);
    assert.deepEqual(forbidden,[]);
    console.log(JSON.stringify({passed:true,symbol:symbols,screenshots,checks:['BUY/SELL only','IST detection time',
      'pagination','strategy filter','side filter','empty state','refresh/polling','failure retains rows',
      'stale response suppression','mobile scroll','no order requests']}));
  } finally { await browser.close(); }
})().catch(error => {console.error(error);process.exitCode=1;});
