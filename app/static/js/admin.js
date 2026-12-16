/* Admin dashboard JS: status bar, sync buttons, editable results table. */
(function () {
  function csrf() {
    var c = document.cookie.split('; ').find(function (x) { return x.indexOf('rc_csrf=') === 0; });
    return c ? c.split('=')[1] : '';
  }
  function api(url, opts) {
    opts = opts || {};
    opts.headers = Object.assign({'Content-Type': 'application/json', 'X-CSRF-Token': csrf()}, opts.headers || {});
    return fetch(url, opts).then(function (r) {
      if (!r.ok) return r.json().then(function (j) { throw new Error(j.detail || 'Ошибка'); });
      return r.json();
    });
  }
  function fmt(v) { return v === null || v === undefined ? '' : (Math.round(v * 100) / 100).toString().replace('.', ','); }
  function fmtDay(iso) { return iso.slice(8, 10) + '/' + iso.slice(5, 7); }

  // ---------------------------------------------------------------- status
  function loadStatus() {
    api('/admin/api/status').then(function (s) {
      var conn = s.demo ? '<span class="badge">ДЕМО</span>' :
        s.connected === true ? '<span class="status-ok">Telegram: подключено</span>' :
          s.connected === false ? '<span class="status-err">Telegram: ошибка</span>' :
            '<span class="status-warn">Telegram: не подключён</span>';
      var el = document.getElementById('status-bar');
      el.innerHTML = conn +
        ' · авто-синхронизация: ' + (s.paused ? '<span class="status-warn">приостановлена</span>' : '<span class="status-ok">включена</span>') +
        ' · последняя: ' + (s.last_sync_at ? new Date(s.last_sync_at).toLocaleString('ru-RU') : '—') +
        ' · следующая: ' + (s.next_sync_at ? new Date(s.next_sync_at).toLocaleTimeString('ru-RU') : '—') +
        ' · участников: ' + s.counts.participants +
        ' · сообщений: ' + s.counts.messages +
        ' · нераспознано: <a href="/admin/errors">' + s.counts.unparsed + '</a>' +
        ' · БД: ' + (s.db_size / 1024).toFixed(0) + ' КБ' +
        ' · v' + s.version +
        (s.worker_error ? ' · <span class="status-err">' + s.worker_error + '</span>' : '');
      document.getElementById('toggle-pause').textContent = s.paused ? 'Возобновить' : 'Приостановить';
    }).catch(function () {});
  }

  // -------------------------------------------------------------- sync btns
  function doSync(scope, extra) {
    var body = Object.assign({scope: scope}, extra || {});
    api('/admin/api/sync', {method: 'POST', body: JSON.stringify(body)})
      .then(function () { alert('Синхронизация поставлена в очередь'); setTimeout(loadStatus, 2000); })
      .catch(function (e) { alert(e.message); });
  }
  document.getElementById('sync-today').onclick = function () { doSync('today'); };
  document.getElementById('sync-yesterday').onclick = function () { doSync('yesterday'); };
  document.getElementById('sync-date-go').onclick = function () {
    doSync('date', {date: document.getElementById('sync-date').value});
  };
  document.getElementById('sync-period').onclick = function () {
    doSync('period', {date: document.getElementById('sync-from').value, date_to: document.getElementById('sync-to').value});
  };
  document.getElementById('sync-all').onclick = function () { doSync('all'); };
  document.getElementById('toggle-pause').onclick = function () {
    var paused = this.textContent.trim() === 'Приостановить';
    api('/admin/api/pause', {method: 'POST', body: JSON.stringify({paused: paused})})
      .then(loadStatus).catch(function (e) { alert(e.message); });
  };

  // ------------------------------------------------------------------ table
  var stats = null;
  function manualSet(p, day) { return (p.manual_dates || []).indexOf(day) >= 0; }

  function render() {
    var thead = '<th>Участник</th><th>Всего</th>' + stats.days.map(function (d) {
      return '<th' + (d === stats.today ? ' class="today-col"' : '') + '>' + fmtDay(d) + '</th>';
    }).join('');
    document.getElementById('admin-thead').innerHTML = thead;
    var html = stats.participants.map(function (p) {
      var cells = stats.days.map(function (day) {
        var v = p.days[day];
        var flag = manualSet(p, day) ? '<span class="manual-flag" title="Ручное значение">✎</span>' : '';
        return '<td data-p="' + p.id + '" data-day="' + day + '" style="cursor:pointer">' +
          (v === null || v === undefined ? '' : fmt(v)) + flag + '</td>';
      }).join('');
      return '<tr><td>' + p.name + ' <span class="muted small">(' + p.team + ')</span></td>' +
        '<td class="total">' + fmt(p.total) + '</td>' + cells + '</tr>';
    }).join('');
    document.getElementById('admin-tbody').innerHTML = html;
    document.querySelectorAll('#admin-tbody td[data-p]').forEach(function (td) {
      td.onclick = function () { openCellModal(td.dataset.p, td.dataset.day); };
    });
  }

  function openCellModal(pid, day) {
    var root = document.getElementById('modal-root');
    root.innerHTML = '<div class="modal-backdrop"><div class="modal">' +
      '<h3>Ячейка ' + fmtDay(day) + '</h3>' +
      '<label>Дистанция, км <input type="number" step="0.01" min="0" id="m-km"></label>' +
      '<label>Причина <input type="text" id="m-reason"></label>' +
      '<div class="table-controls">' +
      '<button class="btn" id="m-set">Установить</button>' +
      '<button class="btn secondary" id="m-zero">Ноль</button>' +
      '<button class="btn secondary" id="m-clear">Очистить</button>' +
      '<button class="btn secondary" id="m-reset">Авто</button>' +
      '<button class="btn danger" id="m-close">Закрыть</button></div></div></div>';
    var close = function () { root.innerHTML = ''; };
    document.getElementById('m-close').onclick = close;
    var send = function (action, km) {
      api('/admin/api/cell', {method: 'POST', body: JSON.stringify({
        participant_id: parseInt(pid), result_date: day, action: action,
        distance_km: km, reason: document.getElementById('m-reason').value})})
        .then(function () { close(); reload(); })
        .catch(function (e) { alert(e.message); });
    };
    document.getElementById('m-set').onclick = function () {
      var v = parseFloat(document.getElementById('m-km').value.replace(',', '.'));
      if (isNaN(v) || v < 0) return alert('Некорректная дистанция');
      send('set', v);
    };
    document.getElementById('m-zero').onclick = function () { send('set', 0); };
    document.getElementById('m-clear').onclick = function () { send('clear'); };
    document.getElementById('m-reset').onclick = function () { send('reset'); };
  }

  function reload() {
    fetch('/api/stats').then(function (r) { return r.json(); }).then(function (d) {
      stats = d; render();
    });
  }
  loadStatus(); reload();
  setInterval(function () { loadStatus(); reload(); }, 45000);
})();