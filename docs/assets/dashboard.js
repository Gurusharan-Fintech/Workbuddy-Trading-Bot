/* Shared local dashboard behaviour. No CDN, no external fonts. */

(function () {
  'use strict';
  document.documentElement.classList.add('js');

  var API = 'https://raw.githubusercontent.com/Gurusharan-Fintech/Workbuddy-Trading-Bot/main/docs/live_data.json';
  var HOLIDAYS = new Set([
    '2026-01-01','2026-01-19','2026-02-16','2026-04-03','2026-05-25',
    '2026-06-19','2026-07-03','2026-09-07','2026-11-26','2026-12-25',
    '2027-01-01','2027-01-18','2027-02-15','2027-03-26','2027-05-31',
    '2027-06-18','2027-07-05','2027-09-06','2027-11-25','2027-12-24'
  ]);

  function money(value) {
    var number = Number(value || 0);
    return (number > 0 ? '+' : number < 0 ? '-' : '') + '$' + Math.abs(number).toLocaleString('en-US', {
      minimumFractionDigits: 2, maximumFractionDigits: 2
    });
  }
  function signClass(value) { var n = Number(value || 0); return n > 0 ? 'positive' : n < 0 ? 'negative' : 'neutral'; }

  function marketOpen() {
    var parts = new Intl.DateTimeFormat('en-US', {timeZone:'America/New_York', weekday:'short', year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false}).formatToParts(new Date());
    var p = {}; parts.forEach(function (x) { if (x.type !== 'literal') p[x.type] = x.value; });
    if (p.weekday === 'Sat' || p.weekday === 'Sun') return false;
    if (HOLIDAYS.has(p.year + '-' + p.month + '-' + p.day)) return false;
    var minutes = (Number(p.hour) % 24) * 60 + Number(p.minute);
    return minutes >= 570 && minutes < 960;
  }

  function cellValue(cell) {
    var text = cell ? (cell.textContent || '').trim() : '';
    if (!text || text === '\u2014' || text.toLowerCase() === 'n/a') return { text: text.toLowerCase(), num: null };
    var cleaned = text.replace(/[$%,\u00a0\u202f\s]/g, '');
    var negative = false;
    if (/^\(.*\)$/.test(cleaned)) { negative = true; cleaned = cleaned.slice(1, -1); }
    var value = Number(cleaned);
    return isFinite(value) ? { text: text.toLowerCase(), num: negative ? -value : value } : { text: text.toLowerCase(), num: null };
  }

  function sortBy(table, column, header) {
    var body = table.tBodies[0]; if (!body) return;
    var direction = header.getAttribute('aria-sort') === 'ascending' ? 'descending' : 'ascending';
    Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th) { if (th !== header) th.setAttribute('aria-sort', 'none'); });
    header.setAttribute('aria-sort', direction);
    var rows = Array.prototype.slice.call(body.rows).filter(function (row) { return !row.hidden; });
    rows.sort(function (a, b) {
      var av = cellValue(a.cells[column]); var bv = cellValue(b.cells[column]);
      var result = av.num !== null && bv.num !== null ? av.num - bv.num : av.num !== null ? -1 : bv.num !== null ? 1 : av.text.localeCompare(bv.text);
      return direction === 'ascending' ? result : -result;
    });
    rows.forEach(function (row) { body.appendChild(row); });
  }

  function initTables() {
    document.querySelectorAll('table').forEach(function (table, index) {
      if (!table.tHead) return;
      if (table.getAttribute('data-no-sort') === null) {
        Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th, column) {
          if (!(th.textContent || '').trim()) return;
          th.classList.add('sortable'); th.setAttribute('tabindex', '0'); th.setAttribute('role', 'button'); th.setAttribute('aria-sort', 'none');
          function activate() { sortBy(table, column, th); }
          th.addEventListener('click', activate);
          th.addEventListener('keydown', function (event) { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); activate(); } });
        });
      }
      var wrap = table.closest('.table-wrap') || table;
      var anchor = wrap.parentNode;
      var tools = anchor.querySelector('.table-tools');
      if (!tools) { tools = document.createElement('div'); tools.className = 'table-tools'; anchor.insertBefore(tools, wrap); }
      var key = table.id || 'table-' + (index + 1);
      if (tools.querySelector('[data-export-table="' + key + '"]')) return;
      var button = document.createElement('button');
      button.type = 'button'; button.className = 'csv-button'; button.textContent = 'Save CSV';
      button.setAttribute('data-export-table', key);
      button.setAttribute('aria-label', 'Save ' + key + ' as CSV');
      button.addEventListener('click', function () {
        var lines = [];
        Array.prototype.forEach.call(table.rows, function (row) {
          lines.push(Array.prototype.slice.call(row.cells).map(function (cell) {
            return '"' + (cell.textContent || '').trim().replace(/"/g, '""') + '"';
          }).join(','));
        });
        var blob = new Blob([lines.join('\n')], {type:'text/csv;charset=utf-8'});
        var link = document.createElement('a');
        link.href = URL.createObjectURL(blob); link.download = key + '.csv'; link.click();
        setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
      });
      tools.appendChild(button);
    });
  }

  function initFilters() {
    document.querySelectorAll('[data-filter-table]').forEach(function (bar) {
      var table = document.getElementById(bar.getAttribute('data-filter-table'));
      if (!table || !table.tBodies.length) return;
      var selects = Array.prototype.slice.call(bar.querySelectorAll('select[data-filter-column]'));
      var rows = Array.prototype.slice.call(table.tBodies[0].rows);
      var counter = bar.querySelector('[data-filter-count]');
      function apply() {
        var shown = 0;
        rows.forEach(function (row) {
          var visible = selects.every(function (select) {
            var value = (select.value || '').trim().toLowerCase();
            if (!value || value === 'all') return true;
            var key = select.getAttribute('data-filter-key');
            if (key && row.dataset[key]) return row.dataset[key].toLowerCase() === value;
            var cell = row.cells[Number(select.getAttribute('data-filter-column'))];
            return cell && cell.textContent.trim().toLowerCase() === value;
          });
          row.hidden = !visible; if (visible) shown += 1;
        });
        if (counter) counter.textContent = shown + (shown === 1 ? ' row' : ' rows');
      }
      selects.forEach(function (select) { select.addEventListener('change', apply); });
      apply();
    });
    document.querySelectorAll('.filter-chips').forEach(function (bar) {
      var category = bar.getAttribute('data-filter-chips');
      var targets = Array.prototype.slice.call(document.querySelectorAll('[data-tile-category]'));
      var buttons = Array.prototype.slice.call(bar.querySelectorAll('button[data-filter]'));
      buttons.forEach(function (button) {
        button.addEventListener('click', function () {
          var value = button.getAttribute('data-filter');
          buttons.forEach(function (item) { item.classList.toggle('active', item === button); });
          targets.forEach(function (tile) {
            tile.hidden = value !== 'all' && tile.getAttribute('data-tile-category') !== value;
          });
        });
      });
    });
  }

  function initTooltips() {
    var tip = document.createElement('div'); tip.className = 'chart-tip'; document.body.appendChild(tip);
    function show(text, event) { tip.textContent = text; tip.style.display = 'block'; move(event); }
    function move(event) {
      var x = Math.min(event.clientX + 12, window.innerWidth - 320);
      var y = Math.max(8, event.clientY - 48);
      tip.style.left = x + 'px'; tip.style.top = y + 'px';
    }
    document.addEventListener('pointerover', function (event) {
      var node = event.target.closest('[data-tip]'); if (node) show(node.getAttribute('data-tip'), event);
    });
    document.addEventListener('pointermove', function (event) { if (tip.style.display === 'block') move(event); });
    document.addEventListener('pointerout', function (event) { if (event.target.closest('[data-tip]')) tip.style.display = 'none'; });
    return {show: show, hide: function () { tip.style.display = 'none'; }};
  }

  var tooltip = null;

  function initHeatmap() {
    document.querySelectorAll('.heatmap').forEach(function (map) {
      var cells = Array.prototype.slice.call(map.querySelectorAll('.heat-cell'));
      var labels = Array.prototype.slice.call(map.querySelectorAll('.heat-label'));
      function clear() { cells.forEach(function (c) { c.classList.remove('heat-focus','heat-dim'); }); labels.forEach(function (l) { l.classList.remove('heat-focus'); }); }
      cells.forEach(function (cell) {
        cell.addEventListener('pointerenter', function () {
          clear(); var row = cell.getAttribute('data-heat-row'); var col = cell.getAttribute('data-heat-col');
          cells.forEach(function (item) {
            var match = item.getAttribute('data-heat-row') === row || item.getAttribute('data-heat-col') === col;
            item.classList.add(match ? 'heat-focus' : 'heat-dim');
          });
          labels.forEach(function (label) {
            if ((label.hasAttribute('data-heat-row') && label.getAttribute('data-heat-row') === row) ||
                (label.hasAttribute('data-heat-col') && label.getAttribute('data-heat-col') === col)) label.classList.add('heat-focus');
          });
        });
        cell.addEventListener('pointerleave', clear);
      });
    });
  }

  function initLegends() {
    document.querySelectorAll('.legend button[data-series]').forEach(function (button) {
      button.addEventListener('click', function () {
        var name = button.getAttribute('data-series'); button.classList.toggle('series-off');
        var off = button.classList.contains('series-off');
        document.querySelectorAll('[data-series-line="' + name + '"]').forEach(function (line) {
          line.style.transition = 'opacity 180ms ease-out'; line.style.opacity = off ? '0.12' : '1';
        });
      });
    });
  }

  function initRanges() {
    document.querySelectorAll('[data-range-buttons]').forEach(function (bar) {
      var target = document.getElementById(bar.getAttribute('data-range-buttons')); if (!target) return;
      var buttons = Array.prototype.slice.call(bar.querySelectorAll('button[data-range]'));
      buttons.forEach(function (button) {
        button.addEventListener('click', function () {
          var range = button.getAttribute('data-range');
          buttons.forEach(function (item) { item.classList.toggle('active', item === button); });
          var lines = target.querySelectorAll('[data-window]');
          lines.forEach(function (line) {
          var window = line.getAttribute('data-window');
          var show = range === 'all' || window === range || window === 'all';
          line.style.transition = 'opacity 180ms ease-out';
          line.style.display = show ? '' : 'none';
          line.style.opacity = show ? '1' : '0';
          });
          target.setAttribute('data-active-range', range);
        });
      });
    });
  }

  function chartData(svg) {
    var node = svg.parentNode.querySelector('script[data-chart-data="' + svg.id + '"]');
    if (!node) return null;
    try { return JSON.parse(node.textContent); } catch (error) { return null; }
  }

  function initCrosshairs() {
    document.querySelectorAll('svg.chart[data-time-series]').forEach(function (svg) {
      var data = chartData(svg); if (!data) return;
      var left = Number(svg.getAttribute('data-left') || 72);
      var right = Number(svg.getAttribute('data-right') || 18);
      var top = Number(svg.getAttribute('data-top') || 18);
      var bottom = Number(svg.getAttribute('data-bottom') || 42);
      var width = Number(svg.getAttribute('data-width') || 900);
      var height = Number(svg.getAttribute('data-height') || 300);
      var group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      group.setAttribute('class', 'crosshair-group');
      var vline = document.createElementNS('http://www.w3.org/2000/svg', 'line'); vline.setAttribute('class', 'crosshair-line'); vline.style.display = 'none';
      var hline = document.createElementNS('http://www.w3.org/2000/svg', 'line'); hline.setAttribute('class', 'crosshair-line'); hline.style.display = 'none';
      var dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle'); dot.setAttribute('class', 'crosshair-dot'); dot.setAttribute('r', '5'); dot.style.display = 'none';
      group.appendChild(vline); group.appendChild(hline); group.appendChild(dot); svg.appendChild(group);
      svg.addEventListener('pointermove', function (event) {
        var data = chartData(svg); if (!data) return;
        var lo = Number(svg.getAttribute('data-lo') || 0);
        var hi = Number(svg.getAttribute('data-hi') || 1);
        var point = svg.createSVGPoint();
        point.x = event.clientX; point.y = event.clientY;
        var ctm = svg.getScreenCTM(); if (!ctm) return;
        var local = point.matrixTransform(ctm.inverse());
        var vbX = local.x;
        var vbY = local.y;
        var labels = data.labels || [];
        if (!labels.length) return;
        var activeRange = svg.getAttribute('data-active-range') || 'all';
        var seriesList = (data.series || []).filter(function (series) {
          return activeRange === 'all' || series.window === activeRange || series.window === 'all';
        });
        if (!seriesList.length) seriesList = data.series || [];
        var points = [];
        seriesList.forEach(function (series) {
          (series.values || []).forEach(function (raw, index) {
            var value = Number(raw);
            if (!isFinite(value)) return;
            var px = left + index / Math.max(labels.length - 1, 1) * (width - left - right);
            points.push({x: px, y: top + (hi - value) / Math.max(hi - lo, 1e-12) * (height - top - bottom),
              value: value, label: labels[index], name: series.name, series: series});
          });
        });
        if (!points.length) return;
        var nearest = points[0];
        var nearestDistance = Infinity;
        points.forEach(function (point) {
          var dx = point.x - vbX;
          var dy = point.y - vbY;
          var distance = dx * dx + dy * dy * 0.12;
          if (distance < nearestDistance) { nearestDistance = distance; nearest = point; }
        });
        var x = vbX; var y = vbY;
        vline.setAttribute('x1', x); vline.setAttribute('x2', x); vline.setAttribute('y1', top); vline.setAttribute('y2', height - bottom); vline.style.display = '';
        hline.setAttribute('x1', left); hline.setAttribute('x2', width - right); hline.setAttribute('y1', y); hline.setAttribute('y2', y); hline.style.display = '';
        dot.setAttribute('cx', x); dot.setAttribute('cy', y); dot.setAttribute('r', '5'); dot.style.display = '';
        var valueText = svg.getAttribute('data-value-format') === 'balance'
          ? '$' + nearest.value.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2})
          : money(nearest.value);
        var detail = nearest.label + '\n' + nearest.name + ': ' + valueText;
        tooltip.show(detail, event);
        document.dispatchEvent(new CustomEvent('chart-crosshair', {detail: {
          chart: svg.id, label: nearest.label, value: nearest.value, series: nearest.name
        }}));
      });
      svg.addEventListener('pointerleave', function () {
        vline.style.display = 'none'; hline.style.display = 'none'; dot.style.display = 'none'; tooltip.hide();
      });
    });
  }

  function initCalendar() {
    document.querySelectorAll('[data-calendar]').forEach(function (calendar) {
      var detail = document.querySelector('[data-calendar-detail="' + calendar.getAttribute('data-calendar') + '"]');
      var select = document.querySelector('select[data-calendar-month="' + calendar.getAttribute('data-calendar') + '"]');
      var panels = Array.prototype.slice.call(calendar.querySelectorAll('[data-calendar-panel]'));
      function selectMonth(month) {
        panels.forEach(function (panel) { panel.hidden = panel.getAttribute('data-calendar-panel') !== month; });
        if (detail) detail.textContent = '';
      }
      if (select) {
        select.addEventListener('change', function () { selectMonth(select.value); });
        selectMonth(select.value);
      }
      calendar.querySelectorAll('.calendar-day[data-day-detail]').forEach(function (cell) {
        cell.addEventListener('click', function () {
          calendar.querySelectorAll('.calendar-day').forEach(function (item) { item.classList.remove('selected'); });
          cell.classList.add('selected'); if (detail) detail.textContent = cell.getAttribute('data-day-detail');
        });
      });
    });
  }

  function initReveal() {
    var targets = document.querySelectorAll('.reveal');
    if (!('IntersectionObserver' in window)) { targets.forEach(function (n) { n.classList.add('visible'); }); return; }
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) { if (entry.isIntersecting) { entry.target.classList.add('visible'); observer.unobserve(entry.target); } });
    }, {threshold:0.08});
    targets.forEach(function (node) { observer.observe(node); });
  }

  function initChartDraw() {
    document.querySelectorAll('.chart .line, .chart polyline.draw').forEach(function (line) {
      if (!line.getTotalLength) return;
      try { var length = line.getTotalLength(); line.style.strokeDasharray = length; line.style.strokeDashoffset = length; requestAnimationFrame(function () { line.style.transition = 'stroke-dashoffset 340ms ease-out'; line.style.strokeDashoffset = '0'; }); } catch (error) {}
    });
  }

  function initStickySubnav() {
    if (document.body.getAttribute('data-page') === 'index') return;
    var head = document.querySelector('.page-head'); if (!head || document.querySelector('.sticky-subnav')) return;
    var sections = Array.prototype.slice.call(document.querySelectorAll('.section[id]'));
    if (!sections.length) return;
    var nav = document.createElement('nav'); nav.className = 'sticky-subnav'; nav.setAttribute('aria-label','Page sections');
    var links = [];
    sections.forEach(function (section) {
      var heading = section.querySelector('h2'); if (!heading) return;
      var link = document.createElement('a'); link.href = '#' + section.id; link.textContent = heading.textContent.trim(); nav.appendChild(link); links.push(link);
    });
    head.parentNode.insertBefore(nav, head.nextSibling);
    function updateActive() {
      var active = sections[0].id;
      sections.forEach(function (section) { if (section.getBoundingClientRect().top <= 90) active = section.id; });
      links.forEach(function (link) {
        var current = link.getAttribute('href') === '#' + active;
        link.classList.toggle('active', current);
        if (current) link.setAttribute('aria-current','true'); else link.removeAttribute('aria-current');
      });
    }
    window.addEventListener('scroll', updateActive, {passive:true});
    updateActive();
  }

  function initSubnavHighlight() {
    var fading = 'subnav-fading';
    document.addEventListener('click', function (event) {
      var link = event.target.closest && event.target.closest('.sticky-subnav a[href^="#"]');
      if (!link) return;
      var id = link.getAttribute('href').slice(1);
      if (!id) return;
      var section = document.getElementById(id);
      if (!section) return;
      var panel = section.matches('.glass, .panel, .hero, .tile')
        ? section
        : (section.querySelector('.glass, .panel, .hero, .tile') || section);
      var timers = panel.__subnavFlashTimers;
      if (timers) { clearTimeout(timers.hold); clearTimeout(timers.end); }
      panel.classList.remove(fading);
      panel.classList.add('subnav-focus');
      var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      var fadeMs = reduce ? 0 : 240;
      panel.__subnavFlashTimers = {
        hold: setTimeout(function () { panel.classList.add(fading); }, 1200),
        end: setTimeout(function () { panel.classList.remove('subnav-focus', fading); }, 1200 + fadeMs)
      };
    });
  }

  function initSearch() {
    var overlay = document.createElement('div'); overlay.className = 'search-overlay'; overlay.setAttribute('role','dialog'); overlay.setAttribute('aria-label','Search dashboard');
    overlay.innerHTML = '<div class="search-box"><input type="search" aria-label="Search rows and pages" placeholder="Search rows and pages"><div class="search-results"></div></div>';
    document.body.appendChild(overlay);
    var input = overlay.querySelector('input'); var results = overlay.querySelector('.search-results');
    function close() { overlay.classList.remove('open'); input.value = ''; results.innerHTML = ''; document.querySelectorAll('tr[data-search-hidden]').forEach(function (row) { row.hidden = false; delete row.dataset.searchHidden; }); }
    function run() {
      var query = input.value.trim().toLowerCase(); results.innerHTML = '';
      document.querySelectorAll('tbody tr').forEach(function (row) { if (row.dataset.searchHidden) { row.hidden = false; delete row.dataset.searchHidden; } });
      if (!query) return;
      document.querySelectorAll('tbody tr').forEach(function (row) {
        if (row.textContent.toLowerCase().indexOf(query) === -1) { row.hidden = true; row.dataset.searchHidden = 'true'; }
      });
      var items = [];
      document.querySelectorAll('.rail-link').forEach(function (link) { items.push({label:link.textContent.trim(), href:link.getAttribute('href')}); });
      document.querySelectorAll('.section[id] h2').forEach(function (heading) { items.push({label:heading.textContent.trim(), href:'#' + heading.closest('.section').id}); });
      items.filter(function (item) { return item.label.toLowerCase().indexOf(query) !== -1; }).slice(0,8).forEach(function (item) {
        var button = document.createElement('button'); button.type = 'button'; button.textContent = item.label;
        button.addEventListener('click', function () { close(); if (item.href.charAt(0) === '#') document.querySelector(item.href).scrollIntoView({behavior:'smooth'}); else window.location.href = item.href; });
        results.appendChild(button);
      });
    }
    input.addEventListener('input', run);
    overlay.addEventListener('click', function (event) { if (event.target === overlay) close(); });
    document.addEventListener('keydown', function (event) {
      var typing = /input|textarea|select/i.test(event.target.tagName);
      if ((event.key === '/' && !typing) || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k')) {
        event.preventDefault(); overlay.classList.add('open'); input.focus();
      } else if (event.key === 'Escape' && overlay.classList.contains('open')) close();
    });
  }

  function setLiveText(field, value, className) {
    document.querySelectorAll('[data-live="' + field + '"]').forEach(function (node) {
      var base = Array.prototype.slice.call(node.classList).filter(function (name) { return name !== 'positive' && name !== 'negative' && name !== 'neutral'; });
      node.textContent = value; node.className = base.concat(className ? [className] : []).join(' ');
    });
  }

  function renderPositions(payload) {
    var table = document.querySelector('[data-live-positions]'); if (!table) return;
    var body = table.querySelector('tbody'); if (!body) return;
    var rows = payload.positions || []; body.innerHTML = '';
    if (!rows.length) { var empty = document.createElement('tr'); empty.innerHTML = '<td colspan="6">No open positions</td>'; body.appendChild(empty); return; }
    rows.forEach(function (item) {
      var tr = document.createElement('tr');
      [item.symbol, item.qty, Number(item.avg_entry_price).toFixed(2), Number(item.bid).toFixed(2), Number(item.last).toFixed(2), money(item.unrealized_pnl)].forEach(function (value, index) {
        var td = document.createElement('td'); td.textContent = value;
        if (index === 1 || index === 5) td.className = 'num';
        if (index === 0) td.className = 'ticker';
        if (index === 5) td.classList.add(Number(item.unrealized_pnl) >= 0 ? 'positive' : 'negative');
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function renderSleeves(payload) {
    var table = document.querySelector('[data-live-sleeves]'); if (!table) return;
    var body = table.querySelector('tbody'); if (!body) return;
    var bot = payload.bot || {};
    var rows = bot.sleeves || [];
    if (!rows.length) return;
    body.innerHTML = '';
    rows.forEach(function (item) {
      var tr = document.createElement('tr');
      var pct = function (value) { return (Number(value || 0) * 100).toFixed(2) + '%'; };
      [item.ticker, item.status, pct(item.drawdown), pct(item.kill_line)].forEach(function (value, index) {
        var td = document.createElement('td'); td.textContent = value;
        if (index === 0) td.className = 'ticker';
        if (index === 2 || index === 3) td.className = 'num';
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function renderOpenOrders(payload) {
    var table = document.querySelector('[data-live-open-orders]'); if (!table) return;
    var body = table.querySelector('tbody'); if (!body) return;
    var rows = payload.open_orders || []; body.innerHTML = '';
    if (!rows.length) {
      var empty = document.createElement('tr'); empty.innerHTML = '<td colspan="6">No broker open orders</td>'; body.appendChild(empty); return;
    }
    rows.forEach(function (item) {
      var tr = document.createElement('tr');
      var type = String(item.type || item.broker_type || 'market').replace(/_/g, '-');
      var status = String(item.status || '').replace(/_/g, ' ');
      [item.ticker, item.side, item.shares, type, status, item.client_order_id || ''].forEach(function (value, index) {
        var td = document.createElement('td'); td.textContent = value;
        if (index === 0) td.className = 'ticker';
        if (index === 2) td.className = 'num';
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function renderMeters(payload) {
    var account = payload.account || {}; var summary = payload.summary || {};
    var equity = Number(account.equity || 0); var pnl = Number(summary.pnl_vs_start || 0);
    var exposure = (payload.positions || []).reduce(function (sum, item) { return sum + Number(item.qty || 0) * Number(item.price || 0); }, 0);
    var values = {equity: Math.min(Math.abs(equity)/100000,1), pnl: Math.min(Math.abs(pnl)/10000,1), exposure: equity > 0 ? Math.min(exposure/equity,1) : 0};
    document.querySelectorAll('[data-meter]').forEach(function (meter) {
      if (meter.hasAttribute('data-meter-static')) return;
      var key = meter.getAttribute('data-meter'); var fill = meter.querySelector('.meter-fill'); var label = meter.querySelector('[data-meter-value]');
      if (fill) { fill.style.width = (values[key]*100).toFixed(1)+'%'; fill.className = 'meter-fill ' + (key === 'pnl' ? signClass(pnl) : ''); }
      if (label) label.textContent = key === 'pnl' ? money(pnl) : key === 'equity' ? '$'+equity.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}) : (values[key]*100).toFixed(1)+'%';
    });
  }

  var portfolioFull = [];
  var portfolioRange = 'all';
  var PORTFOLIO_RANGES = {'1d': 1, '1m': 30, '1y': 365, 'all': 0};

  function parsePortfolioDate(value) {
    var match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '');
    return match ? Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
  }

  function filteredPortfolio() {
    var days = PORTFOLIO_RANGES[portfolioRange] || 0;
    if (!portfolioFull.length || !days) return portfolioFull.slice();
    var last = parsePortfolioDate(portfolioFull[portfolioFull.length - 1].date);
    if (last === null) return portfolioFull.slice();
    var cutoff = last - days * 86400000;
    return portfolioFull.filter(function (item) {
      var date = parsePortfolioDate(item.date);
      return date !== null && date >= cutoff;
    });
  }

  function renderPortfolioRange() {
    var svg = document.getElementById('portfolio-chart'); if (!svg) return;
    var staticGroup = svg.querySelector('.portfolio-static'); if (!staticGroup) return;
    var history = filteredPortfolio();
    if (!history.length) return;
    var width = 900, height = 300, left = 72, right = 18, top = 18, bottom = 56;
    var plotW = width - left - right, plotH = height - top - bottom;
    var values = history.map(function (item) { return Number(item.value || 0); });
    var baseline = 100000;
    var lo = Math.min.apply(null, values.concat([baseline])) * 0.97;
    var hi = Math.max.apply(null, values.concat([baseline])) * 1.03;
    var count = Math.max(values.length - 1, 1);
    function x(index) { return left + index / count * plotW; }
    function y(value) { return top + (hi - value) / Math.max(hi - lo, 1e-12) * plotH; }
    var parts = [];
    for (var fraction = 0; fraction < 5; fraction += 1) {
      var value = lo + (hi - lo) * fraction / 4;
      parts.push('<line class="grid" x1="' + left + '" y1="' + y(value).toFixed(1) + '" x2="' + (width - right) + '" y2="' + y(value).toFixed(1) + '"/>');
      parts.push('<text class="axis" x="' + (left - 8) + '" y="' + (y(value) + 3).toFixed(1) + '" text-anchor="end">$' + (value / 1000).toFixed(0) + 'k</text>');
    }
    parts.push('<line class="baseline" x1="' + left + '" y1="' + y(baseline).toFixed(1) + '" x2="' + (width - right) + '" y2="' + y(baseline).toFixed(1) + '"/>');
    var coords = values.map(function (value, index) { return x(index).toFixed(1) + ',' + y(value).toFixed(1); });
    parts.push('<polygon class="area" points="' + left + ',' + (height - bottom) + ' ' + coords.join(' ') + ' ' + x(values.length - 1).toFixed(1) + ',' + (height - bottom) + '"/>');
    parts.push('<polyline class="line" data-series-line="account" data-window="all" points="' + coords.join(' ') + '"/>');
    var labelCount = Math.min(6, history.length);
    var labelIndices = [];
    for (var i = 0; i < labelCount; i += 1) {
      var idx = Math.round(i * Math.max(history.length - 1, 0) / Math.max(labelCount - 1, 1));
      if (labelIndices.indexOf(idx) === -1) labelIndices.push(idx);
    }
    labelIndices.sort(function (a, b) { return a - b; });
    labelIndices.forEach(function (index) {
      var anchor = index === 0 ? 'start' : index === history.length - 1 ? 'end' : 'middle';
      parts.push('<text class="axis" x="' + x(index).toFixed(1) + '" y="' + (height - 16) + '" text-anchor="' + anchor + '">' + history[index].date + '</text>');
    });
    [0, values.length - 1].forEach(function (markerIndex) {
      parts.push('<circle class="point" cx="' + x(markerIndex).toFixed(1) + '" cy="' + y(values[markerIndex]).toFixed(1) + '" r="4" data-tip="' + history[markerIndex].date + ': $' + values[markerIndex].toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2}) + '"/>');
    });
    staticGroup.innerHTML = parts.join('');
    svg.setAttribute('data-lo', String(lo)); svg.setAttribute('data-hi', String(hi));
    svg.setAttribute('data-bottom', String(bottom));
    var node = document.querySelector('script[data-chart-data="portfolio-chart"]');
    if (node) node.textContent = JSON.stringify({labels: history.map(function (item) { return item.date; }), series: [{name: 'account', window: 'all', values: values}]});
  }

  function renderPortfolio(payload) {
    var history = payload.portfolio_history || [];
    if (!history.length) return;
    portfolioFull = history;
    renderPortfolioRange();
  }

  function initPortfolioRanges() {
    var buttons = Array.prototype.slice.call(document.querySelectorAll('.range-button[data-portfolio-range]'));
    if (!buttons.length) return;
    buttons.forEach(function (button) {
      button.addEventListener('click', function () {
        var range = button.getAttribute('data-portfolio-range');
        if (!PORTFOLIO_RANGES.hasOwnProperty(range)) return;
        portfolioRange = range;
        buttons.forEach(function (item) { item.classList.toggle('active', item === button); });
        renderPortfolioRange();
      });
    });
  }

  function paint(payload, state) {
    var account = payload.account || {}; var summary = payload.summary || {};
    var equity = Number(account.equity || 0); var pnl = Number(summary.pnl_vs_start || 0);
    var daily = Number(summary.daily_change || 0); var unrealized = Number(summary.unrealized_pnl || 0);
    setLiveText('equity', '$'+equity.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}));
    setLiveText('cash', '$'+Number(account.cash||0).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}));
    setLiveText('buying-power', '$'+Number(account.buying_power||0).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}));
    setLiveText('pnl', money(pnl), signClass(pnl));
    setLiveText('daily-change', money(daily), signClass(daily));
    setLiveText('unrealized', money(unrealized), signClass(unrealized));
    var bot = payload.bot || {};
    if (bot.ny_time) {
      setLiveText('ny-time', String(bot.ny_time).slice(0, 16).replace('T', ' '));
      setLiveText('trading-gate', bot.trading_gate || 'closed');
      setLiveText('paper-account', bot.paper_account ? 'yes' : 'no');
      setLiveText('last-evening-run', bot.last_evening_run || 'none');
      setLiveText('last-morning-run', bot.last_morning_run || 'none');
      setLiveText('broker-open-orders', String(bot.broker_open_orders || 0));
      setLiveText('saved-dry-run-orders', String(bot.saved_dry_run_orders || 0) + ' not sent');
      setLiveText('pause-file', bot.pause_file ? 'active' : 'clear');
      setLiveText('sell-everything', bot.sell_everything ? 'active' : 'clear');
      setLiveText('borrowing-stop', bot.borrowing_stop ? 'active' : 'clear');
    }
    renderPositions(payload); renderOpenOrders(payload); renderSleeves(payload); renderMeters(payload); renderPortfolio(payload);
    var status = document.getElementById('live-status'); if (!status) return;
    status.textContent = state; status.className = 'live-status ' + state.toLowerCase();
  }

  function snapshot() {
    var node = document.getElementById('live-snapshot'); if (!node) return {account:{},summary:{},positions:[]};
    try { return JSON.parse(node.textContent); } catch (error) { return {account:{},summary:{},positions:[]}; }
  }

  var timer = null;
  async function poll() {
    var page = document.body.getAttribute('data-page') || ''; var open = marketOpen();
    try {
      var response = await fetch(API + '?t=' + Date.now(), {cache:'no-store'}); if (!response.ok) throw new Error('HTTP ' + response.status);
      var payload = await response.json(); paint(payload, payload.ok ? (open ? 'LIVE' : 'DELAYED') : 'DELAYED');
    } catch (error) { paint(snapshot(), 'OFFLINE'); }
    timer = setTimeout(poll, page === 'trades' ? (open ? 5000 : 10000) : 10000);
  }

  function initWidgetTabs() {
    document.querySelectorAll('[data-widget-tabs]').forEach(function (group) {
      var buttons = Array.prototype.slice.call(group.querySelectorAll('button[data-widget-tab]'));
      var panels = Array.prototype.slice.call(document.querySelectorAll('[data-widget-panel]'));
      buttons.forEach(function (button) { button.addEventListener('click', function () {
        var target = button.getAttribute('data-widget-tab');
        buttons.forEach(function (item) { item.classList.toggle('active', item === button); });
        panels.forEach(function (panel) { if (panel.getAttribute('data-widget-group') === group.getAttribute('data-widget-tabs')) panel.hidden = panel.getAttribute('data-widget-panel') !== target; });
      }); });
    });
  }

  function init() {
    tooltip = initTooltips();
    initTables(); initFilters(); initDisclosures(); initHeatmap(); initLegends(); initRanges(); initPortfolioRanges();
    initCrosshairs(); initCalendar(); initReveal(); initChartDraw(); initStickySubnav(); initSubnavHighlight(); initSearch(); initWidgetTabs();
    var cached = snapshot(); paint(cached, cached.ok ? (marketOpen() ? 'LIVE' : 'DELAYED') : 'OFFLINE'); poll();
  }

  function initDisclosures() {
    document.querySelectorAll('details.disclosure').forEach(function (detail) {
      function sync() { detail.setAttribute('data-open', detail.open ? 'true' : 'false'); }
      detail.addEventListener('toggle', sync); sync();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, {once:true}); else init();
})();
