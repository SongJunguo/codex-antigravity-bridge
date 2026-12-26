# Codex Antigravity Bridge

[English](README.md) · Ubuntu · main 分支 · MIT

把 Antigravity 对话链接贴给 Codex，就能请 Gemini 根据之前的讨论回答问题。反过来也可以。答复会回到你正在使用的窗口，两个应用各自保留对话记录。

> 请联系这条 Gemini 对话 `<链接>`，问它当初为什么把超时设为 30 秒，再举一个不适用的例子。只问一次，把答复带回来，不修改文件。

两端需要使用本机同一个项目目录。可以接续已有对话，也可以让对方新建对话。通信桥复用桌面客户端的登录状态，无需额外的中转账户、API 密钥或 Skill。

**按对话选择模型**。请使用 main 分支。已发布的 v0.1.0rc1 压缩包仍是原版。要升级已有安装，见[卸载或升级](#卸载或升级)。

## 安装

实测环境为 Ubuntu 24.04、Python 3.12、ChatGPT 桌面版 26.1218.51550 中的 Codex 项目对话，以及 Antigravity App 2.43.0。客户端升级可能改变通信接口和本地存储格式。此版本不支持普通 ChatGPT 网页聊天、跨机器调用或 CLI 历史，也未适配 Windows 和 macOS。

1. 登录两个应用，把同一个本地文件夹添加为项目。关闭应用后再安装，避免同时写入配置。
2. 解压源码包或克隆仓库，在根目录使用普通用户权限执行以下命令。保留当前版本的源码，卸载时需要它。

```sh
python3.12 -IB install.py
python3.12 -IB install.py --doctor
```

3. 重新打开两个应用，在 Antigravity 的 Automations 中确认 **Codex Antigravity Bridge** 已启用。建议从新对话发起首次请求，对方可以是已有对话。

```sh
python3.12 -IB install.py --live
```

`--doctor` 核对文件和配置并提示缺少的可执行程序。`--live` 还会检查 Antigravity 管理的本地通信进程。这两项检查都不会向模型发送消息，也不能验证账号额度。

## 试一次双向通信

1. 在 Gemini 测试对话里让它记住一个随机词，复制对话链接。
2. 在 Codex 里贴上链接，让它联系该对话并带回测试词。提问时不要透露这个词。
3. 把这条 Codex 对话的链接贴进另一条 Gemini 对话，让它联系 Codex 并把刚才的词倒序写出。到双方原窗口核对新增消息。

| 发起端和 MCP 服务名 | 新建项目对话 | 继续指定的空闲对话 |
| --- | --- | --- |
| Codex 的 `cab-antigravity` | `antigravity-app` | `antigravity-app-reply` |
| Antigravity 的 `cab-codex` | `codex-app` | `codex-app-reply` |

如果电脑里还装有其他通信桥，可以在提示中点名上表的服务。直接调用工具时，`cwd` 填项目绝对路径，`prompt` 填任务。续聊还需要在 `threadId` 中填原生链接或对话 ID。链接只用于识别本地对话，不能授权访问远程主机。`timeout` 默认 900 秒。如需防止重复投递，每项操作设置唯一的 `requestId`。同一方向的同一编号只接受一次，超时后也是如此。

## 实时选择模型

| 发起端 | 无参数查询 | 数据来源 |
|---|---|---|
| Codex | `antigravity-app-models` | Antigravity 桌面端当前模型和思考档位分组 |
| Antigravity | `codex-app-models` | Codex App Server 的分页 `model/list` |

查询不创建对话，也不消耗一次模型生成。返回 `models`、`source`、`defaultModel` 和 `defaultEffort`。顶层默认值属于通信桥。每个选项的 `id`、`name`、`efforts`、`defaultEffort` 来自目标客户端。可见条目不保证还有可用额度。模型列表随账号和客户端变化。

> 在当前项目查询 Antigravity 桌面可用模型。用 Carbon High 新建对话，让它只读审阅引言，先说最重要的一处问题。

> 接着这条 Codex 对话 <链接> 讨论，保留型号，把推理档位改成 high。只给建议。

四个桌面对话工具都接受可选的 `model` 和 `effort`。新建时省略两项使用桥的默认设置。续聊时省略两项，Antigravity 继承最近一次生成记录中的完整型号，Codex 继承线程设置。只传 `effort` 可以在同系列调整档位。原型号不可确认时请明确选择。

- **Antigravity** 优先传完整 `id`，例如 `gemini-4-carbon-high`。若列表提供了档位分组，也可以传 `model=gemini-4-carbon` 和 `effort=high`。每一行代表一个完整选项。同一 `family` 下的其他行对应其他档位。完整型号与所给档位冲突时拒绝发送。
- **Codex** 使用目录中的具体型号和对应档位，例如 `model=gpt-6.3-astra` 和 `effort=high`。显式指定型号但省略档位时使用该型号的目录默认值。已有窗口持有线程时，必须先在原窗口选择匹配的型号和档位。
- **核验**。Antigravity 核对本轮桌面生成记录。Codex 核对线程设置，直接启动的轮次还会检查重新路由通知。原窗口排队模式仅核对线程设置及匹配的回复。客户端回执仅反映客户端可见的信息。若未确认选型或投递，检查原对话，不自动重发。

## 默认设置和常见问题

实测默认值为 `gpt-6.3-astra` 的 `ultra` 档和 `gemini-4-neon-xhigh`。请按自己的账号选择可用型号。需要调整时，将 [config.example.toml](config.example.toml) 复制到 `~/.config/codex-antigravity-bridge/config.toml`，编辑后重启两个应用。

- **找不到程序**。默认先检查应用自带的 Linux 路径，再查 PATH。可以设置 `codex_bin` 和 `agentapi`，Codex 程序需要支持桌面的 app-server 接口。
- **项目不匹配或窗口忙碌**。两端应使用完全相同的目录或工作树，等对方结束当前任务再发起。原窗口持有的 Codex 对话需要匹配模型和推理档位。
- **投递状态不确定**。先看原对话，避免重复发送。超时前消息可能已经到达。若客户端升级后无法核实回复，通信桥会停止并提示检查。
- **安装冲突**。请使用标准 TOML 配置节和 JSON 对象。安装器遇到软链接配置、同名冲突或已改动的安装文件时会停止，请先核对差异。

## 安装范围和隐私

运行文件安装到 `~/.local/share/codex-antigravity-bridge/`。安装器在 `~/.codex/config.toml` 和 `~/.gemini/config/mcp_config.json` 各新增一项服务，并在 `~/.gemini/config/sidecars/` 与 `~/.gemini/config/config.json` 中登记通信进程。JSON 排版可能变化。通信进程使用当前用户的私有 Unix 套接字，接收端只读查询 Antigravity 的本地对话数据库以匹配本轮输入和最终答复。

桌面对话沿用各自应用的项目权限，可能修改文件。只转交你愿意让另一家模型服务处理的内容。模型请求仍会经过服务商，并可能消耗额度。客户端会保留自己的历史，部分原生调用通过命令行参数传递消息，请勿发送密钥。通信桥在 `~/.local/state/codex-antigravity-bridge/receipts/` 保存编号和状态等回执信息，不保存提问和回复正文。请勿公开回执或真实对话编号。

## 卸载或升级

关闭客户端，在新版源码根目录用原 Python 解释器执行下列命令。升级支持未自行改动的 v0.1.0rc1 和此前的 d1eab38 版。运行文件或注册不匹配时会停止，原有配置、回执和历史会保留。

```sh
python3.12 -IB install.py --upgrade
python3.12 -IB install.py --doctor
# 仅在已安装可选 OpenCode 扩展时执行下一条
python3.12 -IB install_opencode.py --upgrade
```

重启两个客户端后执行 `python3.12 -IB install.py --live`。要卸载，请关闭客户端，在与已安装版本匹配的源码目录执行下列命令。

```sh
python3.12 -IB install.py --uninstall
```

离线测试命令为 `python3.12 -IB -m unittest discover -s tests`。参见 [许可证](LICENSE) 和 [第三方说明](THIRD_PARTY_NOTICES.md)。

## 可选的 OpenCode 接入

请使用 main 分支源码，原 v0.1.0rc1 压缩包只含两端桌面通信。在仓库根目录单独运行以下命令。扩展可以与已有桌面桥共存。

```sh
python3.12 -IB install_opencode.py
python3.12 -IB install_opencode.py --doctor
```

在 Codex 或 Antigravity 中指定使用 `cab-opencode`。例如“让 OpenCode 在当前项目用 deepseek/deepseek-flash 的 max 档独立审阅，自己选择学术技能，查阅本地资料和已配置的 Zotero 文献，给出原文证据”。先用 `opencode-models` 核对可用档位，`opencode` 新建会话，`opencode-list` 列出当前目录的会话，`opencode-reply` 接受原生 ID 或 `opencode://session/<id>`。模型和档位分别填在 `model` 和 `effort`。

受托审阅使用 Plan，限制为项目读取、检索、技能及可选的 Zotero 只读工具。原会话会保留新的 Agent 和模型选择。只在可信项目使用，模型服务会收到所选的上下文。反向调用需安装原桌面桥，单次指定一个目标，桌面端保留自身权限。工具超时请先核对原会话，不要重复发送。详见[工具参数、反向命令与卸载说明](docs/opencode.md)。
