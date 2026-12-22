# Agent Eval · AI Agent 自动化评测中台

Agent Eval 用同一组任务比较模型、执行策略和上下文管理方式。平台保存每次执行的回答、工具轨迹和评分依据，帮助开发者查明一次失败发生在执行、判分，还是题目本身。

**技术栈**　Python 3.11+ · FastAPI · SQLAlchemy · PostgreSQL · React · TypeScript · Vite · Docker

## 一次评测如何运行

```mermaid
flowchart LR
    A[任务版本与评测集] --> B[批次配置与自检]
    B --> C[调度器分配执行槽位]
    C --> D[本地执行器或外部 Agent]
    D --> E[保存执行证据]
    E --> F[独立评分]
    F --> G[批次报告]
    F --> H[失败归因与离线复验]
    H --> I[评测集质量复核]
    I --> G
```

| 场景 | 解决的问题 | 代码入口 |
| --- | --- | --- |
| 批次调度 | 限制并发，区分执行错误与评分错误，支持复用执行证据重试评分 | [调度器](eval_platform/scheduler.py) · [工作进程](eval_platform/worker.py) |
| Harness 对照实验 | 固定任务和模型，比较工具调用、停止条件或状态恢复策略 | [实验计划](eval_platform/experiments/plan.py) |
| 上下文工程 | 比较历史保留和压缩策略对任务通过率与 Token 用量的影响 | [上下文实验](eval_platform/context_campaign.py) |
| 外部 Agent 评测 | 统一接口返回的回答、工具轨迹和最终状态，将可复用的评分模板绑定到任务版本 | [接口与模板](eval_platform/external.py) · [评分执行](eval_platform/external_runner.py) |
| 评测质量 | 用正反例自测评分器，回放失败样本，复核参考答案 | [证据复验](eval_platform/verifier.py) · [质量复核](eval_platform/quality.py) |

## 案例：评分一致，参考答案却有问题

在一次 AgentBench DBBench 开发集的 5 题只读抽样中，Agent 提交了 Qena，公开标签为 Giza。平台按标签判错。复核时去掉面积字段中的千位分隔符，按数值排序，发现 Qena 为 107,887 km²，Giza 为 85,153 km²。另有一道日期查询题在样本表中找不到满足条件的记录。

| 统计口径 | 通过次数 | 纳入次数 | 通过率 |
| --- | ---: | ---: | ---: |
| 原始成绩 | 2 | 5 | 40.0% |
| 排除两道确认有问题的题目后 | 2 | 3 | 66.7% |

两项统计来自同一批执行记录，差异来自分母变化。这个小样本只用于说明复核机制，不能代表完整基准成绩。详见[独立复算代码](eval_platform/dbbench_checks.py)。

- 两种口径都只计入已评分的试验。有效成绩按任务版本排除已确认问题的所有试验，包括通过记录。
- 外部 Agent 评分未通过时，平台自动回放确定性规则。人工及模型评审沿用已保存的判断，不重复调用模型。
- 评分器自测检查判分逻辑。验证参考答案还需要独立计算或人工复核。

## 快速验证

以下命令在仓库根目录执行。建议使用 Python 3.12 和虚拟环境。

```bash
python -m venv .venv
```

Windows PowerShell 执行 `.\.venv\Scripts\Activate.ps1`，macOS 或 Linux 执行 `source .venv/bin/activate`。激活后安装依赖并运行离线测试。

```bash
python -m pip install -e "./agent_eval[dev,mock,sandbox]" -r platform/requirements.txt
python -m pytest -q platform/tests/test_external.py platform/tests/test_quality.py platform/tests/test_verifier.py
```

默认使用临时 SQLite 数据库和本地测试接口，无需模型密钥、原始题库或 PostgreSQL。测试覆盖外部接口适配、规则绑定、评分复验、权限和质量结论撤销。

## 本地运行中台

准备 Node.js 22、npm 和 Docker Compose。已有 PostgreSQL 实例时可直接设置 `EVAL_DATABASE_URL` 并跳过容器启动步骤。

### 1. 配置数据库

在仓库根目录新建 `.env`。将两处 `CHANGE_ME` 替换为同一个随机密码，建议使用随机十六进制字符串。不要提交此文件。

```dotenv
EVAL_POSTGRES_PASSWORD=CHANGE_ME
EVAL_DATABASE_URL=postgresql+psycopg://agent_eval:CHANGE_ME@127.0.0.1:55432/agent_eval
```

```bash
docker compose --env-file .env -f platform/compose.yaml up -d --wait
python -m eval_platform.manage init
python -m eval_platform.manage admin
```

首次创建管理员时按提示输入用户名和至少 12 位的密码。

### 2. 构建前端并运行 API

```bash
npm --prefix platform/frontend ci
npm --prefix platform/frontend run build
python -m eval_platform.manage serve --host 127.0.0.1 --port 8766
```

打开 [评测中台](http://127.0.0.1:8766/)。另开一个终端，切换到仓库根目录并激活同一虚拟环境，启动调度器处理排队任务。

```bash
python -m eval_platform.manage scheduler
```

### 3. 创建外部评测

1. 在「新题目编辑」创建并发布文本任务，将任务加入评测集并发布。
2. 在「Agent 接入」登记可信测试端点，配置回答字段及可选的工具记录和状态字段。支持自定义 HTTP、Dify、Coze 工作流、LangGraph 和 OpenAI 兼容接口。
3. 在「评分模板库」定义规则、权重和通过线，将模板绑定到任务版本。使用 `{{expected}}` 引用每道题的期望值。
4. 在「外部 Agent 评测」选择 Agent 和评测集，运行自检。确认允许外发题面、目标环境可安全重复执行后再提交。
5. 在「评测批次」查看逐项得分，进入「失败归因」查看复验依据。

连接检查不验证推理权限或账户余额。正式评测可能产生费用，外部 Agent 也可能触发实际业务操作，请使用隔离测试环境。

## 仓库范围

- [agent_eval](agent_eval/) 提供评测引擎、Mock 服务、评分器及部分任务索引。
- [eval_platform](eval_platform/) 提供平台 API、调度、实验管理和质量复核。
- [platform/frontend](platform/frontend/) 和 [platform/tests](platform/tests/) 分别包含中台前端与测试。
- [dashboard](dashboard/) 是独立的单任务控制台，默认端口为 8765。

公开仓库未包含完整题库、任务素材、私有配置、历史执行轨迹或实验数据库。新环境不会自动出现历史批次。要运行依赖原始题库的任务，请先补齐对应的 `agent_eval/tasks/<任务目录>/task.yaml`、评分器和素材，再执行 `python -m eval_platform.manage sync`。根目录的 [verify-deployment.py](verify-deployment.py) 用于具备配套任务数据的环境。
