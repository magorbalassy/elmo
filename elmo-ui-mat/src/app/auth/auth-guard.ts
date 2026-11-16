import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { BackendService } from '../services/backend';

// Lets only logged-in users through, others are redirected to the login page.
// Users who must change their password are sent to the change password page.
export const authGuard: CanActivateFn = (route, state) => {
  const backend = inject(BackendService);
  const router = inject(Router);
  if (!backend.isLoggedIn()) {
    return router.createUrlTree(['/login']);
  }
  if (backend.mustChangePassword() && !state.url.startsWith('/change-password')) {
    return router.createUrlTree(['/change-password']);
  }
  return true;
};

// Admin-only pages (e.g. Kubernetes connections); others go to the clusters page.
export const adminGuard: CanActivateFn = () => {
  const backend = inject(BackendService);
  return backend.isAdmin() || inject(Router).createUrlTree(['/clusters']);
};
