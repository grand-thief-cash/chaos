# Aegis

Aegis 是 Chaos 独立的风险评估服务。它消费 PhoenixA 治理后的数据或已发布 Feature，生成多主体、多期限、可解释、可追溯的风险结果；它不下载原始数据、不直连 PostgreSQL、不维护图谱，也不输出交易指令。

当前 `v0.1.0` 是 Phase 1 Slice 1：

- 支持 A 股 `POST_CLOSE` 国内市场规则基线；
- 输出 `1d/5d/20d/60d` 四个期限；
- 展示趋势/回撤、指数广度代理、波动、流动性、相关性和集中度；
- 输出 Top Drivers、数据质量和版本血缘；
- development-home 可只读查询生产 PhoenixA，Aegis 没有任何写入客户端。

股票级市场广度、持久化 Assessment、`PRE_OPEN`、历史时间线和 Episode 属于后续 Phase 1 Slice。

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

## 接口

```text
GET /health
GET /api/v1/risk/domestic-market/assessments/latest?snapshot_type=POST_CLOSE
```
