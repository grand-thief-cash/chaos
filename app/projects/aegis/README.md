# Aegis

Aegis 是 Chaos 独立的风险评估服务。它消费 PhoenixA 治理后的数据或已发布 Feature，生成多主体、多期限、可解释、可追溯的风险结果；它不下载原始数据、不直连 PostgreSQL、不维护图谱，也不输出交易指令。

当前 `v0.9.0` 仍处于 Phase 1 的可证伪研究阶段：

- 支持 A 股 `POST_CLOSE` 国内市场规则基线；
- 输出 `1d/5d/20d/60d` 四个期限；
- 展示趋势/回撤、指数广度代理、波动、流动性、相关性和集中度；
- 输出 Top Drivers、数据质量和版本血缘；
- development-home 可只读查询生产 PhoenixA，Aegis 没有任何写入客户端。

大盘 S/F 综合预警已经过 2013–2026 的独立事件检验，未达到相对简单基线的增量门禁，因此不能继续把综合分解释成可靠预警。股票级市场广度、持久化 Assessment 和 `PRE_OPEN` 不应在该结论改变前扩张；行业和个股风险可以独立演进。

## 启动

```bash
cd /home/machine/projects/chaos
PYTHONPATH=app/projects/aegis venv/bin/python -m aegis.main \
  -c app/projects/aegis/config/config.yaml -e development-home
```

## 测试

```bash
cd /home/machine/projects/chaos/app/projects/aegis
PYTHONPATH=. ../../../venv/bin/python -m pytest tests -q
```

## 大盘模型离线证伪

该工具只调用 development-home 配置指向的 PhoenixA GET API，逐段缓存生产输入并在本地生成 JSON/Markdown；不会写入 PhoenixA、数据库或 Aegis 业务结果。

```bash
cd /home/machine/projects/chaos/app/projects/aegis
../../../venv/bin/python tools/evaluate_domestic_market_signals.py \
  --config config/config.yaml \
  --environment development-home \
  --start-date 2010-01-01 \
  --end-date 2026-09-03 \
  --breadth-chunk-days 100 \
  --request-interval-seconds 3 \
  --cache-dir /tmp/aegis-market-falsification-cache-v1 \
  --output-dir /tmp/aegis-market-falsification-v1
```

生产全市场广度冷查询在 250/500 日窗口会触发约 60 秒服务端超时；100 日串行分块是当前已验证的安全设置。成功响应会立即落盘，任务中断后可复用缓存。报告中的事件标签由 CSI300 回撤/波动和 31 个申万一级行业广度独立定义，不使用待检的个股广度候选字段。

## 接口

```text
GET /health
GET /api/v1/risk/domestic-market/assessments/latest?snapshot_type=POST_CLOSE
```
