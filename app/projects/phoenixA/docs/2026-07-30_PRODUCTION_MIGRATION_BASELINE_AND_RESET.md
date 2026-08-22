# PhoenixA 干净迁移基线与受控 rebaseline

更新日期：2026-08-22

## 1. 当前结论

PhoenixA 的 PostgreSQL migration 保持一张表只有一份最终定义：

- `0000_data_source_registry.sql` 创建稳定的数据源注册表和兼容 alias；
- `0001`～`0011` 中所有持久化 `source` 字段直接定义为 `SMALLINT` 外键；
- `0012_ods_market_data_foundation.sql` 直接创建宏观指标、个股估值和盈利预测专表；
- migration 目录不包含 `ALTER TABLE` 或 `DROP TABLE`；
- 已部署环境的结构升级由显式的 `cmd/schemaops` 运维工具完成，不把一次性修补混入 migration 链。

最终领域边界：

- `ods.macro_indicator_daily`：`series_id + observation_date + source`，纵向 `date/type/value`；
- `ods.security_valuation_daily`：`security_id + trade_date + source`，个股估值宽表；
- `ods.earnings_consensus_snapshot`：`security_id + as_of_date + fiscal_year + source`，盈利预测宽表；
- `govern.macro_series_registry`：宏观 series 的稳定 ID、code、单位和供应商字段映射；
- `govern.data_source_registry`：数据源稳定 ID；业务 API 仍暴露可读 code。

## 2. 2026-08-22 上线前审计

| 项目 | 开发 `security_dev` | 生产 `security_prod` |
|---|---:|---:|
| `ods.security_registry` | 11,154 | 10,497 |
| `ods.research_report_download_record` | 659 | 97,951 |
| `ods.market_observation_daily` | 149,401 | 0 |
| `ods.financial_statement` | 6,813 | 0 |
| `ods.corporate_action` | 57 | 0 |
| `ods.equity_structure` | 223 | 0 |
| `ods.taxonomy_category` / DWD flags | 511 / 511 | 0 / 0 |
| Govern 字典 | 3 / 565 / 76 | 3 / 565 / 76 |

上线前所有相关 `source` 列仍为文本类型。生产旧市场观测表为空；生产研报表有数据，必须原地转换并保持行数不变。

## 3. `schemaops` 安全边界

只读审计：

```bash
PHOENIXA_DB_DSN="$DSN" go run ./cmd/schemaops audit
```

受控 rebaseline：

```bash
PHOENIXA_DB_DSN="$DSN" go run ./cmd/schemaops rebaseline \
  --migration-dir ./migrations/postgresql/security \
  --confirm '<database>:REBASELINE_SOURCE_OBSERVATIONS'
```

如果旧 `market_observation_daily` 有可重抓数据，必须额外显式传入：

```bash
--drop-market-data
```

工具在单个 PostgreSQL 事务中执行，并且：

1. 获取 advisory transaction lock；
2. 记录 `security_registry` 和研报行数；
3. 创建/校验 source registry；
4. 预检所有历史 source 值，遇到未知值立即回滚；
5. 原地把 14 个历史 `source` 列转换为 `SMALLINT` 并添加外键；
6. 只删除旧 `market_observation_daily`，创建三个领域专表；
7. 用数值 source ID 重新生成 Govern seeds；
8. 校验保留表行数、source 类型、新旧表存在性后才提交。

除旧市场观测表外，工具不会删除业务数据。特别是：

- `ods.security_registry` 永久保留；
- `ods.research_report_download_record` 永久保留；
- 财务报表、公司行为、股本、taxonomy、Govern 和 Atlas 数据均原地转换；
- `_migrations` 保留，并登记最前置的 `0000_data_source_registry.sql`。

## 4. 开发环境验收顺序

1. 停止开发 PhoenixA/Artemis 写入；
2. 执行 `schemaops audit`；
3. 使用 `--drop-market-data` 执行 rebaseline；
4. 再次 audit，确认旧表消失、新表存在、所有 source 为 `smallint`；
5. 启动新 PhoenixA，验证健康检查、source registry、macro series 和三组领域 API；
6. 启动新 Artemis，运行三个下载任务 smoke；
7. 验证写入行数、水位和查询返回的 source code。

## 5. 生产上线顺序

1. 确认 Cronjob 相关任务保持暂停；
2. 停止生产 Artemis 和 PhoenixA；
3. 备份 `security_registry`、`research_report_download_record` 和 `_migrations`；
4. 执行生产 `schemaops audit`，旧市场表必须为 0 行；
5. 不带 `--drop-market-data` 执行生产 rebaseline；
6. 再次 audit，重点核对研报仍为 97,951 行；
7. 部署并启动 PhoenixA、Artemis；
8. 执行生产 API smoke 和三个数据任务回补；
9. 验证宏观、估值、盈利预测新表的数据范围和幂等 watermark；
10. 本次不自动恢复 Cronjob 调度，由验收结果决定恢复窗口。

## 6. 失败与恢复

rebaseline 在单事务中执行。任何 source 未注册、DDL 失败、保留表行数变化或最终结构不一致都会整体回滚。

如果服务部署失败：

- 保持 Cronjob 暂停；
- 回滚 PhoenixA/Artemis 镜像；
- 不恢复旧市场观测表数据，因为该数据可由上游重抓；
- 若保留表校验异常，使用上线前备份恢复，并停止后续数据任务。
