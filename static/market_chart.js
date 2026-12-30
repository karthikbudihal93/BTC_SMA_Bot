/* Read-only market chart. Trade levels never submit or modify orders. */
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const positive = value => Number.isFinite(Number(value)) && Number(value) > 0 ? Number(value) : null;
  const clock = new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit'});
  const stamp = new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit'});
  const timeLabel = time => clock.format(new Date(Number(time) * 1000));
  const colors = {entry: '#62caff', stop: '#ff5c68', target: '#22ce92', bid: '#dae4ed', ask: '#e7ba60'};

  class MarketChart {
    constructor(fetchBars, options = {}) {
      this.fetchBars = fetchBars;
      this.symbol = options.symbol || 'BTCUSD';
      this.displaySymbol = this.symbol;
      this.defaultOffset = options.defaultOffset ?? 3;
      this.quantityUnit = options.quantityUnit || 'lot';
      this.volumeLabel = options.volumeLabel || 'Tick volume';
      this.timeframe = options.timeframe || 'M3';
      el('chartTimeframe').value = this.timeframe;
      el('chartSymbol').textContent = this.displaySymbol;
      this.rows = [];
      this.levels = [];
      this.priceLines = new Map();
      this.config = {};
      this.inFlight = false;
      const L = window.LightweightCharts;
      if (!L) { this.status('Chart library unavailable. Refresh the page.', true); return; }
      this.chart = L.createChart(el('chart'), {
        autoSize: true,
        layout: {background: {type: L.ColorType.Solid, color: '#090e13'}, textColor: '#aab9c7', fontSize: 11, attributionLogo: true},
        grid: {vertLines: {color: '#1a252f'}, horzLines: {color: '#1a252f'}},
        rightPriceScale: {borderColor: '#34404a', minimumWidth: 80, scaleMargins: {top: .1, bottom: .26}},
        timeScale: {borderColor: '#34404a', timeVisible: true, secondsVisible: false, rightOffset: 6, tickMarkFormatter: timeLabel},
        localization: {priceFormatter: price => price.toFixed(2), timeFormatter: time => `${stamp.format(new Date(Number(time)*1000))} IST`},
        crosshair: {mode: L.CrosshairMode.Normal},
      });
      this.candles = this.chart.addSeries(L.CandlestickSeries, {
        upColor: '#12bd89', downColor: '#f34e5c', wickUpColor: '#12bd89', wickDownColor: '#f34e5c', borderVisible: false,
        priceLineVisible: false, lastValueVisible: false, priceFormat: {type: 'price', precision: 2, minMove: .01},
        autoscaleInfoProvider: original => {
          const info = original();
          if (!info) return null;
          for (const level of this.levels) {
            info.priceRange.minValue = Math.min(info.priceRange.minValue, level.price);
            info.priceRange.maxValue = Math.max(info.priceRange.maxValue, level.price);
          }
          return info;
        },
      });
      this.ma = this.chart.addSeries(L.LineSeries, {color: '#30b9e8', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false});
      this.volume = this.chart.addSeries(L.HistogramSeries, {priceScaleId: 'volume', priceFormat: {type: 'volume'}, priceLineVisible: false, lastValueVisible: false});
      this.volume.priceScale().applyOptions({scaleMargins: {top: .8, bottom: .01}, visible: false});
      this.chart.subscribeCrosshairMove(param => {
        this.hovering = Boolean(param.time);
        const bar = param.seriesData.get(this.candles);
        this.header(bar || this.rows.at(-1), param.seriesData.get(this.volume)?.value);
      });
      el('chartTimeframe').addEventListener('change', event => {
        this.timeframe = event.target.value;
        this.resetView = true;
        this.refresh();
      });
      el('chartMA').addEventListener('change', event => this.ma.applyOptions({visible: event.target.checked}));
      el('chartZoomIn').addEventListener('click', () => this.zoom(.75));
      el('chartZoomOut').addEventListener('click', () => this.zoom(1.3));
      el('chartFit').addEventListener('click', () => this.fit());
      el('chartRefresh').addEventListener('click', () => this.refresh());
    }

    status(message, error = false) {
      el('chartStatus').textContent = message;
      el('chartStatus').dataset.error = String(error);
    }

    header(bar, volume) {
      const heading = `${this.displaySymbol} ${this.timeframe}`;
      if (!bar) { el('chartOHLC').textContent = heading; return; }
      const number = n => Number(n).toFixed(2);
      el('chartOHLC').textContent = `${heading}   O ${number(bar.open)}   H ${number(bar.high)}   L ${number(bar.low)}   C ${number(bar.close)}${volume !== undefined ? `   Vol ${Math.round(volume)}` : ''}`;
    }

    fit() {
      if (!this.chart || !this.rows.length) return;
      const count = el('chart').clientWidth < 600 ? 45 : 100;
      this.chart.timeScale().setVisibleLogicalRange({from: Math.max(0, this.rows.length-count), to: this.rows.length+6});
      this.chart.priceScale('right').applyOptions({autoScale: true});
    }

    zoom(factor) {
      const range = this.chart?.timeScale().getVisibleLogicalRange();
      if (!range) return;
      const width = Math.max(12, Math.min(1200, (range.to-range.from)*factor));
      this.chart.timeScale().setVisibleLogicalRange({from: range.to-width, to: range.to});
    }

    updateState(state, config) {
      this.state = state;
      this.config = config;
      this.defaultOffset = config.broker_provider === 'quantower' ? 0 : Number(config.mt5_server_utc_offset_hours ?? this.defaultOffset);
      this.activeTimeframe = state.signals?.timeframe || config.active_signal_timeframe || config.candle_timeframe || 'M3';
      if (!this.chart) return;
      const levels = [];
      const add = (key, title, value, color, style = 2) => {
        const price = positive(value);
        if (price !== null) levels.push({key, title, price, color, lineStyle: style});
      };
      add('bid', 'BID', state.bid, colors.bid);
      add('ask', 'ASK', state.ask, colors.ask);
      const positions = config.mode === 'paper'
        ? (state.paper_position ? [state.paper_position] : [])
        : (state.positions || []);
      for (const [index, position] of positions.entries()) {
        const id = String(position.id ?? position.position_id ?? index);
        const side = String(position.type || '').toUpperCase();
        const suffix = positions.length > 1 ? ` #${id.slice(-4)}` : '';
        add(`${id}-entry`, `${side} ${position.volume ?? position.lot_size ?? ''} ${this.quantityUnit}${suffix}`, position.open ?? position.entry_price, colors.entry, 0);
        add(`${id}-sl`, `SL${suffix}`, position.stop_loss ?? position.sl ?? position.fixed_stop_loss, colors.stop, 0);
        add(`${id}-tp`, `TP${suffix}`, position.take_profit ?? position.tp ?? position.fixed_take_profit, colors.target, 0);
      }
      this.levels = levels;
      const keys = new Set(levels.map(level => level.key));
      for (const [key, line] of this.priceLines) {
        if (!keys.has(key)) { this.candles.removePriceLine(line); this.priceLines.delete(key); }
      }
      for (const level of levels) {
        const options = {...level, lineWidth: 1, axisLabelVisible: true};
        delete options.key;
        if (this.priceLines.has(level.key)) this.priceLines.get(level.key).applyOptions(options);
        else this.priceLines.set(level.key, this.candles.createPriceLine(options));
      }
      el('chartLevels').replaceChildren(...levels.map(level => {
        const span = document.createElement('span');
        span.style.color = level.color;
        span.textContent = `${level.title} ${level.price.toFixed(2)}`;
        return span;
      }));
      // Recalculate bounds when an SL/TP moves beyond the candle range.
      this.candles.applyOptions({autoscaleInfoProvider: this.candles.options().autoscaleInfoProvider});
    }

    async refresh() {
      if (!this.chart) return;
      if (this.inFlight) { this.queued = true; return; }
      this.inFlight = true;
      el('chartRefresh').disabled = true;
      const requested = this.timeframe;
      try {
        const data = await this.fetchBars(requested);
        if (requested !== this.timeframe) return;
        const actual = data.timeframe || this.activeTimeframe || 'M3';
        const changed = actual !== this.timeframe;
        this.timeframe = actual;
        el('chartTimeframe').value = actual;
        this.displaySymbol = data.display_symbol || data.symbol || this.symbol;
        this.quantityUnit = data.quantity_unit || this.quantityUnit;
        this.volumeLabel = data.volume_type === 'contracts' ? 'Contract volume' : data.volume_type === 'tick' ? 'Tick volume' : this.volumeLabel;
        el('chartSymbol').textContent = this.displaySymbol;
        if (data.supported_timeframes) {
          el('chartTimeframe').replaceChildren(...data.supported_timeframes.map(tf => {
            const option = document.createElement('option');
            option.value = tf; option.textContent = tf; option.selected = tf === actual;
            return option;
          }));
        }
        if (data.min_move) this.candles.applyOptions({priceFormat: {type: 'price', precision: 2, minMove: Number(data.min_move)}});
        const offset = Number(data.server_utc_offset_hours ?? this.defaultOffset);
        const unique = new Map();
        for (const row of data.candles || []) {
          const time = Number(row.epoch ?? Math.floor(Date.parse(row.time)/1000-offset*3600));
          const values = ['open','high','low','close'].map(key => Number(row[key]));
          if (!Number.isFinite(time) || !values.every(Number.isFinite) || values[1] < Math.max(values[0],values[2],values[3]) || values[2] > Math.min(values[0],values[1],values[3])) continue;
          unique.set(time, {time, open: values[0], high: values[1], low: values[2], close: values[3], volume: Math.max(0, Number(row.volume) || 0)});
        }
        const rows = [...unique.values()].sort((a,b) => a.time-b.time);
        if (!rows.length) { this.status('No market candles available. Retrying in one minute.', true); return; }
        const range = this.chart.timeScale().getVisibleLogicalRange();
        const atEnd = this.chart.timeScale().scrollPosition() <= 7;
        const first = !this.rows.length || this.resetView || changed;
        this.rows = rows;
        this.candles.setData(rows.map(({volume, ...bar}) => bar));
        this.volume.setData(rows.map(bar => ({time: bar.time, value: bar.volume, color: bar.close >= bar.open ? '#12765f' : '#74333e'})));
        let sum = 0;
        const ma = [];
        rows.forEach((bar, index) => {
          sum += bar.close;
          if (index >= 9) sum -= rows[index-9].close;
          if (index >= 8) ma.push({time: bar.time, value: sum/9});
        });
        this.ma.setData(ma);
        if (first) this.fit();
        else if (atEnd) this.chart.timeScale().scrollToRealTime();
        else if (range) this.chart.timeScale().setVisibleLogicalRange(range);
        this.resetView = false;
        if (!this.hovering) this.header(rows.at(-1), rows.at(-1).volume);
        const note = data.volume_type ? this.volumeLabel : 'Server restart required for timeframe controls and volume';
        const age = Date.now()/1000-rows.at(-1).time;
        const period = actual.startsWith('H') ? Number(actual.slice(1))*3600 : Number(actual.slice(1))*60;
        this.status(`${note} | IST | Last candle ${stamp.format(new Date(rows.at(-1).time*1000))}${age > period*3 ? ' | Feed delayed or market closed' : ''} | Refresh ${clock.format(new Date())}`, !data.volume_type || age > period*3);
        if (this.state) this.updateState(this.state, this.config);
      } catch (error) {
        this.status(`Chart update failed: ${error.message}. Retrying in one minute.`, true);
      } finally {
        this.inFlight = false;
        el('chartRefresh').disabled = false;
        if (this.queued) { this.queued = false; this.refresh(); }
      }
    }
  }
  window.MarketChart = MarketChart;
})();

// Also apply the master header sizing when Flask has cached an older template.
(() => {
  if (document.getElementById('goldCompactHeaderStyle')) return;
  const link = document.createElement('link');
  link.id = 'goldCompactHeaderStyle'; link.rel = 'stylesheet';
  link.href = '/static/gold_compact_header.css?v=20261028';
  document.head.append(link);
})();
