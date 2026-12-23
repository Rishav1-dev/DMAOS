/* Agent Board dashboard: shared helpers. MIT License.
   Pure functions are tested in Node:  node tests/test_lib.js */
(function (root) {
  'use strict';

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function hash32(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }

  var STATUS_COLOR = { working: '#3ddc97', testing: '#b794f6', pushing: '#35d0c5', idle: '#8b95b3', away: '#ff6b6b', stuck: '#ff6b6b' };

  /* A small robot face, always the same for the same name. opts: size, status, uid, x, y */
  function avatarSVG(name, opts) {
    opts = opts || {};
    var size = opts.size || 56;
    var h = hash32(String(name));
    var hue = h % 360, hue2 = (hue + 35 + ((h >>> 8) % 70)) % 360;
    var gid = 'av' + h.toString(16) + (opts.uid || '');
    var eye = (h >>> 3) % 4, mouth = (h >>> 6) % 3, ant = (h >>> 9) % 3, ear = (h >>> 12) % 2;
    var dark = '#1b2238';
    var pos = opts.x != null ? ' x="' + opts.x + '" y="' + opts.y + '"' : '';
    var s = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="' + size + '" height="' + size + '"' + pos +
      ' role="img" aria-label="' + esc(name) + '">';
    s += '<defs><linearGradient id="' + gid + '" x1="0" y1="0" x2="1" y2="1">' +
      '<stop offset="0" stop-color="hsl(' + hue + ',75%,58%)"/><stop offset="1" stop-color="hsl(' + hue2 + ',70%,38%)"/></linearGradient></defs>';
    s += '<rect width="100" height="100" rx="26" fill="url(#' + gid + ')"/>';
    if (ant === 0) {
      s += '<line x1="50" y1="30" x2="50" y2="17" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="50" cy="14" r="5" fill="#fff"/>';
    } else if (ant === 1) {
      s += '<line x1="38" y1="30" x2="33" y2="17" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="32" cy="14" r="4" fill="#fff"/>' +
        '<line x1="62" y1="30" x2="67" y2="17" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="68" cy="14" r="4" fill="#fff"/>';
    }
    if (ear === 1) {
      s += '<rect x="11" y="48" width="9" height="16" rx="4" fill="#fff" fill-opacity=".85"/><rect x="80" y="48" width="9" height="16" rx="4" fill="#fff" fill-opacity=".85"/>';
    }
    s += '<rect x="20" y="30" width="60" height="50" rx="16" fill="#fff" fill-opacity=".95"/>';
    if (eye === 0) {
      s += '<circle cx="38" cy="52" r="6" fill="' + dark + '"/><circle cx="62" cy="52" r="6" fill="' + dark + '"/>';
    } else if (eye === 1) {
      s += '<rect x="28" y="45" width="44" height="14" rx="7" fill="' + dark + '"/><circle cx="40" cy="52" r="3" fill="#fff"/><circle cx="60" cy="52" r="3" fill="#fff"/>';
    } else if (eye === 2) {
      s += '<rect x="32" y="46" width="12" height="12" rx="3" fill="' + dark + '"/><rect x="56" y="46" width="12" height="12" rx="3" fill="' + dark + '"/>';
    } else {
      s += '<path d="M31 54 Q38 46 45 54" stroke="' + dark + '" stroke-width="4" fill="none" stroke-linecap="round"/>' +
        '<path d="M55 54 Q62 46 69 54" stroke="' + dark + '" stroke-width="4" fill="none" stroke-linecap="round"/>';
    }
    if (mouth === 0) {
      s += '<path d="M40 67 Q50 76 60 67" stroke="' + dark + '" stroke-width="4" fill="none" stroke-linecap="round"/>';
    } else if (mouth === 1) {
      s += '<line x1="41" y1="69" x2="59" y2="69" stroke="' + dark + '" stroke-width="4" stroke-linecap="round"/>';
    } else {
      s += '<circle cx="50" cy="69" r="4" fill="' + dark + '"/>';
    }
    if (opts.status) {
      s += '<circle cx="82" cy="82" r="13" fill="' + (STATUS_COLOR[opts.status] || '#8b95b3') + '" stroke="#fff" stroke-width="4"/>';
    }
    return s + '</svg>';
  }

  function ago(sec) {
    if (sec == null || isNaN(sec)) return '-';
    sec = Math.max(0, Math.floor(sec));
    if (sec < 60) return 'just now';
    if (sec < 3600) return Math.floor(sec / 60) + 'm ago';
    if (sec < 86400) return Math.floor(sec / 3600) + 'h ago';
    return Math.floor(sec / 86400) + 'd ago';
  }

  function fmtDur(sec) {
    sec = Math.max(0, Math.floor(sec));
    var m = Math.floor(sec / 60), s = sec % 60;
    return m ? m + 'm ' + (s < 10 ? '0' : '') + s + 's' : s + 's';
  }

  function clock(ts, tzMinutes) {
    if (!ts) return '-';
    var d = new Date((ts + (tzMinutes || 0) * 60) * 1000);
    var p = function (n) { return (n < 10 ? '0' : '') + n; };
    return p(d.getUTCHours()) + ':' + p(d.getUTCMinutes());
  }

  /* Layered left-to-right layout of the dependency graph. */
  function layoutGraph(tasks) {
    var byId = {}, level = {};
    tasks.forEach(function (t) { byId[t.id] = t; });
    function lv(id, trail) {
      if (level[id] != null) return level[id];
      if (trail[id]) return 0;
      trail[id] = true;
      var m = 0;
      (byId[id].needs || []).forEach(function (n) { if (byId[n]) m = Math.max(m, lv(n, trail) + 1); });
      level[id] = m;
      return m;
    }
    tasks.forEach(function (t) { lv(t.id, {}); });
    var cols = {};
    tasks.forEach(function (t) { (cols[level[t.id]] = cols[level[t.id]] || []).push(t); });
    var W = 176, H = 58, GX = 70, GY = 16, PAD = 14, pos = {}, nodes = [], edges = [];
    Object.keys(cols).map(Number).sort(function (a, b) { return a - b; }).forEach(function (l) {
      cols[l].forEach(function (t, i) {
        var x = PAD + l * (W + GX), y = PAD + i * (H + GY);
        pos[t.id] = { x: x, y: y };
        nodes.push({ t: t, x: x, y: y, w: W, h: H });
      });
    });
    tasks.forEach(function (t) {
      (t.needs || []).forEach(function (n) { if (pos[n]) edges.push({ from: n, to: t.id, a: pos[n], b: pos[t.id] }); });
    });
    var levels = Object.keys(cols).map(Number), maxLevel = levels.length ? Math.max.apply(null, levels) : 0;
    var maxRows = 1;
    Object.keys(cols).forEach(function (k) { maxRows = Math.max(maxRows, cols[k].length); });
    return { nodes: nodes, edges: edges, W: W, H: H,
      width: PAD * 2 + (maxLevel + 1) * W + maxLevel * GX, height: PAD * 2 + maxRows * H + (maxRows - 1) * GY };
  }

  /* Parse a unified diff into numbered lines. Lines starting with --- or +++ are headers only before the first hunk. */
  function parseDiff(text) {
    var out = [], oldNo = 0, newNo = 0, inHunk = false;
    var lines = String(text || '').split('\n');
    lines.forEach(function (line, i) {
      if (i === lines.length - 1 && line === '') return;
      if (line.indexOf('@@') === 0) {
        var m = /@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
        if (m) { oldNo = parseInt(m[1], 10); newNo = parseInt(m[2], 10); }
        inHunk = true;
        out.push({ type: 'hunk', text: line });
      } else if (!inHunk) {
        out.push({ type: 'meta', text: line });
      } else if (line.charAt(0) === '+') {
        out.push({ type: 'add', text: line.slice(1), newNo: newNo++ });
      } else if (line.charAt(0) === '-') {
        out.push({ type: 'del', text: line.slice(1), oldNo: oldNo++ });
      } else if (line.charAt(0) === '\\') {
        out.push({ type: 'meta', text: line });
      } else {
        out.push({ type: 'ctx', text: line.slice(1), oldNo: oldNo++, newNo: newNo++ });
      }
    });
    return out;
  }

  /* Owner notifications: which new events (id > lastId) become a popup, and what each says (plain text).
     lastId null = first load: remember the top id, show nothing. A lower top id = the board was reset. */
  var NOTIFY_KINDS = { plan_submitted: 1, done: 1, fail: 1, push_pushed: 1, push_held: 1, push_gated: 1,
    incomplete: 1, project_paused: 1, project_resumed: 1, agent_joined: 1, reviewer_wanted: 1, all_done: 1, audit_again: 1 };
  function notices(events, lastId, project) {
    var top = 0;
    (events || []).forEach(function (e) { if (e.id > top) top = e.id; });
    if (lastId == null || top < lastId) return { lastId: top, items: [] };
    var title = project ? 'DMAOS · ' + project : 'DMAOS';
    var proposed = function (e) { return e.kind === 'add' && /^\S+ proposed /.test(e.text || ''); };
    var items = (events || []).filter(function (e) { return e.id > lastId && (NOTIFY_KINDS[e.kind] || proposed(e)); })
      .sort(function (a, b) { return a.id - b.id; })
      .map(function (e) {
        var body = e.text;
        if (e.kind === 'plan_submitted') body = 'Plan waiting for you: board plan show --owner, then approve the version it shows';
        if (e.kind === 'project_paused') body = 'Project paused: the owner switched projects';
        if (e.kind === 'project_resumed') body = 'Project resumed';
        if (e.kind === 'all_done') body = e.text + ' Yes: board audit start --owner   No: board audit skip --owner';
        if (proposed(e)) body = e.text + ' - board approve ' + e.task + ' --owner';
        if (e.kind === 'push_held' || e.kind === 'push_gated') {
          var m = /the push of (\S+)/.exec(e.text || '');
          body = e.text + ' - board push approve ' + (m ? m[1] : e.task) + ' --owner';
        }
        return { title: title, body: body, tag: 'dmaos-' + e.id, ask: e.kind === 'all_done' };
      });
    if (items.length > 3) {  // many at once are one popup; the question to the owner is never hidden in it
      var ask = items.filter(function (x) { return x.ask; });
      items = [{ title: title, body: (items.length - ask.length) + ' updates on the board', tag: 'dmaos-burst' }].concat(ask);
    }
    items.forEach(function (x) { delete x.ask; });
    return { lastId: top, items: items };
  }

  /* Data: from the local server (http) or from data/*.js written by the board (file://). */
  var FILE_MODE = typeof location !== 'undefined' && location.protocol === 'file:';

  function loadScript(src) {
    return new Promise(function (resolve, reject) {
      var s = document.createElement('script');
      s.src = src + '?t=' + Date.now();
      s.onload = function () { s.remove(); resolve(); };
      s.onerror = function () { s.remove(); reject(new Error('missing ' + src)); };
      document.head.appendChild(s);
    });
  }

  function getJSON(kind, id) {
    if (!FILE_MODE) {
      var url = kind === 'state' ? '/api/state' : kind === 'diffs' ? '/api/diffs' : '/api/diff/' + encodeURIComponent(id);
      return fetch(url, { cache: 'no-store' }).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
    }
    var file = kind === 'state' ? 'data/state.js' : kind === 'diffs' ? 'data/diffs.js' : 'data/diff-' + id + '.js';
    var key = kind === 'state' ? 'state' : kind === 'diffs' ? 'diffs' : 'diff:' + id;
    return loadScript(file).then(function () { return root.__BOARD__ && root.__BOARD__[key]; });
  }


  // The lock screen of a meltdown: facts for the owner ('' while the board is not locked).
  function lockScreen(m) {
    if (!m || !m.locked) return '';
    var how = /^(.*?)(?: {2,}(.*))?$/.exec(m.unlock || '').slice(1);  // the command, and where to type it
    var rows = [['When', m.ts && m.ts + ' (container time)'], ['What', m.reason], ['Agent behind it', m.agent || 'not known'], ['As user', m.role && m.role + ' (uid ' + m.uid + ')'],
      ['Process', m.pid && m.pid + ', started by ' + m.ppid], ['Seen in', m.socket], ['Program', m.cmd]];
    return '<h1>' + (m.agent ? 'Agent breached: ' + esc(m.agent) : 'Break-in detected') + '</h1><p>The board is locked. Please unlock it with this command:</p><code>' + esc(how[0]) +
      '</code> ' + esc(how[1] || '') + '<p>First look at what happened. Until you unlock it, nothing runs and nothing is pushed.</p><dl>' +
      rows.filter(function (r) { return r[1]; }).map(function (r) { return '<dt>' + r[0] + '</dt><dd>' + esc(r[1]) + '</dd>'; }).join('') +
      '</dl>';
  }

  // The optional audit phase: the question after the last module, then how it goes ('' = nothing to say).
  function auditPanel(a) {
    if (!a) return '';
    if (a.ask) return '<div class="audit ask"><h2>' + esc(a.ask) + '</h2><p>Yes: <code>' + esc(a.yes) + '</code> &nbsp; No: <code>' + esc(a.no) + '</code></p></div>';
    var list = a.findings || [], open = list.filter(function (f) { return f.state === 'waits for you' || f.state === 'STILL THERE'; }).length;
    var say = !a.auditors && !list.length ? 'Waiting for auditors: <code>' + esc(a.up) + '</code>, then in audit/agent: start 3 auditors'
      : (a.sent || 0) + ' of ' + (a.auditors || 0) + ' auditors have sent their report. ' + (list.length ? open + ' of ' + list.length + ' findings wait for you.' : 'No findings yet.');
    return '<div class="audit"><h2>Audit, version ' + esc(a.n) + '</h2><p>' + say + '</p><p>' + (a.files - a.unread) + ' of ' + a.files + ' files are reviewed' +
      (a.unread ? ', <b>' + a.unread + ' not reviewed</b>' : '') + '</p>' + (list.length ? '<ul>' + list.map(function (f) {
        return '<li><b class="sev-' + esc(f.severity) + '">' + esc(f.severity) + '</b> F' + esc(f.id) + (f.proven ? ' <b>proven</b> ' : ' <i>seen in the code</i> ') + esc(f.title) + ' <code>' + esc(f.at) + '</code> <span class="pill' +
          (/^(changed|FIXED)/.test(f.state) ? ' ok' : f.state === 'dismissed' ? '' : ' warn') + '">' + esc(f.state) + '</span></li>';
      }).join('') + '</ul>' : '') + '</div>';
  }

  // Popups about the audit: what is new since the last look.
  function auditNotices(before, now, project) {
    if (!before || !now || before.n == null) return [];
    var title = project ? 'DMAOS \u00b7 ' + project : 'DMAOS', known = {}, out = [];
    if (!now.findings) return [];
    (before.findings || []).forEach(function (f) { known[f.id] = f.state; });
    now.findings.forEach(function (f) {
      if (known[f.id] === f.state || (known[f.id] && !/^changed|^FIXED|STILL THERE/.test(f.state))) return;
      out.push({ title: title, tag: 'dmaos-audit-' + f.id, body: 'Audit: ' + (known[f.id] ? '' : f.severity + ' finding: ') + f.title + ' - ' + f.state });
    });
    return out.length > 3 ? [{ title: title, tag: 'dmaos-audit', body: out.length + ' news from the audit: board audit --owner' }] : out;
  }

  // The dashboard in its own container outlives the board: say so, instead of showing old data as if it were live.
  function stopped(s) {
    if (!s || !s.board || s.board.alive) return '';
    if (!s.board.seen) return 'The board is not set up yet, or starts just now. Setup, once, in the DMAOS folder: docker compose run --rm setup';
    return 'The board has stopped: no news since ' + clock(s.board.seen, s.tz_minutes) + '. Below is its last state. Start it in the DMAOS folder: docker compose restart dmaos';
  }

  var api = { stopped: stopped, lockScreen: lockScreen, esc: esc, hash32: hash32, avatarSVG: avatarSVG, ago: ago, fmtDur: fmtDur, clock: clock,
    layoutGraph: layoutGraph, parseDiff: parseDiff, getJSON: getJSON, notices: notices, auditPanel: auditPanel, auditNotices: auditNotices, FILE_MODE: FILE_MODE, STATUS_COLOR: STATUS_COLOR };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.BoardLib = api;
})(typeof window !== 'undefined' ? window : globalThis);
