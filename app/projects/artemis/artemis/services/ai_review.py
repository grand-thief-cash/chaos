"""Independent AI review service for anonymous structured evidence packets."""
from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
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
        runtime_enabled = getattr(config, 'runtime_enabled', False)
        api_key = os.getenv(config.api_key_env, "").strip() if not runtime_enabled else ''
        if not api_key and not runtime_enabled:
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
        if runtime_enabled:
            return self._runtime_review(config, evidence, system_prompt)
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

    @staticmethod
    def _runtime_review(config, evidence, system_prompt):
        token=os.getenv(config.runtime_token_env,'').strip()
        credential_file=getattr(config,'runtime_credential_file',None)
        if not token and credential_file:
            try:
                lines=Path(credential_file).expanduser().read_text().splitlines()
                token=next((line.split('=',1)[1].strip() for line in lines
                  if line.startswith(config.runtime_token_env+'=')),'')
            except OSError: pass
        if not token: raise AIReviewUnavailable('Leto service credential is not configured')
        fields=['overall_assessment','operating_strengths','operating_concerns','growth_assessment',
                'earnings_quality_assessment','financial_health_assessment','watch_items','data_limitations','conclusion']
        array_fields={'operating_strengths','operating_concerns','watch_items','data_limitations'}
        schema={'type':'object','properties':{name:({'type':'array','items':{'type':'string'}}
          if name in array_fields else {'type':'string'}) for name in fields},'required':fields,'additionalProperties':False}
        payload={'delivery':'sync','operation':{'name':'artemis.evidence.interpret','version':'company-operations-v1'},
          'input':{'type':'structured_context','content':evidence},
          'instructions':{'system_prompt':system_prompt,'user_prompt':'请审查以下匿名经营证据：',
            'response_mode':'json_schema','response_schema':schema,'prompt_id':'artemis-company-operations','prompt_version':'1'},
          'model_preferences':{'preferred':[config.runtime_model],'allow_fallback':False},
          'deadline_seconds':min(1800,max(1,int(config.timeout_seconds))), 'max_tokens':config.maximum_output_tokens,
          'temperature':config.temperature,'max_attempts':2,'repair_format':True}
        key=str(uuid.uuid4())
        try:
            with httpx.Client(timeout=config.timeout_seconds+10) as client:
                for attempt in range(2):
                    try:
                        response=client.post(config.runtime_base_url.rstrip('/')+'/v1/runs',
                          headers={'Authorization':f'Bearer {token}','Idempotency-Key':key},json=payload)
                        break
                    except (httpx.ConnectError,httpx.ReadTimeout):
                        if attempt: raise
            if response.status_code in {401,403,429,503,504}:
                raise AIReviewUnavailable(f'Leto unavailable (HTTP {response.status_code})')
            if response.status_code!=200: raise AIReviewResponseFormatError('Leto review failed')
            body=response.json(); execution=body['model_execution']
            if body.get('status')!='SUCCEEDED' or not execution.get('actual_model'):
                raise AIReviewResponseFormatError('Leto omitted successful model identity')
            if not isinstance(body.get('result'),dict): raise AIReviewResponseFormatError('Leto omitted review object')
            return {'provider':execution['provider'],'requested_model':execution['requested_model'],
              'routed_model':execution['actual_model'],'anonymous_input':True,
              'format_repaired':execution.get('format_repaired',False),'review':body['result'],
              'runtime_run_id':body['run_id'],'model_attempts':body.get('attempts',[])}
        except httpx.HTTPError as exc: raise AIReviewUnavailable('Leto transport unavailable') from exc
        except (KeyError,TypeError,ValueError) as exc: raise AIReviewResponseFormatError('Leto invalid response envelope') from exc
