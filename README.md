# 零售经营问数工作台

用中文查询门店销售额，查看每一笔收款和退款怎样计入结果。当「上周销售」有多种算法时，工作台会追问退款按发生日还是原订单支付日归属。确认口径后，DuckDB 从账本计算金额，页面并排展示答案和交易明细。

**快速导航**　[本地运行](#快速开始) · [工作台实景](#工作台实景) · [查询流程](#查询流程) · [评测结果](#评测结果) · [MIT 许可](LICENSE)

| 工作台可以做什么 | 你会看到什么 |
| --- | --- |
| 用中文提问或改口径 | 对话保留已确定的门店和日期，可以接着说「改按订单算」 |
| 核对一个销售数字 | 在同一页对照计算公式、订单、退款发生日和计入日 |
| 发现漏传的流水 | 缺失的批次会影响相应指标。补交零笔退款批次可以明确当天确实没有退款 |

## 工作台实景

**从门店问题查到交易明细。** 左侧可以用中文提问，右侧列出所选门店、统计期间和计入金额的每笔交易。下图使用内置样例查询，安装依赖后即可体验。

![门店工作台全景，左侧是中文问答，右侧显示 S01 当周净收款和两笔交易](docs/screenshots/workbench.png)

**核对跨周退款。** 切换到「订单净额」，看退款 R2 的两列日期。退款实际发生在 11 月 10 日，按原订单归属时计入 11 月 3 日，因此会从那一周的订单收入中扣除。

![订单净额查询显示 150 元，以及退款 R2 的发生日和计入日](docs/screenshots/refund-attribution.png)

**识别漏传的流水。** 在同一份合成数据中留出 S01 的 11 月 4 日退款批次，净收款就会显示「暂不可报」。缺口表列出日期、批次和原因，方便找到要补传的文件。

![净收款暂不可报，缺口表指出 11 月 4 日的退款文件缺失](docs/screenshots/missing-batch.png)

## 快速开始

建议使用 Python 3.12。演示自带两家虚拟门店的合成流水。装好依赖后，切换指标和逐笔核账可离线运行，只有自由对话需要 DeepSeek API 密钥。

```bash
git clone https://github.com/Stviat/retail-analytics.git
cd retail-analytics
```

如果已下载压缩包，直接在解压后的项目目录中创建虚拟环境。

```bash
python -m venv .venv
```

激活环境。Linux、macOS 和 GitHub Codespaces 使用 `source .venv/bin/activate`；Windows PowerShell 使用 `.\.venv\Scripts\Activate.ps1`。然后执行：

```bash
python -m pip install -r requirements.txt
python stage2.py sample sample-data
python stage2.py import sample-data retail.duckdb
python -m uvicorn stage4:app --host 127.0.0.1 --port 8001
```

打开 [本机工作台](http://127.0.0.1:8001/)。Codespaces 用户可在「端口」中打开 8001。首次生成样本需要空目录；重复演示可直接用已有数据库启动服务。右侧显示固定样例周，点击「当期净收款」和「订单净额」即可对照交易明细。

### 启用中文对话

自由问答会调用 DeepSeek 的 `deepseek-flash`。将 `DEEPSEEK_API_KEY` 设为服务端环境变量或同名 Codespaces Secret，再启动服务；也可停止上面的 uvicorn，运行 `python serve_chat.py`，在前台隐藏提示中输入密钥。密钥由服务端读取，浏览器只获取配置状态。

1. 问「S01 上周销售扣掉退款后还剩多少？」。系统应询问按实际退款时间核算，还是扣除原订单的后续退款。
2. 选「按退款实际发生日」并发送，核对右侧的 170 元。
3. 接着发「改成按上周付款的那些订单算，后来的退款也扣掉」，核对 150 元与 R2 的计入日。

## 查询流程

```mermaid
flowchart LR
    A[中文提问] --> B[DeepSeek 提取查询字段]
    B --> C{后端核对统计口径}
    C -->|需要澄清| D[追问并保留上下文]
    D -->|补充说明| B
    C -->|口径明确| E[参数化查询 DuckDB]
    F[页面样例按钮] --> E
    E --> G[金额、交易明细与批次缺口]
```

`stage2.py` 生成日批次；`ledger.py` 对照来源清单检查事件和金额并导入 DuckDB。`retail_chat.py` 将中文解析为门店、期间、指标和退款归属，后端检查字段和口径证据，追问时保留已确定的门店与日期。`metric_query.py` 执行参数化查询。页面分别通过 `/chat` 和 `/query` 获取对话和样例结果。[API 文档](http://127.0.0.1:8001/docs)

```bash
python -m unittest discover -v
python stage2.py demo
```

第二个命令在临时数据库里演示完整上传、周三退款批次漏传、补传零笔退款三个状态。批次漏传时，受影响的净额显示「暂不可报」，仍可查询支付金额。

服务运行时，在另一个已激活的终端执行 `python verify_demo.py`，可核对两个净额及每笔退款的归属日期。

## 评测结果

这组问题检查两种容易混淆的行为：用户只说「扣退款」时，系统是否擅自选择归属周？用户已经说清按哪一周算时，系统是否还会多问一次？

| 首轮评测 | 模糊题自行选口径，改前 → 改后 | 明确题多问，改前 → 改后 |
|---|---:|---:|
| 原有 22 题 | 3/16 → 0/16 | 1/6 → 0/6 |
| 提前写定的 12 道新题 | 5/6 → 0/6 | 0/6 → 0/6 |

以上为同一快照、每题一次、空会话的应用首答。新题集中在跨周退款。详细判分条件、题目和原始响应可从[评测报告](refund-evaluation-v2.md)查看。启用模型后，可用 `python eval_refunds.py refund-holdout.tsv rerun.jsonl` 对当前服务重新测量，请使用新的输出文件名。

## 许可

项目采用 [MIT License](LICENSE)。前端内嵌了 Tabler v1.4.0 的部分 MIT 样式，保留上游版权和许可正文。[第三方说明](THIRD_PARTY_NOTICES.md)
