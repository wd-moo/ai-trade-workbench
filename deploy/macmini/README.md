# 海鱼工作台 · Mac mini 部署指南

## 1. 一键启动
```bash
git clone <仓库> ~/haiyu-local-cli && cd ~/haiyu-local-cli
bash deploy/macmini/start-macmini.sh
```
脚本会检查 Python 3.11+、创建 `.venv`、安装依赖、创建数据目录 `~/haiyu-data`（权限 700），默认只监听 `http://127.0.0.1:8000`，并把 Homebrew、`~/.local/bin` 等加入 `PATH`。

环境变量：`HAIYU_BIND_HOST`（默认 `127.0.0.1`）、`HAIYU_PORT`（默认 `8000`）、`HAIYU_DATA_DIR`（默认 `~/haiyu-data`）。

## 2. launchd 开机常驻
```bash
REPO="$HOME/haiyu-local-cli"
sed -e "s#__REPO_DIR__#$REPO#g" -e "s#__HOME__#$HOME#g" \
  "$REPO/deploy/macmini/com.haiyu.workbench.plist.template" \
  > ~/Library/LaunchAgents/com.haiyu.workbench.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.haiyu.workbench.plist
launchctl kickstart -k gui/$(id -u)/com.haiyu.workbench
```
停止：`launchctl bootout gui/$(id -u)/com.haiyu.workbench`。
日志：`~/Library/Logs/haiyu-workbench.out.log` / `.err.log`。
> LaunchAgent 在用户登录后运行；如需无人登录也启动，请开启自动登录。

## 3. Tailscale 远程访问
推荐保持绑定 `127.0.0.1`，用 Tailscale Serve 转发（仅你的 tailnet 可访问）：
```bash
tailscale serve --bg 8000
```
或把 plist 中 `HAIYU_BIND_HOST` 改为 Mac mini 的 Tailscale IP（`tailscale ip -4`）。不要绑定 `0.0.0.0`，不要使用 Funnel 暴露公网。

## 4. 本机 CLI 登录检查
用运行服务的同一用户在终端分别确认已登录：
```bash
gemini --version; codex --version; claude --version; agy --version; grok --version
```
首次请各自交互登录一次订阅账号。随后打开「设置 → 本机 AI CLI」点击「重新扫描」与「连通测试」，并切换到「本机 CLI 订阅模式」。若扫描不到，检查 plist 的 `PATH` 或在设置中指定绝对路径。

## 5. 安全提示
- **不要与交易服务器混跑**：请使用独立机器或独立系统用户，避免 CLI 登录态、数据目录与交易密钥相互接触。
- 本机 CLI 在独立空临时目录中运行，系统始终保持人工审核，绝不自动发信。
- 数据目录含客户数据与密钥，保持权限 700，定期备份。
