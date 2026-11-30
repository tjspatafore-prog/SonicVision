# SonicVision AI — Music Video Forge

Turn any song (MP3/WAV/M4A/WEBM upload or YouTube/SoundCloud/Suno URL) into a frame-accurate, stylized lyric music video with live overlay preview, Karaoke/Kinetic ASS subtitle baking, and 9:16 + 1:1 social teasers.

## Architecture

- **Frontend (`frontend/`)**: Vite + React 19 + Tailwind CSS + WaveSurfer.js
- **Backend (`backend/`)**: FastAPI + Native FFmpeg (`zoompan` Ken Burns, drift-free `xfade`, `libass` subtitle burning) + Gemini / Deepgram / Whisper / OpenAI / Claude / Grok
- **Cloud-ready (`vercel.json`)**:
  - Deployed together via **Vercel Services** (Vite static SPA + Dockerized FastAPI container with full FFmpeg/`libass`)
  - **Vercel Blob** for persistent media storage & byte-range video streaming
  - **Chunked Uploads** (≤ 3 MB slices) to bypass serverless payload limits
  - **Step-based Resumable Pipeline** (`/steps/transcribe` -> `/steps/generate-images` -> `/steps/render`)
  - **MongoDB Atlas** (or automatic local JSON store when running locally without MongoDB)

---

## Local Quick Start

### 1. Backend
```bash
cd backend
python -m venv venv
# Windows: .\venv\Scripts\activate  |  macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Add your API keys to backend/.env (at least GOOGLE_AI_API_KEY + OPENAI_API_KEY or XAI_API_KEY)
uvicorn server:app --reload --port 8001
```
*(No local MongoDB required — if `MONGO_URL` / `MONGODB_URI` is blank, SonicVision automatically uses a local JSON file under `backend/storage/`.)*

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```
Open **http://localhost:3000**. Vite automatically proxies `/api/*` to `http://127.0.0.1:8001`.

On Windows, you can also run `./start.ps1` to launch both servers in one step.

---

## Deploy Online to Vercel (via GitHub)

1. Go to **[vercel.com/new](https://vercel.com/new)** and import **`tjspatafore-prog/SonicVision`**.
2. Leave the **Root Directory** at the repository root — `vercel.json` automatically configures both the `frontend` (Vite) and `backend` (`Dockerfile.vercel` container with FFmpeg) services.
3. In your Vercel project dashboard, add Storage integrations from the **Vercel Marketplace**:
   - **Vercel Blob** (automatically injects `BLOB_READ_WRITE_TOKEN`)
   - **MongoDB Atlas** (automatically injects `MONGODB_URI`)
4. Add your AI API keys in **Project Settings -> Environment Variables**:
   - `GOOGLE_AI_API_KEY` (required for lyric transcription & optional Gemini image/prompt generation)
   - `OPENAI_API_KEY` (OpenAI GPT Image + ChatGPT Art Director + Whisper timing fallback)
   - Optional: `XAI_API_KEY` (Grok Imagine), `ANTHROPIC_API_KEY` (Claude Art Director), `DEEPGRAM_API_KEY` (Deepgram Nova-3 acoustic word alignment)
5. Deploy! Note: long songs generate images in small batches; Vercel **Pro** (800s max duration) is recommended if you render high-resolution 1080p full-length videos, while shorter tracks work within Hobby's 300s limit.
