// Dev server proxy: forwards /api calls to the backend, so the UI always uses a relative /api URL.
// The proxy runs on the machine where `ng serve` runs; override the target with ELMO_BACKEND_URL.
export default {
  '/api': {
    target: process.env['ELMO_BACKEND_URL'] || 'http://localhost:8000',
    secure: false,
    changeOrigin: true
  }
};
