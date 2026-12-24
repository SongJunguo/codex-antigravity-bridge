# Codex Antigravity Bridge

[中文说明](README.zh-CN.md) · Ubuntu preview · v0.1.0rc1 · MIT

Paste an Antigravity conversation link into Codex and ask Gemini a question about its earlier work. Or paste a Codex link into Antigravity. The answer comes back to the chat you're using. Each app keeps its own history.

> Ask the Gemini conversation at `<link>` why it chose a 30-second timeout. Bring back its reasoning and one counterexample. Ask once and leave the files alone.

Both apps must have the same local project open. The target can use its existing context. You can also ask for a new conversation. The bridge uses local MCP tools and your existing desktop logins. It requires no separate relay account, API key or Skill.

## Install

Tested on Ubuntu 24.04 with Python 3.12, ChatGPT desktop 26.1218.51550 (Codex project threads) and Antigravity App 2.43.0. Desktop interfaces and local storage can change between releases. Ordinary ChatGPT web chats, unrelated remote machines, CLI sessions, Windows and macOS are outside this preview.

1. Sign in to both apps. Register the same folder in each. Close the apps before editing their settings.
2. Unpack the source archive or clone the repository. From its root run the commands below as your regular user. Keep this version for uninstall.

```sh
python3.12 -IB install.py
python3.12 -IB install.py --doctor
```

3. Reopen both apps. Check **Codex Antigravity Bridge** in Antigravity's Automations. Start a fresh sender chat to pick up the new tools. The target chat can already exist.

```sh
python3.12 -IB install.py --live
```

`--doctor` checks installed files and registrations and reports missing executables. `--live` also checks the local sidecar. Neither sends prompts or checks account quotas.

## Try both directions

1. In a disposable Gemini chat, ask it to remember a random test word. Copy the conversation link.
2. In Codex, paste the link and ask it to contact that chat and retrieve the word. Leave the word out of your request.
3. Copy the Codex thread link into a different Gemini chat. Ask it to contact that thread and return the word in reverse. Verify the new turns in both apps.

| Ask from | New project chat | Continue an idle chat |
| --- | --- | --- |
| Codex (`cab-antigravity`) | `antigravity-app` | `antigravity-app-reply` |
| Antigravity (`cab-codex`) | `codex-app` | `codex-app-reply` |

If another bridge is installed, name the server in your prompt. Tools accept an absolute project path in `cwd`, a `prompt`, and, for replies, a native link or ID in `threadId`. A link identifies a local thread and grants no access to a different host. Optional `timeout` defaults to 900 seconds. Supply a unique `requestId` for each operation if you need duplicate protection. The same ID cannot be reused for that target, even after a timeout.

## Models and troubleshooting

The tested defaults are `gpt-6.3-astra` with `ultra` effort and `gemini-4-neon-xhigh`. Choose model IDs available in your apps. Copy [config.example.toml](config.example.toml) to `~/.config/codex-antigravity-bridge/config.toml` for overrides. Restart both apps after changes.

- **Missing executable**. The bridge checks the bundled Linux paths, then PATH. You can set `codex_bin` and `agentapi`. Use a Codex binary with the desktop app-server interface.
- **Project mismatch**. Use the same exact folder or worktree in both apps. Wait for the target to finish. A Codex thread owned by a window needs a matching model and effort.
- **Uncertain delivery**. Inspect the original thread before sending anything else. A timeout can occur after delivery. If an app update changes the response format, the bridge stops when it cannot verify the reply.
- **Registration conflict**. The installer expects standard TOML sections and JSON objects. It refuses linked config files and conflicting entries. Keep existing registrations until you understand the conflict.

## Local changes and privacy

The installer copies the runtime into `~/.local/share/codex-antigravity-bridge/`, adds one entry each to `~/.codex/config.toml` and `~/.gemini/config/mcp_config.json`, and registers a sidecar in `~/.gemini/config/sidecars/` and `~/.gemini/config/config.json`. JSON formatting can change. The sidecar uses a private Unix socket. The bridge checks Antigravity's local conversation database in read-only mode to match the submitted turn and final answer.

Desktop actions use each app's normal project permissions and can modify files. Only share tasks and content you want the other provider to receive. Model requests use the providers' services and may consume quota. The clients may save messages. Some native calls pass text in command arguments, so keep secrets out of prompts. Local receipts under `~/.local/state/codex-antigravity-bridge/receipts/` contain IDs and status metadata. They exclude prompt and reply bodies. Keep IDs and receipts private.

To remove or upgrade, close the apps and run the original release with the same Python executable. User settings, receipts and conversations are retained. Install a newer version after removal.

```sh
python3.12 -IB install.py --uninstall
```

Run offline tests with `python3.12 -IB -m unittest discover -s tests`. See [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).

## Optional OpenCode support on main

[Install the OpenCode extension](docs/opencode.md) to start or continue a project review, select a provider/model and reasoning variant, or ask a desktop peer from OpenCode. The original v0.1.0rc1 ZIP contains the two desktop clients only.
