// DMAOS owner guard for VS Code. MIT License.
// One way only: it READS the board's dashboard data (GET /api/state) and never sends anything to the board. It holds
// no credential. Files the board is still using open read-only with a warning; claiming happens in the Exec tab.
'use strict';
const vscode = require('vscode');
const http = require('http');
const path = require('path');
const guard = require('./guard');

let state = null;          // last good /api/state, or null when the board is not reachable
const accepted = new Set(); // files the owner chose to edit anyway (this session, one file each)
const locked = new Set();   // files this extension made read-only (so it can unlock them again)
let bar = null;

function port() {
  return vscode.workspace.getConfiguration('dmaosGuard').get('port', 4747);
}

function poll() {
  const req = http.get({ host: '127.0.0.1', port: port(), path: '/api/state', timeout: 2000 }, (res) => {
    let body = '';
    res.setEncoding('utf8');
    res.on('data', (c) => { body += c; });
    res.on('end', () => {
      try { state = res.statusCode === 200 ? JSON.parse(body) : null; } catch (e) { state = null; }
      bar.text = guard.statusText(state);
    });
  });
  req.on('timeout', () => req.destroy());
  req.on('error', () => { state = null; bar.text = guard.statusText(null); });
}

function relPath(doc) {
  const folder = vscode.workspace.getWorkspaceFolder(doc.uri);
  if (!folder || doc.uri.scheme !== 'file' && doc.uri.scheme !== 'vscode-remote') return null;
  return path.posix.relative(folder.uri.path, doc.uri.path);
}

async function check(editor) {
  if (!editor || !editor.document) return;
  const rel = relPath(editor.document);
  if (!rel || rel.startsWith('..')) return;
  const file = guard.normPath(rel);
  const r = guard.fileStatus(state, rel, accepted);
  const act = guard.nextAction(r, locked.has(file));
  if (act === 'unlock') {
    await vscode.commands.executeCommand('workbench.action.files.setActiveEditorWriteableInSession');
    locked.delete(file);
  }
  if (act !== 'lock') return;
  await vscode.commands.executeCommand('workbench.action.files.setActiveEditorReadonlyInSession');
  locked.add(file);
  const buttons = ['Accept and continue'].concat(r.claimCmd ? ['Copy claim command'] : []);
  const pick = await vscode.window.showWarningMessage(r.message, { modal: true }, ...buttons);
  if (pick === 'Accept and continue') {
    accepted.add(file);
    if (vscode.window.activeTextEditor === editor) {
      await vscode.commands.executeCommand('workbench.action.files.setActiveEditorWriteableInSession');
      locked.delete(file);
    }  // otherwise it is unlocked the next time this file is focused
  } else if (pick === 'Copy claim command') {
    await vscode.env.clipboard.writeText(r.claimCmd);
    vscode.window.showInformationMessage('Copied: ' + r.claimCmd + '  Paste it in the Docker Desktop Exec tab.');
  }
}

function activate(context) {
  bar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  bar.text = guard.statusText(null);
  bar.tooltip = 'DMAOS board (read-only view). Claim tasks in the Docker Desktop Exec tab.';
  bar.show();
  poll();
  const timer = setInterval(poll, 5000);
  context.subscriptions.push(bar, { dispose: () => clearInterval(timer) },
    vscode.window.onDidChangeActiveTextEditor((e) => { check(e); }));
  setTimeout(() => check(vscode.window.activeTextEditor), 1500); // after the first poll
}

function deactivate() {}

module.exports = { activate, deactivate };
