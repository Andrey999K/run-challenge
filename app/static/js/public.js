/* Public stats page: fetch /api/stats, render table, sorting, filtering,
   auto-refresh every 45s. Vanilla JS only. */
(function () {
  var state = { data: null, search: '', teamFilter: null, sort: 'total', sortDay: null, dir: 'desc' };

  function fmt(v) {
    if (v === null || v === undefined) return '';
    var s = (Math.round(v * 100) / 100).toString().replace('.', ',');
    return s;
  }
  function fmtDay(iso) { return iso.slice(8, 10) + '/' + iso.slice(5, 7); }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function teamClass(name) {
    var n = (name || '').toLowerCase();
    if (n.indexOf('ж') === 0 || n.indexOf('yellow') >= 0) return 'team-yellow';
    if (n.indexOf('ч') === 0 || n.indexOf('black') >= 0) return 'team-black';
    return '';
  }

  function filtered() {
    var d = state.data;
    var rows = d.participants.filter(function (r) {
      if (state.teamFilter && String(r.team_id) !== state.teamFilter) return false;
      if (state.search && r.name.toLowerCase().indexOf(state.search) < 0) return false;
      return true;
    });
    var key = state.sort === 'name' ? 'name' :
      (state.sort === 'day' && state.sortDay ? ['days', state.sortDay] : 'total');
    rows.sort(function (a, b) {
      var va, vb;
      if (key === 'name') { va = a.name; vb = b.name; return state.dir === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va); }
      if (Array.isArray(key)) { va = a.days[key[1]]; vb = b.days[key[1]]; }
      else { va = a[key]; vb = b[key]; }
      va = (va === null || va === undefined) ? -1 : va;
      vb = (vb === null || vb === undefined) ? -1 : vb;
      return state.dir === 'asc' ? va - vb : vb - va;
    });
    return rows;
  }

  function renderSummary() {
    var d = state.data;
    document.getElementById('challenge-name').textContent = d.challenge.name;
    document.getElementById('challenge-period').textContent =
      fmtDay(d.challenge.start) + ' — ' + fmtDay(d.challenge.end);
    document.getElementById('summary-facts').innerHTML =
      '<div>Осталось дней: <b>' + d.days_left + '</b></div>' +
      '<div>Лидер: <b>' + (d.leader || '—') + '</b>' +
      (d.diff_km ? ' (+' + fmt(d.diff_km) + ' км)' : '') + '</div>' +
      '<div class="muted small">Обновлено: ' + new Date(d.generated_at).toLocaleTimeString('ru-RU') + '</div>';

    var cards = d.teams.map(function (t) {
      return '<div class="team-card" style="border-left-color:' + t.color + '">' +
        '<h3>' + t.name + ' <span class="rank-badge">#' + t.rank + '</span></h3>' +
        '<div class="big">' + fmt(t.total_km) + ' км</div>' +
        '<div class="muted small">сегодня: ' + fmt(t.today_km) + ' км · участников: ' +
        t.members + ' · отчитались: ' + t.reported_today + ' · ср.: ' + fmt(t.avg_km) + ' км</div></div>';
    }).join('');
    document.getElementById('team-cards').innerHTML = cards;

    var total = d.teams.reduce(function (s, t) { return s + t.total_km; }, 0) || 1;
    document.getElementById('team-progress').innerHTML = d.teams.map(function (t) {
      return '<div class="progress-seg" style="width:' + (t.total_km / total * 100) + '%;background:' + t.color + '"></div>';
    }).join('');
  }

  function renderTable() {
    var d = state.data;
    var thead = '<th>Участник</th><th>Команда</th><th>Всего</th>' +
      d.days.map(function (day) {
        var cls = day === d.today ? ' class="today-col"' : '';
        return '<th' + cls + '>' + fmtDay(day) + '</th>';
      }).join('');
    document.getElementById('thead-row').innerHTML = thead;

    var rows = filtered();
    var html = rows.map(function (r) {
      var cells = d.days.map(function (day) {
        var v = r.days[day];
        var cls = day === d.today ? ' class="today"' : '';
        return '<td' + cls + '>' + (v === null || v === undefined ? '' : fmt(v)) + '</td>';
      }).join('');
      var nameHtml = r.tg_link
        ? '<a class="tg-link" href="' + r.tg_link + '" target="_blank" rel="noopener">' + esc(r.name) + '</a>'
        : esc(r.name);
      return '<tr class="' + teamClass(r.team) + '"><td>' + nameHtml + '</td>' +
        '<td><span class="team-dot" style="background:' + r.team_color + '"></span>' + r.team + '</td>' +
        '<td class="total">' + (r.total === null ? '' : fmt(r.total)) + '</td>' + cells + '</tr>';
    }).join('');
    var foot = '';
    if (rows.length) foot = totalsRowsHtml(rows);
    document.getElementById('tbody').innerHTML = html + foot ||
      '<tr><td colspan="99" class="muted">Ничего не найдено</td></tr>';
    fixStickyOffset();
  }

  function totalRowHtml(label, color, list) {
    var dayTotals = state.data;
    var sum = list.reduce(function (s, r) { return s + (r.total || 0); }, 0);
    var cells = dayTotals.days.map(function (day) {
      var has = list.some(function (r) { return r.days[day] !== null && r.days[day] !== undefined; });
      var cls = day === dayTotals.today ? ' class="today"' : '';
      if (!has) return '<td' + cls + '></td>';
      var v = list.reduce(function (s, r) { return s + (r.days[day] || 0); }, 0);
      return '<td' + cls + '>' + fmt(v) + '</td>';
    }).join('');
    var name = '<span class="team-dot" style="background:' + (color || '#888') + '"></span>' + esc(label);
    return '<tr class="total-row"><td>' + name + '</td><td></td>' +
      '<td class="total">' + fmt(sum) + '</td>' + cells + '</tr>';
  }

  function totalsRowsHtml(rows) {
    var d = state.data;
    if (state.teamFilter) {
      var t = d.teams.filter(function (t) { return String(t.id) === String(state.teamFilter); })[0];
      return totalRowHtml('Всего', t && t.color, rows);
    }
    // no team filter: one "Всего" row per team, so each team's daily
    // contribution is visible
    return d.teams.map(function (t) {
      var list = rows.filter(function (r) { return r.team_id === t.id; });
      return totalRowHtml('Всего: ' + t.name, t.color, list);
    }).join('');
  }

  // keep the sticky "Ком" column aligned with the actual first-column width
  function fixStickyOffset() {
    var td = document.querySelector('#tbody tr td');
    if (td) {
      document.documentElement.style.setProperty(
        '--col1w', Math.ceil(td.getBoundingClientRect().width) + 'px');
    }
  }

  function renderControls() {
    var d = state.data;
    var teams = {};
    d.participants.forEach(function (r) { teams[r.team_id] = r.team; });
    var chips = '<span class="chip' + (state.teamFilter === null ? ' active' : '') + '" data-team="">Все</span>' +
      Object.keys(teams).map(function (id) {
        return '<span class="chip' + (String(state.teamFilter) === String(id) ? ' active' : '') +
          '" data-team="' + id + '">' + teams[id] + '</span>';
      }).join('');
    document.getElementById('team-filters').innerHTML = chips;
    document.querySelectorAll('#team-filters .chip').forEach(function (c) {
      c.addEventListener('click', function () {
        state.teamFilter = c.dataset.team || null;
        render();
      });
    });
    var sel = document.getElementById('sort-day');
    sel.innerHTML = d.days.map(function (day) {
      return '<option value="' + day + '">' + fmtDay(day) + '</option>';
    }).join('');
    sel.value = state.sortDay || d.days[d.days.length - 1];
  }

  function render() { renderSummary(); renderControls(); renderTable(); }

  function load() {
    fetch('/api/stats').then(function (r) { return r.json(); }).then(function (d) {
      state.data = d;
      document.getElementById('stale-warning').classList.toggle('hidden',
        !(d.last_sync_at && (Date.now() - new Date(d.last_sync_at).getTime()) > 15 * 60 * 1000));
      render();
    }).catch(function () {
      document.getElementById('stale-warning').classList.remove('hidden');
    });
  }

  document.getElementById('search').addEventListener('input', function (e) {
    state.search = e.target.value.trim().toLowerCase(); renderTable();
  });
  document.getElementById('sort-by').addEventListener('change', function (e) {
    state.sort = e.target.value;
    document.getElementById('sort-day').classList.toggle('hidden', state.sort !== 'day');
    renderTable();
  });
  document.getElementById('sort-day').addEventListener('change', function (e) {
    state.sortDay = e.target.value; renderTable();
  });
  document.getElementById('sort-dir').addEventListener('change', function (e) {
    state.dir = e.target.value; renderTable();
  });

  load();
  setInterval(load, 45000);
})();