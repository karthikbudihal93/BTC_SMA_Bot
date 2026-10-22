const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const {execFileSync} = require('node:child_process');
const {chromium} = require('C:/Users/Admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root = path.join(__dirname, '..');
const fixture = JSON.parse(execFileSync('C:/Python314/python.exe', [path.join(__dirname,'chart_preview_fixture.py')], {encoding:'utf8'}));
const screenshots = fs.mkdtempSync(path.join(os.tmpdir(), 'daily-loss-display-'));
let blocked = true, ready = true, combined = 'neutral', strategy = fixture.lucid ? 'codex_liquidity_sweep' : 'ema';
let latched = false;
const errors = [], forbidden = [];
function payload() {
  const risk = {blocked, ready, loss_usd: ready ? (latched ? 10 : blocked ? 72.06 : 0) : null, limit_usd:45};
  if (!ready) risk.reason = 'Daily loss safety check unavailable: broker history is stale. New entries blocked.';
  if (latched) risk.reason = 'Daily loss limit reached: broker daily loss hit $80.00 / $45.00. New entries blocked until 12:00 AM IST; existing protection remains active.';
  const config = {...fixture.config, strategy_mode:strategy, daily_stop_loss_status:risk, mode:'paper'};
  const signals = {strategy, combined, reason:'Waiting for a liquidity sweep', timeframe:'M3',
    liquidity_sweep:{events:[]}, daily_stop_loss:{blocked:!blocked},
    current_session_gate: strategy === 'sma50' ? 'blocked' : 'open'};
  const state = {symbol:fixture.symbol, view_symbol:fixture.symbol, signals, positions:[], running:true, status:'running',
    daily_stop_loss:{blocked:!blocked}, account:{currency:'USD',balance:1000,equity:1000,profit:0}};
  return {ok:true, config, state, markets:{[fixture.symbol]:state},
    trade_page:{items:[],page:1,pages:1,total:0}, trades:[]};
}
(async () => {
  const browser = await chromium.launch({headless:true, channel:'msedge'});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:1000}});
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const request = route.request(), u = new URL(request.url());
      if (u.origin !== 'http://daily-loss.test' || (request.method() !== 'GET' && u.pathname !== '/api/refresh')) {
        forbidden.push(u.pathname); return route.abort();
      }
      const json = body => route.fulfill({contentType:'application/json',body:JSON.stringify(body)});
      if (u.pathname === '/') return route.fulfill({contentType:'text/html',body:fixture.html});
      if (u.pathname.startsWith('/static/')) return route.fulfill({path:path.join(root,'static',u.pathname.slice(8))});
      if (u.pathname === '/api/state' || u.pathname === '/api/refresh') return json(payload());
      if (u.pathname === '/api/candles') return json({ok:true,candles:[],timeframe:'M3',symbol:fixture.symbol,supported_timeframes:['M3']});
      return json({ok:true,events:[],summary:{},trades:[],items:[],total:0,pages:1,page:1});
    });
    await page.goto('http://daily-loss.test/');
    await page.waitForFunction(() => document.getElementById('signal').textContent === 'DAILY LOSS BLOCKED');
    const strategies = fixture.lucid ? ['liquidity_sweep','codex_liquidity_sweep'] : ['ema','kattyy','codex','liquidity_sweep','adaptive_supertrend','sma50'];
    for (strategy of strategies) {
      for (combined of ['neutral','buy','sell']) {
        await page.evaluate(async () => {await loadState();});
        assert.equal(await page.locator('#signal').textContent(),'DAILY LOSS BLOCKED');
        assert.equal(await page.locator('#signalBig').textContent(),'DAILY LOSS BLOCKED');
        assert.equal(await page.locator('#runText').textContent(),'Daily Loss Blocked');
        assert.match(await page.locator('#banner').textContent(),/72.06.*45.00.*12:00 AM IST/);
        assert.match(await page.locator('#reason').textContent(),/72.06.*45.00/);
        assert.equal(await page.locator('#runDot').getAttribute('class'),'dot warn');
      }
    }
    await page.screenshot({path:path.join(screenshots,'desktop.png')});
    await page.setViewportSize({width:390,height:844});
    await page.screenshot({path:path.join(screenshots,'mobile.png')});
    assert(await page.locator('#signal').evaluate(el=>el.scrollWidth <= el.clientWidth+1));
    assert(await page.locator('#banner').evaluate(el=>el.scrollWidth <= el.clientWidth+1 && el.getBoundingClientRect().right <= innerWidth+1));
    ready = false;
    await page.evaluate(async () => {await loadState();});
    assert.equal(await page.locator('#signal').textContent(),'RISK CHECK BLOCKED');
    assert.equal(await page.locator('#runText').textContent(),'Risk Check Blocked');
    assert.match(await page.locator('#banner').textContent(),/history is stale/);
    assert.equal((await page.locator('#banner').textContent()).includes('limit reached'),false);
    ready = true; latched = true;
    await page.evaluate(async () => {await loadState();});
    assert.equal(await page.locator('#signal').textContent(),'DAILY LOSS BLOCKED');
    assert.match(await page.locator('#banner').textContent(),/80.00/);
    latched = false; blocked = false;
    strategy = fixture.lucid ? 'codex_liquidity_sweep' : 'ema'; combined = 'buy';
    await page.evaluate(async () => {await loadState();});
    assert.equal(await page.locator('#signal').textContent(),'BUY');
    assert.equal(await page.locator('#runText').textContent(),'Running');
    assert.equal(await page.locator('#banner').textContent(),'');
    assert.deepEqual(errors,[]);
    assert.deepEqual(forbidden,[]);
    console.log(JSON.stringify({passed:true,symbol:fixture.symbol,screenshots,
      checks:['daily block overrides all signals/strategies','header and banner','mobile fit',
      'unavailable risk distinct','latched breach reason retained','fresh status overrides cached signals',
      'reset restores signals','no trading actions']}));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
