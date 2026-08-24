"""Deliberately small industry-card pilots for Opportunity Discovery.

The configuration below is a research checklist, not a generic series registry.
It names the eight questions that matter for each pilot industry and explicitly
marks whether Artemis has a direct observation, only a limited proxy, or no data.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Dict, List, Optional

from artemis.core.clients.phoenixA_client import PhoenixAClient
from artemis.services.opportunity_discovery import (
    _build_client,
    get_change_summary,
)


CAPEX_SYMBOLS = ["AAPL", "MSFT", "AMZN", "GOOGL", "META", "NVDA", "AVGO"]

INDUSTRY_CARD_SPECS: Dict[str, Dict[str, Any]] = {
    "pcb": {
        "industry_code": "pcb",
        "name": "PCB / 高速互连",
        "thesis": "先验证 AI 基础设施投资能否传导到高端 PCB 的订单、价格与产能利用率。",
        "indicators": [
            {
                "code": "HYPERSCALER_CAPEX",
                "name": "大型科技公司 CapEx",
                "phase": "leading",
                "availability": "direct",
                "source": "SEC CompanyFacts",
                "description": "观察 AI 与云基础设施投资强度；按公司展示标准财年累计值，不把七家公司简单相加。",
                "preferred_period": "12m",
                "reference": {"domain": "capex_group", "symbols": CAPEX_SYMBOLS},
                "limitation": "只比较同一公司、同一财季、相同累计长度；缺少可对齐上年数据时不生成同比。",
            },
            {
                "code": "AI_SERVER_SHIPMENTS",
                "name": "AI 服务器出货量",
                "phase": "leading",
                "availability": "missing",
                "source": "待接入",
                "description": "验证 AI 服务器数量是否形成真实硬件需求。",
                "next_action": "寻找可长期维护的季度出货量或供应链调研数据。",
            },
            {
                "code": "GPU_SERVER_DEMAND",
                "name": "GPU 服务器需求",
                "phase": "leading",
                "availability": "missing",
                "source": "待接入",
                "description": "区分普通服务器更新与高层数 PCB 密集的 GPU 服务器需求。",
                "next_action": "需要 GPU 服务器订单、交付或可信渠道调查数据。",
            },
            {
                "code": "HIGH_SPEED_PCB_ORDERS",
                "name": "高速 PCB 订单",
                "phase": "leading",
                "availability": "missing",
                "source": "待接入",
                "description": "最接近行业景气拐点的订单信号。",
                "next_action": "优先从龙头公告、调研纪要或行业协会寻找订单口径。",
            },
            {
                "code": "CCL_PRICE_COPPER_PROXY",
                "name": "覆铜板价格环境",
                "phase": "coincident",
                "availability": "proxy",
                "source": "Sina / AKShare",
                "description": "当前只有沪铜连续合约，可观察部分原料价格环境。",
                "preferred_period": "3m",
                "reference": {"domain": "futures", "symbol": "CU0", "source": "sina_akshare"},
                "limitation": "铜期货不是 CCL 报价，不能替代铜箔、树脂和加工费。",
                "next_action": "接入可审计的铜箔与 CCL 报价后移除代理标记。",
            },
            {
                "code": "US_PCB_PPI",
                "name": "美国裸 PCB 制造业 PPI",
                "phase": "coincident",
                "availability": "direct",
                "source": "FRED / BLS",
                "description": "观察美国裸 PCB 制造环节的价格环境。",
                "preferred_period": "3m",
                "reference": {"domain": "industry", "series_code": "US_PCB_PPI", "source": "fred"},
                "limitation": "美国行业 PPI 不等于中国高端 PCB 的报价与利润率。",
            },
            {
                "code": "PCB_UTILIZATION",
                "name": "PCB 产能利用率",
                "phase": "coincident",
                "availability": "missing",
                "source": "待接入",
                "description": "判断订单是否真正转化为产线紧张程度。",
                "next_action": "需要协会或龙头公司可比较的利用率披露。",
            },
            {
                "code": "PCB_ASP_BACKLOG",
                "name": "PCB ASP 与龙头在手订单",
                "phase": "lagging",
                "availability": "missing",
                "source": "待接入",
                "description": "确认景气是否已经反映到售价和收入兑现。",
                "next_action": "从财报、公告和业绩会提取可追溯的 ASP/订单指标。",
            },
        ],
    },
    "memory": {
        "industry_code": "memory",
        "name": "Memory / 存储周期",
        "thesis": "先找价格与库存拐点，再确认利用率、资本开支和 AI/HBM 需求是否独立共振。",
        "indicators": [
            {
                "code": "DRAM_PRICE",
                "name": "DRAM 现货与合约价格",
                "phase": "leading",
                "availability": "missing",
                "source": "待接入",
                "description": "存储周期最直接的价格信号。",
                "next_action": "需要合法、稳定并允许长期保存的 DRAM 报价源。",
            },
            {
                "code": "NAND_PRICE",
                "name": "NAND 现货与合约价格",
                "phase": "leading",
                "availability": "missing",
                "source": "待接入",
                "description": "验证 NAND 是否与 DRAM 同步进入补库或涨价。",
                "next_action": "需要合法、稳定并允许长期保存的 NAND 报价源。",
            },
            {
                "code": "HBM_DEMAND_PRICE",
                "name": "HBM 需求与价格",
                "phase": "leading",
                "availability": "missing",
                "source": "待接入",
                "description": "区分传统存储周期与 AI 带来的结构性需求。",
                "next_action": "优先寻找厂商披露、产能规划和可审计的供需数据。",
            },
            {
                "code": "MEMORY_INVENTORY",
                "name": "渠道与厂商库存",
                "phase": "coincident",
                "availability": "missing",
                "source": "待接入",
                "description": "价格反弹若没有库存下降，持续性通常较弱。",
                "next_action": "建立厂商库存天数与渠道库存周数的同口径序列。",
            },
            {
                "code": "MEMORY_UTILIZATION",
                "name": "晶圆厂产能利用率",
                "phase": "coincident",
                "availability": "missing",
                "source": "待接入",
                "description": "确认减产、复产和供给纪律。",
                "next_action": "需要存储厂商或研究机构的可持续利用率数据。",
            },
            {
                "code": "MEMORY_MAKER_CAPEX",
                "name": "存储厂商 CapEx",
                "phase": "leading",
                "availability": "missing",
                "source": "待接入",
                "description": "跟踪供给扩张及设备订单周期。",
                "next_action": "下一批 SEC 白名单应优先评估 Micron，并补充亚洲厂商披露。",
            },
            {
                "code": "AI_CAPEX_MEMORY_PROXY",
                "name": "AI 基础设施 CapEx",
                "phase": "leading",
                "availability": "proxy",
                "source": "SEC CompanyFacts",
                "description": "作为 AI/HBM 下游需求环境；按公司展示标准财年累计值，不直接代表存储采购量。",
                "preferred_period": "12m",
                "reference": {"domain": "capex_group", "symbols": CAPEX_SYMBOLS},
                "limitation": "CapEx 同时购买计算、网络、机房等资产；只做同财季同累计长度同比，不能映射成 Memory 数量。",
            },
            {
                "code": "US_SEMICONDUCTOR_PPI",
                "name": "美国半导体制造业 PPI",
                "phase": "lagging",
                "availability": "proxy",
                "source": "FRED / BLS",
                "description": "只观察广义半导体制造价格环境。",
                "preferred_period": "3m",
                "reference": {"domain": "industry", "series_code": "US_SEMICONDUCTOR_PPI", "source": "fred"},
                "limitation": "广义半导体 PPI 不是 DRAM、NAND 或 HBM 报价。",
            },
        ],
    },
}


def _identity_maps(client: PhoenixAClient) -> Dict[str, Dict[str, int]]:
    industry = {
        str(row.get("series_code") or ""): int(row["series_id"])
        for row in client.list_industry_series()
        if row.get("series_id") is not None
    }
    spots = {
        str(row.get("spot_code") or ""): int(row["spot_id"])
        for row in client.list_commodity_spots()
        if row.get("spot_id") is not None
    }
    futures_rows = client.get_securities(
        asset_type="futures", market="zh", limit=100,
    )
    futures = {
        str(row.get("symbol") or "").upper(): int(row["security_id"])
        for row in futures_rows.values()
    }
    company_rows = client.get_securities(
        symbols=CAPEX_SYMBOLS, asset_type="stock", market="us", limit=100,
    )
    companies = {
        str(row.get("symbol") or "").upper(): int(row["security_id"])
        for row in company_rows.values()
    }
    return {
        "industry": industry, "spots": spots, "futures": futures,
        "companies": companies,
    }


def _summary_for_reference(
    reference: Dict[str, Any],
    identities: Dict[str, Dict[str, int]],
    client: PhoenixAClient,
    start_date: str,
    end_date: str,
    change_loader: Callable[..., Dict[str, Any]],
) -> List[Dict[str, Any]]:
    domain = reference.get("domain")
    if domain == "capex_group":
        result = []
        for symbol in reference.get("symbols", []):
            identity_id = identities["companies"].get(symbol)
            if identity_id:
                result.append(change_loader(
                    domain="capex", identity_id=identity_id, source="sec",
                    start_date=start_date, end_date=end_date, client=client,
                ))
        return result
    if domain == "spot_group":
        result = []
        for spot_code in reference.get("spot_codes", []):
            identity_id = identities["spots"].get(str(spot_code or ""))
            if not identity_id:
                raise ValueError(f"industry-card spot identity missing: {spot_code}")
            result.append(change_loader(
                domain="spot", identity_id=identity_id,
                source=str(reference.get("source") or "akshare"),
                start_date=start_date, end_date=end_date, client=client,
            ))
        return result
    if domain == "industry_group":
        result = []
        for series_code in reference.get("series_codes", []):
            identity_id = identities["industry"].get(str(series_code or ""))
            if not identity_id:
                raise ValueError(f"industry-card series identity missing: {series_code}")
            result.append(change_loader(
                domain="industry", identity_id=identity_id,
                source=str(reference.get("source") or ""),
                start_date=start_date, end_date=end_date, client=client,
            ))
        return result
    if domain == "industry":
        identity_id = identities["industry"].get(str(reference.get("series_code") or ""))
    elif domain == "futures":
        identity_id = identities["futures"].get(str(reference.get("symbol") or "").upper())
    else:
        identity_id = None
    if not identity_id:
        raise ValueError(f"industry-card identity missing: {reference}")
    return [change_loader(
        domain=domain,
        identity_id=identity_id,
        source=str(reference.get("source") or ""),
        start_date=start_date,
        end_date=end_date,
        client=client,
    )]


def build_industry_card(
    card_code: str,
    *,
    client: PhoenixAClient,
    identities: Optional[Dict[str, Dict[str, int]]] = None,
    start_date: str = "2015-01-01",
    end_date: str = "",
    change_loader: Callable[..., Dict[str, Any]] = get_change_summary,
) -> Dict[str, Any]:
    spec = INDUSTRY_CARD_SPECS.get(card_code)
    if spec is None:
        raise ValueError(f"unsupported industry card: {card_code}")
    end_date = end_date or date.today().isoformat()
    identities = identities or _identity_maps(client)
    indicators: List[Dict[str, Any]] = []
    for raw_indicator in spec["indicators"]:
        indicator = {
            key: value for key, value in raw_indicator.items()
            if key not in {"reference", "references"}
        }
        indicator["summaries"] = []
        references = list(raw_indicator.get("references") or [])
        if raw_indicator.get("reference"):
            references.append(raw_indicator["reference"])
        if references:
            try:
                for reference in references:
                    indicator["summaries"].extend(_summary_for_reference(
                        reference, identities, client, start_date, end_date, change_loader,
                    ))
                max_freshness_days = raw_indicator.get("max_freshness_days")
                if max_freshness_days is not None:
                    for summary in indicator["summaries"]:
                        coverage = summary.setdefault("coverage", {})
                        freshness_days = coverage.get("freshness_days")
                        if coverage.get("row_count", 0) and freshness_days is not None:
                            coverage["freshness_status"] = (
                                "stale" if freshness_days > max_freshness_days else "current"
                            )
                populated = [
                    item for item in indicator["summaries"]
                    if item.get("coverage", {}).get("row_count", 0)
                ]
                if not populated:
                    indicator["runtime_status"] = "empty"
                elif all(
                    item.get("coverage", {}).get("freshness_status") == "stale"
                    for item in populated
                ):
                    indicator["runtime_status"] = "stale"
                else:
                    indicator["runtime_status"] = "ready"
            except Exception as exc:
                indicator["runtime_status"] = "error"
                indicator["runtime_error"] = str(exc)
        else:
            indicator["runtime_status"] = "missing"
        indicators.append(indicator)

    capability = {
        availability: sum(1 for item in indicators if item["availability"] == availability)
        for availability in ("direct", "proxy", "missing")
    }
    return {
        "industry_code": spec["industry_code"],
        "name": spec["name"],
        "thesis": spec["thesis"],
        "validation_rule": spec.get("validation_rule", ""),
        "causal_chain": spec.get("causal_chain", []),
        "capability": capability,
        "indicator_count": len(indicators),
        "indicators": indicators,
    }


def get_industry_cards(
    *,
    start_date: str = "2015-01-01",
    end_date: str = "",
) -> Dict[str, Any]:
    if end_date and start_date > end_date:
        raise ValueError("start_date must be <= end_date")
    client = _build_client()
    identities = _identity_maps(client)
    return {
        "generated_at": date.today().isoformat(),
        "cards": [
            build_industry_card(
                card_code,
                client=client,
                identities=identities,
                start_date=start_date,
                end_date=end_date,
            )
            for card_code in ("pcb", "memory")
        ],
    }
