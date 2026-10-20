import {Component} from '@angular/core';
import {environment} from '../../../environments/environment';

@Component({
  selector: 'app-leto', standalone: true,
  template: `<section class="page"><span class="eyebrow">MODEL RUNTIME</span><h1>Leto 模型运行中心</h1>
    <p>统一查看 Atlas 与 Artemis 的模型运行、实际模型、容量限额和用量。</p>
    <div class="cards"><article><h2>运行追踪</h2><p>查看任务状态、尝试记录与实际执行模型，定位超时、回退和格式错误。</p></article>
    <article><h2>共享容量</h2><p>查看模型共享凭证的并发、速率与日用量限额。</p></article>
    <article><h2>用量账本</h2><p>每次调用与修复分别计量，缺失的上游用量明确标记为未知。</p></article></div>
    <a class="open" [href]="url" target="_blank" rel="noopener noreferrer">打开 Leto 管理页面 ↗</a>
    <p class="hint">管理页面使用独立的管理员访问凭证。</p></section>`,
  styles: [`.page{max-width:1050px;margin:30px auto;padding:24px}.eyebrow{color:#508c83;letter-spacing:2px;font-size:12px}
    h1{font-size:32px;color:#19314c;margin:12px 0}p{color:#64758a;line-height:1.8}.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin:30px 0}
    article{background:white;border:1px solid #dbe4ee;border-radius:10px;padding:24px}h2{font-size:18px;color:#19314c}
    .open{display:inline-block;background:#19314c;color:white;border-radius:6px;padding:12px 22px}.hint{font-size:12px}
    @media(max-width:800px){.cards{grid-template-columns:1fr}}`]
})
export class LetoPage { readonly url=environment.letoApiBase; }
