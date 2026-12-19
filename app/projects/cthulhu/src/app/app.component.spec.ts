import {TestBed} from '@angular/core/testing';
import {AppComponent} from './app.component';
import {USRiskNoticeDeliveryService} from './features/workbench/services/us-risk-notice-delivery.service';
import {signal} from '@angular/core';

describe('AppComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AppComponent],
      providers: [{provide:USRiskNoticeDeliveryService,useValue:{
        start:()=>{}, notices:signal([]), errorVisible:signal(false), summaryVisible:signal(false),
      }}],
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it(`should have the 'cthulhu' title`, () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app.title).toEqual('cthulhu');
  });

  it('should render the root component shell', () => {
    const fixture = TestBed.createComponent(AppComponent);
    fixture.detectChanges();
    expect(fixture.nativeElement).toBeTruthy();
  });
});
