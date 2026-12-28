from __future__ import annotations
import os, re, uuid, json, shutil, subprocess, threading, time, zipfile
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, HttpUrl, Field

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv('CLIPGENIUS_DATA', ROOT / 'data'))
DATA.mkdir(parents=True, exist_ok=True)
JOBS: dict[str, dict[str, Any]] = {}
app = FastAPI(title='ClipGenius-jonny API', version='1.0.0')
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])

class CreateJob(BaseModel):
    url: HttpUrl
    max_clips: int = Field(default=15, ge=10, le=20)
    clip_seconds: int = Field(default=25, ge=20, le=30)
    # Users must have rights to process the source video.
    rights_confirmed: bool = False


def run(cmd: list[str], timeout: int = 3600) -> str:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-2500:])
    return p.stdout


def update(job_id: str, **kwargs):
    JOBS[job_id].update(kwargs)


def safe_youtube_url(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or '').lower()
    return host in {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be', 'music.youtube.com'}


def get_video(url: str, folder: Path) -> Path:
    # yt-dlp is used only after the user confirms they own or have permission to process the video.
    out = folder / 'source.%(ext)s'
    run(['yt-dlp', '--no-playlist', '--format', 'bv*[height<=1080]+ba/b[height<=1080]', '--merge-output-format', 'mp4', '-o', str(out), url], timeout=7200)
    found = list(folder.glob('source.*'))
    found = [p for p in found if p.suffix.lower() in {'.mp4', '.mkv', '.webm', '.mov'}]
    if not found: raise RuntimeError('Could not retrieve a playable video. Check the URL and your access rights.')
    target = folder / 'source.mp4'
    if found[0] != target: run(['ffmpeg', '-y', '-i', str(found[0]), '-c', 'copy', str(target)])
    return target


def transcribe(video: Path, folder: Path):
    audio = folder / 'audio.wav'
    run(['ffmpeg', '-y', '-i', str(video), '-vn', '-ac', '1', '-ar', '16000', str(audio)])
    from faster_whisper import WhisperModel
    model = WhisperModel(os.getenv('WHISPER_MODEL', 'small'), device=os.getenv('WHISPER_DEVICE', 'cpu'), compute_type=os.getenv('WHISPER_COMPUTE_TYPE', 'int8'))
    segments, info = model.transcribe(str(audio), word_timestamps=True, vad_filter=True)
    result = []
    for seg in segments:
        words = []
        for w in (seg.words or []):
            words.append({'start': float(w.start), 'end': float(w.end), 'word': w.word.strip()})
        result.append({'start': float(seg.start), 'end': float(seg.end), 'text': seg.text.strip(), 'words': words})
    return result, audio


LAUGH = re.compile(r'\b(lol|lmao|haha+|hahaha|laugh|laughing|funny|joke|kidding|bro|what\?|no way|oh my god|shut up|crazy|wild)\b', re.I)

def score_windows(segments, duration: float, clip_len: int, count: int):
    # Candidate scoring is a transparent heuristic, not a promise of virality.
    step = max(4, clip_len // 3)
    candidates = []
    for start in range(0, max(1, int(duration - clip_len) + 1), step):
        end = min(duration, start + clip_len)
        chosen = [s for s in segments if s['end'] > start and s['start'] < end]
        text = ' '.join(s['text'] for s in chosen)
        words = sum(len(s['text'].split()) for s in chosen)
        duration_speech = max(1, end-start)
        density = min(words / duration_speech / 3.0, 1.0)
        humor = min(len(LAUGH.findall(text)) / 4.0, 1.0)
        question = min(text.count('?') / 3.0, 1.0)
        exclaim = min(text.count('!') / 4.0, 1.0)
        dialogue = min(len(chosen) / 8.0, 1.0)
        # Favor a fast start: meaningful speech in the first 3 seconds.
        opening = any(s['start'] < start + 3 and s['end'] > start for s in chosen)
        score = 100 * (0.30*humor + 0.20*density + 0.15*question + 0.10*exclaim + 0.15*dialogue + 0.10*opening)
        if text.strip(): candidates.append({'start': float(start), 'end': float(end), 'score': round(score,1), 'text': text.strip()})
    candidates.sort(key=lambda x: x['score'], reverse=True)
    selected = []
    for c in candidates:
        if all(abs(c['start']-s['start']) > clip_len*0.72 for s in selected): selected.append(c)
        if len(selected) >= count: break
    selected.sort(key=lambda x: x['score'], reverse=True)
    return selected


def make_srt(segments, start, end, path):
    def stamp(sec):
        ms = int(max(0, sec)*1000); h=ms//3600000; ms%=3600000; m=ms//60000; ms%=60000; s=ms//1000; ms%=1000
        return f'{h:02}:{m:02}:{s:02},{ms:03}'
    lines=[]; idx=1
    for seg in segments:
        for w in seg.get('words', []):
            a=max(start,w['start']); b=min(end,w['end'])
            if b<=a or not w['word']: continue
            # short word-by-word chunks give the bold karaoke caption feel
            lines += [str(idx), f'{stamp(a-start)} --> {stamp(b-start)}', w['word'].upper(), '']; idx+=1
    path.write_text('\n'.join(lines), encoding='utf-8')


def render_clip(video, segments, candidate, index, folder):
    start, end = candidate['start'], candidate['end']
    srt = folder / f'clip_{index:02}.srt'; out = folder / f'clip_{index:02}.mp4'
    make_srt(segments, start, end, srt)
    # Face-aware vertical crop: detect faces on sampled frames, follow their average center.
    # Fallback is a centered crop for videos without a detectable face.
    crop_x = 'iw/2'
    try:
        import cv2
        cap=cv2.VideoCapture(str(video)); cascade=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
        centers=[]
        for t in [start+1, start+(end-start)*.25, start+(end-start)*.5, start+(end-start)*.75, end-1]:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0,t)*1000); ok, frame=cap.read()
            if ok:
                gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY); faces=cascade.detectMultiScale(gray,1.1,4,minSize=(50,50))
                if len(faces):
                    x,y,w,h=max(faces,key=lambda z:z[2]*z[3]); centers.append(x+w/2)
        cap.release()
        if centers: crop_x=str(sum(centers)/len(centers))
    except Exception: pass
    # Scale to fill 1080x1920, crop around face center. Subtitles use bold white text with black outline.
    vf=(f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920:" 
        f"x='max(0,min(iw-1080,{crop_x}-540))':y='(ih-1920)/2'," 
        f"setsar=1,subtitles='{srt.as_posix().replace(':','\\:')}:force_style='FontName=Arial,FontSize=17,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=4,Shadow=1,Alignment=2,MarginV=260'")
    run(['ffmpeg','-y','-ss',str(start),'-i',str(video),'-t',str(end-start),'-vf',vf,
         '-c:v','libx264','-preset','veryfast','-crf','20','-c:a','aac','-b:a','160k','-movflags','+faststart',str(out)], timeout=1800)
    return out


def process_job(job_id: str, url: str, max_clips: int, clip_seconds: int):
    folder=DATA/job_id; folder.mkdir(parents=True,exist_ok=True)
    try:
        update(job_id,status='processing',progress=5,message='Retrieving source video…')
        video=get_video(url,folder)
        probe=json.loads(run(['ffprobe','-v','quiet','-print_format','json','-show_format',str(video)]))
        duration=float(probe['format']['duration'])
        update(job_id,progress=20,message='Transcribing and analyzing dialogue…')
        segments,audio=transcribe(video,folder)
        update(job_id,progress=50,message='Finding and ranking entertaining moments…')
        candidates=score_windows(segments,duration,clip_seconds,max_clips)
        if not candidates: raise RuntimeError('No usable speech was detected. Try a video with clear dialogue.')
        clips=[]
        for i,c in enumerate(candidates,1):
            update(job_id,progress=50+int(45*i/len(candidates)),message=f'Rendering vertical clip {i} of {len(candidates)}…')
            out=render_clip(video,segments,c,i,folder)
            clips.append({'id':i,'filename':out.name,'url':f'/media/{job_id}/{out.name}','score':c['score'],'start':c['start'],'end':c['end'],'duration':round(c['end']-c['start'],1),'transcript':c['text'],'title':(c['text'][:70]+'…') if len(c['text'])>70 else c['text']})
        clips.sort(key=lambda x:x['score'],reverse=True)
        for rank,c in enumerate(clips,1): c['rank']=rank
        update(job_id,status='completed',progress=100,message=f'{len(clips)} clips ready',clips=clips)
    except Exception as e:
        update(job_id,status='failed',progress=100,message='Processing failed',error=str(e))

@app.post('/api/jobs')
def create_job(req: CreateJob, background: BackgroundTasks):
    url=str(req.url)
    if not safe_youtube_url(url): raise HTTPException(400,'Please enter a YouTube URL.')
    if not req.rights_confirmed: raise HTTPException(400,'Confirm that you own the video or have permission to edit and republish it.')
    job_id=uuid.uuid4().hex[:12]
    JOBS[job_id]={'id':job_id,'status':'queued','progress':0,'message':'Queued','clips':[]}
    background.add_task(process_job,job_id,url,req.max_clips,req.clip_seconds)
    return JOBS[job_id]

@app.get('/api/jobs/{job_id}')
def get_job(job_id: str):
    if job_id not in JOBS: raise HTTPException(404,'Job not found')
    return JOBS[job_id]

@app.get('/api/jobs/{job_id}/download')
def download_all(job_id: str):
    from fastapi.responses import FileResponse
    if job_id not in JOBS: raise HTTPException(404,'Job not found')
    if JOBS[job_id].get('status') != 'completed': raise HTTPException(409,'Clips are not ready yet')
    folder=DATA/job_id; archive=folder/'clipgenius-shorts.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
        for clip in JOBS[job_id].get('clips',[]):
            path=folder/clip['filename']
            if path.exists(): z.write(path,arcname=f"{clip['rank']:02d}-{path.name}")
    return FileResponse(archive,media_type='application/zip',filename='clipgenius-shorts.zip')

@app.get('/api/health')
def health(): return {'ok':True,'name':'ClipGenius-jonny'}

app.mount('/media',StaticFiles(directory=DATA),name='media')
app.mount('/',StaticFiles(directory=ROOT.parent/'frontend',html=True),name='frontend')
