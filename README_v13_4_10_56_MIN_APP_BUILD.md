# 13.0.4.10.56 - Minimum app build

New company settings (Driver app settings → App security):

- **أقل رقم بناء مسموح للتطبيق** (`driver_app_min_build`, default 0 = off).
- **رابط تحديث التطبيق** (`driver_app_update_url`).

The app sends its build number in the `X-Qimam-App-Build` header (from app 0.5.128+159).
When the minimum is above 0 and the build is lower or missing, the server returns
`UPDATE_REQUIRED` (status 426) with `details: {min_build, update_url}` on:

- every authenticated endpoint (`authenticate_driver`), without revoking the session;
- `/login`, `/biometric/login` (after credentials are valid);
- `/device-pairing/request`.

Apps without the header (older than 0.5.128) show the Arabic message; newer apps show
a full-screen update page with a button that opens the update link.

Use: before enabling a feature that old apps cannot handle (e.g. device proof), set the
minimum to the build that supports it, so drivers are told to update instead of failing.
