/* Agent Board dashboard: Board page. MIT License. */
(function () {
  'use strict';
  var L = window.BoardLib, esc = L.esc;
  var $ = function (id) { return document.getElementById(id); };
  var shown = {}, openIds = {}, state = null, skew = 0, fetchedAt = 0;

  var COLS = [
    { title: 'Waiting', hint: 'needs another task', states: ['WAITING', 'PROPOSED'] },
    { title: 'Ready', hint: 'free to take', states: ['READY'] },
    { title: 'Incomplete', hint: 'agent went quiet', states: ['INCOMPLETE'], hot: true },
    { title: 'In progress', hint: '', states: ['IN PROGRESS'] },
    { title: 'Written', hint: 'waits for another task to pass', states: ['WRITTEN, WAITING'] },
    { title: 'Review', hint: 'test, then push', states: ['IN REVIEW', 'TESTING', 'PASSED'] },
    { title: 'Done', hint: 'tested and pushed', states: ['DONE'] }
  ];
  var STATE_COLOR = { 'INCOMPLETE': '#ff6b6b', 'IN PROGRESS': '#6ea8ff', 'TESTING': '#b794f6', 'IN REVIEW': '#f08bd8',
    'PASSED': '#35d0c5', 'WRITTEN, WAITING': '#e0c36a', 'READY': '#3ddc97', 'WAITING': '#ffb454', 'PROPOSED': '#93a0c4', 'DONE': '#5f8f78' };

  function set(id, html) { if (shown[id] !== html) { shown[id] = html; $(id).innerHTML = html; } }
  function nowSec() { return Date.now() / 1000 + skew; }
  function cls(st) { return 'st-' + String(st).toLowerCase().replace(/[ ,]+/g, '-'); }
  function av(name, size, status) { return L.avatarSVG(name, { size: size, status: status }); }
  function trunc(s, n) { s = String(s); return s.length > n ? s.slice(0, n - 1) + '\u2026' : s; }
  function known(st) { return COLS.some(function (c) { return c.states.indexOf(st) >= 0; }); }

  function statusText(a) {
    switch (a.status) {
      case 'working': return 'working on ' + a.task;
      case 'testing': return 'testing ' + a.task;
      case 'pushing': return 'pushing ' + a.task;
      case 'stuck': return 'quiet - ' + a.task + ' will reopen';
      case 'away': return 'away';
      default: return 'idle - ready for work';
    }
  }

  function agentCard(a, kids) {
    var task = a.task ? '<span class="chip">' + esc(a.task) + ' &middot; ' + esc(a.task_title) + '</span>' : '';
    var role = a.parent ? 'sub-agent of ' + esc(a.parent) : 'agent';
    var seen = a.last_seen ? L.ago(nowSec() - a.last_seen) : 'never';
    var html = '<div class="agent st-' + a.status + '"><div class="av">' + av(a.name, 72, a.status) + '</div>' +
      '<div class="who"><b>' + esc(a.name) + '</b><span class="role">' + role + '</span>' +
      '<span class="stat">' + esc(statusText(a)) + '</span>' + task + '<small>last seen ' + seen + '</small></div>';
    if (kids.length) {
      html += '<div class="kids">' + kids.map(function (k) {
        return '<div class="kid"><span class="av">' + av(k.name, 36, k.status) + '</span><span><b>' + esc(k.name) +
          '</b> &middot; ' + esc(statusText(k)) + '</span></div>';
      }).join('') + '</div>';
    }
    return html + '</div>';
  }

  function renderAgents(s) {
    if (!s.agents.length) {
      return '<div class="empty">No agent has used the board yet. Agents show up here after their first board command.</div>';
    }
    var byName = {};
    s.agents.forEach(function (a) { byName[a.name] = a; });
    return s.agents.filter(function (a) { return !a.parent || !byName[a.parent]; }).map(function (a) {
      return agentCard(a, s.agents.filter(function (k) { return k.parent === a.name; }));
    }).join('');
  }

  function taskCard(t, s) {
    var who = '';
    if (t.owner) who += '<span class="who">' + av(t.owner, 22) + esc(t.owner) + '</span>';
    if (t.reviewer) who += '<span class="who">' + av(t.reviewer, 22) + 'tests: ' + esc(t.reviewer) + '</span>';
    if (t.state === 'INCOMPLETE' && t.prev_owner) who += '<span class="who">' + av(t.prev_owner, 22) + 'left by ' + esc(t.prev_owner) + '</span>';
    var dep = !t.needs.length ? '<span class="pill ok">independent</span>' : t.needs.map(function (n) {
      var open = t.needs_open.indexOf(n) >= 0;
      return '<span class="pill ' + (open ? 'warn' : 'ok') + '">' + (open ? 'needs ' : 'after ') + esc(n) + '</span>';
    }).join('');
    var bar = '';
    if (t.status === 'claimed' && t.last_activity) {
      var idle = Math.max(0, nowSec() - t.last_activity), limit = s.inactive_minutes * 60, p = Math.min(1, idle / limit);
      var color = p < 0.5 ? 'var(--ok)' : p < 0.85 ? 'var(--warn)' : 'var(--bad)';
      bar = '<div class="bar"><i style="width:' + Math.round(p * 100) + '%;background:' + color + '"></i></div>' +
        '<div class="sub">quiet ' + L.fmtDur(idle) + ' of ' + s.inactive_minutes + ' min</div>';
    }
    var files = t.files.length ? '<div class="files">' + t.files.slice(0, 2).map(esc).join(', ') +
      (t.files.length > 2 ? ' +' + (t.files.length - 2) : '') + '</div>' : '';
    var diff = t.diff ? '<a class="diffchip" href="diffs.html#' + encodeURIComponent(t.id) + '">+' + t.diff.added + ' -' +
      t.diff.removed + ' &middot; ' + t.diff.files + ' file' + (t.diff.files === 1 ? '' : 's') + '</a>' : '';
    var detail = '';
    if (openIds[t.id]) {
      detail = '<div class="detail">' +
        (t.note ? '<div><span>note</span> ' + esc(t.note) + '</div>' : '') +
        (t.result ? '<div><span>result</span> ' + esc(t.result) + '</div>' : '') +
        (t.how ? '<div><span>how to test</span> ' + esc(t.how) + '</div>' : '') +
        (t.files.length ? '<div><span>files</span> ' + esc(t.files.join(', ')) + '</div>' : '') +
        (t.partial.length ? '<div><span>left unfinished</span> ' + esc(t.partial.join(', ')) + '</div>' : '') +
        (t.blocks.length ? '<div><span>unblocks</span> ' + esc(t.blocks.join(', ')) + '</div>' : '') + '</div>';
    }
    return '<div class="task ' + cls(t.state) + '" data-id="' + esc(t.id) + '">' +
      '<div class="row"><b>' + esc(t.id) + '</b><span class="badge">' + esc(t.state) + '</span>' +
        (t.again ? '<span class="badge">' + esc(t.again) + '</span>' : '') + '</div>' +
      '<div class="title">' + esc(t.title) + '</div>' + who + '<div>' + dep + '</div>' + files + diff + bar + detail + '</div>';
  }

  function renderBoard(s) {
    return COLS.map(function (c, i) {
      var list = s.tasks.filter(function (t) {
        return c.states.indexOf(t.state) >= 0 || (i === 0 && !known(t.state));
      });
      var body = list.length ? list.map(function (t) { return taskCard(t, s); }).join('') : '<div class="sub">none</div>';
      return '<div class="col' + (c.hot && list.length ? ' hot' : '') + '"><h3>' + c.title + ' <small>' + list.length +
        (c.hint ? ' &middot; ' + c.hint : '') + '</small></h3>' + body + '</div>';
    }).join('');
  }

  function renderGraph(s) {
    if (!s.tasks.length) return '<div class="empty">No tasks yet.</div>';
    var g = L.layoutGraph(s.tasks);
    var svg = '<svg width="' + g.width + '" height="' + g.height + '" viewBox="0 0 ' + g.width + ' ' + g.height + '">' +
      '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">' +
      '<path d="M0 0L10 5L0 10z" fill="#93a0c4"/></marker></defs>';
    g.edges.forEach(function (e) {
      var x1 = e.a.x + g.W, y1 = e.a.y + g.H / 2, x2 = e.b.x, y2 = e.b.y + g.H / 2, mx = (x1 + x2) / 2;
      svg += '<path d="M' + x1 + ' ' + y1 + ' C' + mx + ' ' + y1 + ',' + mx + ' ' + y2 + ',' + x2 + ' ' + y2 +
        '" fill="none" stroke="#93a0c4" stroke-opacity=".7" stroke-width="1.6" marker-end="url(#arr)"/>';
    });
    g.nodes.forEach(function (n) {
      var t = n.t, c = STATE_COLOR[t.state] || '#93a0c4';
      svg += '<g><rect x="' + n.x + '" y="' + n.y + '" width="' + n.w + '" height="' + n.h + '" rx="10" style="fill:var(--panel2)" stroke="' + c + '" stroke-width="1.6"/>' +
        '<rect x="' + n.x + '" y="' + (n.y + 8) + '" width="5" height="' + (n.h - 16) + '" rx="2" fill="' + c + '"/>' +
        '<text class="gid" x="' + (n.x + 16) + '" y="' + (n.y + 23) + '">' + esc(t.id) + '</text>' +
        '<text x="' + (n.x + 16) + '" y="' + (n.y + 42) + '">' + esc(trunc(t.title, 19)) + '</text>';
      var who = t.owner || t.reviewer || t.prev_owner;
      if (who) svg += L.avatarSVG(who, { size: 26, x: n.x + n.w - 34, y: n.y + 6, uid: 'g' + t.id });
      svg += '<title>' + esc(t.id + ' ' + t.title + ' - ' + t.state) + '</title></g>';
    });
    return svg + '</svg>';
  }

  function render() {
    var s = state;
    if (!s) return;
    if (s.project) {  // several projects: name the active one (nothing else on the page changes)
      document.title = 'DMAOS: ' + s.project;
      var brand = document.querySelector('.brand');
      if (brand) brand.innerHTML = '<span class="logo">&#9670;</span> DMAOS: ' + esc(s.project);
    }
    var inc = s.tasks.filter(function (t) { return t.state === 'INCOMPLETE'; });
    var gone = L.stopped(s);
    set('banner', (gone ? '<div class="banner"><b>' + esc(gone) + '</b></div>' : '') + (inc.length ? '<div class="banner"><b>' + inc.length + ' task' + (inc.length > 1 ? 's' : '') +
      ' reopened</b> because the agent went quiet for ' + s.inactive_minutes + ' minutes: ' +
      inc.map(function (t) { return esc(t.id) + ' (left by ' + esc(t.prev_owner || '?') + ')'; }).join(', ') +
      '. Another agent can take over.</div>' : ''));
    set('audit', L.auditPanel(s.audit));
    set('agents', renderAgents(s));
    set('summary', Object.keys(s.counts).map(function (k) {
      return '<span class="pill ' + (k === 'INCOMPLETE' ? 'warn' : '') + '">' + s.counts[k] + ' ' + esc(k.toLowerCase()) + '</span>';
    }).join('') || '<span class="pill">no tasks yet</span>');
    set('board', renderBoard(s));
    set('graph', renderGraph(s));
    set('locks', s.locks.length ? s.locks.map(function (l) {
      return '<span class="pill warn">' + esc(l.name) + ' &rarr; ' + esc(l.holder) + '</span>';
    }).join('') : '<span class="sub">none held</span>');
    set('feed', s.events.map(function (e) {
      return '<li class="k-' + esc(e.kind) + '"><time>' + L.clock(e.ts, s.tz_minutes) + '</time>' + esc(e.text) + '</li>';
    }).join('') || '<li>nothing yet</li>');
    var age = L.ago(Date.now() / 1000 - fetchedAt);
    $('stamp').textContent = L.FILE_MODE
      ? 'from disk - data written ' + L.ago(Date.now() / 1000 - s.now) + ' (updates when a board command runs)'
      : (gone ? 'the board does not answer' : 'live - updated ' + age);
  }

  /* Owner notifications: Windows popups from this tab (it must stay open; minimized is fine). */
  var lastAudit = null, lastId = null, wasGone = null, lastProject, canNotify = !L.FILE_MODE && typeof Notification !== 'undefined';
  function notifyOn() {
    try { return canNotify && localStorage.dmaosNotify === '1' && Notification.permission === 'granted'; } catch (e) { return false; }
  }
  function notifyLabel() {
    var b = $('notify');
    if (!canNotify) return;
    b.hidden = false;
    b.textContent = '\uD83D\uDD14 ' + (Notification.permission === 'denied' ? 'Notifications blocked' : 'Notify me: ' + (notifyOn() ? 'on' : 'off'));
    b.className = 'pill' + (notifyOn() ? ' ok' : '');
  }
  function notify(s) {
    if (s.project !== lastProject) { lastProject = s.project; lastId = null; lastAudit = null; }  // a switch: the other board's ids are not new
    var gone = L.stopped(s);
    if (gone && wasGone === '' && notifyOn()) new Notification('DMAOS: the board has stopped', { body: gone, tag: 'dmaos-stopped' });
    wasGone = gone;
    var r = L.notices(s.events, lastId, s.project);  // every tick, so turning it on never floods old events
    lastId = r.lastId;
    var news = r.items.concat(L.auditNotices(lastAudit, s.audit, s.project));
    lastAudit = s.audit;
    if (!notifyOn() || !(document.hidden || !document.hasFocus())) return;  // looking at the page: the feed shows it
    news.forEach(function (it) {
      var n = new Notification(it.title, { body: it.body, tag: it.tag });
      n.onclick = function () { window.focus(); n.close(); };
    });
  }
  $('notify').addEventListener('click', function () {
    if (notifyOn()) { localStorage.dmaosNotify = '0'; notifyLabel(); return; }
    Notification.requestPermission().then(function (p) {
      if (p === 'granted') localStorage.dmaosNotify = '1';
      notifyLabel();
    });
  });
  notifyLabel();

  // An alarm while the board is locked, only if the owner switches it on: browsers allow sound only after a click.
  // The browser makes the two tones itself, so there is no sound file.
  var Sound = L.FILE_MODE ? null : window.AudioContext || window.webkitAudioContext, sound = null, siren = null, locked = false;
  function ring(secs) { // no secs: until hush()
    hush();
    var tone = sound.createOscillator(), swing = sound.createOscillator(), depth = sound.createGain(), loud = sound.createGain();
    tone.type = swing.type = 'square'; tone.frequency.value = 760; swing.frequency.value = 1.6; depth.gain.value = 170; loud.gain.value = 0.12;
    swing.connect(depth); depth.connect(tone.frequency); tone.connect(loud); loud.connect(sound.destination);
    tone.start(); swing.start(); siren = [tone, swing];
    if (secs) siren.forEach(function (x) { x.stop(sound.currentTime + secs); });
  }
  function hush() { if (siren) siren.forEach(function (x) { x.stop(); }); siren = null; }
  $('sound').hidden = !Sound;
  $('sound').addEventListener('click', function () {
    if (sound) { hush(); sound.close(); sound = null; } else { sound = new Sound(); ring(locked ? 0 : 0.6); } // a short try, so you know how it sounds
    $('sound').textContent = 'Alarm sound: ' + (sound ? 'on' : 'off');
  });
  function lock(m) {
    var html = L.lockScreen(m), on = !!html;
    if ($('lock').innerHTML !== html || $('lock').hidden === on) { $('lock').innerHTML = html; $('lock').hidden = !on; }
    if (sound && on !== locked) { if (on) ring(); else hush(); }
    locked = on;
  }

  function tick() {
    L.getJSON('state').then(function (s) {
      state = s;
      lock(s.meltdown);
      try { notify(s); } catch (e) { /* a browser that refuses popups must not stop the page */ }
      fetchedAt = Date.now() / 1000;
      skew = L.FILE_MODE ? 0 : s.now - Date.now() / 1000;
      $('dot').className = L.stopped(s) ? 'dot bad' : 'dot ok';
      render();
    }).catch(function () {
      $('dot').className = 'dot bad';
      $('stamp').textContent = L.FILE_MODE ? 'no data yet - run any board command' : 'cannot reach the board server';
    });
  }

  $('board').addEventListener('click', function (e) {
    if (e.target.closest('a')) return;
    var el = e.target.closest('.task');
    if (!el) return;
    var id = el.getAttribute('data-id');
    openIds[id] = !openIds[id];
    render();
  });

  tick();
  setInterval(tick, L.FILE_MODE ? 4000 : 2500);
  setInterval(render, 1000);
})();
