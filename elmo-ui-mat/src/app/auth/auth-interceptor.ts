import { inject } from '@angular/core';
import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { Router } from '@angular/router';
import { catchError, throwError } from 'rxjs';
import { BackendService } from '../services/backend';

// Adds the session token to backend API calls; on 401 clears the session and goes to the login page
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const backend = inject(BackendService);
  const router = inject(Router);

  if (!req.url.startsWith('/api')) {
    return next(req);
  }

  const token = backend.getToken();
  const authReq = token ? req.clone({ setHeaders: { Authorization: `Bearer ${token}` } }) : req;

  return next(authReq).pipe(
    catchError(err => {
      if (err instanceof HttpErrorResponse && err.status === 401 && !req.url.endsWith('/login')) {
        backend.clearSession();
        router.navigate(['/login']);
      }
      return throwError(() => err);
    })
  );
};
