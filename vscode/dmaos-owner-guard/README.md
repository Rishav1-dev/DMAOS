# DMAOS owner guard

Edit any project file from VS Code attached to the board's container. Files the board is still using (claimed by an
agent, in review or testing, or waiting on another task) open read-only with a warning:

- **Accept and continue**: edit this one file anyway (other files in use still warn).
- **Copy claim command** (task claimed by an agent): copies `board claim <ID> --force --owner`. Paste it in the
  Docker Desktop Exec tab; it asks for your owner credential there. Then the task is yours and its files stop warning.

The extension only reads the board's read-only dashboard (`http://localhost:4747/api/state`). It holds no credential
and can never change the board. The status bar shows `Board: live`, `Board: you hold TA3`, or
`Board: not reachable (no warnings)`.

## Install (owner)
1. VS Code with the **Dev Containers** extension. Command palette: **Dev Containers: Attach to Running Container...**,
   pick `dmaos`.
2. In that window: command palette **Dev Containers: Open Attached Container Configuration File** and set
   `"remoteUser": "owner"`. Also turn off sharing your PC's Git config and Git credentials with the container: in
   VS Code settings search "Dev Containers git" and switch off the options that copy the Git config and forward Git
   credentials. Reopen the window.
3. Extensions view, `...` menu, **Install from VSIX...**, choose `dmaos-owner-guard-0.1.0.vsix`
   from the `vscode` folder of your own clone on your PC. Never install it from a copy inside the container: agents
   can write there, and an extension runs with your rights in VS Code.
4. Open the project folder. The status bar shows `Board: live`.
