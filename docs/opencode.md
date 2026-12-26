# OpenCode · optional peer

This extension adds a third local client to Codex and Antigravity. It needs OpenCode v2 with a configured provider. Tested on Linux with OpenCode 2.6.7 and Python 3.12. Its CLI and session metadata formats are version dependent. The extension is on the main branch, separate from the original desktop-only preview archive.

## Install

Use the checkout root and the same interpreter for install, checks and removal. You can install this extension alongside the original desktop bridge or on its own. Finish outstanding work before refreshing clients.

```sh
opencode --version
opencode models
python3.12 -IB install_opencode.py
python3.12 -IB install_opencode.py --doctor
```

This adds `cab-opencode` to the two desktop MCP configuration files and stores the runtime under `~/.local/share/codex-antigravity-bridge-opencode/runtime`. No changes to OpenCode configuration, provider keys or desktop sidecars are required. The doctor verifies registrations and files without a model call. The executable is discovered via PATH or `~/.opencode/bin/opencode`. Set `CAB_OPENCODE_BIN` to an absolute path in the MCP process environment if needed.

## Codex or Antigravity → OpenCode

Open the project in the sending app. Ask it to use `cab-opencode` with that exact folder. Treat local IDs and titles as private. If a client requires tool approval, use its normal approval UI.

| Tool | Inputs | Result |
|---|---|---|
| `opencode-list` | `cwd`, optional `includeTitles` | Up to 100 recent top-level sessions in the exact folder, with update times and busy hints. Titles are opt-in. |
| `opencode-models` | `cwd` | Enabled provider/model names and their supported variants. |
| `opencode` | `cwd`, `prompt`, `model`, optional `effort` | New Plan session and verified answer. |
| `opencode-reply` | `cwd`, `threadId`, `prompt`, optional `model`, `effort` | Continue the selected session. Omit both overrides to keep its previous model and variant. |

> Ask OpenCode to review the experiment description in this project. Use deepseek/deepseek-flash with max effort if available. Choose an appropriate skill, inspect the project and check the cited methods in Zotero. Return specific evidence only.

> Continue the OpenCode conversation at opencode://session/&lt;id&gt;. Which earlier assumption does the new result contradict?

Use a full absolute directory and either the local `ses_…` ID or `opencode://session/<id>`. The bridge checks scope, activity, queue and model before sending. It uses the local shared service for metadata and a standalone CLI for the turn. The selected session retains the new Plan agent and model choice. The reply must match the submitted prompt, prior user turn, final message, model and requested variant. The client may still update session history, local state and caches. Use trusted projects and skills. The Plan policy restricts tools, not operating system access.

The review allows project reading, searching, skill loading, skill references and selected read-only `zotero-next` actions when that server is already configured. Project skills in `docs/skills` are included for bridge reviews. There is no bundled literature, library connection or provider account. Only send questions and sources you consent to share with your provider.

A new request can include `timeout` in seconds (15–1750, default 900) and a unique `requestId`. Do not include sensitive data in IDs. If delivery is uncertain, inspect the original session. Never retry blindly. Model calls may incur charges. Bridge receipts hold only operational metadata and stay on the local machine.

## OpenCode → either desktop

This opt-in direction requires the original desktop bridge installed and working. Select exactly one destination for a standalone Plan request. This invocation grants access to the selected desktop’s model list, new chat and reply tools. The sender’s `--model` flag selects the OpenCode model. Specify the destination model and effort in the question. A desktop agent can act with its own project permissions. Only request actions you authorize.

```sh
sender="$HOME/.local/share/codex-antigravity-bridge-opencode/runtime/opencode_peer.py"
printf '%s' 'Ask Codex in a new desktop conversation for one review question. No file changes.' |
  python3.12 -IB "$sender" codex --model 'deepseek/deepseek-flash#max'
```

Use `antigravity` instead of `codex` for Gemini. To resume a desktop conversation, put its native link in the question. Optional `--session` selects the OpenCode **sender** session. `--format json` emits the native OpenCode event stream which may contain private content. The default desktop entry point is the installed desktop runtime. For a compatible deployment, set `CAB_DESKTOP_BRIDGE` to its trusted absolute `bridge.py` path. These settings do not register extra tools in everyday OpenCode sessions.

## Remove

From the matching checkout run `python3.12 -IB install_opencode.py --uninstall`. The original bridge, local conversations and receipts are retained. To update the unmodified d1eab38 extension, run `python3.12 -IB install_opencode.py --upgrade` from the new checkout, then `python3.12 -IB install_opencode.py --doctor`. Review conflicts if local files differ.
