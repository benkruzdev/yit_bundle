#!/usr/bin/env python3
import os, json, time, tempfile, subprocess, shlex
from datetime import datetime, timezone
from urllib.parse import urlencode
import requests
from tenacity import retry, wait_exponential, stop_after_attempt
from dotenv import load_dotenv
import boto3

# Optional dependency for ISO8601 duration parsing
try:
    import isodate
except ImportError:
    isodate = None

load_dotenv()

# === Config ===
YT_API_KEY            = os.getenv("YT_API_KEY")
YT_CHANNEL_ID         = os.getenv("YT_CHANNEL_ID")
IG_ACCESS_TOKEN       = os.getenv("IG_ACCESS_TOKEN")
IG_USER_ID            = os.getenv("IG_USER_ID")
FB_GRAPH_VERSION      = os.getenv("FB_GRAPH_VERSION", "v20.0")
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "300"))
STATE_FILE            = os.getenv("STATE_FILE", ".yit_state.json")
S3_BUCKET             = os.getenv("S3_BUCKET")
DELETE_S3_AFTER       = os.getenv("DELETE_S3_AFTER_PUBLISH", "true").lower() == "true"
CAPTION_TEMPLATE      = os.getenv("CAPTION_TEMPLATE", "{title}\\n\\n{url}")

GRAPH_BASE = f"https://graph.facebook.com/{FB_GRAPH_VERSION}"
YT_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YT_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"

s3 = None
if S3_BUCKET:
    try:
        s3 = boto3.client("s3")
    except Exception as e:
        print("[WARN] S3 client init failed:", e)

def require_env(name: str):
    val = os.getenv(name)
    if not val:
        raise RuntimeError(f"Missing environment variable: {name}")
    return val

def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    return {"processed_ids": [], "last_checked_iso": None}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

def iso_now():
    return datetime.now(timezone.utc).isoformat()

def youtube_search_shorts(since_iso=None, max_results=10):
    params = {
        "key": require_env("YT_API_KEY"),
        "channelId": require_env("YT_CHANNEL_ID"),
        "part": "id",
        "type": "video",
        "order": "date",
        "maxResults": max_results,
        "videoDuration": "short",
    }
    if since_iso:
        params["publishedAfter"] = since_iso
    r = requests.get(YT_SEARCH_URL, params=params, timeout=30)
    r.raise_for_status()
    items = r.json().get("items", [])
    return [i["id"]["videoId"] for i in items if i.get("id", {}).get("videoId")]

def iso_to_seconds(duration_iso):
    if not isodate:
        raise RuntimeError("isodate module not installed. Please `pip install isodate`.")
    return int(isodate.parse_duration(duration_iso).total_seconds())

def youtube_video_details(video_ids):
    if not video_ids:
        return {}
    params = {
        "key": require_env("YT_API_KEY"),
        "id": ",".join(video_ids),
        "part": "contentDetails,snippet"
    }
    r = requests.get(YT_VIDEOS_URL, params=params, timeout=30)
    r.raise_for_status()
    data = {}
    for it in r.json().get("items", []):
        vid = it["id"]
        duration_iso = it["contentDetails"]["duration"]
        seconds = iso_to_seconds(duration_iso)
        title = it["snippet"]["title"]
        desc = it["snippet"].get("description", "") or ""
        url = f"https://www.youtube.com/watch?v={vid}"
        data[vid] = {"duration_s": seconds, "title": title, "description": desc, "url": url}
    return data

def run(cmd):
    print(f"$ {cmd}")
    proc = subprocess.run(shlex.split(cmd), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc.stdout.strip()

def download_youtube_video(video_url, out_dir):
    template = os.path.join(out_dir, "%(id)s.%(ext)s")
    cmd = f'yt-dlp -f mp4 --no-playlist -o "{template}" "{video_url}"'
    run(cmd)
    files = [os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.endswith(".mp4")]
    if not files:
        raise RuntimeError("Video indirilemedi (mp4 bulunamadı).")
    return files[0]

def s3_upload_local_file(local_path, key):
    global s3
    if s3 is None:
        raise RuntimeError("S3 client not initialized. Check AWS creds and S3_BUCKET.")
    s3.upload_file(local_path, S3_BUCKET, key, ExtraArgs={"ContentType": "video/mp4"})
    url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": S3_BUCKET, "Key": key},
        ExpiresIn=3600
    )
    return url

@retry(wait=wait_exponential(multiplier=1, min=2, max=30), stop=stop_after_attempt(5))
def ig_create_reels_container(video_url, caption):
    params = {
        "access_token": require_env("IG_ACCESS_TOKEN"),
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "share_to_feed": "true",
    }
    url = f"{GRAPH_BASE}/{require_env('IG_USER_ID')}/media"
    r = requests.post(url, data=params, timeout=120)
    if r.status_code >= 400:
        raise RuntimeError(f"IG container create error: {r.status_code} {r.text}")
    j = r.json()
    return j["id"]

def ig_check_container_status(container_id):
    url = f"{GRAPH_BASE}/{container_id}"
    params = {"fields": "status_code,status", "access_token": require_env("IG_ACCESS_TOKEN")}
    r = requests.get(url, params=params, timeout=60)
    r.raise_for_status()
    return r.json()

@retry(wait=wait_exponential(multiplier=1, min=2, max=30), stop=stop_after_attempt(5))
def ig_publish_container(container_id):
    url = f"{GRAPH_BASE}/{require_env('IG_USER_ID')}/media_publish"
    r = requests.post(url, data={"creation_id": container_id, "access_token": require_env("IG_ACCESS_TOKEN")}, timeout=120)
    if r.status_code >= 400:
        raise RuntimeError(f"IG publish error: {r.status_code} {r.text}")
    return r.json().get("id")

def process_one(video_meta):
    vid = video_meta["id"]
    title = video_meta["title"]
    url = video_meta["url"]
    caption = CAPTION_TEMPLATE.format(title=title, url=url)

    with tempfile.TemporaryDirectory() as td:
        local_path = download_youtube_video(url, td)
        s3_key = f"yit/{vid}.mp4"
        presigned = s3_upload_local_file(local_path, s3_key)

    container_id = ig_create_reels_container(presigned, caption)

    for _ in range(40):
        status = ig_check_container_status(container_id)
        code = status.get("status_code")
        print("[IG status]", code, status.get("status"))
        if code in ("FINISHED", "PUBLISHED"):
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG processing failed: {status}")
        time.sleep(15)

    media_id = ig_publish_container(container_id)

    if DELETE_S3_AFTER:
        try:
            import boto3
            boto3.client("s3").delete_object(Bucket=S3_BUCKET, Key=s3_key)
        except Exception as e:
            print("S3 cleanup failed:", e)

    return media_id

def main_loop():
    # Sanity checks early
    for var in ["YT_API_KEY", "YT_CHANNEL_ID", "IG_ACCESS_TOKEN", "IG_USER_ID", "S3_BUCKET"]:
        if not os.getenv(var):
            raise SystemExit(f"Missing required env var {var}. Please set it in .env")

    state = load_state()
    print("Starting YIT autoposter...")
    while True:
        try:
            since_iso = state.get("last_checked_iso")
            video_ids = youtube_search_shorts(since_iso=since_iso, max_results=10)
            details_map = youtube_video_details(video_ids)

            new_candidates = []
            for vid in video_ids[::-1]:
                meta = details_map.get(vid)
                if not meta:
                    continue
                # <= 60s -> muhtemel Shorts
                if meta["duration_s"] <= 60 and vid not in state["processed_ids"]:
                    new_candidates.append({
                        "id": vid,
                        "title": meta["title"],
                        "description": meta["description"],
                        "url": meta["url"],
                    })

            for vm in new_candidates:
                print(f"Processing {vm['id']} - {vm['title']}")
                try:
                    media_id = process_one(vm)
                    print("Published to Instagram:", media_id)
                    state["processed_ids"].append(vm["id"])
                    save_state(state)
                except Exception as e:
                    print("Error processing:", vm["id"], e)

            state["last_checked_iso"] = iso_now()
            save_state(state)

        except Exception as e:
            print("Loop error:", e)

        time.sleep(POLL_INTERVAL_SECONDS)

if __name__ == "__main__":
    main_loop()
