import { Component, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { PasswordModule } from 'primeng/password';
import { CardModule } from 'primeng/card';
import { BackendService } from '../../services/backend.service';

@Component({
  selector: 'app-login',
  standalone: true,
  imports: [FormsModule, ButtonModule, InputTextModule, PasswordModule, CardModule],
  templateUrl: './login.html',
  styleUrl: './login.scss'
})
export class LoginComponent {
  username = '';
  password = '';
  loading = signal(false);
  error = signal('');

  constructor(private backend: BackendService, private router: Router) {
    // Redirect if already logged in
    if (this.backend.isLoggedIn()) {
      this.router.navigate(['/clusters']);
    }
  }

  login(): void {
    this.loading.set(true);
    this.error.set('');

    this.backend.login(this.username, this.password).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success) {
          this.router.navigate(['/clusters']);
        } else {
          this.error.set(response.error || 'Login failed');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to server');
      }
    });
  }
}
