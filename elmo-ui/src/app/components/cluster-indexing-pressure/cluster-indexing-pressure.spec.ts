import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ClusterIndexingPressure } from './cluster-indexing-pressure';

describe('ClusterIndexingPressure', () => {
  let component: ClusterIndexingPressure;
  let fixture: ComponentFixture<ClusterIndexingPressure>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ClusterIndexingPressure]
    })
    .compileComponents();

    fixture = TestBed.createComponent(ClusterIndexingPressure);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
