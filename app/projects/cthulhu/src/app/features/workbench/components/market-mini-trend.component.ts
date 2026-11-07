import { CommonModule } from '@angular/common';
import { Component, Input } from '@angular/core';
import { CardTrend } from '../models/card-trend';
@Component({selector:'app-market-mini-trend',standalone:true,imports:[CommonModule],templateUrl:'./market-mini-trend.component.html',styleUrls:['./market-mini-trend.component.scss']})
export class MarketMiniTrendComponent {
 @Input({required:true}) trend!:CardTrend;
 @Input() metric='';@Input() large=false;@Input() tone='blue';
 number(value:number):string{return value.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});}
}
