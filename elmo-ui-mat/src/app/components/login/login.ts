import { Component, signal, inject, ChangeDetectorRef, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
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
  selector: 'app-login',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule
  ],
  templateUrl: './login.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './login.scss'
})
export class LoginComponent {
  private backend = inject(BackendService);
  private router = inject(Router);
  private cdr = inject(ChangeDetectorRef);

  username = '';
  password = '';
  hidePassword = true;
  loading = signal(false);
  error = signal('');

  constructor() {
    if (this.backend.isLoggedIn()) {
      this.router.navigate(['/clusters']);
    }
  }

  login(): void {
    if (this.loading() || !this.username || !this.password) return;
    this.loading.set(true);
    this.error.set('');

    this.backend.login(this.username, this.password).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success) {
          this.router.navigate(['/clusters']);
        } else {
          this.error.set(response.error || 'Login failed');
          this.cdr.markForCheck();
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to server');
        this.cdr.markForCheck();
      }
    });
  }
}