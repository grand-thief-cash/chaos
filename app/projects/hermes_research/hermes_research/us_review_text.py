"""Reviewed vocabulary used by the UI and the derived MinIO edition."""
QUESTIONS = {
    "BREADTH": ("参与能否跟上指数？","行业广度和等权相对收益可能指向不同方向。不能推断个股集中度。"),
    "CREDIT": ("政策宣布后，信用条件如何变化？","利差取近期变化，观察窗口可能跨越公告日，不能当作政策效果。"),
    "POLICY": ("政策宣布后应跟踪什么？","缺少相匹配的信用读数。只登记验证条件，不推断政策已生效。"),
    "RISK": ("为何短期波动与信用压力方向不同？","两者观察期限不同，需核对持续性。"),
    "STYLE": ("大盘成长和小盘表现为何分化？","相对强弱不代表绝对上涨。"),
    "ISSUERS": ("订单措辞分歧是否源于业务范围？","原文线索待核。不同公司不一定可比，沉默不算反证。"),
}
MECHANISMS = {
    "CONCENTRATION":"指数变化可能集中于少数成分，需核实权重和贡献",
    "ROTATION":"领先行业可能正在轮换，原有强势行业暂时降温",
    "CATCH_UP":"落后行业的参与可能滞后于指数，随后才出现改善",
    "TRANSMISSION":"融资成本对政策变化的反应可能存在时滞",
    "REFINANCING":"企业再融资需求可能比政策变化更能解释信用定价",
    "RISK_APPETITE":"投资者承担风险的意愿可能独立于政策变化",
    "HEDGE":"短期避险需求可能先改变波动率",
    "DURATION":"不同期限的现金流对利率变化的敏感程度可能不同",
    "END_DEMAND":"终端需求可能在不同客户群体间分化",
    "MIX":"业务和客户构成差异可能造成表述不一致",
    "TIMING":"交付与收入确认时点可能造成暂时差异",
}
CHECKS = {
    "SECTORS":("随后 10 个交易日核对行业参与和领先集合更替。","若行业数恢复且等权同步改善，重新检查收窄假设。"),
    "EQUAL_WEIGHT":("随后 10 个交易日比较等权相对表现与站上均线的行业数。","若等权回升但行业未扩散，不能判为普遍修复。"),
    "SPREAD":("跟踪后续 5 和 20 个有效信用观察日，分别记录利差变化。","若两段方向相反，保留分歧。缺数时不判断传导。"),
    "FACILITY":("核对政策实际生效日、覆盖对象及后续两次公开使用量。","若仅有公告或使用量无法核对，保留待核。"),
    "VOLATILITY":("比较后续 5 个同日可用的波动率和信用利差读数。","若波动率很快回落且信用未恶化，重新评估持续压力。"),
    "RELATIVE":("随后 20 个交易日比较成长、小盘相对大盘的总回报。","若差距消失且领导行业更替，复核风格持续性。"),
    "DISCLOSURES":("限定同一产品及期间，核对后续两次可比披露。","若披露范围不同，不能作行业判断。"),
    "ORDERS":("60 日内查找至少两份可比的独立订单披露。","明确稳定或增长且未延期才构成反方材料。"),
}
SOURCES = {"P":"SPX 收盘","E":"ETF 参与","C":"信用利差","V":"VIX 收盘","F":"美联储声明",
           "A":"公司披露甲","B":"公司披露乙"}
GAPS = {"SPX":"当日中期方向","ETF":"行业与等权","CREDIT":"信用变化","POLICY_WINDOW":"同期政策",
        "COMPARABLE_FILINGS":"可比订单披露"}


def describe(note):
    rows = []
    for card in note["cards"]:
        title, boundary = QUESTIONS[card["id"]]
        test, invalidation = CHECKS[card["check"]]
        reasons = [dict(key=k,label=SOURCES[k],ref=note["references"][k]) for k in card["refs"]]
        rows.append(dict(topic=card["id"],title=title,boundary=boundary,main=MECHANISMS[card["main"]],
                         rival=MECHANISMS[card["rival"]],test=test,invalidation=invalidation,sources=reasons))
    return dict(questions=rows,gaps=[GAPS[k] for k in note["gaps"]])
