// DMAOS owner guard: which files the board is still using. Pure logic, no VS Code API (tested with node).
// MIT License. The board's live data comes from the read-only dashboard (GET /api/state); nothing is ever sent.
'use strict';

const REVIEW = ['IN REVIEW', 'TESTING', 'PASSED'];
// The dashboard is not authenticated: only a plain task id may ever end up in a command the owner pastes.
const TASK_ID = /^T[A-Z]*[0-9]+$/;

function normPath(p) {
  let s = String(p || '').replace(/\\/g, '/');
  while (s.startsWith('./')) s = s.slice(2);
  return s.replace(/\/+$/, '');
}

function owns(file, entry) {
  const e = normPath(entry);
  return !!e && (file === e || file.startsWith(e + '/'));
}

// -> {protect: false} or {protect: true, task, message, claimCmd?}
function fileStatus(state, relPath, accepted) {
  const file = normPath(relPath);
  const tasks = state && Array.isArray(state.tasks) ? state.tasks : [];
  if (!file || (accepted && accepted.has(file))) return { protect: false };
  for (const t of tasks) {
    if (!t || !Array.isArray(t.files) || !t.files.some((f) => owns(file, f))) continue;
    if (t.state === 'IN PROGRESS' && t.owner && t.owner !== 'owner') {
      const ok = typeof t.id === 'string' && TASK_ID.test(t.id);
      return { protect: true, task: t.id, claimCmd: ok ? 'board claim ' + t.id + ' --force --owner' : undefined,
        message: file + ' belongs to ' + t.id + ', claimed by ' + t.owner + '. Editing it now may clash with ' +
          t.owner + "'s work." };
    }
    if (REVIEW.indexOf(t.state) >= 0) {
      return { protect: true, task: t.id,
        message: file + ' belongs to ' + t.id + ', which is being reviewed. Editing it now changes what the reviewer is checking.' };
    }
    if (t.state === 'WAITING') {
      return { protect: true, task: t.id,
        message: file + ' belongs to ' + t.id + ', which is waiting for ' + (t.needs_open || []).join(', ') +
          '. Editing it now may clash with the work it waits for.' };
    }
  }
  return { protect: false };
}

function statusText(state) {
  if (!state || !Array.isArray(state.tasks)) return 'Board: not reachable (no warnings)';
  const mine = state.tasks.filter((t) => t && t.state === 'IN PROGRESS' && t.owner === 'owner').map((t) => t.id);
  return mine.length ? 'Board: you hold ' + mine.join(', ') : 'Board: live';
}

// What to do with the editor: lock a file in use; unlock a file this extension locked earlier that needs no warning
// any more (accepted, or its task finished); otherwise leave it alone.
function nextAction(status, wasLocked) {
  if (status && status.protect) return 'lock';
  return wasLocked ? 'unlock' : 'none';
}

module.exports = { normPath, fileStatus, statusText, nextAction };
