import copy
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('apply_review', Path(__file__).parents[1] / 'apply_hermes_review_patch.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.fixture
def inputs(tmp_path):
    statuses = ['满足', '部分满足', '部分满足', '部分满足', '部分满足', '未满足']
    base = {'报告类型': 'isolated cycle report', '报告周期': {'start_date': '2026-10-19', 'end_date': '2026-10-25'},
            '生成时间': '2026-10-28T08:00:00+08:00', '数据截止': {'observation_date': '2026-10-25'},
            '总体判断': {'结论': '旧断言', '六项条件汇总': {'满足': 1, '部分满足': 4, '未满足': 1, '数据不足': 0, '总计': 6, '统计方式': '六项逐项统计'}},
            '入场观察': {'当前观察结论': '仅支持观察'}, '数据质量审计': {'缺失': ['缺少原表']},
            '六项条件明细': [{'id': i+1, 'name': 'condition', 'status': value, 'reason': '待复核', 'evidence_ids': ['S1'], 'counter_evidence': ['摘要读数']} for i,value in enumerate(statuses)],
            '来源清单': [{'source_id': 'S1', 'url': 'https://example.com/original', 'verification_status': '仅搜索摘要'}, {'source_id': 'S2', 'url': 'https://example.com/other', 'verification_status': '已访问原文'}],
            '原始数据台账': [{'metric': 'original value', 'value': 123.45, 'unit': '元', 'source_ids': ['S1'], 'evidence_type': '事实'}],
            '计算结果': [{'name': 'original ratio', 'operation': 'divide', 'inputs': [10, 2], 'result': 5, 'unit': '倍', 'source_ids': ['S1']}],
            '指标跟踪': [{'name': '指标', 'value': 123.45, 'quality': '摘要'}]}
    replacement_summary = {**base['总体判断']['六项条件汇总'], '满足': 0, '数据不足': 1}
    def patch(path, expected, replacement):
        return {'path': path, 'expected': copy.deepcopy(expected), 'replacement': copy.deepcopy(replacement), 'reason': '原证据只支持摘要，修正边界', 'evidence_refs': [{'source_id': 'S1', 'scope': 'existing original evidence'}]}
    document = {'review_id': 'isolated-review', 'base_report_sha256': tool.digest(base), 'patches': [
        patch('/总体判断/结论', '旧断言', '修订后的证据边界'),
        patch('/六项条件明细/0/status', '满足', '数据不足'),
        patch('/六项条件明细/0/evidence_ids', ['S1'], ['S1', 'S2']),
        patch('/总体判断/六项条件汇总', base['总体判断']['六项条件汇总'], replacement_summary)]}
    base_path, patch_path, output = tmp_path/'base.json', tmp_path/'patch.json', tmp_path/'new-report.json'
    base_path.write_bytes(tool.encode(base));patch_path.write_bytes(tool.encode(document))
    return base, document, base_path, patch_path, output, patch


def test_exact_cas_writes_new_report_and_preserves_financial_inputs_and_source_file(inputs):
    base, doc, base_path, patch_path, output, patch = inputs
    before = base_path.read_bytes()
    result = tool.apply_files(base_path, patch_path, output, clock=datetime(2026,10,28,13,0,tzinfo=timezone.utc))
    report = json.loads(output.read_bytes())
    assert base_path.read_bytes() == before
    assert report['总体判断']['结论'] == '修订后的证据边界'
    assert report['原始数据台账'] == base['原始数据台账'] and report['计算结果'] == base['计算结果']
    assert report['报告周期'] == base['报告周期'] and report['来源清单'] == base['来源清单'] and report['数据截止'] == base['数据截止']
    assert report['生成时间'] == '2026-10-28T21:00:00+08:00'
    receipt = report['数据质量审计']['独立内容修订']
    assert receipt['原生成时间'] == base['生成时间'] and receipt['base_report_sha256'] == doc['base_report_sha256']
    assert receipt['patches'] == doc['patches'] and receipt['本工具新增网络取文次数'] == 0
    assert receipt['原输入计算复核'][0]['recomputed'] == 5
    assert result['applied_patch_count'] == 4 and result['model_calls_by_this_tool'] == 0


def test_all_cas_checks_precede_any_new_file_and_type_is_strict(inputs):
    base, doc, base_path, patch_path, output, patch = inputs
    doc['patches'][1]['expected'] = 'wrong original state'
    patch_path.write_bytes(tool.encode(doc));before = base_path.read_bytes()
    with pytest.raises(ValueError, match='CAS expected'):
        tool.apply_files(base_path, patch_path, output)
    assert not output.exists() and base_path.read_bytes() == before
    doc['patches'][1]['expected'] = '满足'
    doc['patches'][3]['expected']['满足'] = True
    with pytest.raises(ValueError, match='CAS expected'):
        tool.apply_document(base, doc)


@pytest.mark.parametrize('path', ['/报告周期/start_date', '/原始数据台账/0/value', '/原始数据台账/0/unit', '/来源清单/0/url', '/计算结果/0/result', '/生成时间', '/数据截止/observation_date', '/总体判断'])
def test_protected_fields_and_parent_objects_cannot_be_changed(inputs, path):
    base, doc, base_path, patch_path, output, patch = inputs
    value = tool.at_pointer(base, tool.pointer_parts(path))
    replacement = 'changed' if isinstance(value, str) else 999 if isinstance(value, (int, float)) else copy.deepcopy(value)
    doc['patches'] = [patch(path, value, replacement)]
    with pytest.raises(ValueError):tool.apply_document(base, doc)


def test_summary_counts_are_recomputed_and_false_narrative_counts_are_rejected(inputs):
    base, doc, base_path, patch_path, output, patch = inputs
    doc['patches'] = doc['patches'][:3]
    report, receipt = tool.apply_document(base, doc)
    assert report['总体判断']['六项条件汇总']['数据不足'] == 1
    assert receipt['条件统计重算']['replacement']['满足'] == 0
    doc['patches'].append(patch('/入场观察/当前观察结论', '仅支持观察', '六项中1项满足、4项部分满足、1项未满足'))
    with pytest.raises(ValueError, match='count text'):tool.apply_document(base, doc)


def test_summary_metadata_unknown_references_and_source_access_upgrades_are_rejected(inputs):
    base, doc, base_path, patch_path, output, patch = inputs
    doc['patches'][3]['replacement']['统计方式'] = 'forged'
    with pytest.raises(ValueError, match='metadata'):tool.apply_document(base, doc)
    doc['patches'] = [patch('/六项条件明细/0/evidence_ids', ['S1'], ['unknown'])]
    with pytest.raises(ValueError, match='existing report sources'):tool.apply_document(base, doc)
    doc['patches'] = [patch('/来源清单/0/verification_status', '仅搜索摘要', '已访问原文')]
    with pytest.raises(ValueError, match='cannot upgrade'):tool.apply_document(base, doc)


def test_output_existing_and_input_output_symlinks_are_rejected(inputs, tmp_path):
    base, doc, base_path, patch_path, output, patch = inputs
    output.write_bytes(b'original output')
    with pytest.raises(ValueError, match='already exists'):tool.apply_files(base_path, patch_path, output)
    assert output.read_bytes() == b'original output'
    output.unlink()
    link = tmp_path/'base-link.json';link.symlink_to(base_path)
    with pytest.raises(ValueError, match='symlink'):tool.apply_files(link, patch_path, output)
    output.symlink_to(tmp_path/'absent.json')
    with pytest.raises(ValueError, match='symlink'):tool.apply_files(base_path, patch_path, output)


def test_exclusive_atomic_publication_never_overwrites_a_racing_output(inputs, monkeypatch):
    base, doc, base_path, patch_path, output, patch = inputs
    link = os.link
    def race(source, target, **kwargs):
        Path(target).write_bytes(b'concurrent existing file')
        return link(source, target, **kwargs)
    monkeypatch.setattr(tool.os, 'link', race)
    with pytest.raises(FileExistsError):tool.apply_files(base_path, patch_path, output)
    assert output.read_bytes() == b'concurrent existing file'
    assert not list(output.parent.glob('.review-*'))


@pytest.mark.parametrize('raw', [b'{"a":NaN}', b'{"a":1e999}', b'{"a":1,"a":2}'])
def test_nonfinite_or_duplicate_json_never_creates_an_output(inputs, raw):
    base, doc, base_path, patch_path, output, patch = inputs
    patch_path.write_bytes(raw)
    with pytest.raises(ValueError):tool.apply_files(base_path, patch_path, output)
    assert not output.exists()


def test_wrong_base_hash_duplicate_pointer_and_wrong_supplied_arithmetic_fail(inputs):
    base, doc, base_path, patch_path, output, patch = inputs
    changed = copy.deepcopy(doc);changed['base_report_sha256'] = '0' * 64
    with pytest.raises(ValueError, match='checksum'):tool.apply_document(base, changed)
    changed = copy.deepcopy(doc);changed['patches'].append(copy.deepcopy(changed['patches'][0]))
    with pytest.raises(ValueError, match='CAS expected'):tool.apply_document(base, changed)
    base['计算结果'][0]['result'] = 10;doc['base_report_sha256'] = tool.digest(base)
    with pytest.raises(ValueError, match='arithmetic disagrees'):tool.apply_document(base, doc)


def test_explicit_source_metadata_and_nullable_ledger_dates_preserve_financial_identity(inputs):
    base, doc, base_path, patch_path, output, patch = inputs
    base['来源清单'][0].update(published_at='2026-10-28', observation_date='2026-10-28')
    base['原始数据台账'][0].update(published_at='2026-10-28', observation_date='2026-10-28')
    source = copy.deepcopy(base['来源清单'][0])
    replacement = {**source, 'published_at': None, 'observation_date': None, 'note': '仅沿用旧页面快照，本次没有重新获取',
        'upstream_report_object_key': 'agent_research/research_report/2026-W43/source/report.json'}
    doc['base_report_sha256'] = tool.digest(base)
    doc['patches'] = [patch('/来源清单/0', source, replacement),
        patch('/原始数据台账/0/published_at', '2026-10-28', None), patch('/原始数据台账/0/observation_date', '2026-10-28', None)]
    report, receipt = tool.apply_document(base, doc)
    assert report['来源清单'][0]['url'] == source['url']
    assert report['来源清单'][0]['source_id'] == source['source_id']
    assert report['原始数据台账'][0]['value'] == base['原始数据台账'][0]['value']
    assert report['原始数据台账'][0]['published_at'] is None


@pytest.mark.parametrize('changed', [{'url': 'https://different.example'}, {'source_id': 'invented'}, {'title': 'new title'}, {'value': 999}, {'verification_status': '已访问原文'}])
def test_whole_source_object_cannot_hide_identity_url_fact_or_access_upgrades(inputs, changed):
    base, doc, base_path, patch_path, output, patch = inputs
    source = base['来源清单'][0]
    doc['patches'] = [patch('/来源清单/0', source, {**source, **changed})]
    with pytest.raises(ValueError):tool.apply_document(base, doc)


def test_explicit_repeated_path_is_an_ordered_in_memory_cas_chain(inputs):
    base, doc, base_path, patch_path, output, patch = inputs
    doc['patches'] = [patch('/总体判断/结论', '旧断言', '中间修订'), patch('/总体判断/结论', '中间修订', '最终修订')]
    report, receipt = tool.apply_document(base, doc)
    assert report['总体判断']['结论'] == '最终修订' and base['总体判断']['结论'] == '旧断言'
    assert len(receipt['patches']) == 2
    doc['patches'][1]['expected'] = '与中间值不符'
    patch_path.write_bytes(tool.encode(doc))
    with pytest.raises(ValueError, match='CAS expected'):tool.apply_files(base_path, patch_path, output)
    assert not output.exists()
