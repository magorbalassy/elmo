import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { BackendService } from '../services/backend';

// Lets only logged-in users through, others are redirected to the login page
export const authGuard: CanActivateFn = () => {
  const backend = inject(BackendService);
  const router = inject(Router);
  return backend.isLoggedIn() ? true : router.createUrlTree(['/login']);
};
