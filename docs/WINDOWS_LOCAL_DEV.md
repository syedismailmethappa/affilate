# AffiliatePilot AI — Windows 11 Local Development (PowerShell + VS Code)

## 1. Prerequisites
- Python 3.12 or 3.13
- Node.js 22 LTS (with `npm`)
- FFmpeg & FFprobe
- Git and VS Code

Install FFmpeg on Windows 11 via winget:
```powershell
winget install --id Gyan.FFmpeg -e
ffmpeg -version
ffprobe -version
```

## 2. Backend Setup (Django 5.2 LTS)
```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Generate a Fernet encryption key and Django secret key locally:
```powershell
python -c "from cryptography.fernet import Fernet; print('FIELD_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
python -c "import secrets; print('DJANGO_SECRET_KEY=' + secrets.token_urlsafe(50))"
```

Copy environment template and fill in your local values:
```powershell
Copy-Item ..\.env.example .env
# Keep DRY_RUN=true, ALLOW_LIVE_PUBLISHING=false, AUTOMATION_ENABLED=false locally.
```

Run migrations and create your superuser (uses SQLite automatically when `DATABASE_URL` is blank):
```powershell
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser
```

Start the Django API server:
```powershell
python manage.py runserver 0.0.0.0:8000
```

## 3. Frontend Setup (React + Vite + npm)
Open a second PowerShell terminal at the repository root:
```powershell
npm ci
npm run dev
```
Open `http://localhost:3000`.

## 4. Running Workers & Preflight Manually
```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m apps.media_pipeline.preflight
```

## 5. Verification & Tests
```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python manage.py check
python manage.py makemigrations --check --dry-run
pytest
```

Frontend checks at repository root:
```powershell
npm run lint
npm ci
npm run build
```

## 6. Deploying to Render, Neon & Cloudflare
```powershell
# 1. Provision Neon PostgreSQL and copy DATABASE_URL (sslmode=require).
# 2. Push repo to GitHub and connect render.yaml on Render.
# 3. Deploy frontend to Cloudflare Pages (build: npm run build, output: dist).
# 4. Deploy scheduler worker:
cd workers/scheduler
npx wrangler secret put WORKER_SERVICE_TOKEN
npx wrangler deploy
```
