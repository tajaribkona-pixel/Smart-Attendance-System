# Smart Attendance System

A Flask + SQLite web application for employee attendance tracking, supporting both manual check-in/check-out and optional automated facial recognition over RTSP IP cameras using OpenCV and `face_recognition`.

## Features

- **Dashboard (`/`)**: Live overview of active employees, employees present today, configured/online cameras, and the 8 most recent attendance events.
- **Employee Management (`/employees`)**: Add employees with code, full name, department, email, phone, and a frontal photo (`png`, `jpg`, `jpeg`, `webp`, up to 8 MB). Automatically encodes faces when `face_recognition` is installed, and supports activating/deactivating or deleting employees.
- **Attendance Tracking (`/attendance`)**: Record manual `IN` / `OUT` events for active employees and view the 250 most recent attendance logs (`MANUAL` or `CAMERA`). Includes a 60-second anti-duplicate window (`DUPLICATE_WINDOW_SECONDS = 60`) to ignore repeated consecutive events of the same type.
- **RTSP IP Cameras (`/cameras`)**: Configure `ENTRY` (`IN`) and `EXIT` (`OUT`) RTSP cameras, enable/disable streams, and monitor status (`ONLINE`, `OFFLINE`, `ERROR`, `UNKNOWN`). Background worker threads scan frames every 1.0 second (`CAMERA_SCAN_INTERVAL`) at 0.25x scale using HOG face detection (`FACE_MATCH_TOLERANCE = 0.48`).
- **Reports (`/reports`)**: Filter attendance summaries (entries, exits, and total events per employee) by date range.
- **Authentication & Security (`/login`, `/settings/password`)**: Session-based authentication with Werkzeug password hashing, `HttpOnly` / `SameSite=Lax` session cookies, CSRF protection on all `POST` forms, and an in-app password change form (10-character minimum).

## Tech Stack

- **Backend:** Python 3, [Flask](https://flask.palletsprojects.com/), Werkzeug
- **Database:** SQLite (`data/attendance.db`, auto-initialized on startup)
- **Optional Computer Vision:** `opencv-python`, `face_recognition`, `numpy`
- **UI:** Server-rendered HTML/CSS (French interface)

## Project Structure

```text
Smart-Attendance-System/
├── main.py              # Flask app, SQLite schema, routes, and RTSP camera workers
├── README.md            # Project documentation
├── .gitignore           # Excludes .venv, __pycache__, *.db, data/, and uploads/
├── data/                # Auto-created; stores attendance.db
└── uploads/
    └── employees/       # Auto-created; stores uploaded employee photos
```

## Setup & Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/tajaribkona-pixel/Smart-Attendance-System.git
   cd Smart-Attendance-System
   ```

2. **Create and activate a virtual environment**
   ```bash
   python -m venv .venv
   # Windows (PowerShell)
   .\.venv\Scripts\Activate.ps1
   # Linux / macOS
   source .venv/bin/activate
   ```

3. **Install dependencies**
   - Core web app (manual attendance, employees, reports):
     ```bash
     pip install flask
     ```
   - Optional RTSP camera facial recognition:
     ```bash
     pip install opencv-python face_recognition numpy
     ```
   *(If `opencv-python` or `face_recognition` are not installed, the web app still runs with facial recognition disabled.)*

4. **Set a secret key (recommended)**
   ```bash
   # Windows (PowerShell)
   $env:SECRET_KEY = "your-long-random-secret-key"
   # Linux / macOS
   export SECRET_KEY="your-long-random-secret-key"
   ```

## Running the App

```bash
python main.py
```

Open **http://127.0.0.1:5000** in your browser.

### Default Credentials

- **Username:** `admin`
- **Password:** `Admin@12345`

> Change the default password immediately after your first login under **Mot de passe** (`/settings/password`).

## Configuration Constants (`main.py`)

| Constant | Default | Description |
| --- | --- | --- |
| `DB_PATH` | `data/attendance.db` | SQLite database file path |
| `ALLOWED_EXTENSIONS` | `{"png", "jpg", "jpeg", "webp"}` | Allowed employee photo formats (max 8 MB) |
| `CAMERA_SCAN_INTERVAL` | `1.0` | Delay in seconds between camera recognition scans |
| `FACE_MATCH_TOLERANCE` | `0.48` | Distance threshold for `face_recognition.compare_faces` |
| `DUPLICATE_WINDOW_SECONDS` | `60` | Minimum seconds before recording the same `IN`/`OUT` event again |
