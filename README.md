# 零售经营问数工作台

「S01 上周销售扣掉退款，还剩多少钱？」在同一份账本里，**当周净收款是 170 元，当周支付订单的净额是 150 元**。这个项目让用户用中文讲清退款归属，再把金额、计算公式和交易明细并排展示。数据为两家虚拟门店的合成日批次。

**技术栈**　Python · FastAPI · DuckDB · Pydantic · DeepSeek API · Tabler 样式组件

## 从空目录启动

以下命令从解压后的项目根目录或仓库根目录运行。建议 Python 3.12。首次安装依赖需要联网；看样例、切换口径和核账均可在安装后离线运行。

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

## 两分钟演示

保持页面参考日为 **2026-11-09**，「上周」就是 11 月 2 日到 8 日。退款观察到 11 月 15 日结束。接口的结束日和截止日都不含当天，金额单位为分。

| 日期 | 事件 | 对这周的影响 |
|---|---|---|
| 10 月 31 日 | 订单 A 支付 100 元 | 上一周的订单 |
| 11 月 3 日 | 订单 B 支付 200 元 | 本周收款 |
| 11 月 5 日 | A 的退款 R1，30 元 | 计入本周资金流 |
| 11 月 10 日 | B 的退款 R2，50 元 | 归回 B 的支付日 11 月 3 日 |

- **顾客实付**为 200 元，本周只有 B 付款。
- **当期净收款**为 200 − 30 = **170 元**。明细中的 R1 属于 A，发生日与计入日都是 11 月 5 日。
- **订单净额**为 200 − 50 = **150 元**。R2 发生在 11 月 10 日，按订单归到 11 月 3 日。

服务保持运行，在另一个已激活环境的终端核对真实 HTTP 返回。脚本同时检查金额、订单、退款事件、发生日、计入日和批次完整性，失败会以非零状态退出。

```bash
python verify_demo.py
```

### 中文对话

自由问答会调用 DeepSeek 的 `deepseek-flash`。将 `DEEPSEEK_API_KEY` 设为服务端环境变量或同名 Codespaces Secret，再启动服务；也可停止上面的 uvicorn，运行 `python serve_chat.py`，在前台隐藏提示中输入密钥。密钥由服务端读取，浏览器只获取配置状态。

1. 问「S01 上周销售扣掉退款后还剩多少？」。系统应询问按实际退款时间核算，还是扣除原订单的后续退款。
2. 选「按退款实际发生日」并发送，核对右侧的 170 元。
3. 接着发「改成按上周付款的那些订单算，后来的退款也扣掉」，核对 150 元与 R2 的计入日。

## 实现与验证

`stage2.py` 生成日批次；`ledger.py` 对照来源清单检查事件和金额并导入 DuckDB。`retail_chat.py` 将中文解析为门店、期间、指标和退款归属，后端检查字段和口径证据，追问时保留已确定的门店与日期。`metric_query.py` 执行参数化查询。页面分别通过 `/chat` 和 `/query` 获取对话和样例结果。[API 文档](http://127.0.0.1:8001/docs)

```bash
python -m unittest discover -v
python stage2.py demo
```

第二个命令在临时数据库里演示完整上传、周三退款批次漏传、补传零笔退款三个状态。批次漏传时，受影响的净额显示「暂不可报」，仍可查询支付金额。

| 首轮评测 | 模糊题自行选口径，改前 → 改后 | 明确题多问，改前 → 改后 |
|---|---:|---:|
| 原有 22 题 | 3/16 → 0/16 | 1/6 → 0/6 |
| 提前写定的 12 道新题 | 5/6 → 0/6 | 0/6 → 0/6 |

以上为同一快照、每题一次、空会话的应用首答。新题集中在跨周退款。详细判分条件、题目和原始响应可从[评测报告](refund-evaluation-v2.md)查看。启用模型后，可用 `python eval_refunds.py refund-holdout.tsv rerun.jsonl` 对当前服务重新测量，请使用新的输出文件名。

## 许可

项目采用 [MIT License](LICENSE)。前端内嵌了 Tabler v1.4.0 的部分 MIT 样式，保留上游版权和许可正文。[第三方说明](THIRD_PARTY_NOTICES.md)
