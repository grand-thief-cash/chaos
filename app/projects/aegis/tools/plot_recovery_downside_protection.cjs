// Scientific figure rendered with the project's installed ECharts SVG runtime.
const fs=require('fs');
const path=require('path');
const {spawnSync}=require('child_process');
const root=path.resolve(__dirname,'../../../..');
const out=process.argv[2]||path.join(root,'logs/macro-market-r38-20261018');
const echarts=require(path.join(root,'app/projects/cthulhu/node_modules/echarts/dist/echarts.js'));
const csv=fs.readFileSync(path.join(out,'primary_daily_paths.csv'),'utf8').trim().split(/\r?\n/);
const columns=csv.shift().split(',');
const rows=csv.map(line=>{const values=line.split(',');if(values.length!==columns.length)throw Error('Unexpected research CSV shape');return Object.fromEntries(columns.map((key,index)=>[key,values[index]]));});
const methods=[['BUY_HOLD','Buy & hold','#6c747c','solid'],['R26_HALF','R26 uniform half','#8263af','dashed'],
 ['STAGED_R26','Staged recovery','#087f8c','solid'],['TOTAL20_Q75','Total volatility','#8fa3b4','dotted'],['DOWNSIDE20_Q75','Downside volatility','#da7a20','solid']];
const grids=[],xAxis=[],yAxis=[],series=[];
for(const [column,asset] of ['SPX','NDX','SOX'].entries()){
 const data=rows.filter(row=>row.asset===asset);
 for(const row of [0,1]){
  const index=row*3+column;grids[index]={left:75+column*520,top:row?485:160,width:455,height:255};
  xAxis[index]={type:'time',gridIndex:index,splitNumber:4,axisLabel:{formatter:'{yyyy}'},axisLine:{lineStyle:{color:'#8996a1'}}};
  yAxis[index]={gridIndex:index,type:row?'value':'log',name:row?'Drawdown (%)':'Growth of 1 (log)',nameTextStyle:{fontSize:12},
    axisLabel:{fontSize:11},splitLine:{lineStyle:{color:'#e7ebee'}},...(row?{min:-55,max:0}:{scale:true})};
 }
 for(const [name,label,color,type] of methods){
  let wealth=1,peak=1;const nav=[],drawdown=[];
  for(const item of data){const value=Number(item[name+'_net']);if(!Number.isFinite(value))throw Error('Nonfinite research return');wealth*=1+value;peak=Math.max(peak,wealth);nav.push([item.date,wealth]);drawdown.push([item.date,100*(wealth/peak-1)]);}
  for(const [row,points] of [[0,nav],[1,drawdown]])series.push({name:label,type:'line',xAxisIndex:row*3+column,yAxisIndex:row*3+column,data:points,
    showSymbol:false,lineStyle:{width:1.8,color,type},itemStyle:{color},animation:false});
 }
}
const chart=echarts.init(null,null,{renderer:'svg',ssr:true,width:1640,height:830});
chart.setOption({backgroundColor:'#ffffff',animation:false,textStyle:{fontFamily:'Arial, sans-serif'},
 title:[{text:'R38: protection after costs and an extra publication-lag session',left:'center',top:15,textStyle:{fontSize:23,color:'#172b3b'},
    subtext:'Reused historical sample: 2019-2026 | 10bp one-way modeled cost | first affected return t+3',subtextStyle:{fontSize:13,color:'#5c6e7b'}},
   ...['SPX','NDX','SOX'].map((text,index)=>({text,left:265+index*520,top:117,textStyle:{fontSize:18}}))],
 legend:{top:82,left:'center',data:methods.map(method=>method[1]),textStyle:{fontSize:13},itemWidth:27,itemGap:25},
 grid:grids,xAxis,yAxis,series,
 graphic:[{type:'text',left:'center',bottom:18,style:{text:'All methods evaluated on identical dates. Neither candidate passed the registered criteria; original warning rules remain unchanged.',fontSize:13,fill:'#4b6070'}}]});
fs.writeFileSync(path.join(out,'protection_policies.svg'),chart.renderToSVGString());chart.dispose();
console.log('SAVED',path.join(out,'protection_policies.svg'));
