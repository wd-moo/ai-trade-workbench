# 海鱼外贸数字员工工作台（MVP A 线）

面向中小外贸企业的**单机本地中文工作台**。当前交付 **海鱼 MVP A 线**：按产品档案跑通主动获客 6 步，并在网页端人工确认开发信草稿。

启动后会预置「保洋泳池」和「不锈钢保温杯（示例）」两个可切换示例品类。工具本身按品类档案与关键词配置驱动，只需填写品类 / 产品名称即可开始找客；公司名、官网和署名都可以稍后补全。示例可编辑或删除，删除后不会在重启时强制恢复。

系统**不会自动发送**任何邮件或其他对外消息，也**不内置**任何平台 API Key。

## 运行环境

- Python 3.11 或更高
- 首次构建前端需要 Node.js 18+（构建完成后，日常启动只需 Python）
- 浏览器（Chrome / Edge / Safari 均可）

数据默认写在仓库目录下的 `./data/workbench.db`。服务只监听 `127.0.0.1`，默认端口 `8765`；若被占用会自动改用后续空闲端口。

## 发布说明

发布环境如果没有配置持久目录，数据会在重启后丢失。当前发布平台如果本身不提供持久磁盘，应用无法自行把 SQLite 变成持久存储。需要持久化时，请把 `WORKBENCH_DATA_DIR` 指到一块重启后仍保留的存储；未配置时，页面顶部会提示「当前数据保存在临时目录，重启后会丢失」。

## 一键启动

### macOS

1. 在 Finder 中双击 `start.command`（若提示无法打开，先在终端执行 `chmod +x start.command`）。
2. 首次运行会创建虚拟环境、安装依赖，并在缺少前端产物时自动 `npm install && npm run build`。
3. 浏览器会打开本地页面。若未自动打开，请查看终端里打印的地址，例如 `http://127.0.0.1:8765`。

### Windows

1. 双击 `start.bat`。
2. 首次运行同样会创建 `.venv`、安装依赖并构建前端。
3. 按终端提示在浏览器打开本地地址。

### 手动启动

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cd frontend && npm install && npm run build && cd ..
PYTHONPATH=backend python backend/run.py
```

## 加载保洋真实试跑数据

仓库当前**没有** `seed/haiyu-trial.db`，页面上也没有可用的「加载保洋试跑数据」按钮。若本地补齐该快照后，可执行：

```bash
source .venv/bin/activate
python scripts/load_haiyu_trial.py
```

`POST /api/v1/pipeline/load-trial` 在缺文件时会返回明确错误，不会假装已经加载。

如需重新实跑：

```bash
python scripts/run_haiyu_trial.py
```

线索来源见 `seed/baoyang-buyers.csv`。系统只访问公开网页，不编造公司、域名或邮箱。

## A 线 6 步

找客户页的主按钮「开始找客户」现在只做搜集入库（`collect_only`），写入线索池后即停止。清洗、背调打分和开发信草稿改为后续明确步骤，需人工再点对应按钮才会执行。

1. **intake**：按当前档案导入 CSV / URL，或按关键词做公开网页搜索，结果进入线索池。
2. **plan**：域名去重，过滤黄页、平台和中国同行；从买家官网公开页面提取邮箱，并用 `email-validator` 做格式与 DNS MX 校验。
3. **execute / 背调打分**：抓取官网公开正文，输出摘要、匹配依据、0–100 分和 A/B/C。未配置 API Key 时走确定性规则引擎，不阻塞演示。
4. **execute / 开发信**：生成英文首触草稿和 3/7/14 天跟进草稿。保洋 3 处待确认信息（署名主体、厂房面积、漏气测试时长）不会写入草稿。
5. **review**：独立初审幻觉、待确认红线、买家匹配度和报价/交期/合同承诺。未配置模型 Key 时界面标注为「规则初审」；配置兼容大模型 API 并实际调用成功后标注为「AI 模型初审」。对外草稿强制 `requires_human_gate = true`。被拦截的草稿不能直接通过，需先改稿或二次确认。
6. **deliver**：网页端待确认开发信审核台，支持微调、通过、驳回和 CSV 导出。审核通过后进入跟进排期工作台：业务员自行发出首触后，再标记已发出；系统按 +3/+7/+14 天生成跟进任务，并维护全局抑制名单。全过程零自动发信。

每个关键词、每个渠道默认最多取 20 条结果，可在 1 到 50 之间调整。开始检索前，页面会根据检索计划显示预计请求次数。

Google Maps 优先使用本机 gosom `google-maps-scraper` 命令行工具；未就绪时再尝试已配置的付费 Key，最后回退 OpenStreetMap。浏览器 RPA 渠道默认关闭。

海关提单、展会名录和客户名单导入默认进入线索池。CRM 导入对话框会先询问；只有用户明确选择时，才会以 `direct_import=true` 直接写入 CRM。

新增能力包括：检索计划预览、线索上的命中关键词、基于公开页面文本的规则采购信号、城市坐标检索、大城市网格覆盖（每城最多 4 个子查询），以及相似买家发现。

单条官网超时、无邮箱或接口异常会被隔离，失败原因可查，并可断点续跑。

## 数字员工最小契约

- 核心业务表预留 `workspace_id`，默认 `default`。
- `ai_jobs` 记录 `workflow_run_id`、`upstream_job_id`、`role_id`、`step_stage`、`executor_type`、`artifacts`、`review_result`、`requires_human_gate`。
- 状态机：`queued` → `running` → `needs_review` → `approved` / `rejected` → `completed` / `failed`。
- `job_events` 记录状态变更，并预留 webhook 字段。

## AI 接入模式

| 模式 | 说明 |
|---|---|
| A 网页 AI 一键联动（默认） | 免 API Key。流水线默认可独立跑完；也可复制提示词到网页 AI 后回填。 |
| B OpenAI 兼容 API | 自填 Base URL / Model / API Key。Key 只存在 `data/settings.local.json`。模型失败时回退规则引擎。 |
| C 本机官方 CLI | 已实现：本机已登录的 Gemini / Codex / Claude / Grok CLI 可用于流水线、线索清洗与询盘。Antigravity / `agy` 只检测并提示，不作为执行后端。发布环境禁用本机 CLI。 |

## 测试

```bash
source .venv/bin/activate
PYTHONPATH=backend pytest
cd frontend && npm run build
```

## 合规红线

- 零自动发送：没有发信、发消息接口。审核通过只表示草稿可导出。跟进工作台只记录人工发出时间和渠道备注。
- 抑制名单：退订、退信、已回复、同行或人工屏蔽的邮箱/域名会被标为 suppressed，并阻止继续生成或通过开发信与跟进。
- 零编造联系方式：邮箱只从公开页面提取，不猜测、不拼造。
- 仅采集公开合法来源，不绕过网站风控。
- 密钥安全：不内置平台 Key；用户 Key 不进日志、不进默认备份。
- 仅本机访问：不监听外网地址。
