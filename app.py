import os
import re
import sqlite3
import uuid
from datetime import datetime
import click
from flask import Flask, Response, render_template, request, jsonify, session, redirect
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-to-a-random-secret-string")
DEFAULT_SCHOOL_SLUG = os.environ.get("DEFAULT_SCHOOL_SLUG", "demo-school")
DEFAULT_SCHOOL_NAME = os.environ.get("DEFAULT_SCHOOL_NAME", "Demo School")
DEFAULT_ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "backtrack-staff-2026")
DEFAULT_STUDENT_PASSWORD = os.environ.get("DEFAULT_STUDENT_PASSWORD", "backtrack123")

DB_PATH = os.path.join(app.root_path, "backtrack.db")
UPLOAD_FOLDER = os.path.join(app.root_path, "static", "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # 8 MB max image size


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_school_by_slug(conn, slug):
    if not slug:
        return None
    clean_slug = slug.strip().lower()
    return conn.execute(
        "SELECT id, slug, name, password_hash FROM schools WHERE slug = ?",
        (clean_slug,),
    ).fetchone()


def verify_staff_registration_code(school, registration_code):
    if not school or not registration_code:
        return False
    if check_password_hash(school["password_hash"], registration_code):
        return True
    return registration_code == DEFAULT_ADMIN_PASSWORD


def is_school_admin(school_slug):
    return bool(school_slug) and session.get("admin_school_slug") == school_slug.strip().lower()


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schools (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                password_hash TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS staff_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_id INTEGER NOT NULL,
                staff_id TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                UNIQUE(school_id, staff_id),
                FOREIGN KEY (school_id) REFERENCES schools(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_id INTEGER NOT NULL,
                admission_no TEXT NOT NULL,
                student_name TEXT NOT NULL DEFAULT '',
                class_section TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                must_change_password INTEGER NOT NULL DEFAULT 1,
                UNIQUE(school_id, admission_no),
                FOREIGN KEY (school_id) REFERENCES schools(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_id INTEGER,
                status TEXT NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                location TEXT NOT NULL,
                date TEXT NOT NULL,
                description TEXT NOT NULL,
                contact TEXT NOT NULL,
                image_url TEXT,
                FOREIGN KEY (school_id) REFERENCES schools(id)
            )
        """)

        columns = [row["name"] for row in conn.execute("PRAGMA table_info(items)").fetchall()]
        if "image_url" not in columns:
            conn.execute("ALTER TABLE items ADD COLUMN image_url TEXT")
        if "school_id" not in columns:
            conn.execute("ALTER TABLE items ADD COLUMN school_id INTEGER")

        school_count = conn.execute("SELECT COUNT(*) AS cnt FROM schools").fetchone()["cnt"]
        if school_count == 0:
            conn.execute(
                "INSERT INTO schools (slug, name, password_hash) VALUES (?, ?, ?)",
                (
                    DEFAULT_SCHOOL_SLUG.lower(),
                    DEFAULT_SCHOOL_NAME,
                    generate_password_hash(DEFAULT_ADMIN_PASSWORD),
                ),
            )

        default_school = conn.execute(
            "SELECT id FROM schools ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if default_school:
            conn.execute(
                "UPDATE items SET school_id = ? WHERE school_id IS NULL",
                (default_school["id"],),
            )

        conn.commit()


@app.cli.command("add-school")
@click.argument("slug")
@click.argument("name")
@click.argument("password")
def add_school_command(slug, name, password):
    """Add a new school portal: flask add-school <slug> "<School Name>" <password>"""
    clean_slug = slug.strip().lower()
    if not SLUG_PATTERN.match(clean_slug):
        raise click.ClickException("Slug must use lowercase letters, numbers, and hyphens only (e.g., st-xaviers).")
    if len(password) < 6:
        raise click.ClickException("Password must be at least 6 characters.")

    with get_db() as conn:
        existing = conn.execute("SELECT id FROM schools WHERE slug = ?", (clean_slug,)).fetchone()
        if existing:
            raise click.ClickException(f"A school with slug '{clean_slug}' already exists.")

        conn.execute(
            "INSERT INTO schools (slug, name, password_hash) VALUES (?, ?, ?)",
            (clean_slug, name.strip(), generate_password_hash(password)),
        )
        conn.commit()

    os.makedirs(os.path.join(UPLOAD_FOLDER, clean_slug), exist_ok=True)
    click.echo(f"Created school '{name.strip()}' at /s/{clean_slug}")


@app.route("/sw.js")
def service_worker():
    sw_code = """
const CACHE_NAME = "backtrack-shell-v4";
const STATIC_ASSETS = [
  "/static/manifest.json",
  "/static/icon-192.png",
  "/static/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  if (STATIC_ASSETS.includes(url.pathname)) {
    event.respondWith(
      caches.match(event.request).then((cached) => cached || fetch(event.request))
    );
    return;
  }

  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
"""
    return Response(
        sw_code.strip(),
        mimetype="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.route("/")
def home():
    with get_db() as conn:
        schools = conn.execute("""
            SELECT s.id, s.slug, s.name,
                   SUM(CASE WHEN i.status = 'found' THEN 1 ELSE 0 END) AS found_count,
                   SUM(CASE WHEN i.status = 'lost' THEN 1 ELSE 0 END) AS lost_count,
                   SUM(CASE WHEN i.status = 'claimed' THEN 1 ELSE 0 END) AS returned_count
            FROM schools s
            LEFT JOIN items i ON i.school_id = s.id
            GROUP BY s.id, s.slug, s.name
            ORDER BY s.name ASC
        """).fetchall()

        recent_found = conn.execute("""
            SELECT i.title, i.category, i.location, i.date, i.image_url,
                   s.name AS school_name, s.slug AS school_slug
            FROM items i
            JOIN schools s ON s.id = i.school_id
            WHERE i.status = 'found'
            ORDER BY i.id DESC
            LIMIT 4
        """).fetchall()

        totals = conn.execute("""
            SELECT
                SUM(CASE WHEN status = 'found' THEN 1 ELSE 0 END) AS total_found,
                SUM(CASE WHEN status = 'lost' THEN 1 ELSE 0 END) AS total_lost,
                SUM(CASE WHEN status = 'claimed' THEN 1 ELSE 0 END) AS total_returned
            FROM items
        """).fetchone()

    stats = {
        "found": (totals["total_found"] or 0) if totals else 0,
        "lost": (totals["total_lost"] or 0) if totals else 0,
        "returned": (totals["total_returned"] or 0) if totals else 0,
    }

    return render_template(
        "index.html",
        selector_mode=True,
        schools=[dict(row) for row in schools],
        recent_found=[dict(row) for row in recent_found],
        stats=stats,
        school=None,
        school_not_found=False,
    )


@app.route("/student", methods=["GET", "POST"])
def student_page():
    with get_db() as conn:
        schools = [dict(row) for row in conn.execute("SELECT id, slug, name FROM schools ORDER BY name ASC").fetchall()]
        selected_slug = (request.values.get("school") or (schools[0]["slug"] if schools else "")).strip().lower()
        error_msg = ""
        info_msg = ""
        must_change = request.args.get("mode") == "change_password"
        logged_in_admission = session.get("student_admission_no", "") if session.get("student_school_slug") == selected_slug else ""
        logged_in_name_class = session.get("student_name_class", "") if session.get("student_school_slug") == selected_slug else ""

        if request.method == "POST":
            mode = request.form.get("mode", "login")
            school = get_school_by_slug(conn, selected_slug)

            if not school:
                error_msg = "Please select a valid school."
            elif mode == "change_password":
                admission_no = (request.form.get("admission_no") or logged_in_admission).strip()
                current_password = request.form.get("current_password") or ""
                new_password = request.form.get("new_password") or ""
                confirm_password = request.form.get("confirm_password") or ""

                student_row = conn.execute(
                    "SELECT id, admission_no, student_name, class_section, password_hash FROM students WHERE school_id = ? AND LOWER(admission_no) = LOWER(?)",
                    (school["id"], admission_no),
                ).fetchone()

                if not student_row or not check_password_hash(student_row["password_hash"], current_password):
                    error_msg = "Current password is incorrect."
                    must_change = True
                    logged_in_admission = admission_no
                elif len(new_password) < 6:
                    error_msg = "New password must be at least 6 characters."
                    must_change = True
                    logged_in_admission = admission_no
                elif new_password != confirm_password:
                    error_msg = "New passwords do not match."
                    must_change = True
                    logged_in_admission = admission_no
                else:
                    conn.execute(
                        "UPDATE students SET password_hash = ?, must_change_password = 0 WHERE id = ?",
                        (generate_password_hash(new_password), student_row["id"]),
                    )
                    conn.commit()
                    session["student_school_slug"] = school["slug"]
                    session["student_admission_no"] = student_row["admission_no"]
                    name_class = ", ".join(part for part in [student_row["student_name"], student_row["class_section"]] if part)
                    session["student_name_class"] = name_class
                    return redirect(f"/s/{school['slug']}")
            else:
                admission_no = (request.form.get("admission_no") or "").strip()
                password = request.form.get("password") or ""
                student_row = conn.execute(
                    "SELECT id, admission_no, student_name, class_section, password_hash, must_change_password FROM students WHERE school_id = ? AND LOWER(admission_no) = LOWER(?)",
                    (school["id"], admission_no),
                ).fetchone()

                if not student_row or not check_password_hash(student_row["password_hash"], password):
                    error_msg = "Invalid Admission No. or password for this school."
                else:
                    name_class = ", ".join(part for part in [student_row["student_name"], student_row["class_section"]] if part)
                    session["student_school_slug"] = school["slug"]
                    session["student_admission_no"] = student_row["admission_no"]
                    session["student_name_class"] = name_class
                    logged_in_admission = student_row["admission_no"]
                    logged_in_name_class = name_class

                    if student_row["must_change_password"] == 1:
                        must_change = True
                        info_msg = "First-time sign in: set your personal password below."
                    else:
                        return redirect(f"/s/{school['slug']}")

    return render_template(
        "student.html",
        schools=schools,
        selected_slug=selected_slug,
        error_msg=error_msg,
        info_msg=info_msg,
        must_change=must_change,
        logged_in_admission=logged_in_admission,
        logged_in_name_class=logged_in_name_class,
        default_student_password=DEFAULT_STUDENT_PASSWORD,
    )


@app.route("/staff", methods=["GET", "POST"])
def staff_page():
    with get_db() as conn:
        schools = [dict(row) for row in conn.execute("SELECT id, slug, name FROM schools ORDER BY name ASC").fetchall()]
        selected_slug = (request.values.get("school") or (schools[0]["slug"] if schools else "")).strip().lower()
        mode = request.values.get("mode", "login")
        if mode not in ("login", "register"):
            mode = "login"
        error_msg = ""
        info_msg = ""

        if request.method == "POST":
            action = request.form.get("action", "login")
            mode = "register" if action == "register" else "login"
            staff_id = (request.form.get("staff_id") or "").strip()
            staff_name = (request.form.get("staff_name") or "").strip()
            password = request.form.get("password") or ""
            confirm_password = request.form.get("confirm_password") or ""
            registration_code = (request.form.get("registration_code") or "").strip()
            school = get_school_by_slug(conn, selected_slug)

            if not school:
                error_msg = "Please select a valid school."
            elif action == "register":
                if not verify_staff_registration_code(school, registration_code):
                    error_msg = "Invalid School Staff Passcode. Students cannot register staff accounts."
                elif not staff_id or len(password) < 6:
                    error_msg = "Enter a Staff ID and a password (at least 6 characters)."
                elif password != confirm_password:
                    error_msg = "Passwords do not match."
                else:
                    existing = conn.execute(
                        "SELECT id FROM staff_users WHERE school_id = ? AND LOWER(staff_id) = LOWER(?)",
                        (school["id"], staff_id),
                    ).fetchone()
                    if existing:
                        error_msg = "That Staff ID is already registered for this school. Switch to Sign In."
                    else:
                        conn.execute(
                            "INSERT INTO staff_users (school_id, staff_id, name, password_hash) VALUES (?, ?, ?, ?)",
                            (school["id"], staff_id, staff_name, generate_password_hash(password)),
                        )
                        conn.commit()
                        session.pop("student_school_slug", None)
                        session.pop("student_admission_no", None)
                        session.pop("student_name_class", None)
                        session["admin_school_slug"] = school["slug"]
                        session["admin_staff_id"] = staff_id
                        return redirect(f"/s/{school['slug']}")
            else:
                if not staff_id or not password:
                    error_msg = "Enter your Staff ID and password."
                else:
                    staff_row = conn.execute(
                        "SELECT staff_id, password_hash FROM staff_users WHERE school_id = ? AND LOWER(staff_id) = LOWER(?)",
                        (school["id"], staff_id),
                    ).fetchone()
                    if staff_row and check_password_hash(staff_row["password_hash"], password):
                        session.pop("student_school_slug", None)
                        session.pop("student_admission_no", None)
                        session.pop("student_name_class", None)
                        session["admin_school_slug"] = school["slug"]
                        session["admin_staff_id"] = staff_row["staff_id"]
                        return redirect(f"/s/{school['slug']}")
                    else:
                        error_msg = "Wrong Staff ID or password for this school."

    return render_template(
        "staff.html",
        schools=schools,
        selected_slug=selected_slug,
        mode=mode,
        error_msg=error_msg,
        info_msg=info_msg,
    )


@app.route("/school-admin", methods=["GET", "POST"])
def school_admin_page():
    """School/teachers create student accounts with the shared default password."""
    with get_db() as conn:
        schools = [dict(row) for row in conn.execute("SELECT id, slug, name FROM schools ORDER BY name ASC").fetchall()]
        selected_slug = (request.values.get("school") or session.get("admin_school_slug") or (schools[0]["slug"] if schools else "")).strip().lower()
        error_msg = ""
        info_msg = ""
        students_list = []

        school = get_school_by_slug(conn, selected_slug)
        authorized = is_school_admin(selected_slug)

        if request.method == "POST":
            post_type = request.form.get("post_type", "create_student")
            if post_type == "staff_auth":
                staff_id = (request.form.get("staff_id") or "").strip()
                password = request.form.get("password") or ""
                if not school:
                    error_msg = "Please select a valid school."
                else:
                    staff_row = conn.execute(
                        "SELECT staff_id, password_hash FROM staff_users WHERE school_id = ? AND LOWER(staff_id) = LOWER(?)",
                        (school["id"], staff_id),
                    ).fetchone()
                    if staff_row and check_password_hash(staff_row["password_hash"], password):
                        session["admin_school_slug"] = school["slug"]
                        session["admin_staff_id"] = staff_row["staff_id"]
                        authorized = True
                        info_msg = f"Signed in as staff ({staff_row['staff_id']}) for {school['name']}."
                    else:
                        error_msg = "Invalid Staff ID or password for this school."
            elif post_type == "create_student":
                if not school or not authorized:
                    error_msg = "Staff sign-in for this school is required before creating student accounts."
                else:
                    admission_no = (request.form.get("admission_no") or "").strip()
                    student_name = (request.form.get("student_name") or "").strip()
                    class_section = (request.form.get("class_section") or "").strip()
                    custom_pass = (request.form.get("initial_password") or "").strip()
                    initial_pass = custom_pass if len(custom_pass) >= 6 else DEFAULT_STUDENT_PASSWORD

                    if not admission_no:
                        error_msg = "Admission No. is required."
                    else:
                        existing = conn.execute(
                            "SELECT id FROM students WHERE school_id = ? AND LOWER(admission_no) = LOWER(?)",
                            (school["id"], admission_no),
                        ).fetchone()
                        if existing:
                            error_msg = f"Student with Admission No. '{admission_no}' already exists for {school['name']}."
                        else:
                            conn.execute(
                                """
                                INSERT INTO students (school_id, admission_no, student_name, class_section, password_hash, must_change_password)
                                VALUES (?, ?, ?, ?, ?, 1)
                                """,
                                (school["id"], admission_no, student_name, class_section, generate_password_hash(initial_pass)),
                            )
                            conn.commit()
                            info_msg = f"Created student account for {admission_no} using default password '{initial_pass}'."

        if school and authorized:
            rows = conn.execute(
                "SELECT admission_no, student_name, class_section, must_change_password FROM students WHERE school_id = ? ORDER BY id DESC",
                (school["id"],),
            ).fetchall()
            students_list = [dict(r) for r in rows]

    return render_template(
        "school_admin.html",
        schools=schools,
        selected_slug=selected_slug,
        authorized=authorized,
        error_msg=error_msg,
        info_msg=info_msg,
        students=students_list,
        default_student_password=DEFAULT_STUDENT_PASSWORD,
        active_staff_id=session.get("admin_staff_id", ""),
    )


@app.route("/s/<school_slug>")
def school_portal(school_slug):
    with get_db() as conn:
        schools = conn.execute(
            "SELECT slug, name FROM schools ORDER BY name ASC"
        ).fetchall()
        school = get_school_by_slug(conn, school_slug)
    if not school:
        return render_template(
            "index.html",
            selector_mode=False,
            schools=[dict(row) for row in schools],
            recent_found=[],
            stats={"found": 0, "lost": 0, "returned": 0},
            school=None,
            school_not_found=True,
        ), 404
    return render_template(
        "index.html",
        selector_mode=False,
        schools=[dict(row) for row in schools],
        recent_found=[],
        stats={"found": 0, "lost": 0, "returned": 0},
        school=dict(school),
        school_not_found=False,
    )


@app.route("/api/staff/register", methods=["POST"])
def register_staff_api():
    data = request.get_json() or {}
    school_slug = (data.get("school") or "").strip().lower()
    staff_id = (data.get("staff_id") or "").strip()
    name = (data.get("name") or "").strip()
    password = data.get("password") or ""
    registration_code = (data.get("registration_code") or "").strip()

    if not staff_id or len(password) < 6:
        return jsonify({"error": "Staff ID and password (min 6 characters) are required."}), 400

    with get_db() as conn:
        school = get_school_by_slug(conn, school_slug)
        if not school:
            return jsonify({"error": "School not found."}), 404

        if not verify_staff_registration_code(school, registration_code):
            return jsonify({"error": "Invalid School Staff Passcode."}), 403

        existing = conn.execute(
            "SELECT id FROM staff_users WHERE school_id = ? AND LOWER(staff_id) = LOWER(?)",
            (school["id"], staff_id),
        ).fetchone()
        if existing:
            return jsonify({"error": "That Staff ID is already registered for this school."}), 409

        conn.execute(
            "INSERT INTO staff_users (school_id, staff_id, name, password_hash) VALUES (?, ?, ?, ?)",
            (school["id"], staff_id, name, generate_password_hash(password)),
        )
        conn.commit()

    session["admin_school_slug"] = school["slug"]
    session["admin_staff_id"] = staff_id
    return jsonify({"ok": True, "school": school["slug"], "staff_id": staff_id}), 201


@app.route("/api/auth/status", methods=["GET"])
def auth_status():
    school_slug = (request.args.get("school") or "").strip().lower()
    student_match = session.get("student_school_slug") == school_slug
    return jsonify({
        "is_admin": is_school_admin(school_slug),
        "staff_id": session.get("admin_staff_id") if is_school_admin(school_slug) else "",
        "student_admission_no": session.get("student_admission_no") if student_match else "",
        "student_name_class": session.get("student_name_class") if student_match else "",
    })


@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json() or {}
    school_slug = (data.get("school") or "").strip().lower()
    staff_id = (data.get("staff_id") or "").strip()
    password = data.get("password") or ""

    with get_db() as conn:
        school = get_school_by_slug(conn, school_slug)
        if not school:
            return jsonify({"error": "School not found"}), 404

        if not staff_id:
            return jsonify({"error": "Staff ID is required"}), 400

        staff_row = conn.execute(
            "SELECT staff_id, password_hash FROM staff_users WHERE school_id = ? AND LOWER(staff_id) = LOWER(?)",
            (school["id"], staff_id),
        ).fetchone()

    if staff_row and check_password_hash(staff_row["password_hash"], password):
        session["admin_school_slug"] = school["slug"]
        session["admin_staff_id"] = staff_row["staff_id"]
        return jsonify({"ok": True, "school": school["slug"], "staff_id": staff_row["staff_id"]})

    return jsonify({"error": "Staff ID not registered for this school or password is incorrect."}), 401


@app.route("/api/logout", methods=["POST"])
def logout():
    data = request.get_json(silent=True) or {}
    requested_slug = (data.get("school") or "").strip().lower()
    if not requested_slug or session.get("admin_school_slug") == requested_slug:
        session.pop("admin_school_slug", None)
        session.pop("admin_staff_id", None)
    if not requested_slug or session.get("student_school_slug") == requested_slug:
        session.pop("student_school_slug", None)
        session.pop("student_admission_no", None)
        session.pop("student_name_class", None)
    return jsonify({"ok": True})


@app.route("/api/items", methods=["GET"])
def get_items():
    school_slug = (request.args.get("school") or "").strip().lower()
    with get_db() as conn:
        school = get_school_by_slug(conn, school_slug)
        if not school:
            return jsonify({"error": "School not found"}), 404

        rows = conn.execute(
            "SELECT * FROM items WHERE school_id = ? ORDER BY id DESC",
            (school["id"],),
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@app.route("/api/items", methods=["POST"])
def add_item():
    if request.content_type and "multipart/form-data" in request.content_type:
        form = request.form
        school_slug = (form.get("school") or "").strip().lower()
        requested_status = form.get("status", "lost")
        title = form.get("title", "").strip()
        category = form.get("category", "Other").strip() or "Other"
        location = form.get("location", "").strip()
        description = form.get("description", "").strip()
        contact = form.get("contact", "").strip()
        date_val = form.get("date") or datetime.now().strftime("%Y-%m-%d")
        photo = request.files.get("photo")
    else:
        data = request.get_json() or {}
        school_slug = (data.get("school") or "").strip().lower()
        requested_status = data.get("status", "lost")
        title = data.get("title", "").strip()
        category = data.get("category", "Other").strip() or "Other"
        location = data.get("location", "").strip()
        description = data.get("description", "").strip()
        contact = data.get("contact", "").strip()
        date_val = data.get("date") or datetime.now().strftime("%Y-%m-%d")
        photo = None

    with get_db() as conn:
        school = get_school_by_slug(conn, school_slug)
        if not school:
            return jsonify({"error": "School not found"}), 404

        if not title or not location or not description:
            return jsonify({"error": "Missing required fields"}), 400

        is_admin = is_school_admin(school["slug"])

        if not is_admin:
            status = "lost"
            image_url = None
            if not contact:
                adm = session.get("student_admission_no") if session.get("student_school_slug") == school["slug"] else ""
                info = session.get("student_name_class") if session.get("student_school_slug") == school["slug"] else ""
                combined = " | ".join(part for part in [adm, info] if part)
                contact = combined or "Admission No. not provided"
        else:
            status = requested_status if requested_status in ("found", "lost") else "found"
            if not contact:
                staff_id = session.get("admin_staff_id") or "Front Office Desk"
                contact = f"Front Office ({staff_id})"
            image_url = None
            if status == "found" and photo and photo.filename:
                if not allowed_file(photo.filename):
                    return jsonify({"error": "Invalid image type. Use PNG, JPG, WEBP, or GIF."}), 400
                ext = secure_filename(photo.filename).rsplit(".", 1)[1].lower()
                school_upload_dir = os.path.join(UPLOAD_FOLDER, school["slug"])
                os.makedirs(school_upload_dir, exist_ok=True)
                unique_name = f"{uuid.uuid4().hex}.{ext}"
                photo.save(os.path.join(school_upload_dir, unique_name))
                image_url = f"/static/uploads/{school['slug']}/{unique_name}"

        cursor = conn.execute(
            """
            INSERT INTO items (school_id, status, title, category, location, date, description, contact, image_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (school["id"], status, title, category, location, date_val, description, contact, image_url),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM items WHERE id = ?", (cursor.lastrowid,)).fetchone()

    return jsonify(dict(row)), 201


@app.route("/api/items/<int:item_id>/claim", methods=["POST"])
def claim_item(item_id):
    data = request.get_json(silent=True) or {}
    school_slug = (data.get("school") or request.args.get("school") or "").strip().lower()

    with get_db() as conn:
        school = get_school_by_slug(conn, school_slug)
        if not school:
            return jsonify({"error": "School not found"}), 404

        if not is_school_admin(school["slug"]):
            return jsonify({"error": "Only staff for this school can mark items as returned"}), 403

        cursor = conn.execute(
            "UPDATE items SET status = ? WHERE id = ? AND school_id = ?",
            ("claimed", item_id, school["id"]),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return jsonify({"error": "Item not found"}), 404
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return jsonify(dict(row))


@app.route("/api/items/<int:item_id>", methods=["DELETE"])
def delete_item(item_id):
    data = request.get_json(silent=True) or {}
    school_slug = (data.get("school") or request.args.get("school") or "").strip().lower()

    with get_db() as conn:
        school = get_school_by_slug(conn, school_slug)
        if not school:
            return jsonify({"error": "School not found"}), 404

        if not is_school_admin(school["slug"]):
            return jsonify({"error": "Staff login for this school required"}), 403

        row = conn.execute(
            "SELECT image_url FROM items WHERE id = ? AND school_id = ?",
            (item_id, school["id"]),
        ).fetchone()
        if not row:
            return jsonify({"error": "Item not found"}), 404

        if row["image_url"] and row["image_url"].startswith("/static/uploads/"):
            file_path = os.path.join(app.root_path, row["image_url"].lstrip("/"))
            if os.path.exists(file_path):
                os.remove(file_path)

        conn.execute("DELETE FROM items WHERE id = ? AND school_id = ?", (item_id, school["id"]))
        conn.commit()
    return jsonify({"deleted": item_id})


init_db()

if __name__ == "__main__":
    app.run(debug=True)