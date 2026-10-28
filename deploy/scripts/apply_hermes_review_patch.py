#!/usr/bin/env python3
"""Apply an independently reviewed, exact JSON-pointer patch to a new report.

Standard library only; intended for the original Hermes session's terminal tool.
No network calls, model calls, source downloads, or changes to the base file.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
from datetime import datetime
from functools import reduce
from hashlib import sha256
import json
import math
import operator
import os
from pathlib import Path
import re
import stat
import tempfile
from zoneinfo import ZoneInfo

STATES = ("满足", "部分满足", "未满足", "数据不足")
TEXT_SECTIONS = {"总体判断", "机会评估", "入场观察", "数据质量审计", "情景分析", "待验证清单", "口径与免责"}
ROW_FIELDS = {
    "指标跟踪": {"name", "quality", "interpretation", "note", "source_ids"},
    "原始数据台账": {"metric", "evidence_type", "quality", "interpretation", "note", "source_ids", "observation_date", "published_at"},
    "计算结果": {"name", "note", "interpretation", "quality"},
    "来源清单": {"verification_status", "supports", "note", "verification_notes"},
    "六项条件明细": {"name", "trigger", "status", "evidence_ids", "counter_evidence", "reason"},
}
SOURCE_METADATA = {"verification_status", "supports", "note", "verification_notes", "published_at", "observation_date",
                   "accessed_at", "fetched_at", "retrieved_at", "upstream_report_object_key"}
NULLABLE_DATES = {"published_at", "observation_date", "accessed_at", "fetched_at", "retrieved_at"}


def encode(value):
    # Same byte encoding as hermes_research.storage.encode, preserving key order.
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(encode(value)).hexdigest()


def strict_equal(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(strict_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(strict_equal(a, b) for a, b in zip(left, right))
    return left == right


def ensure_finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite JSON number is prohibited")
    if isinstance(value, dict):
        for child in value.values():
            ensure_finite(child)
    elif isinstance(value, list):
        for child in value:
            ensure_finite(child)


def no_duplicates(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON object key: " + key)
        value[key] = item
    return value


def checked_path(path, *, output=False):
    target = Path(path).absolute()
    for component in (target, *target.parents):
        if component.is_symlink():
            raise ValueError("symlink paths are prohibited")
    if output:
        if os.path.lexists(target):
            raise ValueError("output already exists; refusing to overwrite")
        if not target.parent.is_dir():
            raise ValueError("output parent directory must already exist")
    elif not target.is_file():
        raise ValueError("input must be an existing regular file")
    return target


def load_file(path):
    target = checked_path(path)
    descriptor = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("input must be a regular file")
        data = stream.read(10_000_001)
    if len(data) > 10_000_000:
        raise ValueError("input exceeds 10MB")
    value = json.loads(data, object_pairs_hook=no_duplicates)
    ensure_finite(value)
    return value


def pointer_parts(pointer):
    if not isinstance(pointer, str) or not pointer.startswith("/") or pointer == "/":
        raise ValueError("patch path must be a non-root JSON pointer")
    result = []
    for token in pointer[1:].split("/"):
        if re.search(r"~(?![01])", token):
            raise ValueError("invalid JSON-pointer escape")
        result.append(token.replace("~1", "/").replace("~0", "~"))
    return result


def member(container, key):
    if isinstance(container, list):
        if not re.fullmatch(r"0|[1-9][0-9]*", key) or int(key) >= len(container):
            raise ValueError("array pointer must name an existing canonical index")
        return int(key)
    if not isinstance(container, dict) or key not in container:
        raise ValueError("patch pointer must name an existing field")
    return key


def at_pointer(value, parts):
    for token in parts:
        value = value[member(value, token)]
    return value


def string_tree(value):
    return isinstance(value, str) or isinstance(value, list) and all(string_tree(v) for v in value)


def source_metadata_change(field, old, replacement):
    if field in NULLABLE_DATES:
        if replacement is not None and not isinstance(replacement, str):
            raise ValueError("source date metadata must be a string or null")
        return
    if field == "upstream_report_object_key":
        if not isinstance(replacement, str) or not replacement.startswith("agent_research/research_report/") or ".." in replacement.split("/"):
            raise ValueError("upstream provenance must name an existing research-object namespace")
        return
    if field == "verification_status":
        ranking = {"未核验": 0, "仅搜索摘要": 1, "已访问原文": 2}
        if old not in ranking or replacement not in ranking or ranking[replacement] > ranking[old]:
            raise ValueError("this offline text patch cannot upgrade original-source access")
        return
    if not string_tree(replacement):
        raise ValueError("source review metadata must remain text or a text list")


def allowed_change(parts, old, replacement, known_sources):
    top = parts[0]
    if top == "报告周期" or top == "生成时间" or top == "数据截止":
        raise ValueError("period, generation time and data cutoff cannot be patched")
    if any(token.lower() in ("url", "uri", "href", "link") for token in parts):
        raise ValueError("source URL fields cannot be patched")
    if top == "数据质量审计" and len(parts) > 1 and parts[1] == "独立内容修订":
        raise ValueError("independent review receipt is generated only by the executor")
    if top == "来源清单" and len(parts) == 2:
        if not isinstance(old, dict) or not isinstance(replacement, dict):
            raise ValueError("source object replacement requires the complete original object")
        if old.get("source_id") != replacement.get("source_id") or old.get("url") != replacement.get("url"):
            raise ValueError("source identity and URL must remain unchanged")
        for field in old.keys() | replacement.keys():
            if field not in SOURCE_METADATA:
                if field not in old or field not in replacement or not strict_equal(old[field], replacement[field]):
                    raise ValueError("source object changes an immutable field")
            elif field not in replacement:
                raise ValueError("source metadata must be explicitly corrected rather than deleted")
            elif field not in old or not strict_equal(old[field], replacement[field]):
                source_metadata_change(field, old.get(field), replacement[field])
        return
    if top == "原始数据台账" and len(parts) == 3 and parts[2] in ("published_at", "observation_date"):
        if old is not None and not isinstance(old, str) or replacement is not None and not isinstance(replacement, str):
            raise ValueError("ledger date corrections must remain strings or null")
        return
    if parts == ["总体判断", "六项条件汇总"]:
        if not isinstance(old, dict) or not isinstance(replacement, dict) or old.keys() != replacement.keys():
            raise ValueError("condition summary replacement must preserve its exact keys")
        for key in old:
            if key in (*STATES, "总计", "总数"):
                if type(replacement[key]) is not int or replacement[key] < 0:
                    raise ValueError("condition counts must be nonnegative integers")
            elif not strict_equal(old[key], replacement[key]):
                raise ValueError("condition summary metadata must remain unchanged")
        return
    if parts[:2] == ["总体判断", "六项条件汇总"]:
        raise ValueError("patch the exact complete condition summary, not individual count fields")
    if top in ROW_FIELDS:
        if len(parts) < 3 or not re.fullmatch(r"0|[1-9][0-9]*", parts[1]) or parts[2] not in ROW_FIELDS[top]:
            raise ValueError("row field is outside the explicit review allowlist")
        field = parts[2]
        if field == "status":
            if len(parts) != 3 or replacement not in STATES:
                raise ValueError("condition status must be one of the four existing states")
            return
        if field in ("evidence_ids", "source_ids"):
            if len(parts) != 3 or not isinstance(replacement, list) or any(not isinstance(v, str) or v not in known_sources for v in replacement):
                raise ValueError("evidence references may only name existing report sources")
            return
        if top == "来源清单" and field == "verification_status":
            if len(parts) != 3:
                raise ValueError("source verification status must name its exact field")
            source_metadata_change(field, old, replacement)
            return
        if field == "evidence_type" and replacement not in ("事实", "计算", "推断", "待验证"):
            raise ValueError("unknown ledger evidence type")
    elif top not in TEXT_SECTIONS or len(parts) < 2:
        raise ValueError("patch path is outside explicit report review sections")
    if not string_tree(old) or not string_tree(replacement):
        raise ValueError("only text leaves or text lists may be changed outside condition counts/references")


def condition_counts(report, explicit_summary):
    rows = report.get("六项条件明细")
    summary = report.get("总体判断", {}).get("六项条件汇总")
    if not isinstance(rows, list) or len(rows) != 6 or not isinstance(summary, dict):
        raise ValueError("six original conditions and their summary are required")
    statuses = [row.get("status") for row in rows]
    if any(status not in STATES for status in statuses) or any(key not in summary for key in STATES):
        raise ValueError("condition states or summary are incomplete")
    counts = Counter(statuses)
    corrected = copy.deepcopy(summary)
    for state in STATES:
        corrected[state] = counts[state]
    for key in ("总计", "总数"):
        if key in corrected:
            corrected[key] = 6
    if explicit_summary and not strict_equal(corrected, summary):
        raise ValueError("supplied summary replacement disagrees with the six revised conditions")
    report["总体判断"]["六项条件汇总"] = corrected
    conclusion = report.get("入场观察", {}).get("当前观察结论", "")
    for number, state in re.findall(r"(\d+)项(部分满足|未满足|数据不足|满足)", conclusion):
        if int(number) != counts[state]:
            raise ValueError("entry-observation count text disagrees with revised conditions")
    return {"path": "/总体判断/六项条件汇总", "expected": summary, "replacement": corrected,
            "reason": "从六项状态确定性重新统计；不涉及金融观测数字"} if not strict_equal(summary, corrected) else None


def arithmetic_checks(report):
    results = []
    for row in report.get("计算结果", []):
        operation, claimed = row.get("operation"), row.get("result")
        receipt = {"name": row.get("name"), "operation": operation, "supplied_result": claimed}
        if claimed is None:
            results.append({**receipt, "status": "unavailable", "scope": "原结果缺失，未填入新金融数字"})
            continue
        if type(claimed) not in (int, float) or not math.isfinite(claimed):
            raise ValueError("calculation result must be finite numeric data or null")
        try:
            if operation == "pct_change":
                operands = row["inputs"]
                values = [operands["current"], operands["previous"]]
                if any(type(v) not in (int, float) for v in values):
                    raise ValueError("calculation operands must be numeric")
                calculated = (values[0] / values[1] - 1) * 100
            elif operation in ("add", "subtract", "multiply", "divide"):
                values = row["inputs"]
                if not isinstance(values, list) or len(values) < 2 or any(type(v) not in (int, float) for v in values):
                    raise ValueError("calculation operands must be a numeric list")
                function = {"add": operator.add, "subtract": operator.sub, "multiply": operator.mul, "divide": operator.truediv}[operation]
                calculated = reduce(function, values)
            else:
                results.append({**receipt, "status": "not_recomputed", "scope": "本工具没有实现此运算，不声称已复算"})
                continue
            if not math.isfinite(calculated) or abs(calculated - claimed) > max(.02, abs(calculated) * .001):
                raise ValueError("existing arithmetic disagrees with its unchanged inputs")
            results.append({**receipt, "status": "recomputed", "recomputed": calculated,
                            "scope": "只复算原输入，未独立核验输入的金融事实"})
        except (KeyError, TypeError, ZeroDivisionError, OverflowError) as exc:
            raise ValueError("existing calculation cannot be recomputed safely") from exc
    return results


def apply_document(base, document, *, clock=None):
    ensure_finite(base)
    ensure_finite(document)
    if not isinstance(base, dict) or not isinstance(base.get("数据质量审计"), dict):
        raise ValueError("base must be the report object, not its publication envelope")
    if not isinstance(document, dict) or not isinstance(document.get("review_id"), str) or not document["review_id"].strip():
        raise ValueError("independent review_id is required")
    base_sha = digest(base)
    if document.get("base_report_sha256") != base_sha:
        raise ValueError("base report checksum does not match the independent review")
    patches = document.get("patches")
    if not isinstance(patches, list) or not 1 <= len(patches) <= 200:
        raise ValueError("a nonempty bounded exact patch list is required")
    known_sources = {row["source_id"] for row in base.get("来源清单", [])}
    paths, approved = [], []
    report = copy.deepcopy(base)
    for patch in patches:
        if not isinstance(patch, dict) or any(key not in patch for key in ("path", "expected", "replacement", "reason", "evidence_refs")):
            raise ValueError("each exact patch needs path, expected, replacement, reason and evidence_refs")
        parts = pointer_parts(patch["path"])
        if any(parts != other and (parts[:len(other)] == other or other[:len(parts)] == parts) for other in paths):
            raise ValueError("overlapping parent/child patch paths are prohibited")
        paths.append(parts)
        # Explicit repeated paths are an ordered CAS chain. Every expected value
        # must match the immediately preceding in-memory result, never a fuzzy
        # match or an implicit append. Publication still occurs only after all
        # checks and final invariants pass.
        current = at_pointer(report, parts)
        if not strict_equal(current, patch["expected"]):
            raise ValueError("CAS expected type/value mismatch at " + patch["path"])
        nullable_date = len(parts) == 3 and parts[0] == "原始数据台账" and parts[2] in ("published_at", "observation_date")
        if type(current) is not type(patch["replacement"]) and not nullable_date:
            raise ValueError("replacement must preserve the exact field type")
        if not isinstance(patch["reason"], str) or not patch["reason"].strip() or not isinstance(patch["evidence_refs"], list) or not patch["evidence_refs"]:
            raise ValueError("each correction requires an explicit reason and independent source references")
        for reference in patch["evidence_refs"]:
            if isinstance(reference, dict) and reference.get("source_id") is not None and reference["source_id"] not in known_sources:
                raise ValueError("patch evidence references an unknown report source")
        allowed_change(parts, current, patch["replacement"], known_sources)
        approved.append(copy.deepcopy(patch))
        parent = at_pointer(report, parts[:-1])
        parent[member(parent, parts[-1])] = copy.deepcopy(patch["replacement"])
    count_repair = condition_counts(report, ["总体判断", "六项条件汇总"] in paths)
    calculations = arithmetic_checks(report)
    moment = (clock or datetime.now(ZoneInfo("Asia/Shanghai"))).astimezone(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    report["生成时间"] = moment
    receipt = {"review_id": document["review_id"], "base_report_sha256": base_sha, "patch_document_sha256": digest(document),
        "原生成时间": base.get("生成时间"), "实际修订执行时间": moment,
        "执行工具": "apply_hermes_review_patch.py", "patches": approved, "CAS顺序": "按补丁列表顺序在内存逐项核对；所有检查通过后才发布新文件",
        "条件统计重算": count_repair, "原输入计算复核": calculations,
        "本工具新增网络取文次数": 0,
        "scope": "由独立内容审计提出逐字段更正，原Hermes会话通过终端运行确定性CAS工具；本工具不联网，不把审计意见或原有摘要冒充新取得的原文证据，未新增金融观测数值，原始报告和raw保持不变。",
        "数据时点说明": "仅更新实际修订生成时间；数据截止、来源观察期与取数边界沿用原报告。"}
    if "独立内容修订" in base["数据质量审计"]:
        receipt["上一独立内容修订"] = copy.deepcopy(base["数据质量审计"]["独立内容修订"])
    report["数据质量审计"]["独立内容修订"] = receipt
    ensure_finite(report)
    return report, receipt


def apply_files(base_path, patch_path, output_path, *, clock=None):
    output = checked_path(output_path, output=True)
    base, patch = load_file(base_path), load_file(patch_path)
    report, receipt = apply_document(base, patch, clock=clock)
    content = encode(report)
    # Publish a fully written inode via an exclusive hard link. os.replace would
    # overwrite a file created between the existence check and publication.
    descriptor, temporary_name = tempfile.mkstemp(prefix=".review-", suffix=".json.tmp", dir=output.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        checked_path(output, output=True)
        os.link(temporary, output, follow_symlinks=False)
    finally:
        temporary.unlink(missing_ok=True)
    return {"output": str(output), "report_sha256": sha256(content).hexdigest(), "review_id": receipt["review_id"],
            "applied_patch_count": len(receipt["patches"]), "model_calls_by_this_tool": 0, "network_calls_by_this_tool": 0,
            "receipt_pointer": "/数据质量审计/独立内容修订"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--patch", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    print(json.dumps(apply_files(args.base, args.patch, args.output), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
