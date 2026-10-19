import { USNotice } from './us-risk.model';

export const NOTICE_GROUP_LABELS: Record<string,string> = {
  DAILY_CLOSE:'美股日线压力', INTRADAY:'美股盘中价格',
  CPI_PREPARE:'CPI 即将公布', CPI_RELEASE:'CPI 已公布', CPI_UPDATE:'CPI 源数据更新',
  MACRO_CHANGE:'宏观变动', ECON_PREPARE:'就业数据即将公布', ECON_RELEASE:'就业数据已公布', ECON_UPDATE:'就业数据更新',
  POLICY_RELEASE:'美联储政策决定', POLICY_UPDATE:'美联储政策数值更新',
};
const NAMES: Record<string,string> = {
  SPX:'标普 500', NDX:'纳斯达克 100', SOX:'半导体', CPI:'美国 CPI', JOBS:'就业数据',
  US2Y:'美国 2 年国债', US10Y:'美国 10 年国债', US30Y:'美国 30 年国债', BRENT:'Brent 原油', DXY:'美元指数 DXY',
  CPI_HEADLINE_YOY_NSA:'总体同比', CPI_HEADLINE_MOM_SA:'总体环比', CPI_CORE_YOY_NSA:'核心同比', CPI_CORE_MOM_SA:'核心环比',
  NFP_PAYROLL_CHANGE_SA:'非农就业', UNEMPLOYMENT_RATE_SA:'失业率',
  FOMC:'美联储政策', FED_POLICY_TARGET_RANGE:'美联储政策',
};
export function policyAction(action:string|null|undefined):string {
  return ({HIKE:'加息',CUT:'降息',HOLD:'维持不变'} as Record<string,string>)[action || ''] || '政策决定';
}
export function noticeName(event: USNotice): string {
  return (event.transition==='PREPARE'?NAMES[event.asset]:NAMES[event.metric || '']) || NAMES[event.asset] || event.metric || event.asset;
}
export function noticeTransition(event: USNotice): string {
  if (event.kind==='MACRO_CHANGE') return event.transition==='UPGRADE'?'变动升级':'明显变动';
  return ({OPEN:'进入压力',UPGRADE:'急跌升级',RESOLVE:'压力解除',PREPARE:'发布前提醒',RELEASE:'已公布',UPDATE:'源数值更新'} as Record<string,string>)[event.transition];
}
export function noticeReleaseUnit(event: USNotice): string {
  return event.evidence.unit==='thousand_persons' || event.metric==='NFP_PAYROLL_CHANGE_SA'?' 千人':'%';
}
