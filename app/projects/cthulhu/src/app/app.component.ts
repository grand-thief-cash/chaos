import {Component} from '@angular/core';
import {RouterOutlet} from '@angular/router';
import {USRiskNoticeOutletComponent} from './features/workbench/components/us-risk-notice-outlet.component';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, USRiskNoticeOutletComponent],
  templateUrl: './app.component.html',
  styleUrl: './app.component.scss'
})
export class AppComponent {
  title = 'cthulhu';
}
