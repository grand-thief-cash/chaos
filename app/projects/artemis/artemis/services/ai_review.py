"""Independent AI review service for anonymous structured evidence packets."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict

import httpx

from artemis.core import cfg_mgr


_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class AIReviewUnavailable(RuntimeError):
    pass


class AIReviewResponseFormatError(RuntimeError):
    pass


class AIReviewService:
    """Provider-neutral business boundary with an OpenRouter first adapter."""

    @staticmethod
    def _parse_json_object(content: Any) -> Dict[str, Any]:
        if not isinstance(content, str) or not content.strip():
            raise AIReviewResponseFormatError("AI review returned empty or non-text content")

        raw = content.strip().lstrip("\ufeff")
        match = _FENCE_RE.match(raw)
        candidates = [match.group(1).strip()] if match else [raw]
        first_brace = raw.find("{")
        last_brace = raw.rfind("}")
        if first_brace >= 0 and last_brace > first_brace:
            extracted = raw[first_brace : last_brace + 1]
            if extracted not in candidates:
                candidates.append(extracted)

        last_error: Exception | None = None
        for candidate in candidates:
            try:
                parsed = json.loads(candidate)
            except (TypeError, json.JSONDecodeError) as exc:
                last_error = exc
                continue
            if isinstance(parsed, dict):
                return parsed
            last_error = TypeError("AI review JSON root is not an object")
        raise AIReviewResponseFormatError("AI review did not return valid JSON") from last_error

    @staticmethod
    def _post(config: Any, api_key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with httpx.Client(timeout=config.timeout_seconds) as client:
            response = client.post(
                f"{config.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise AIReviewResponseFormatError("AI review provider returned an invalid envelope")
        return body

    def review_company_operations(self, evidence: Dict[str, Any]) -> Dict[str, Any]:
        config = cfg_mgr.get_config().ai_review
        if not config.enabled:
            raise AIReviewUnavailable("AI review is disabled")
        api_key = os.getenv(config.api_key_env, "").strip()
        if not api_key:
            raise AIReviewUnavailable(f"AI review credential {config.api_key_env} is not configured")

        system_prompt = (
            "你是一名独立、审慎的公司经营质量审查员。输入是匿名公司的结构化财务证据。"
            "不得猜测公司身份，不得讨论股价、PE/PB、目标价、买卖建议或市场情绪。"
            "只分析经营质量、增长变化、盈利质量、现金流、财务健康与需要继续跟踪的指标。"
            "缺失数据必须明确标注，不允许补造业务、渠道或品类事实。"
            "解释分数时遵循score_method：仅role=scored且权重大于零的metrics决定总分。"
            "supplemental_metrics是零权重补充证据，其缺失不扣分；不得将其误写成某模块低分的原因。"
            "current_pulse和最新季报、半年报、TTM用于解释经营变化，不参与年度总分，也不另造动能评分。"
            "同行比较值和缩尾边界以comparison.basis与comparison.unit为准；流动比率可能先映射为绝对分，"
            "不得将0至100分与原始财务比率直接比较，也不得只因单位不同判定计算错误。"
            "现金流证据不等于利润真实性或无审计风险的证明；没有分档标准不能自行称某分数为合格或优秀。"
            "风险标记与缺数须区分，不将任一年亏损或负现金流自动解释为模型硬排除。"
            "输出严格 JSON，键为 overall_assessment, operating_strengths, operating_concerns, "
            "growth_assessment, earnings_quality_assessment, financial_health_assessment, "
            "watch_items, data_limitations, conclusion；数组值使用简洁中文。"
        )
        payload = {
            "model": config.model,
            "temperature": config.temperature,
            "max_tokens": config.maximum_output_tokens,
            "stream": False,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": "请审查以下匿名经营证据：\n" + json.dumps(evidence, ensure_ascii=False),
                },
            ],
        }
        if config.provider == "openrouter":
            payload["provider"] = {"require_parameters": True}
        body = self._post(config, api_key, payload)
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIReviewResponseFormatError("AI review provider omitted response content") from exc

        format_repaired = False
        try:
            parsed = self._parse_json_object(content)
        except AIReviewResponseFormatError:
            repair_payload = {
                "model": config.model,
                "temperature": 0,
                "max_tokens": config.maximum_output_tokens,
                "stream": False,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "把用户给出的审查文本转换为严格合法的 JSON 对象。只修复格式，不添加新事实；"
                            "不得输出 Markdown、代码围栏或任何 JSON 之外的文字。"
                        ),
                    },
                    {"role": "user", "content": str(content)},
                ],
            }
            if config.provider == "openrouter":
                repair_payload["provider"] = {"require_parameters": True}
            repaired_body = self._post(config, api_key, repair_payload)
            try:
                repaired_content = repaired_body["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as exc:
                raise AIReviewResponseFormatError("AI review repair omitted response content") from exc
            parsed = self._parse_json_object(repaired_content)
            body = repaired_body
            format_repaired = True
        return {
            "provider": config.provider,
            "requested_model": config.model,
            "routed_model": body.get("model") or config.model,
            "anonymous_input": True,
            "format_repaired": format_repaired,
            "review": parsed,
        }
