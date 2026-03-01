import { Component, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { BackendService } from '../../services/backend';

@Component({
  selector: 'app-cluster-add',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule
  ],
  templateUrl: './cluster-add.html',
  styleUrl: './cluster-add.scss'
})
export class ClusterAddComponent {
  private backend = inject(BackendService);
  private dialogRef = inject(MatDialogRef<ClusterAddComponent>);

  name = '';
  url = '';
  loading = signal(false);
  error = signal('');

  cancel(): void {
    this.dialogRef.close(false);
  }

  save(): void {
    this.loading.set(true);
    this.error.set('');

    this.backend.addCluster(this.name, this.url).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success) {
          this.dialogRef.close(true);
        } else {
          this.error.set(response.error || 'Failed to add cluster');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }
}