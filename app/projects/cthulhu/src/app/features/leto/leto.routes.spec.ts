import {TestBed} from '@angular/core/testing';
import {provideRouter, Router} from '@angular/router';
import {LETO_ROUTES} from './leto.routes';
import {SideMenuService} from '../../core/services/side-menu.service';

describe('Leto sidebar routes',()=>{
  it('populates the existing Cthulhu sidebar and redirects /leto to runs',async()=>{
    TestBed.configureTestingModule({providers:[provideRouter([{path:'leto',children:LETO_ROUTES}])]});
    const router=TestBed.inject(Router),sidebar=TestBed.inject(SideMenuService);
    await router.navigateByUrl('/leto');expect(router.url).toBe('/leto/runs');
    const items=sidebar.getGroups('leto')[0].items;
    expect(items.map(item=>item.route)).toEqual(['/leto/runs','/leto/providers','/leto/models','/leto/usage','/leto/agent']);
    await router.navigateByUrl('/leto/providers');expect(sidebar.getGroups('leto')[0].title).toBe('Leto');
  });
});
