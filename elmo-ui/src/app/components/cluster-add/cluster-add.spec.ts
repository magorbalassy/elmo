import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ClusterAdd } from './cluster-add';

describe('ClusterAdd', () => {
  let component: ClusterAdd;
  let fixture: ComponentFixture<ClusterAdd>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ClusterAdd]
    })
    .compileComponents();

    fixture = TestBed.createComponent(ClusterAdd);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
