import {CommonModule} from '@angular/common';
import {Component, Input, inject, OnChanges} from '@angular/core';
import {HttpClient} from '@angular/common/http';
import {FormsModule} from '@angular/forms';
import {environment} from '../../../../../environments/environment';

interface Decision {
  strategy:string;state:string;existing:string;fresh:string;change?:string;
  met:string[];missing:string[];unmet:string[];account:string[];risk:string[];covered_by?:string;
}
export interface Opportunity {symbol:string;decisions:Decision[];layers?:{strategy:string;price:boolean|null;etf:boolean|null;countertrend:boolean}[]}

@Component({standalone:true,selector:'app-us-opportunities',imports:[CommonModule,FormsModule],
  templateUrl:'./us-opportunities.html',styleUrls:['./us-cycle.scss']})
export class USOpportunities implements OnChanges {
  @Input() targets:Opportunity[]=[];
  private http=inject(HttpClient);
  private serial=0;
  example='';
  index=0;
  error=false;
  list:Opportunity[]=[];
  observation(value:boolean|null){return value===null?'待核':value?'满足':'未满足';}
  readonly options=[['','本版机会'],['duplicate','模拟 · 同日多策略'],['conflict','模拟 · 退出优先'],
    ['limit','模拟 · 账户上限'],['restored','模拟 · 信用解除']];
  readonly names:Record<string,string>={
    DEFENSE:'防御观察',TREND:'趋势跟随',CORE:'长期核心',PULLBACK:'回调恢复',BREAKOUT:'突破延续',REVERSAL:'底部反转',RANGE:'区间回归',SECTOR:'行业轮动',
    market_up:'大盘中期向上',target_up:'标的中期向上',breadth55:'B50 ≥ 55%',t3_clear:'无 T3',rebalance:'低于目标下限',review_due:'到期复核',
    price_recovery:'回调后价格恢复',target_floor:'守住或收复 MA20',not_down:'标的中期未向下',participation:'广度保持或修复',
    market_support:'大盘上涨或区间突破',third_day:'突破第三日',sectors6:'至少 6 个行业参与',bottom:'阶段底首发',prior_decline:'有前序下跌',
    above5:'高于 MA5',not_blocked:'底部未受阻',range_reclaim:'次日收复分界',leader:'领先行业',sector_breadth:'行业 B50 ≥ 55%',
    ten_sessions:'已过 10 个交易日',new_high:'首次突破 20 日高点',breadth_gain:'广度支持',credit_easing:'信用未扩大',
    UNKNOWN:'待核',MET:'条件满足',NEAR:'还差一项',WATCH:'观察',STALE:'已滞后',NONE:'无仓',EXIT:'退出优先',REDUCE:'减仓优先',HOLD:'保持',
    NO_BUDGET:'未配置风险预算',LIMIT:'风险上限',TRADABILITY:'待核可交易性',TOP_ACTIVE:'有效顶部限制',SYSTEM_REVIEW:'系统事件待核',
    CREDIT_FROZEN:'信用冻结',CREDIT_CAUTION:'信用警惕',CREDIT_UNKNOWN:'信用待核',EXIT_FIRST:'已有退出或减仓',
    PENDING:'尚未满足',RESTRICTED:'受限',DUPLICATE:'同标的合并',HELD:'已有仓位',SIMULATED:'模拟资格通过',
    RESTORED:'资格恢复',LAPSED:'旧候选已失效',INITIALIZED:'初始化',FIRST_VISIBLE:'首次可见',NEW:'新触发',UNCHANGED:'维持'
  };
  text(keys:string[]){return keys.map(k=>this.names[k]||k).join('、')||'无';}
  ngOnChanges(){this.load('');}
  load(id:string){
    const seq=++this.serial;
    this.index=0;this.example=id;this.error=false;
    this.list=id?[]:this.targets;
    if(id)this.http.get<{targets:Opportunity[]}>(environment.aegisApiBase+'/api/v1/research/us/opportunities',{params:{case:id}})
       .subscribe({next:r=>{if(seq===this.serial)this.list=r.targets;},error:()=>{if(seq===this.serial)this.error=true;}});
  }
}
