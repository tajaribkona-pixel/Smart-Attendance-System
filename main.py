"""
Smart Attendance System
Flask + SQLite + optional OpenCV / face_recognition RTSP attendance.
Run: python main.py
Default login: admin / Admin@12345 (change immediately after first login).
"""
from __future__ import annotations

import os
import json
import time
import uuid
import threading
from datetime import datetime, date
from functools import wraps
from pathlib import Path

from flask import (
    Flask, request, redirect, url_for, session, flash, render_template_string,
    send_from_directory, abort
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

try:
    import cv2
    CV2_READY = True
except Exception:
    cv2 = None
    CV2_READY = False

try:
    import face_recognition
    FACE_MODULE_READY = True
except Exception:
    face_recognition = None
    FACE_MODULE_READY = False


BASE_DIR = Path(__file__).resolve().parent
# Vercel serverless deployments have a read-only filesystem except /tmp.
RUNTIME_DIR = Path("/tmp/smart-attendance") if os.environ.get("VERCEL") else BASE_DIR
DATA_DIR = RUNTIME_DIR / "data"
UPLOAD_DIR = RUNTIME_DIR / "uploads"
EMPLOYEE_PHOTOS = UPLOAD_DIR / "employees"
for folder in (DATA_DIR, UPLOAD_DIR, EMPLOYEE_PHOTOS):
    folder.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "attendance.db"
SECRET_KEY = os.environ.get("SECRET_KEY", "CHANGE-ME-use-a-long-random-secret-key")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
CAMERA_SCAN_INTERVAL = 1.0
FACE_MATCH_TOLERANCE = 0.48
DUPLICATE_WINDOW_SECONDS = 60

app = Flask(__name__)
app.config.update(
    SECRET_KEY=SECRET_KEY,
    MAX_CONTENT_LENGTH=8 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

# Camera worker state
_worker_lock = threading.RLock()
_camera_threads: dict[int, threading.Thread] = {}
_camera_stop_events: dict[int, threading.Event] = {}
_last_camera_event: dict[tuple[int, int], float] = {}
_camera_status_lock = threading.Lock()


def get_db():
    import sqlite3
    db = sqlite3.connect(DB_PATH, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db():
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_code TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            department TEXT DEFAULT '',
            email TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            photo TEXT DEFAULT '',
            face_encoding TEXT DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cameras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            rtsp_url TEXT NOT NULL,
            camera_type TEXT NOT NULL CHECK(camera_type IN ('ENTRY','EXIT')),
            location TEXT DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'UNKNOWN',
            last_seen TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id INTEGER NOT NULL,
            event_type TEXT NOT NULL CHECK(event_type IN ('IN','OUT')),
            event_time TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'MANUAL',
            camera_id INTEGER,
            FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE,
            FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE SET NULL
        );
        CREATE INDEX IF NOT EXISTS idx_attendance_time ON attendance(event_time);
        CREATE INDEX IF NOT EXISTS idx_attendance_employee ON attendance(employee_id);
        """)
        user = db.execute("SELECT id FROM users WHERE username='admin'").fetchone()
        if not user:
            db.execute(
                "INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)",
                ("admin", generate_password_hash("Admin@12345"), datetime.now().isoformat(timespec="seconds"))
            )


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def csrf_token():
    token = session.get("_csrf")
    if not token:
        token = uuid.uuid4().hex
        session["_csrf"] = token
    return token


@app.before_request
def protect_post_requests():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("_csrf", "")
        if not sent or not expected or sent != expected:
            abort(400, description="Jeton de sécurité invalide. Rechargez la page et réessayez.")


@app.context_processor
def inject_globals():
    return {"csrf_token": csrf_token(), "current_year": datetime.now().year}


def page(title, body, **context):
    shell = """
    <!doctype html><html lang="fr"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{{ title }} · Smart Attendance</title>
    <style>
    :root{--bg:#081426;--panel:#10213a;--panel2:#142b49;--line:#263d5c;--text:#edf4ff;--muted:#9db0c9;--blue:#3182f6;--cyan:#20c6d7;--red:#ef5b69;--green:#20bd8b;--gold:#f4b942}
    *{box-sizing:border-box}body{margin:0;background:linear-gradient(135deg,#071222,#0c1d34 60%,#102847);color:var(--text);font:15px Segoe UI,Arial,sans-serif;min-height:100vh}
    a{color:#8fc5ff;text-decoration:none}a:hover{color:white}.layout{display:flex;min-height:100vh}.sidebar{width:245px;background:#09172a;border-right:1px solid var(--line);padding:24px 16px;flex-shrink:0}
    .brand{font-size:19px;font-weight:800;margin:0 10px 28px}.brand span{color:var(--cyan)}.nav a{display:block;padding:12px 14px;border-radius:10px;color:#b8c9df;margin:5px 0}.nav a:hover,.nav a.active{background:#17375d;color:white}
    .main{flex:1;min-width:0}.topbar{height:70px;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;padding:0 30px;background:#0b1b30cc}
    .content{padding:28px;max-width:1500px;margin:auto}h1{font-size:27px;margin:0 0 22px}h2{font-size:18px;margin:0 0 16px}.muted{color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:16px;margin-bottom:20px}
    .card{background:linear-gradient(145deg,var(--panel),#0e1d32);border:1px solid var(--line);border-radius:15px;padding:20px;margin-bottom:18px;box-shadow:0 12px 28px #0002}
    .metric{border-top:3px solid var(--blue)}.metric.cyan{border-top-color:var(--cyan)}.metric.green{border-top-color:var(--green)}.metric.gold{border-top-color:var(--gold)}.stat{font-size:31px;font-weight:800;margin-top:9px}
    table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:12px 10px;border-bottom:1px solid var(--line);vertical-align:middle}th{color:#a9bfd9;font-size:12px;text-transform:uppercase;letter-spacing:.06em}tr:last-child td{border-bottom:0}
    input,select,textarea{width:100%;padding:11px 12px;border-radius:9px;border:1px solid #345071;background:#09192d;color:white;margin:6px 0 14px;outline:none}input:focus,select:focus,textarea:focus{border-color:var(--cyan)}
    label{display:block;color:#b8c9df;font-size:13px}button,.btn{display:inline-block;border:0;border-radius:9px;padding:10px 15px;background:var(--blue);color:white;font-weight:700;cursor:pointer;font-size:14px}button:hover,.btn:hover{filter:brightness(1.12);color:white}
    .secondary{background:#34516f}.danger{background:#b83e50}.success{background:#138b6c}.inline{display:inline-block;margin:2px}.inline button{padding:8px 10px;font-size:12px}
    .pill{display:inline-block;padding:5px 9px;border-radius:30px;font-size:12px;background:#30445d}.online{background:#124d40;color:#8ff0cc}.offline{background:#542b36;color:#ffb4bd}
    .flash{padding:12px 15px;border-radius:9px;background:#183d5d;border:1px solid #2d638d;margin-bottom:12px}.flash.error{background:#512d38;border-color:#8c4654}
    .form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 16px}.actions{white-space:nowrap}.photo{width:44px;height:44px;object-fit:cover;border-radius:9px}
    .login-wrap{min-height:100vh;display:grid;place-items:center;padding:20px}.login-card{width:min(430px,100%)}.footer{color:#7188a5;font-size:12px;margin-top:30px}
    @media(max-width:800px){.layout{display:block}.sidebar{width:100%;padding:12px}.brand{margin:5px 10px}.nav{display:flex;overflow:auto}.nav a{white-space:nowrap}.topbar{padding:0 16px}.content{padding:17px}.form-grid{grid-template-columns:1fr}table{display:block;overflow-x:auto}}
    </style></head><body>
    {% if session.get('logged_in') %}
    <div class="layout"><aside class="sidebar"><div class="brand">SMART <span>ATTENDANCE</span></div><nav class="nav">
    <a href="{{ url_for('dashboard') }}">▦ Dashboard</a><a href="{{ url_for('employees') }}">♙ Employés</a>
    <a href="{{ url_for('attendance') }}">◷ Présences</a><a href="{{ url_for('cameras') }}">▣ Caméras</a>
    <a href="{{ url_for('reports') }}">▤ Rapports</a><a href="{{ url_for('change_password') }}">⚙ Mot de passe</a>
    <a href="{{ url_for('logout') }}">⇥ Déconnexion</a></nav></aside>
    <main class="main"><header class="topbar"><b>{{ title }}</b><span class="muted">Connecté : {{ session.get('username') }}</span></header><div class="content">
    {% with messages=get_flashed_messages(with_categories=true) %}{% for category,message in messages %}<div class="flash {{ 'error' if category=='error' else '' }}">{{ message }}</div>{% endfor %}{% endwith %}
    {{ body|safe }}<div class="footer">© {{ current_year }} Smart Attendance System</div></div></main></div>
    {% else %}<div class="login-wrap"><div class="card login-card"><div class="brand">SMART <span>ATTENDANCE</span></div>
    {% with messages=get_flashed_messages(with_categories=true) %}{% for category,message in messages %}<div class="flash error">{{ message }}</div>{% endfor %}{% endwith %}
    {{ body|safe }}</div></div>{% endif %}</body></html>
    """
    return render_template_string(shell, title=title, body=render_template_string(body, **context))


@app.route("/")
@login_required
def dashboard():
    today = date.today().isoformat()
    with get_db() as db:
        employees = db.execute("SELECT COUNT(*) n FROM employees WHERE active=1").fetchone()["n"]
        present = db.execute("SELECT COUNT(DISTINCT employee_id) n FROM attendance WHERE event_type='IN' AND date(event_time)=?", (today,)).fetchone()["n"]
        cameras = db.execute("SELECT COUNT(*) n FROM cameras").fetchone()["n"]
        online = db.execute("SELECT COUNT(*) n FROM cameras WHERE status='ONLINE' AND enabled=1").fetchone()["n"]
        recent = db.execute("""SELECT a.*,e.full_name,e.employee_code FROM attendance a
            JOIN employees e ON e.id=a.employee_id ORDER BY a.id DESC LIMIT 8""").fetchall()
    body = """
    <h1>Dashboard</h1><div class="grid">
    <div class="card metric"><div class="muted">Employés actifs</div><div class="stat">{{ employees }}</div></div>
    <div class="card metric green"><div class="muted">Présents aujourd'hui</div><div class="stat">{{ present }}</div></div>
    <div class="card metric cyan"><div class="muted">Caméras configurées</div><div class="stat">{{ cameras }}</div></div>
    <div class="card metric gold"><div class="muted">Caméras en ligne</div><div class="stat">{{ online }}</div></div></div>
    <div class="card"><h2>Activité récente</h2>{% if recent %}<table><tr><th>Employé</th><th>Événement</th><th>Date et heure</th><th>Source</th></tr>
    {% for r in recent %}<tr><td>{{ r.full_name }} <span class="muted">({{ r.employee_code }})</span></td><td><span class="pill {{ 'online' if r.event_type=='IN' else 'offline' }}">{{ r.event_type }}</span></td><td>{{ r.event_time }}</td><td>{{ r.source }}</td></tr>{% endfor %}</table>{% else %}<p class="muted">Aucune présence enregistrée.</p>{% endif %}</div>
    """
    return page("Dashboard", body, employees=employees, present=present, cameras=cameras, online=online, recent=recent)


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def encode_face(image_path):
    if not FACE_MODULE_READY:
        return ""
    try:
        image = face_recognition.load_image_file(str(image_path))
        encodings = face_recognition.face_encodings(image)
        if len(encodings) != 1:
            return ""
        return json.dumps(encodings[0].tolist())
    except Exception:
        return ""


@app.route("/employees")
@login_required
def employees():
    with get_db() as db:
        rows = db.execute("SELECT * FROM employees ORDER BY id DESC").fetchall()
    body = """
    <h1>Gestion des employés</h1><div class="card"><h2>Ajouter un employé</h2>
    <form method="post" action="{{ url_for('add_employee') }}" enctype="multipart/form-data">
    <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <div class="form-grid"><div><label>Matricule *</label><input name="employee_code" required></div><div><label>Nom complet *</label><input name="full_name" required></div>
    <div><label>Département</label><input name="department"></div><div><label>Email</label><input type="email" name="email"></div>
    <div><label>Téléphone</label><input name="phone"></div><div><label>Photo frontale (JPG/PNG)</label><input type="file" name="photo" accept=".jpg,.jpeg,.png,.webp"></div></div>
    <button>Ajouter l'employé</button></form><p class="muted">Une photo claire avec un seul visage est recommandée pour la reconnaissance.</p></div>
    <div class="card"><h2>Liste des employés</h2>{% if rows %}<table><tr><th>Photo</th><th>Matricule</th><th>Nom</th><th>Département</th><th>État</th><th>Action</th></tr>
    {% for e in rows %}<tr><td>{% if e.photo %}<img class="photo" src="{{ url_for('employee_photo',filename=e.photo) }}">{% else %}—{% endif %}</td><td>{{ e.employee_code }}</td><td>{{ e.full_name }}</td><td>{{ e.department or '—' }}</td><td>{{ 'Actif' if e.active else 'Inactif' }}</td>
    <td><form class="inline" method="post" action="{{ url_for('toggle_employee',employee_id=e.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="secondary">{{ 'Désactiver' if e.active else 'Activer' }}</button></form>
    <form class="inline" method="post" action="{{ url_for('delete_employee',employee_id=e.id) }}" onsubmit="return confirm('Supprimer cet employé et son historique ?')"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="danger">Supprimer</button></form></td></tr>{% endfor %}</table>{% else %}<p class="muted">Aucun employé.</p>{% endif %}</div>
    """
    return page("Employés", body, rows=rows)


@app.route("/uploads/employees/<path:filename>")
@login_required
def employee_photo(filename):
    return send_from_directory(EMPLOYEE_PHOTOS, filename)


@app.route("/employees/add", methods=["POST"])
@login_required
def add_employee():
    code = request.form.get("employee_code", "").strip()
    name = request.form.get("full_name", "").strip()
    if not code or not name:
        flash("Le matricule et le nom sont obligatoires.", "error")
        return redirect(url_for("employees"))
    photo_name, encoding = "", ""
    file = request.files.get("photo")
    if file and file.filename:
        if not allowed_file(file.filename):
            flash("Format de photo non accepté.", "error")
            return redirect(url_for("employees"))
        photo_name = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
        path = EMPLOYEE_PHOTOS / photo_name
        file.save(path)
        encoding = encode_face(path)
        if FACE_MODULE_READY and not encoding:
            flash("Photo sauvegardée, mais aucun visage unique n'a pu être encodé.", "error")
    try:
        with get_db() as db:
            db.execute("""INSERT INTO employees(employee_code,full_name,department,email,phone,photo,face_encoding,created_at)
                VALUES(?,?,?,?,?,?,?,?)""", (code,name,request.form.get("department","").strip(),
                request.form.get("email","").strip(),request.form.get("phone","").strip(),photo_name,encoding,
                datetime.now().isoformat(timespec="seconds")))
        flash("Employé ajouté.")
    except Exception:
        if photo_name:
            (EMPLOYEE_PHOTOS / photo_name).unlink(missing_ok=True)
        flash("Matricule déjà utilisé ou données invalides.", "error")
    return redirect(url_for("employees"))


@app.route("/employees/<int:employee_id>/toggle", methods=["POST"])
@login_required
def toggle_employee(employee_id):
    with get_db() as db:
        db.execute("UPDATE employees SET active=1-active WHERE id=?", (employee_id,))
    flash("État de l'employé modifié.")
    return redirect(url_for("employees"))


@app.route("/employees/<int:employee_id>/delete", methods=["POST"])
@login_required
def delete_employee(employee_id):
    with get_db() as db:
        row = db.execute("SELECT photo FROM employees WHERE id=?", (employee_id,)).fetchone()
        db.execute("DELETE FROM employees WHERE id=?", (employee_id,))
    if row and row["photo"]:
        (EMPLOYEE_PHOTOS / row["photo"]).unlink(missing_ok=True)
    flash("Employé supprimé.")
    return redirect(url_for("employees"))


def record_attendance(employee_id, event_type, source="MANUAL", camera_id=None):
    now = datetime.now()
    with get_db() as db:
        last = db.execute("""SELECT event_type,event_time FROM attendance
            WHERE employee_id=? ORDER BY id DESC LIMIT 1""", (employee_id,)).fetchone()
        if last:
            try:
                elapsed = (now - datetime.fromisoformat(last["event_time"])).total_seconds()
                if last["event_type"] == event_type and elapsed < DUPLICATE_WINDOW_SECONDS:
                    return False
            except Exception:
                pass
        db.execute("INSERT INTO attendance(employee_id,event_type,event_time,source,camera_id) VALUES(?,?,?,?,?)",
                   (employee_id,event_type,now.isoformat(timespec="seconds"),source,camera_id))
    return True


@app.route("/attendance")
@login_required
def attendance():
    with get_db() as db:
        employees = db.execute("SELECT id,employee_code,full_name FROM employees WHERE active=1 ORDER BY full_name").fetchall()
        rows = db.execute("""SELECT a.*,e.full_name,e.employee_code,c.name camera_name FROM attendance a
            JOIN employees e ON e.id=a.employee_id LEFT JOIN cameras c ON c.id=a.camera_id
            ORDER BY a.id DESC LIMIT 250""").fetchall()
    body = """
    <h1>Gestion des présences</h1><div class="card"><h2>Enregistrement manuel</h2>
    <form method="post" action="{{ url_for('manual_attendance') }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <div class="form-grid"><div><label>Employé</label><select name="employee_id" required>{% for e in employees %}<option value="{{ e.id }}">{{ e.employee_code }} — {{ e.full_name }}</option>{% endfor %}</select></div>
    <div><label>Type</label><select name="event_type"><option value="IN">IN — Entrée</option><option value="OUT">OUT — Sortie</option></select></div></div>
    <button>Enregistrer</button></form></div>
    <div class="card"><h2>Historique récent</h2>{% if rows %}<table><tr><th>Employé</th><th>Type</th><th>Date / heure</th><th>Source</th><th>Caméra</th></tr>
    {% for r in rows %}<tr><td>{{ r.full_name }} ({{ r.employee_code }})</td><td>{{ r.event_type }}</td><td>{{ r.event_time }}</td><td>{{ r.source }}</td><td>{{ r.camera_name or '—' }}</td></tr>{% endfor %}</table>{% else %}<p class="muted">Aucun enregistrement.</p>{% endif %}</div>
    """
    return page("Présences", body, employees=employees, rows=rows)


@app.route("/attendance/manual", methods=["POST"])
@login_required
def manual_attendance():
    try:
        employee_id = int(request.form.get("employee_id", ""))
        event_type = request.form.get("event_type", "")
        if event_type not in ("IN", "OUT"):
            raise ValueError()
        if record_attendance(employee_id, event_type):
            flash("Présence enregistrée.")
        else:
            flash("Événement identique ignoré (anti-doublon).")
    except Exception:
        flash("Données invalides.", "error")
    return redirect(url_for("attendance"))


@app.route("/reports")
@login_required
def reports():
    start = request.args.get("start", date.today().replace(day=1).isoformat())
    end = request.args.get("end", date.today().isoformat())
    with get_db() as db:
        rows = db.execute("""SELECT e.employee_code,e.full_name,e.department,
            SUM(CASE WHEN a.event_type='IN' THEN 1 ELSE 0 END) entries,
            SUM(CASE WHEN a.event_type='OUT' THEN 1 ELSE 0 END) exits,
            COUNT(a.id) total
            FROM employees e LEFT JOIN attendance a ON a.employee_id=e.id
            AND date(a.event_time) BETWEEN date(?) AND date(?)
            GROUP BY e.id ORDER BY e.full_name""", (start,end)).fetchall()
    body = """
    <h1>Rapports</h1><div class="card"><form method="get" class="form-grid"><div><label>Du</label><input type="date" name="start" value="{{ start }}"></div><div><label>Au</label><input type="date" name="end" value="{{ end }}"></div><div><button>Filtrer</button></div></form></div>
    <div class="card"><h2>Résumé par employé</h2><table><tr><th>Matricule</th><th>Employé</th><th>Département</th><th>Entrées</th><th>Sorties</th><th>Total</th></tr>
    {% for r in rows %}<tr><td>{{ r.employee_code }}</td><td>{{ r.full_name }}</td><td>{{ r.department or '—' }}</td><td>{{ r.entries or 0 }}</td><td>{{ r.exits or 0 }}</td><td>{{ r.total or 0 }}</td></tr>{% endfor %}</table></div>
    """
    return page("Rapports", body, rows=rows, start=start, end=end)


@app.route("/cameras")
@login_required
def cameras():
    with get_db() as db:
        rows = db.execute("SELECT * FROM cameras ORDER BY id DESC").fetchall()
    body = """
    <h1>Gestion des caméras</h1><div class="grid">
    <div class="card metric"><div class="muted">Total caméras</div><div class="stat">{{ rows|length }}</div></div>
    <div class="card metric cyan"><div class="muted">Moteur de reconnaissance</div><div class="stat" style="font-size:20px">{{ 'Prêt' if face_ready else 'Non installé' }}</div><div class="muted">OpenCV + face_recognition</div></div></div>
    {% if not face_ready %}<div class="flash">La reconnaissance faciale est désactivée. Installez les dépendances optionnelles indiquées dans requirements.txt.</div>{% endif %}
    <div class="card"><h2>Ajouter une caméra IP</h2><form method="post" action="{{ url_for('add_camera') }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <div class="form-grid"><div><label>Nom</label><input name="name" required placeholder="Entrée principale"></div><div><label>URL RTSP</label><input name="rtsp_url" required placeholder="rtsp://user:password@192.168.1.20:554/stream1"></div>
    <div><label>Type</label><select name="camera_type"><option value="ENTRY">ENTRY — Entrée</option><option value="EXIT">EXIT — Sortie</option></select></div><div><label>Emplacement</label><input name="location"></div></div><button>Ajouter caméra</button></form></div>
    <div class="card"><h2>Caméras configurées</h2>{% if rows %}<table><tr><th>Nom / RTSP</th><th>Type</th><th>Emplacement</th><th>État</th><th>Dernière activité</th><th>Actions</th></tr>
    {% for c in rows %}<tr><td><b>{{ c.name }}</b><div class="muted" style="overflow-wrap:anywhere">{{ c.rtsp_url }}</div></td><td>{{ c.camera_type }}</td><td>{{ c.location or '—' }}</td><td><span class="pill {{ 'online' if c.status=='ONLINE' else 'offline' }}">{{ c.status }}</span></td><td>{{ c.last_seen or '—' }}</td><td>
    <form class="inline" method="post" action="{{ url_for('toggle_camera',camera_id=c.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="secondary">{{ 'Désactiver' if c.enabled else 'Activer' }}</button></form>
    <form class="inline" method="post" action="{{ url_for('delete_camera',camera_id=c.id) }}" onsubmit="return confirm('Supprimer cette caméra ?')"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="danger">Supprimer</button></form></td></tr>{% endfor %}</table>{% else %}<p class="muted">Aucune caméra ajoutée.</p>{% endif %}</div>
    <div class="card"><h2>Règles</h2><p>ENTRY enregistre uniquement IN. EXIT enregistre uniquement OUT. Le système reconnaît uniquement les employés actifs ayant une photo faciale encodée.</p></div>
    """
    return page("Caméras", body, rows=rows, face_ready=FACE_MODULE_READY)


def set_camera_status(camera_id, status):
    with _camera_status_lock:
        with get_db() as db:
            db.execute("UPDATE cameras SET status=?,last_seen=? WHERE id=?",
                       (status, datetime.now().isoformat(timespec="seconds"), camera_id))


def load_known_faces():
    known = []
    with get_db() as db:
        rows = db.execute("SELECT id,face_encoding FROM employees WHERE active=1 AND face_encoding!=''").fetchall()
    for row in rows:
        try:
            known.append((row["id"], face_recognition.face_encoding if False else json.loads(row["face_encoding"])))
        except Exception:
            continue
    return known


def _camera_worker(camera_id):
    if not (CV2_READY and FACE_MODULE_READY):
        set_camera_status(camera_id, "ERROR")
        return
    while True:
        stop_event = _camera_stop_events.get(camera_id)
        if stop_event and stop_event.is_set():
            break
        with get_db() as db:
            camera = db.execute("SELECT * FROM cameras WHERE id=?", (camera_id,)).fetchone()
        if not camera or not camera["enabled"]:
            break
        capture = cv2.VideoCapture(camera["rtsp_url"])
        if not capture.isOpened():
            set_camera_status(camera_id, "OFFLINE")
            capture.release()
            time.sleep(5)
            continue
        set_camera_status(camera_id, "ONLINE")
        try:
            while capture.isOpened():
                stop_event = _camera_stop_events.get(camera_id)
                if stop_event and stop_event.is_set():
                    break
                with get_db() as db:
                    current = db.execute("SELECT enabled FROM cameras WHERE id=?", (camera_id,)).fetchone()
                if not current or not current["enabled"]:
                    break
                ok, frame = capture.read()
                if not ok:
                    set_camera_status(camera_id, "OFFLINE")
                    break
                # Process every few frames at reduced resolution to limit CPU use.
                small = cv2.resize(frame, (0, 0), fx=0.25, fy=0.25)
                rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
                locations = face_recognition.face_locations(rgb, model="hog")
                encodings = face_recognition.face_encodings(rgb, locations)
                known = load_known_faces()
                for encoding in encodings:
                    match_id = None
                    for employee_id, known_values in known:
                        import numpy as np
                        if face_recognition.compare_faces([np.array(known_values)], encoding,
                                                           tolerance=FACE_MATCH_TOLERANCE)[0]:
                            match_id = employee_id
                            break
                    if match_id is not None:
                        key = (camera_id, match_id)
                        now = time.time()
                        if now - _last_camera_event.get(key, 0) >= DUPLICATE_WINDOW_SECONDS:
                            event_type = "IN" if camera["camera_type"] == "ENTRY" else "OUT"
                            if record_attendance(match_id, event_type, "CAMERA", camera_id):
                                _last_camera_event[key] = now
                set_camera_status(camera_id, "ONLINE")
                time.sleep(CAMERA_SCAN_INTERVAL)
        except Exception:
            set_camera_status(camera_id, "ERROR")
        finally:
            capture.release()
        time.sleep(2)
    set_camera_status(camera_id, "OFFLINE")


def ensure_camera_workers():
    if not (CV2_READY and FACE_MODULE_READY):
        return
    with _worker_lock:
        with get_db() as db:
            ids = [row["id"] for row in db.execute(
                "SELECT id FROM cameras WHERE enabled=1").fetchall()]
        for camera_id in ids:
            thread = _camera_threads.get(camera_id)
            if thread is None or not thread.is_alive():
                stop_event = threading.Event()
                _camera_stop_events[camera_id] = stop_event
                thread = threading.Thread(target=_camera_worker, args=(camera_id,),
                                          daemon=True, name=f"camera-{camera_id}")
                _camera_threads[camera_id] = thread
                thread.start()


@app.before_request
def start_camera_workers():
    if session.get("logged_in"):
        ensure_camera_workers()


@app.route("/cameras/add", methods=["POST"])
@login_required
def add_camera():
    name = request.form.get("name", "").strip()
    rtsp_url = request.form.get("rtsp_url", "").strip()
    camera_type = request.form.get("camera_type", "")
    location = request.form.get("location", "").strip()
    if not name or not rtsp_url or camera_type not in ("ENTRY", "EXIT"):
        flash("Veuillez renseigner un nom, une URL RTSP et un type valide.", "error")
    else:
        with get_db() as db:
            db.execute("INSERT INTO cameras(name,rtsp_url,camera_type,location) VALUES(?,?,?,?)",
                       (name,rtsp_url,camera_type,location))
        flash("Caméra ajoutée. Le démarrage se fera lors de la prochaine requête.")
    return redirect(url_for("cameras"))


@app.route("/cameras/<int:camera_id>/toggle", methods=["POST"])
@login_required
def toggle_camera(camera_id):
    with get_db() as db:
        db.execute("UPDATE cameras SET enabled=1-enabled,status='UNKNOWN' WHERE id=?", (camera_id,))
    with _worker_lock:
        event = _camera_stop_events.get(camera_id)
        if event:
            event.set()
    flash("État de la caméra modifié.")
    return redirect(url_for("cameras"))


@app.route("/cameras/<int:camera_id>/delete", methods=["POST"])
@login_required
def delete_camera(camera_id):
    with _worker_lock:
        event = _camera_stop_events.get(camera_id)
        if event:
            event.set()
    with get_db() as db:
        db.execute("DELETE FROM cameras WHERE id=?", (camera_id,))
    flash("Caméra supprimée.")
    return redirect(url_for("cameras"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with get_db() as db:
            user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["logged_in"] = True
            session["username"] = username
            csrf_token()
            return redirect(request.args.get("next") or url_for("dashboard"))
        flash("Identifiants incorrects.", "error")
    body = """
    <h1>Connexion</h1><p class="muted">Connectez-vous pour accéder au système.</p>
    <form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <label>Nom d'utilisateur</label><input name="username" required autofocus>
    <label>Mot de passe</label><input type="password" name="password" required>
    <button style="width:100%">Se connecter</button></form>
    <p class="muted" style="font-size:12px">Première connexion : admin / Admin@12345</p>
    """
    return page("Connexion", body)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/settings/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        old = request.form.get("old_password", "")
        new = request.form.get("new_password", "")
        if len(new) < 10:
            flash("Le nouveau mot de passe doit contenir au moins 10 caractères.", "error")
        else:
            with get_db() as db:
                user = db.execute("SELECT * FROM users WHERE username=?", (session["username"],)).fetchone()
                if user and check_password_hash(user["password_hash"], old):
                    db.execute("UPDATE users SET password_hash=? WHERE id=?",
                               (generate_password_hash(new), user["id"]))
                    flash("Mot de passe modifié.")
                else:
                    flash("Ancien mot de passe incorrect.", "error")
    body = """
    <h1>Changer le mot de passe</h1><div class="card"><form method="post">
    <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <label>Mot de passe actuel</label><input type="password" name="old_password" required>
    <label>Nouveau mot de passe (10 caractères minimum)</label><input type="password" name="new_password" minlength="10" required>
    <button>Mettre à jour</button></form></div>
    """
    return page("Mot de passe", body)


@app.errorhandler(400)
def bad_request(error):
    body = """<h1>400 — Requête invalide</h1><p>{{ message }}</p><a class="btn" href="{{ url_for('dashboard') }}">Retour</a>"""
    return page("Erreur 400", body, message=getattr(error, "description", "Requête invalide.")), 400


@app.errorhandler(404)
def not_found(error):
    body = """<h1>404 — Page introuvable</h1><a class="btn" href="{{ url_for('dashboard') }}">Retour au Dashboard</a>"""
    return page("Erreur 404", body), 404


# Initialize database only after all app configuration and route definitions exist.
init_db()

if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=5000, threaded=True, use_reloader=False)
