import os
import uuid
import threading
import re
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from yt_dlp import YoutubeDL

app = Flask(__name__)
# 🔴 CAMBIO IMPORTANTE: Permitimos conexión desde cualquier IP (tu celular, tu PC, etc.)
CORS(app, resources={r"/api/*": {"origins": "*"}})

DOWNLOAD_FOLDER = 'downloads'
if not os.path.exists(DOWNLOAD_FOLDER):
    os.makedirs(DOWNLOAD_FOLDER)

tasks = {}
tasks_lock = threading.Lock()

def sanitize_filename(name):
    return re.sub(r'[\\/*?:"<>|]', "", name)

def download_worker(task_id, url, format_type):
    def progress_hook(d):
        if d['status'] == 'downloading':
            with tasks_lock:
                tasks[task_id]['status'] = 'descargando'
                total = d.get('total_bytes') or d.get('total_bytes_estimate')
                if total:
                    progress = (d.get('downloaded_bytes', 0) / total) * 100
                    tasks[task_id]['progress'] = f"{progress:.2f}"

    ydl_opts = {
        'outtmpl': os.path.join(DOWNLOAD_FOLDER, f'{task_id}.%(ext)s'),
        'progress_hooks': [progress_hook],
        'noplaylist': True,
    }

    try:
        if format_type == 'mp3':
            ydl_opts.update({
                'format': 'bestaudio/best',
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '320',
                }],
            })
        elif format_type == 'm4a':
            ydl_opts.update({
                'format': 'bestaudio[ext=m4a]/bestaudio',
            })
        else:
            ydl_opts.update({
                'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
                'merge_output_format': 'mp4'
            })

        with YoutubeDL(ydl_opts) as ydl:
            with tasks_lock:
                tasks[task_id]['status'] = 'iniciando'
            
            info = ydl.extract_info(url, download=False)
            video_title = info.get('title', 'video_descargado')
            clean_title = sanitize_filename(video_title)
            final_name = f"{clean_title}.{format_type}"

            with tasks_lock:
                tasks[task_id]['filename'] = final_name
                tasks[task_id]['internal_id'] = task_id

            ydl.download([url])

        with tasks_lock:
            tasks[task_id]['status'] = 'completado'
            tasks[task_id]['progress'] = "100.00"

    except Exception as e:
        print(f"Error en tarea {task_id}: {e}")
        with tasks_lock:
            tasks[task_id]['status'] = 'error'
            tasks[task_id]['error'] = str(e)

@app.route('/api/start-download', methods=['POST'])
def start_download():
    data = request.json
    url = data.get('url')
    fmt = data.get('format')
    if not url: return jsonify({'error': 'Falta la URL'}), 400

    task_id = str(uuid.uuid4())
    with tasks_lock:
        tasks[task_id] = {'status': 'pendiente', 'progress': 0, 'filename': 'Cargando...'}
    
    threading.Thread(target=download_worker, args=(task_id, url, fmt)).start()
    return jsonify({'task_id': task_id})

@app.route('/api/status/<task_id>', methods=['GET'])
def get_status(task_id):
    task = tasks.get(task_id)
    if not task: return jsonify({'error': 'No encontrado'}), 404
    return jsonify(task)

@app.route('/api/download/<task_id>', methods=['GET'])
def download_file(task_id):
    task = tasks.get(task_id)
    if not task or task['status'] != 'completado': return jsonify({'error': 'No listo'}), 404

    ext = '.mp3' if task['filename'].endswith('.mp3') else ('.m4a' if task['filename'].endswith('.m4a') else '.mp4')
    internal_filename = f"{task_id}{ext}"
    
    return send_from_directory(DOWNLOAD_FOLDER, internal_filename, as_attachment=True, download_name=task['filename'])

if __name__ == '__main__':
    # 🔴 CAMBIO IMPORTANTE: host='0.0.0.0' hace visible tu PC en el Wi-Fi
    app.run(host='0.0.0.0', debug=True, port=5000)