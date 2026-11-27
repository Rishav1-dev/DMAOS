/* Agent Board dashboard: Diffs page (task -> files -> diff). MIT License. */
(function () {
  'use strict';
  var L = window.BoardLib, esc = L.esc;
  var $ = function (id) { return document.getElementById(id); };
  var idx = null, cache = {}, shown = {}, sel = parseHash(), loading = {};
  var MAX_LINES = 4000;

  function set(id, html) { if (shown[id] !== html) { shown[id] = html; $(id).innerHTML = html; } }

  function parseHash() {
    var h = '';
    try { h = decodeURIComponent(location.hash.replace(/^#/, '')); } catch (e) { h = ''; }
    var i = h.indexOf('|');
    return i < 0 ? { task: h, file: '' } : { task: h.slice(0, i), file: h.slice(i + 1) };
  }
  function setHash(task, file) { location.hash = encodeURIComponent(task + (file ? '|' + file : '')); }
  function sigOf(t) { return t.files.map(function (f) { return f.path + ':' + f.at; }).join(','); }
  function curTask() { return idx && idx.tasks.filter(function (t) { return t.id === sel.task; })[0]; }

  function renderTasks() {
    if (!idx) return '<p class="note">Loading...</p>';
    if (!idx.tasks.length) return '<p class="note">No tasks yet.</p>';
    var list = idx.tasks.map(function (t) {
      var real = t.files.filter(function (f) { return f.kind !== 'undeclared'; });
      var meta = real.length ? '<span class="plus">+' + t.added + '</span> <span class="minus">-' + t.removed + '</span> &middot; ' +
        real.length + ' file' + (real.length === 1 ? '' : 's') : 'no diff yet';
      return '<div class="item' + (t.id === sel.task ? ' sel' : '') + '" data-task="' + esc(t.id) + '">' +
        '<span class="av">' + (t.owner ? L.avatarSVG(t.owner, { size: 32, uid: 'd' + t.id }) : '') + '</span>' +
        '<div class="grow"><div class="t">' + esc(t.id) + ' &middot; ' + esc(t.title) + '</div><div class="m">' + meta + '</div></div></div>';
    }).join('');
    var out = idx.outside || [];
    if (out.length) {
      list += '<div class="outside"><h2>Changed outside any task</h2><p class="note">No task declared these files. Check who changed them.</p>' +
        out.map(function (o) {
          return '<div class="item"><div class="grow"><div class="path">' + esc(o.path) + '</div><div class="m">' +
            L.clock(o.at, idx.tz_minutes) + ' &middot; while ' + esc(o['while'].join(', ')) + ' ran</div></div></div>';
        }).join('') + '</div>';
    }
    return list;
  }

  function fileRow(f, i) {
    return '<div class="item' + (f.path === sel.file ? ' sel' : '') + '" data-file="' + i + '"><div class="grow">' +
      '<div class="path">' + esc(f.path) + '</div><div class="m"><span class="kind ' + esc(f.kind) + '">' + esc(f.kind) + '</span>' +
      (f.kind === 'modified' || f.kind === 'added' || f.kind === 'deleted'
        ? ' <span class="plus">+' + f.added + '</span> <span class="minus">-' + f.removed + '</span>' : '') + '</div></div></div>';
  }

  function renderFiles() {
    var t = curTask();
    if (!t) return '<p class="note">Pick a task on the left.</p>';
    if (!t.files.length) return '<p class="note">No diff recorded for ' + esc(t.id) + ' yet. The board stores it when the agent runs <code>board submit</code> or <code>board done</code>.</p>';
    return t.files.map(function (f, i) { return fileRow(f, i); }).join('');
  }

  function renderViewer() {
    var t = curTask();
    if (!t || !sel.file) return '<p class="note">Pick a file to see the diff the board recorded.</p>';
    var entry = cache[t.id];
    if (!entry) return '<p class="note">Loading the diff...</p>';
    var f = entry.data.files.filter(function (x) { return x.path === sel.file; })[0];
    if (!f) return '<p class="note">No diff stored for that file.</p>';
    var head = '<div class="vhead"><span class="path">' + esc(f.path) + '</span><span class="kind ' + esc(f.kind) + '">' + esc(f.kind) +
      '</span><span class="plus">+' + f.added + '</span><span class="minus">-' + f.removed + '</span></div>';
    var lines = L.parseDiff(f.diff);
    if (f.kind === 'undeclared' || f.kind === 'withheld' || f.kind === 'binary') {
      return head + '<p class="note">' + esc(f.diff) + '</p>';
    }
    var rows = lines.slice(0, MAX_LINES).map(function (ln) {
      if (ln.type === 'hunk' || ln.type === 'meta') {
        return '<tr class="' + ln.type + '"><td colspan="3">' + esc(ln.text) + '</td></tr>';
      }
      var sign = ln.type === 'add' ? '+' : ln.type === 'del' ? '-' : ' ';
      return '<tr class="' + ln.type + '"><td class="ln">' + (ln.oldNo != null ? ln.oldNo : '') + '</td><td class="ln">' +
        (ln.newNo != null ? ln.newNo : '') + '</td><td>' + sign + esc(ln.text) + '</td></tr>';
    }).join('');
    var more = lines.length > MAX_LINES ? '<p class="note">... ' + (lines.length - MAX_LINES) + ' more lines not shown.</p>' : '';
    return head + '<table class="code">' + rows + '</table>' + more;
  }

  function render() {
    set('tasks', renderTasks());
    set('files', renderFiles());
    set('viewer', renderViewer());
  }

  function ensureLoaded() {
    var t = curTask();
    if (!t || !t.files.length) return;
    var sig = sigOf(t), entry = cache[t.id];
    if ((entry && entry.sig === sig) || loading[t.id] === sig) return;
    loading[t.id] = sig;
    L.getJSON('diff', t.id).then(function (data) {
      cache[t.id] = { sig: sig, data: data };
      loading[t.id] = null;
      render();
    }).catch(function () { loading[t.id] = null; });
  }

  function refresh() {
    L.getJSON('diffs').then(function (d) {
      idx = d;
      $('dot').className = 'dot ok';
      $('stamp').textContent = L.FILE_MODE ? 'from disk - updates when a board command runs' : 'live';
      render();
      ensureLoaded();
    }).catch(function () {
      $('dot').className = 'dot bad';
      $('stamp').textContent = L.FILE_MODE ? 'no data yet - run any board command' : 'cannot reach the board server';
    });
  }

  document.addEventListener('click', function (e) {
    var t = e.target.closest('[data-task]');
    if (t) { setHash(t.getAttribute('data-task'), ''); return; }
    var f = e.target.closest('[data-file]');
    var cur = curTask();
    if (f && cur) { setHash(cur.id, cur.files[parseInt(f.getAttribute('data-file'), 10)].path); }
  });
  window.addEventListener('hashchange', function () { sel = parseHash(); render(); ensureLoaded(); });

  refresh();
  setInterval(refresh, L.FILE_MODE ? 5000 : 3000);
})();
