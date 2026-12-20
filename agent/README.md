# Start an agent here

Each terminal you open in this folder is one agent. Docker and the `dmaos` container must be running. You sign in to your AI tool yourself, on your PC: DMAOS never sees that sign-in.

| Tool | Start it with | Settings | State |
|---|---|---|---|
| Claude Code | `claude` | `.mcp.json`, `.claude/settings.json` | tested |
| Codex | `codex` | `.codex/config.toml` | new, not tested with the real tool yet |
| Gemini CLI | `gemini` | `.gemini/settings.json` | new, not tested with the real tool yet |
| Hermes Agent | `hermes -p dmaos` | `hermes/config.yaml`, see below | new, not tested with the real tool yet |

The first time, the tool asks whether you trust this folder. Say yes: without it, the settings here are not read, and the agent is neither connected nor locked.

## What the settings do

They connect the tool to the board and switch off its own terminal and file tools, so the agent works only inside the container. **The tool enforces this, not DMAOS.** An agent with a terminal on your PC could use Docker to get around the board's rules, so:

- Don't start a tool here with options that widen its rights, such as `--yolo`.
- Other MCP servers in your own Codex or Claude Code settings also load here. Switch off any that give access to your files or a terminal.
- After an update of the tool, check it again: ask the agent to list its tools. It should have `board`, `shell`, `read_file`, `write_file` and `edit_file` from `dmaos`, and no other terminal or file tool. That `shell` runs inside the container.

## Hermes Agent

Hermes keeps its settings in profiles, not in the folder. Once:

1. `hermes profile create dmaos --clone` copies your model and sign-in settings to a new profile.
2. Open `~/.hermes/profiles/dmaos/config.yaml` and add what is in `hermes/config.yaml` here.

Then start each agent with `hermes -p dmaos`.

## Open models on your own PC (Strata)

Strata runs the model; it isn't an agent itself. Start the model with `strata launch`, connect one of the tools above with `strata connect codex` (or `claude-code`, `hermes`), then start that tool here as usual. For Hermes, do this before you create the profile. Several agents share one model, so they may wait for each other.

## If nobody comes to review

The board sometimes asks an agent to start a subagent that reviews a module. Some tools can't do that. If nobody came after two requests, the board asks you, on the dashboard and in `board status --owner`, to open one more agent here. Do that: the new agent gets the review by itself.

Or switch the rule off with `board setting fresh_review off --owner`.
