export interface PressureHistory {
 as_of:string;days:number;basis:string;
 points:{date:string;as_of:string;degree:number|null;assets:Record<string,{level:string;degree:number;drawdown_pct:number;source_session:string;state_id:string}>}[];
}
