# Exam Buddy (Zero-Database, Google Drive-Powered)

Exam Buddy is a Django web application that runs with **zero database** (`DATABASES = {}`). Your organized syllabus notes and mock test files live directly in **Google Drive**, and only Google Drive owners/editors can upload or modify anything.

## Architecture

- **No Database Hosting Cost:** Django's `admin`, `auth`, `contenttypes`, and `sessions` apps are removed. Everything is read-only and cached in memory (`LocMemCache`).
- **Admin-Only Control via Google Drive:** Keep Editor permissions exclusively for admins. Exam Buddy reads files using read-only scopes (`drive.readonly` or a view-only API key) and exposes only HTTP `GET` routes.
- **Auto-Parsed Mock Tests:** Upload `.mock.json`, `.mock.csv`, or Google Sheets (named with `mock` or placed inside `_mock_tests/`) and Exam Buddy renders a timed, in-browser mock test with instant scoring and explanations.

## Recommended Google Drive Structure

```text
Exam Buddy/                          # Set folder ID as GDRIVE_ROOT_FOLDER_ID
├── Data Structures/                 # Becomes Subject "Data Structures"
│   ├── Unit 1 - Arrays.pdf          # Becomes Note under "Unit 1"
│   ├── Unit 2 - Binary Trees.pdf
│   └── _mock_tests/
│       └── dsa_midterm.mock.json
├── Operating Systems/
│   ├── Unit 1 - Scheduling.pdf
│   └── os_quiz.mock.csv
└── _mock_tests/
    └── general_aptitude.mock.json
```

Ready-to-use templates are included at:
- `static/templates/sample.mock.json`
- `static/templates/sample.mock.csv`
- Live guide (admin-only): `http://127.0.0.1:8000/portal/format-guide/`

## Setup

Copy `.env.example` values into your environment variables:

### Option A — Link-Viewable Folder (Easiest, zero extra packages)
1. Share your root Drive folder as **Anyone with the link → Viewer**.
2. Enable **Google Drive API** in Google Cloud Console and create an API key.
3. Set:
   ```powershell
   $env:GDRIVE_ROOT_FOLDER_ID="your_folder_id"
   $env:GDRIVE_API_KEY="your_api_key"
   ```

### Option B — Private Folder (Service Account, Viewer only)
1. Keep your Drive folder **Private** and share it with your Service Account email as **Viewer**.
2. Install optional auth packages: `pip install google-auth requests`
3. Set:
   ```powershell
   $env:GDRIVE_ROOT_FOLDER_ID="your_folder_id"
   $env:GDRIVE_SERVICE_ACCOUNT_FILE="path\to\service-account.json"
   ```

## Run Locally

```powershell
.\.venv\Scripts\Activate.ps1
python manage.py runserver
```

Routes:
- **Student pages (read-only, no admin clutter):**
  - Landing page: `http://127.0.0.1:8000/`
  - Notes & syllabus library: `http://127.0.0.1:8000/notes/`
  - Mock tests: `http://127.0.0.1:8000/mock-tests/`
  - Mock test runner: `http://127.0.0.1:8000/mock-tests/<file_id>/`
- **Admin Console (dedicated layout, login required):**
  - Dashboard (upload, rename, replace, delete, coverage checklist, warnings): `http://127.0.0.1:8000/portal/`
  - Format & setup guide: `http://127.0.0.1:8000/portal/format-guide/`

## Admin Upload Portal Setup (Zero Database)

1. Set login credentials in `.env` (login stays locked until both are set):
   ```env
   ADMIN_USERNAME=admin
   ADMIN_PASSWORD=choose-a-strong-password
   ```
2. Because a Google Drive **API key** is strictly read-only, enable uploads by adding **OAuth2 refresh token credentials** (works with personal Google Drive):
   ```env
   GDRIVE_OAUTH_CLIENT_ID=your_oauth_client_id
   GDRIVE_OAUTH_CLIENT_SECRET=your_oauth_client_secret
   GDRIVE_OAUTH_REFRESH_TOKEN=your_refresh_token
   ```
   *(Scope note: `drive.file` only edits/deletes files created by this app. To rename, replace, or trash files uploaded manually in Google Drive, grant the broader `https://www.googleapis.com/auth/drive` scope.)*
   Or, if using a Google Workspace **Shared Drive**, supply `GDRIVE_SERVICE_ACCOUNT_FILE` / `GDRIVE_SERVICE_ACCOUNT_JSON` with the folder shared as **Editor**.

### Built-in Admin Portal Features
- **Sync Now button** + last synced timestamp (`load_catalog(force_refresh=True)`).
- **Parser warnings & sync errors** surfaced directly inside `/portal/`.
- **Upload, Rename, Replace in place, Create Folder & Move to Trash** (preserves Google Drive file links on replace).
- **Pre-upload validation** for extensions, max size (`MAX_UPLOAD_MB=25`), and mock test JSON/CSV schema before anything touches Google Drive.
- **Security polish:** cache-backed failed-login lockout (`5` attempts / `15` min default, HTTP `429`), signed `HttpOnly` admin cookie, CSRF protection, and automatic HTTPS/secure cookies (`SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `ADMIN_COOKIE_SECURE`, `SECURE_SSL_REDIRECT`, HSTS) when `DJANGO_DEBUG=False`.

## Tests

```powershell
python manage.py check
python manage.py test
```
