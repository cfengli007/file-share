import os
import sys
import uuid
import time
import zipfile
import threading
import shutil
import sqlite3
from queue import Queue
from flask import Flask, send_file, request, jsonify, make_response, render_template
from werkzeug.serving import make_server
from werkzeug.middleware.proxy_fix import ProxyFix

def _get_template_path():
    if getattr(sys, 'frozen', False):
        return os.path.join(sys._MEIPASS, 'templates')
    return os.path.abspath(os.path.join(os.path.dirname(__file__), 'templates'))

app = Flask(__name__, template_folder=_get_template_path())
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

task_queue = Queue()      # 接收客户端多路请求队列

# --- DB API 抽象层 ---
def init_db(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS shares (
            sid TEXT PRIMARY KEY, path TEXT, name TEXT,
            expire_at REAL, is_zip INTEGER, download_count INTEGER,
            size INTEGER, source TEXT, owner TEXT
        )''')

def db_add_share(sid, path, name, expire_at, is_zip, size, source, owner):
    db_path = app.config.get('db_path')
    if not db_path: return
    with sqlite3.connect(db_path) as conn:
        conn.execute('''INSERT INTO shares (sid, path, name, expire_at, is_zip, download_count, size, source, owner)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                     (sid, path, name, expire_at, int(is_zip), 0, size, source, owner))

def db_get_all_shares():
    db_path = app.config.get('db_path')
    if not db_path or not os.path.exists(db_path): return {}
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT * FROM shares")
        return {r['sid']: dict(r) for r in cur.fetchall()}

def db_delete_share(sid):
    db_path = app.config.get('db_path')
    if not db_path: return None
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT * FROM shares WHERE sid=?", (sid,))
        row = cur.fetchone()
        if row:
            conn.execute("DELETE FROM shares WHERE sid=?", (sid,))
            return dict(row)
    return None

def db_get_share(sid):
    db_path = app.config.get('db_path')
    if not db_path: return None
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT * FROM shares WHERE sid=?", (sid,))
        r = cur.fetchone()
        return dict(r) if r else None

def db_inc_download(sid):
    db_path = app.config.get('db_path')
    if not db_path: return
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE shares SET download_count = download_count + 1 WHERE sid=?", (sid,))


def _cleanup_loop():
    """后台清理线程：每 60 秒扫描并删除过期记录及缓存 zip。FIX #10"""
    while True:
        time.sleep(60)
        now = time.time()
        
        db_path = app.config.get('db_path')
        if db_path and os.path.exists(db_path):
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute("SELECT sid, path, is_zip FROM shares WHERE expire_at != 0 AND expire_at < ?", (now,))
                expired = cur.fetchall()
                for r in expired:
                    path = r['path']
                    cur.execute("DELETE FROM shares WHERE sid=?", (r['sid'],))
                    conn.commit()
                    cache_dir = app.config.get('cache_dir', '')
                    if path.startswith(os.path.abspath(cache_dir)):
                        try:
                            if os.path.isfile(path): os.remove(path)
                            elif os.path.isdir(path): shutil.rmtree(path)
                        except OSError: pass
            # 顺畅清理废弃超过 24 小时的 Web 未生成（幽灵）文件池
            try:
                s_base = os.path.join(app.config.get('cache_dir', ''), 'staging')
                if os.path.exists(s_base):
                    for d in os.listdir(s_base):
                        d_path = os.path.join(s_base, d)
                        if os.path.isdir(d_path) and os.path.getmtime(d_path) < now - 86400:
                            shutil.rmtree(d_path)
            except Exception:
                pass


threading.Thread(target=_cleanup_loop, daemon=True).start()


# --- Web 页面及 API ---
def __cookie_ttl(uid):
    m_rem = -1
    now = time.time()
    db_path = app.config.get('db_path')
    if not db_path or not os.path.exists(db_path): return None
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT expire_at FROM shares WHERE owner=?", (uid,))
        for r in cur.fetchall():
            if r['expire_at'] == 0: return 31536000
            rem = r['expire_at'] - now
            if rem > m_rem: m_rem = rem
    return int(m_rem) if m_rem > 0 else None

def set_cookie(resp, uid):
    ttl = __cookie_ttl(uid)
    if ttl: resp.set_cookie('fs_uid', uid, max_age=ttl)
    else: resp.set_cookie('fs_uid', uid)
    return resp

def get_uid():
    return request.cookies.get('fs_uid') or uuid.uuid4().hex

@app.route('/')
def index():
    uid = get_uid()
    resp = make_response(render_template('index.html'))
    return set_cookie(resp, uid)

@app.route('/download/<share_id>')
def download_file(share_id):
    rec = db_get_share(share_id)
    if not rec:
        return "Invalid or Expired Link", 404
    if rec['expire_at'] != 0 and time.time() > rec['expire_at']:
        return "Link Expired", 410
    if not os.path.exists(rec['path']):
        return "File Deleted", 404

    range_head = request.headers.get('Range')
    if not range_head or (range_head.startswith('bytes=0-') and '-' not in range_head[8:]): 
        # 规避断点多核心疯狂刷请求头、仅统计整体首度请求
        db_inc_download(share_id)
        
    return send_file(rec['path'], as_attachment=True, download_name=rec['name'], conditional=True)

@app.route('/api/session_data', methods=['GET'])
def get_session_data():
    uid = request.cookies.get('fs_uid')
    if not uid: return jsonify({"staged": [], "history": []})
    
    s_base = os.path.join(app.config.get('cache_dir', ''), 'staging', uid)
    s_list = []
    if os.path.exists(s_base):
        for f in os.listdir(s_base):
            s_list.append({"name": f, "size": os.path.getsize(os.path.join(s_base, f))})
            
    h_list = []
    db_path = app.config.get('db_path')
    if db_path and os.path.exists(db_path):
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.execute("SELECT * FROM shares WHERE owner=?", (uid,))
            for r in cur.fetchall():
                h_list.append({
                    "sid": r['sid'],
                    "name": r['name'],
                    "size": r['size'],
                    "expire_at": r['expire_at'],
                    "url": f"{app.config.get('base_url', '')}/download/{r['sid']}",
                    "source": r['source'] if r['source'] else 'web',
                    "download_count": r['download_count'] if r['download_count'] else 0
                })
    return jsonify({"staged": s_list, "history": sorted(h_list, key=lambda x: x['expire_at'], reverse=True)})

@app.route('/api/staging_upload', methods=['POST'])
def staging_upload():
    uid = get_uid()
    if 'file' not in request.files: return "No file", 400
    file = request.files['file']
    if file.filename == '': return "Empty filename", 400
    
    s_base = os.path.join(app.config.get('cache_dir', ''), 'staging', uid)
    save_path = os.path.join(s_base, file.filename)
    try:
        os.makedirs(s_base, exist_ok=True)
        file.save(save_path)
    except Exception as e:
        if os.path.exists(save_path):
            try: os.remove(save_path)
            except: pass
        return jsonify({"error": f"暂存落盘异常(可能存储空间不足): {str(e)}"}), 500
    
    resp = make_response(jsonify({"status": "ok"}))
    return set_cookie(resp, uid)

@app.route('/api/generate_share', methods=['POST'])
def generate_share():
    uid = request.cookies.get('fs_uid')
    if not uid: return jsonify({"error": "No session"}), 403
    
    s_base = os.path.join(app.config.get('cache_dir', ''), 'staging', uid)
    if not os.path.exists(s_base) or not os.listdir(s_base):
        return jsonify({"error": "No files to package"}), 400
        
    try: exp_hrs = int(request.json.get('expiry', 3))
    except: exp_hrs = 3
    
    sid = uuid.uuid4().hex
    c_dir = app.config.get('cache_dir', '')
    
    files = os.listdir(s_base)
    if len(files) == 1:
        try:
            f = files[0]
            ext = os.path.splitext(f)[1]
            zpath = os.path.join(c_dir, f"WebDrop_{sid[:8]}{ext}")
            name = f
            shutil.move(os.path.join(s_base, f), zpath)
            is_zip = False
        except Exception as e:
            return jsonify({"error": f"节点转移失败: {str(e)}"}), 500
    else:
        try:
            zpath = os.path.join(c_dir, f"WebDrop_{sid[:8]}.zip")
            name  = f"WebDrop_{sid[:8]}.zip"
            with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_STORED) as zf:
                for f in files:
                    zf.write(os.path.join(s_base, f), f)
            is_zip = True
        except Exception as e:
            if os.path.exists(zpath):
                try: os.remove(zpath)
                except: pass
            return jsonify({"error": f"压包操作失败: {str(e)}"}), 500
            
    # clear staging
    shutil.rmtree(s_base, ignore_errors=True)
    size = os.path.getsize(zpath)
    
    db_add_share(sid, zpath, name, time.time() + (exp_hrs * 3600), is_zip, size, "🌐网页", uid)
    
    resp = make_response(jsonify({"url": f"{app.config['base_url']}/download/{sid}"}))
    return set_cookie(resp, uid)

@app.route('/api/add_file', methods=['POST'])
def api_add_file():
    data = request.json
    if data and 'filepath' in data:
        task_queue.put(data['filepath'])
        return jsonify({"status": "ok"})
    return jsonify({"error": "No filepath"}), 400

@app.route('/api/bring_to_front', methods=['POST'])
def api_bring_to_front():
    task_queue.put("<FRONT>")
    return jsonify({"status": "ok"})


class ServerThread(threading.Thread):
    def __init__(self, host, port, ssl_context, base_url, cache_dir):
        super().__init__(daemon=True)  # FIX #16: daemon，主进程退出时自动终止
        app.config['base_url'] = base_url
        app.config['cache_dir'] = cache_dir
        
        db_path = os.path.join(cache_dir, "shares.db")
        app.config['db_path'] = db_path
        init_db(db_path)
        
        self.server = make_server(host, port, app,
                                  ssl_context=ssl_context, threaded=True)

    def run(self):
        self.server.serve_forever()

    def shutdown(self):
        self.server.shutdown()