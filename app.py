import os
import re
import json
import uuid
import threading
import requests
import yt_dlp

from datetime import datetime
from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    send_from_directory
)

app = Flask(__name__)

# =====================================
# CONFIGURATION
# =====================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DOWNLOAD_DIR = "/sdcard/Download/PRO_VIDEO"

os.makedirs(DOWNLOAD_DIR, exist_ok=True)

API_KEY = os.environ.get("YOUTUBE_API_KEY", "")

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"

HISTORY_FILE = os.path.join(BASE_DIR, "history.json")

tasks = {}
lock = threading.Lock()


# =====================================
# HISTORY SYSTEM
# =====================================

def read_history():

    try:
        with open(HISTORY_FILE, "r") as f:
            return json.load(f)

    except:
        return []


def save_history(item):

    history = read_history()

    history.insert(0, item)

    history = history[:500]

    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)


# =====================================
# HOME / SEARCH API
# =====================================

@app.route("/")
def index():

    return render_template("index.html")


@app.route("/api/home")
def home():

    if not API_KEY:

        return jsonify({
            "success": False,
            "error": "YouTube API Key সেট করা হয়নি।"
        }), 400

    query = request.args.get("q", "Bangla music")

    page_token = request.args.get("pageToken", "")

    params = {
        "part": "snippet",
        "q": query,
        "type": "video",
        "maxResults": 20,
        "key": API_KEY,
        "safeSearch": "moderate"
    }

    if page_token:
        params["pageToken"] = page_token

    try:

        response = requests.get(
            YOUTUBE_API + "/search",
            params=params,
            timeout=20
        )

        data = response.json()

        if response.status_code != 200:

            error = data.get("error", {}).get(
                "message",
                "YouTube API Error"
            )

            return jsonify({
                "success": False,
                "error": error
            }), 400

        videos = []

        for item in data.get("items", []):

            video_id = item["id"].get("videoId")

            if not video_id:
                continue

            snippet = item["snippet"]

            thumbnails = snippet.get("thumbnails", {})

            thumbnail = (
                thumbnails.get("high", {}).get("url")
                or thumbnails.get("medium", {}).get("url")
                or thumbnails.get("default", {}).get("url")
            )

            videos.append({
                "id": video_id,
                "title": snippet.get("title", ""),
                "thumbnail": thumbnail,
                "channel": snippet.get("channelTitle", ""),
                "url": "https://www.youtube.com/watch?v=" + video_id
            })

        return jsonify({
            "success": True,
            "videos": videos,
            "nextPageToken": data.get("nextPageToken")
        })

    except Exception as e:

        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


# =====================================
# DOWNLOAD SYSTEM
# =====================================

def download_video(task_id, url, fmt, quality):

    try:

        def progress_hook(d):

            with lock:

                if task_id not in tasks:
                    return

                if d["status"] == "downloading":

                    total = (
                        d.get("total_bytes")
                        or d.get("total_bytes_estimate")
                        or 0
                    )

                    downloaded = d.get("downloaded_bytes", 0)

                    percent = 0

                    if total:
                        percent = int(downloaded * 100 / total)

                    tasks[task_id]["progress"] = min(
                        percent, 99
                    )

                    tasks[task_id]["status"] = "downloading"

                elif d["status"] == "finished":

                    tasks[task_id]["progress"] = 99

        output_template = os.path.join(
            DOWNLOAD_DIR,
            "%(title).100s_" + task_id + ".%(ext)s"
        )

        ydl_opts = {

            "outtmpl": output_template,

            "noplaylist": True,

            "progress_hooks": [progress_hook],

            "retries": 10,

            "fragment_retries": 10,

            "ignoreerrors": False,

            "quiet": True,

            "no_warnings": True,

            "windowsfilenames": True,

            "overwrites": False,

        }

        if fmt == "mp3":

            ydl_opts.update({

                "format": "bestaudio/best",

                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192"
                }]

            })

        else:

            height = int(quality)

            ydl_opts.update({

                "format": (
                    f"bestvideo[height<={height}]+bestaudio/"
                    f"best[height<={height}]/best"
                ),

                "merge_output_format": "mp4"

            })

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:

            info = ydl.extract_info(
                url,
                download=True
            )

            filename = ydl.prepare_filename(info)

            if fmt == "mp3":

                filename = os.path.splitext(filename)[0] + ".mp3"

            elif filename.endswith(".webm"):

                possible_mp4 = os.path.splitext(filename)[0] + ".mp4"

                if os.path.exists(possible_mp4):
                    filename = possible_mp4

        if not os.path.exists(filename):

            raise Exception("Downloaded file পাওয়া যায়নি।")

        file_name = os.path.basename(filename)

        save_history({

            "title": info.get("title", file_name),

            "filename": file_name,

            "format": fmt.upper(),

            "date": datetime.now().strftime(
                "%Y-%m-%d %H:%M:%S"
            )

        })

        with lock:

            tasks[task_id].update({

                "status": "completed",

                "progress": 100,

                "filename": file_name,

                "title": info.get("title", file_name),

                "error": None

            })

    except Exception as e:

        with lock:

            tasks[task_id].update({

                "status": "error",

                "error": str(e)

            })


# =====================================
# START DOWNLOAD
# =====================================

@app.route("/api/download/start", methods=["POST"])
def start_download():

    data = request.get_json(silent=True) or {}

    url = data.get("url", "")

    fmt = data.get("format", "mp4")

    quality = data.get("quality", "720")

    if not url or not re.match(
        r"^https?://(www\.)?(youtube\.com|youtu\.be)/",
        url
    ):

        return jsonify({
            "success": False,
            "error": "Invalid YouTube URL"
        }), 400

    if fmt not in ["mp4", "mp3"]:

        return jsonify({
            "success": False,
            "error": "Invalid format"
        }), 400

    if quality not in ["360", "480", "720", "1080"]:

        quality = "720"

    task_id = str(uuid.uuid4())[:8]

    with lock:

        tasks[task_id] = {

            "status": "starting",

            "progress": 0,

            "title": "",

            "filename": "",

            "error": None

        }

    thread = threading.Thread(

        target=download_video,

        args=(task_id, url, fmt, quality),

        daemon=True

    )

    thread.start()

    return jsonify({

        "success": True,

        "task_id": task_id

    })


# =====================================
# DOWNLOAD STATUS
# =====================================

@app.route("/api/download/status/<task_id>")
def download_status(task_id):

    with lock:

        task = tasks.get(task_id)

        if not task:

            return jsonify({
                "success": False,
                "error": "Task not found"
            }), 404

        return jsonify(task)


# =====================================
# MY DOWNLOADS
# =====================================

@app.route("/api/files")
def files():

    result = []

    for filename in os.listdir(DOWNLOAD_DIR):

        path = os.path.join(
            DOWNLOAD_DIR,
            filename
        )

        if not os.path.isfile(path):
            continue

        if filename.endswith(
            (".mp4", ".mp3", ".m4a", ".webm")
        ):

            size = round(
                os.path.getsize(path) / (1024 * 1024),
                2
            )

            result.append({

                "name": filename,

                "size": size,

                "url": "/media/" + requests.utils.quote(
                    filename
                )

            })

    return jsonify({

        "success": True,

        "files": result

    })


# =====================================
# OFFLINE MEDIA
# =====================================

@app.route("/media/<path:filename>")
def media(filename):

    return send_from_directory(
        DOWNLOAD_DIR,
        filename,
        as_attachment=False
    )


# =====================================
# DOWNLOAD HISTORY
# =====================================

@app.route("/api/history")
def history():

    return jsonify({

        "success": True,

        "history": read_history()

    })


# =====================================
# DELETE DOWNLOAD
# =====================================

@app.route("/api/files/delete", methods=["POST"])
def delete_file():

    data = request.get_json(silent=True) or {}

    filename = data.get("filename", "")

    if not filename or os.path.basename(filename) != filename:

        return jsonify({
            "success": False,
            "error": "Invalid filename"
        }), 400

    path = os.path.join(
        DOWNLOAD_DIR,
        filename
    )

    if os.path.isfile(path):

        os.remove(path)

        return jsonify({
            "success": True
        })

    return jsonify({
        "success": False,
        "error": "File not found"
    }), 404


# =====================================
# RUN SERVER
# =====================================

if __name__ == "__main__":

    print("================================")

    print("PRO VIDEO DOWNLOADER")

    print("================================")

    print("Download Folder:", DOWNLOAD_DIR)

    print("YouTube API:", "Connected" if API_KEY else "Missing")

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
        threaded=True
    )
