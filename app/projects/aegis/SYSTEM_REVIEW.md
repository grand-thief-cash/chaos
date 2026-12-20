# 美股日报的系统事件复核

用于 PRD 4.2 §8、§12.3、E10 和 E11。仅适用于启用本地试运行的 Linux 主机。默认无登记，页面显示待核。只有已获批准的规则和指定复核人的实际结论才可录入。一个试运行目录仅供一名可信操作人使用，依赖操作系统的文件权限。复核人字段用于追溯，不提供多人身份认证。

在 Aegis 服务目录，以运行报告的同一用户和虚拟环境执行。每次从标准输入读取一条 JSON 对象。

```sh
AEGIS_US_LOCAL_TRIAL=1 python -m aegis.application.us_system_review < decision.json
```

收到时刻由本机写入。文件位于 `~/.local/share/chaos/us-research/system-reviews.jsonl`，首次登记时建立，操作按顺序追加。保留原始日志，避免手动改写。录入前核对字段，已封存的报告不回填。原文、密钥和私人联系方式不写入记录。日志校验值用于比较可见版本，不能替代签名。

每次提供 `action`、`rule_id`、`reviewer`、`reason` 和 `reference`。后两者是复核理由和依据定位。时间使用含时区的 ISO 8601 格式。布尔值使用 JSON 的 true 或 false。

| 操作 | 其他字段和要求 |
|---|---|
| REGISTER | `operator` 为权威机构，`function` 取 TRADING 或 SETTLEMENT，`condition` 为异常条件，`recovery_source` 为权威恢复来源，`release_condition` 为解除条件。范围固定为非计划、全市场中断。只登记一次，规则必须早于事件 |
| OPEN | `event_id`、`source`、`event_type` 为 OUTAGE、`function`、`affected` 为 MARKET、`started`、`known`、`verified` 与 `unplanned` 均为 true、`due` 为下次复核期限。事件 ID 在规则内唯一 |
| RESTORE | 沿用事件 ID、功能和范围，来源必须匹配恢复机构，事件类型改为 RESTORED，提供恢复的 `started`、`known` 和 `verified`。仅在 `other_clear` 为 true 且 `feed_gap` 为 false 时解除对应事件。其他事件仍独立保留 |
| CHECK | 美东交易日收盘后逐条规则复核。提供 `complete` 和 `feed_gap`。必须已核对全日关键来源和所有未结事件。不能从零条公告推断 complete。若发生新中断或恢复，需重新 CHECK |

在当版截止前所有规则复核完整且来源未中断，才纳入信用共同样本。确认的中断在恢复前持续限制新增，逾期只催办。没有事件登记或复核不能产生交易权限。持仓与下单不在此功能内。
