import { Component, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { BackendService } from '../../services/backend';

@Component({
  selector: 'app-change-password',
  standalone: true,
  imports: [
    FormsModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule
  ],
  templateUrl: './change-password.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './change-password.scss'
})
export class ChangePasswordComponent {
  backend = inject(BackendService);
  private router = inject(Router);

  readonly minLength = 8;

  currentPassword = '';
  newPassword = '';
  confirmPassword = '';
  loading = signal(false);
  error = signal('');

  canSubmit(): boolean {
    return !this.loading() && !!this.currentPassword && this.newPassword.length >= this.minLength
      && this.newPassword === this.confirmPassword;
  }

  save(): void {
    if (!this.canSubmit()) return;
    this.loading.set(true);
    this.error.set('');

    this.backend.changePassword(this.currentPassword, this.newPassword).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success) {
          this.router.navigate(['/clusters']);
        } else {
          this.error.set(response.error || 'Failed to change password');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to server');
      }
    });
  }
}
