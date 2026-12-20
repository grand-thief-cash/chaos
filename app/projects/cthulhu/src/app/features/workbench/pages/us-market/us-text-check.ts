import {CommonModule} from '@angular/common';
import {Component} from '@angular/core';
import {audit,categories} from './us-text-audit';

@Component({standalone:true,selector:'app-us-text-check',imports:[CommonModule],
  templateUrl:'./us-text-check.html',styles:[`details{padding:.6rem 0;border-top:1px solid #dbe3ef;overflow-wrap:anywhere}
    summary{cursor:pointer;font-weight:600}p{line-height:1.6}
    button,input{margin:.3rem;max-width:96%;font:inherit}
    article{background:#f5f7fb;margin:.5rem 0;padding:.7rem}small{display:block}`]})
export class USTextCheck{
  result?:ReturnType<typeof audit>;
  error='';
  private revision=0;
  readonly titles={RULE:'规则',MODEL:'规则与模型',REVIEW:'模型与人工复核'};
  fraction(x:number,n:number){return n?x+'/'+n+' · '+(100*x/n).toFixed(1)+'%':'无分母';}
  template(){
    const empty={claims:[],wrongMerges:0,criticalErrors:0,cost:0,waitSeconds:0};
    const rows=Array.from({length:30},(_,i)=>({id:'doc-'+(i+1),family:'',source:'',topic:'',
      category:categories[i%10],split:'TEST',published:'',retrieved:null,available:null,failed:false,
      reviewed:'',disputed:false,rechecked:null,gold:[],predictions:{RULE:empty,MODEL:empty,REVIEW:empty}}));
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify(rows,null,2)],{type:'application/json'}));
    a.download='us-review-30.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  async load(el:HTMLInputElement){
    const file=el.files?.[0], n=++this.revision;
    this.result=undefined;this.error='';el.value='';
    if(!file)return;
    try{
      if(file.size>5_000_000)throw Error('文件超过 5 MB');
      const data=JSON.parse(await file.text());
      if(n===this.revision)this.result=audit(data);
    }catch(e){
      if(n===this.revision)this.error=e instanceof SyntaxError||e instanceof TypeError?'清单结构或字段不完整。':(e as Error).message;
    }
  }
}
