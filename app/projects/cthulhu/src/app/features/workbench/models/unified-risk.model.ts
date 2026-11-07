export interface UnifiedRiskSignal {
  version:string; as_of:string; level:'NORMAL'|'WATCH'|'HIGH'|'RECOVERING'|'UNKNOWN';
  data_status:'CURRENT'|'DEGRADED'; expected_daily_session:string;
  affected_assets:string[]; stale_assets:string[]; missing_assets:string[];
  evidence:{asset:string;session:string;kind:string;level:number;phase?:string;episode_id?:string;reference_id?:string;change_pct?:number|null;drawdown_pct?:number|null}[];
  volatility:{status:string;signal?:string;latest:{value:number;source:string;observation_date:string}|null;change_points:number|null;change_pct:number|null};
}
export const riskLabel=(level:string):string=>({NORMAL:'平稳',WATCH:'风险升高',HIGH:'高风险',RECOVERING:'风险修复中',UNKNOWN:'等待行情'}[level] || '风险待确认');
export const assetLabel=(assets:string[]):string=>assets.map(a=>({SPX:'标普',NDX:'科技',SOX:'半导体'}[a] || a)).join('、');
