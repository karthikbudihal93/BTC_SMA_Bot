const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require('C:/Users/Admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root = path.join(__dirname,'..');
const fixture = JSON.parse(execFileSync('C:/Python314/python.exe',[path.join(__dirname,'chart_preview_fixture.py')],{encoding:'utf8'}));
const output = fs.mkdtempSync(path.join(os.tmpdir(),fixture.lucid ? 'lucid-chart-qa-' : 'btc-chart-qa-'));
const base = fixture.lucid ? 4100 : 100000;
let bid = base+22.05, stop = base+5.86, open = true, failure = false;
const errors = [], requests = [];
const cfg = {...fixture.config, mode:'live', allow_live_trading:true};
const supported = fixture.lucid ? ['M3','M15','H1'] : ['M1','M3','M5','M15','H1'];
function state() {
  const signals = {strategy:cfg.strategy_mode, combined:'neutral', reason:'Waiting', timeframe:'M3', liquidity_sweep:{events:[]}};
  const positions = open ? [{id:123,type:'BUY',symbol:fixture.symbol,volume:fixture.lucid?1:.03,open:base+7.09,
    current:bid,stop_loss:stop,fixed_stop_loss:base-1,take_profit:base+34.08}] : [];
  const market = {symbol:fixture.symbol,ask:bid+.2,bid,signals,positions};
  return {ok:true,config:cfg,state:{...market,running:true,status:'running',markets:{[fixture.symbol]:market},
    account:{currency:'USD',balance:1000,equity:1040,profit:40}},trade_page:{items:[],page:1,pages:1,total:0},trades:[]};
}
function bars(tf) {
  const period=tf==='H1'?3600:Number(tf.slice(1))*60, last=Math.floor(Date.now()/1000/period)*period;
  return Array.from({length:400},(_,i)=>{
    const close=base+15+Math.sin(i/13)*5+i*.009, open=close+Math.sin(i*1.7)*.8;
    return {epoch:last-(399-i)*period,open,close,high:Math.max(open,close)+.5,low:Math.min(open,close)-.5,volume:300+i%70*30};
  });
}
async function main() {
  const browser=await chromium.launch({headless:true,channel:'msedge'});
  try {
    const page=await browser.newPage({viewport:{width:1500,height:1100}});
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('http://market-chart-preview.test/**',async route=>{
      const req=route.request(),url=new URL(req.url());
      requests.push(url.pathname);
      assert.ok(!['/api/start','/api/stop','/api/manual_order','/api/config','/api/quantower/command'].includes(url.pathname),'No trading/config actions');
      const json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
      if(url.pathname==='/') return route.fulfill({contentType:'text/html',body:fixture.html});
      if(url.pathname.startsWith('/static/')) return route.fulfill({path:path.join(root,'static',url.pathname.slice(8))});
      if(url.pathname==='/api/state'||url.pathname==='/api/refresh') return json(state());
      if(url.pathname==='/api/candles') {
        assert.equal(url.searchParams.get('symbol'),fixture.symbol);
        if(failure) return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'Feed unavailable'})});
        const tf=url.searchParams.get('timeframe')||'M3';
        return json({ok:true,candles:bars(tf),timeframe:tf,symbol:fixture.symbol,
          display_symbol:fixture.lucid?'MGCZ6':fixture.symbol,server_utc_offset_hours:fixture.lucid?0:3,
          volume_type:fixture.lucid?'contracts':'tick',quantity_unit:fixture.lucid?'ct':'lot',supported_timeframes:supported,min_move:fixture.lucid?.1:.01});
      }
      return json({ok:true,events:[],news:[],summary:{},items:[]});
    });
    await page.goto('http://market-chart-preview.test/');
    await page.waitForFunction(()=>marketChart?.rows.length===400&&marketChart?.priceLines.size===5);
    assert.equal(await page.locator('#chartSymbol').textContent(),fixture.lucid?'MGCZ6':'BTCUSD');
    assert.match(await page.locator('#chartStatus').textContent(),fixture.lucid?/Contract volume/:/Tick volume/);
    assert.ok((await page.locator('#chartLevels').textContent()).includes('SL '+stop.toFixed(2)));
    assert.doesNotMatch(await page.locator('#chartLevels').textContent(),new RegExp('SL '+(base-1).toFixed(2)));
    await page.locator('#chartPanel').screenshot({path:path.join(output,'desktop.png')});
    const pixels=await page.locator('#chart').evaluate(host=>{
      let green=0,red=0;
      for(const c of host.querySelectorAll('canvas')){
        const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
        for(let i=0;i<d.length;i+=4){if(d[i+1]>100&&d[i+1]>d[i]*1.5)green++;if(d[i]>150&&d[i]>d[i+1]*1.5)red++;}
      }return {green,red};
    });
    assert.ok(pixels.green>100&&pixels.red>100,JSON.stringify(pixels));
    assert.ok(await page.evaluate(()=>marketChart.levels.every(l=>{const y=marketChart.candles.priceToCoordinate(l.price);return y!==null&&y>=0&&y<=document.getElementById('chart').clientHeight;})));
    await page.locator('#chartPanel').screenshot({path:path.join(output,'desktop.png')});
    const before=await page.evaluate(()=>{const r=marketChart.chart.timeScale().getVisibleLogicalRange();return r.to-r.from;});
    await page.locator('#chartZoomIn').click();
    const zoom=await page.evaluate(()=>{const r=marketChart.chart.timeScale().getVisibleLogicalRange();return r.to-r.from;});
    assert.ok(zoom<before);
    await page.evaluate(()=>marketChart.refresh());
    const after=await page.evaluate(()=>{const r=marketChart.chart.timeScale().getVisibleLogicalRange();return r.to-r.from;});
    assert.ok(Math.abs(after-zoom)<1);
    await page.selectOption('#chartTimeframe',fixture.lucid?'M15':'M5');
    await page.waitForFunction(()=>!marketChart.inFlight);
    assert.equal(cfg.candle_timeframe,'M3');
    if(fixture.lucid) assert.equal(await page.locator('#chartTimeframe option[value=M1]').count(),0);
    bid=base+25;stop=base+15;
    await page.evaluate(()=>loadState());
    assert.ok((await page.locator('#chartLevels').textContent()).includes('SL '+stop.toFixed(2)));
    await page.setViewportSize({width:390,height:844});
    await page.locator('#chartPanel').scrollIntoViewIfNeeded();
    await page.locator('#chartFit').click();
    await page.locator('#chartPanel').screenshot({path:path.join(output,'mobile.png')});
    assert.ok(await page.locator('#chart').evaluate(h=>h.getBoundingClientRect().right<=390));
    open=false;
    await page.evaluate(()=>loadState());
    assert.equal(await page.evaluate(()=>marketChart.priceLines.size),2);
    failure=true;
    await page.evaluate(()=>marketChart.refresh());
    assert.match(await page.locator('#chartStatus').textContent(),/update failed/);
    assert.equal(await page.evaluate(()=>marketChart.rows.length),400);
    failure=false;
    await page.evaluate(()=>marketChart.refresh());
    assert.doesNotMatch(await page.locator('#chartStatus').textContent(),/update failed/);
    assert.match(fixture.html,/setInterval\(loadChart, 60000\)/);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({passed:true,symbol:fixture.symbol,pixels,screenshots:output,checks:['candles and volume','TP/SL fit','current trailing SL','zoom preservation','timeframe isolation','quote updates','closed-position cleanup','mobile fit','feed recovery','minute refresh','no trading actions']}));
  } finally {await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
