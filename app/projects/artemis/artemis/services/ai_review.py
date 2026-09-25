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


class AIReviewService:
    """Provider-neutral business boundary with an OpenRouter first adapter."""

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
        with httpx.Client(timeout=config.timeout_seconds) as client:
            response = client.post(
                f"{config.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
        response.raise_for_status()
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        match = _FENCE_RE.match(content or "")
        parsed = json.loads(match.group(1) if match else content)
        if not isinstance(parsed, dict):
            raise ValueError("AI review did not return a JSON object")
        return {
            "provider": config.provider,
            "requested_model": config.model,
            "routed_model": body.get("model") or config.model,
            "anonymous_input": True,
            "review": parsed,
        }
