# ClipGenius-jonny

A self-hosted AI video repurposing starter: paste an authorized YouTube URL, transcribe it, rank distinct 20–30 second candidate moments, face-aware crop to 9:16, burn in word-timed bold captions, and export MP4 clips.

## Important scope and honest limitations

- Use only videos you own or have permission to download, edit, and republish. Confirm this in the UI. Respect YouTube's Terms of Service, copyright, privacy, and any applicable platform rules.
- The initial ranking is a heuristic based on transcript cues, dialogue density, punctuation, and opening activity. It is **not** a trained humor model and cannot predict views or guarantee virality. The score is an editorial triage signal.
- Face tracking uses sampled OpenCV face detections to choose a crop center for the clip. It is not identity tracking or speaker diarization; clips without detectable faces use a centered crop.
- Captions are word-timed and styled through FFmpeg's subtitles filter. This starter does not yet implement animated per-word color karaoke, multi-person active-speaker tracking, or automatic thumbnail/title/hashtag generation.
- The UI includes a batch-download action placeholder; ZIP packaging is a next implementation step. Individual MP4 downloads work.

## Requirements

- Python 3.11 recommended
- FFmpeg + FFprobe installed and on PATH (FFmpeg build must include `libx264`, `aac`, and `subtitles`/libass)
- Enough disk space for source videos and rendered clips
- For faster transcription, use a machine with a supported GPU and configure `WHISPER_DEVICE` / `WHISPER_COMPUTE_TYPE`.

## Run locally

```bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000. The first transcription run downloads the selected Whisper model. Default model is `small`; set `WHISPER_MODEL=base` for faster/lower-resource processing or `medium` for higher quality. Data is stored in `backend/data` by default; set `CLIPGENIUS_DATA` to change it.

## Production notes

This is a local single-process starter, not a public multi-user deployment. Before deploying publicly, add authentication, per-user storage isolation, job queue/workers, rate limits, request-size and duration limits, retention/deletion controls, malware and URL validation, secure CORS, HTTPS, observability, and a persistent database. Do not expose it as an open proxy or allow arbitrary URLs. Add a rights/consent workflow appropriate to your use case.

## API

- `GET /api/health`
- `POST /api/jobs` with `{ "url": "https://www.youtube.com/watch?v=...", "max_clips": 15, "clip_seconds": 25, "rights_confirmed": true }`
- `GET /api/jobs/{job_id}`
- Rendered files are served under `/media/{job_id}/{filename}`.

## Chromebook setup (recommended: cloud hosting)

A Chromebook can open and use ClipGenius in Chrome. Video analysis is too resource-intensive to run reliably on most Chromebooks, so run the processing backend on a cloud host and use the Chromebook as the browser/dashboard. You do **not** need to enable Linux on your Chromebook.

### Deploy using GitHub + Render

1. On your Chromebook, sign in to GitHub and create a **private** repository named `clipgenius-jonny`.
2. Choose **Add file → Upload files**, then upload the contents of this project folder (not the ZIP itself). Make sure `Dockerfile`, `render.yaml`, `backend/`, and `frontend/` are at the repository root.
3. Sign in to Render and choose **New → Blueprint**. Connect the GitHub repository and deploy the `render.yaml` blueprint.
4. The blueprint uses a paid Standard web service and a 20 GB persistent disk. Video rendering and Whisper transcription need sustained CPU, memory, and disk; a free web service is not suitable and may sleep, run out of memory, or lose files.
5. When Render finishes deploying, open the service URL it gives you (for example, `https://clipgenius-jonny.onrender.com`) in Chrome on your Chromebook. Bookmark it. That is your ClipGenius website.

### Important deployment notes

- Render may ask you to add a payment method. Review the current plan and disk pricing before deploying; charges are controlled by the hosting provider, not this project.
- The first transcription can take longer because the Whisper model must be downloaded. Large or long videos can take substantial time and storage.
- This starter keeps job status in process memory. A restart/redeploy can interrupt a job and clear its status. It is intended for one user's prototype workflow, not a public multi-user service.
- Only process videos you own or have permission to download, edit, and republish. Follow YouTube's Terms of Service and copyright law. Some YouTube URLs may not be downloadable, even with permission.
- Never publish your Render service as a public multi-user clipping service without adding authentication, per-user isolation, queue workers, quotas, and stronger URL/security controls.

### Optional: run locally with Chromebook Linux

If your Chromebook supports the Linux development environment, you can install Python 3.11 and FFmpeg in the Linux terminal and follow the **Run locally** instructions above. This is optional; cloud hosting is the recommended route for Chromebook users because video rendering and transcription can exceed Chromebook resources.
