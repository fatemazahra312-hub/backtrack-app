import os
import sqlite3
import uuid
from datetime import datetime
from functools import wraps
from urllib.parse import urlparse

from flask import (
    Flask,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")
STATIC_DIR = os.path.join(BASE_DIR, "static")

# Support persistent disk mount on Render if configured, else local DB
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "backtrack.db")
if os.path.isdir("/var/data") and os.access("/var/data", os.W_OK):
    DEFAULT_DB_PATH = "/var/data/backtrack.db"

DEFAULT_UPLOAD_FOLDER = (
    "/var/data/uploads"
    if (os.path.isdir("/var/data") and os.access("/var/data", os.W_OK))
    else os.path.join(STATIC_DIR, "uploads")
)

DB_PATH = os.environ.get("DATABASE_PATH", DEFAULT_DB_PATH)
UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", DEFAULT_UPLOAD_FOLDER)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB

DEFAULT_ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "backtrack-staff-2026")
DEFAULT_STUDENT_PASSWORD = os.environ.get("DEFAULT_STUDENT_PASSWORD", "student123")

app = Flask(
    __name__,
    template_folder=TEMPLATES_DIR,
    static_folder=STATIC_DIR,
)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key-in-production")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def get_db():
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def allowed_file(filename: str) -> bool:
    if not filename or "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in ALLOWED_EXTENSIONS


def slugify_school(name_or_slug: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in (name_or_slug or "").strip())
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned.strip("-")


def is_safe_local_path(target: str) -> bool:
    if not target or not target.startswith("/"):
        return False
    parsed = urlparse(target)
    return parsed.scheme == "" and parsed.netloc == ""


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schools (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            admin_password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('found', 'lost', 'claimed')),
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            location TEXT NOT NULL,
            description TEXT NOT NULL,
            contact TEXT NOT NULL,
            image_url TEXT,
            date_label TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            admission_no TEXT NOT NULL,
            full_name TEXT NOT NULL,
            class_section TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            must_change_password INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE(school_id, admission_no),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS staff_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            staff_id TEXT NOT NULL,
            full_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(school_id, staff_id),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS borrow_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            post_type TEXT NOT NULL CHECK(post_type IN ('giveaway', 'lend', 'request')),
            status TEXT NOT NULL DEFAULT 'available' CHECK(status IN ('available', 'borrowed', 'claimed')),
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            duration TEXT NOT NULL DEFAULT 'Keep Forever',
            condition TEXT NOT NULL DEFAULT 'Good',
            description TEXT NOT NULL,
            owner_admission_no TEXT NOT NULL DEFAULT '',
            owner_info TEXT NOT NULL,
            claimed_by TEXT NOT NULL DEFAULT '',
            image_url TEXT,
            date_label TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        );
        """
    )

    now_str = datetime.utcnow().isoformat()

    seed_schools = [
        ("greenwood-high", "Greenwood High School"),
        ("st-joseph-academy", "St. Joseph Academy"),
        ("oakridge-public", "Oakridge Public School"),
    ]
    for slug, name in seed_schools:
        existing = conn.execute("SELECT id FROM schools WHERE slug = ?", (slug,)).fetchone()
        if not existing:
            conn.execute(
                """
                INSERT INTO schools (slug, name, admin_password_hash, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (slug, name, generate_password_hash(DEFAULT_ADMIN_PASSWORD), now_str),
            )

    greenwood = conn.execute("SELECT id FROM schools WHERE slug = ?", ("greenwood-high",)).fetchone()
    if greenwood:
        gid = greenwood["id"]
        item_count = conn.execute("SELECT COUNT(*) AS cnt FROM items WHERE school_id = ?", (gid,)).fetchone()["cnt"]
        if item_count == 0:
            sample_items = [
                (
                    gid,
                    "found",
                    "Casio FX-991EX Scientific Calculator",
                    "Electronics",
                    "Physics Lab, Bench 4",
                    "Black calculator with slide cover and 'R.K.' written on back.",
                    "Main Office Desk",
                    None,
                    "Dec 10",
                    now_str,
                ),
                (
                    gid,
                    "found",
                    "Navy Blue Insulated Water Bottle",
                    "Bottles & Lunchboxes",
                    "Auditorium Row G",
                    "750ml steel bottle with a small soccer sticker near the base.",
                    "Main Office Desk",
                    None,
                    "Dec 10",
                    now_str,
                ),
                (
                    gid,
                    "lost",
                    "Class 10 Mathematics Notebook",
                    "Books & Notes",
                    "Room 204",
                    "Spiral-bound notebook with trigonometry notes and a blue bookmark.",
                    "ADM-1042 | Aarav Sharma, Class 10-B",
                    None,
                    "Dec 09",
                    now_str,
                ),
            ]
            conn.executemany(
                """
                INSERT INTO items
                (school_id, status, title, category, location, description, contact, image_url, date_label, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                sample_items,
            )

        student_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM students WHERE school_id = ?", (gid,)
        ).fetchone()["cnt"]
        if student_count == 0:
            sample_students = [
                (
                    gid,
                    "ADM-1042",
                    "Aarav Sharma",
                    "Class 10-B",
                    generate_password_hash(DEFAULT_STUDENT_PASSWORD),
                    1,
                    now_str,
                ),
                (
                    gid,
                    "ADM-1088",
                    "Diya Menon",
                    "Class 9-A",
                    generate_password_hash(DEFAULT_STUDENT_PASSWORD),
                    1,
                    now_str,
                ),
            ]
            conn.executemany(
                """
                INSERT INTO students
                (school_id, admission_no, full_name, class_section, password_hash, must_change_password, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                sample_students,
            )

        borrow_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM borrow_items WHERE school_id = ?", (gid,)
        ).fetchone()["cnt"]
        if borrow_count == 0:
            sample_borrow = [
                (
                    gid,
                    "giveaway",
                    "available",
                    "Class 10 Science & Maths Reference Set",
                    "Textbooks & Guides",
                    "Keep Forever",
                    "Good",
                    "Clean copies from last session with solved sample papers. Free for a junior to keep.",
                    "ADM-1042",
                    "ADM-1042 | Aarav Sharma, Class 10-B",
                    "",
                    None,
                    "Dec 10",
                    now_str,
                ),
                (
                    gid,
                    "lend",
                    "available",
                    "Percy Jackson & The Lightning Thief",
                    "Novels & Reading",
                    "2 Weeks",
                    "Like New",
                    "Hardcover edition. Happy to lend for up to two weeks—handover during lunch break.",
                    "ADM-1088",
                    "ADM-1088 | Diya Menon, Class 9-A",
                    "",
                    None,
                    "Dec 10",
                    now_str,
                ),
            ]
            conn.executemany(
                """
                INSERT INTO borrow_items
                (school_id, post_type, status, title, category, duration, condition, description,
                 owner_admission_no, owner_info, claimed_by, image_url, date_label, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                sample_borrow,
            )

    conn.commit()
    conn.close()


def get_all_schools(db=None):
    conn = db or get_db()
    rows = conn.execute(
        """
        SELECT
            s.id,
            s.slug,
            s.name,
            COALESCE(SUM(CASE WHEN i.status = 'found' THEN 1 ELSE 0 END), 0) AS found_count,
            COALESCE(SUM(CASE WHEN i.status = 'lost' THEN 1 ELSE 0 END), 0) AS lost_count,
            (
                SELECT COUNT(*)
                FROM borrow_items b
                WHERE b.school_id = s.id AND b.status = 'available'
            ) AS borrow_open_count
        FROM schools s
        LEFT JOIN items i ON i.school_id = s.id
        GROUP BY s.id
        ORDER BY s.name ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_school_by_slug(slug: str, db=None):
    if not slug:
        return None
    conn = db or get_db()
    row = conn.execute("SELECT * FROM schools WHERE slug = ?", (slug.strip().lower(),)).fetchone()
    return dict(row) if row else None


def get_admin_schools() -> list[str]:
    admin_map = session.get("admin_schools")
    if isinstance(admin_map, dict):
        return [k for k, v in admin_map.items() if v]
    return []


def is_school_admin(school_slug: str) -> bool:
    if not school_slug:
        return False
    admin_map = session.get("admin_schools")
    return bool(isinstance(admin_map, dict) and admin_map.get(school_slug))


def set_school_admin(school_slug: str, staff_id: str = ""):
    admin_map = session.get("admin_schools")
    if not isinstance(admin_map, dict):
        admin_map = {}
    admin_map[school_slug] = True
    session["admin_schools"] = admin_map

    staff_ids = session.get("staff_ids")
    if not isinstance(staff_ids, dict):
        staff_ids = {}
    if staff_id:
        staff_ids[school_slug] = staff_id
    session["staff_ids"] = staff_ids


def clear_school_admin(school_slug: str):
    admin_map = session.get("admin_schools")
    if isinstance(admin_map, dict) and school_slug in admin_map:
        admin_map.pop(school_slug, None)
        session["admin_schools"] = admin_map

    staff_ids = session.get("staff_ids")
    if isinstance(staff_ids, dict) and school_slug in staff_ids:
        staff_ids.pop(school_slug, None)
        session["staff_ids"] = staff_ids


def verify_staff_registration_code(school_row: dict, provided_code: str) -> bool:
    code = (provided_code or "").strip()
    if not code:
        return False
    if check_password_hash(school_row["admin_password_hash"], code):
        return True
    if code == DEFAULT_ADMIN_PASSWORD:
        return True
    return False


def get_student_session(school_slug: str):
    students_map = session.get("students")
    if isinstance(students_map, dict) and school_slug in students_map:
        return students_map[school_slug]
    return None


def set_student_session(school_slug: str, student_row: dict):
    students_map = session.get("students")
    if not isinstance(students_map, dict):
        students_map = {}
    students_map[school_slug] = {
        "admission_no": student_row["admission_no"],
        "full_name": student_row["full_name"],
        "class_section": student_row["class_section"],
        "must_change_password": bool(student_row["must_change_password"]),
    }
    session["students"] = students_map


def clear_student_session(school_slug: str):
    students_map = session.get("students")
    if isinstance(students_map, dict) and school_slug in students_map:
        students_map.pop(school_slug, None)
        session["students"] = students_map


def save_uploaded_photo(file_storage) -> str | None:
    if not file_storage or not file_storage.filename:
        return None
    if not allowed_file(file_storage.filename):
        raise ValueError("Unsupported image format. Use PNG, JPG, JPEG, WEBP, or GIF.")
    ext = file_storage.filename.rsplit(".", 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex}.{ext}"
    safe_name = secure_filename(unique_name)
    dest_path = os.path.join(UPLOAD_FOLDER, safe_name)
    file_storage.save(dest_path)
    return f"/uploads/{safe_name}"


@app.route("/uploads/<path:filename>")
def serve_upload(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)


@app.route("/sw.js")
def service_worker():
    sw_path = os.path.join(STATIC_DIR, "sw.js")
    if os.path.isfile(sw_path):
        return send_from_directory(STATIC_DIR, "sw.js", mimetype="application/javascript")
    return "/* no service worker */", 200, {"Content-Type": "application/javascript"}


@app.route("/")
def home():
    db = get_db()
    schools = get_all_schools(db)
    active_slug = schools[0]["slug"] if schools else "greenwood-high"

    stats_row = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN status = 'found' THEN 1 ELSE 0 END), 0) AS found,
            COALESCE(SUM(CASE WHEN status = 'lost' THEN 1 ELSE 0 END), 0) AS lost,
            COALESCE(SUM(CASE WHEN status = 'claimed' THEN 1 ELSE 0 END), 0) AS returned
        FROM items
        """
    ).fetchone()

    borrow_stats = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END), 0) AS borrow_available,
            COALESCE(SUM(CASE WHEN status != 'available' THEN 1 ELSE 0 END), 0) AS borrow_shared
        FROM borrow_items
        """
    ).fetchone()

    stats = {
        "found": stats_row["found"] if stats_row else 0,
        "lost": stats_row["lost"] if stats_row else 0,
        "returned": stats_row["returned"] if stats_row else 0,
        "borrow_available": borrow_stats["borrow_available"] if borrow_stats else 0,
        "borrow_shared": borrow_stats["borrow_shared"] if borrow_stats else 0,
    }

    recent_rows = db.execute(
        """
        SELECT
            i.id,
            i.title,
            i.category,
            i.location,
            i.image_url,
            i.date_label AS date,
            s.slug AS school_slug,
            s.name AS school_name
        FROM items i
        JOIN schools s ON s.id = i.school_id
        WHERE i.status = 'found'
        ORDER BY i.id DESC
        LIMIT 6
        """
    ).fetchall()

    return render_template(
        "index.html",
        selector_mode=True,
        schools=schools,
        active_slug=active_slug,
        stats=stats,
        recent_found=[dict(r) for r in recent_rows],
        school=None,
        school_not_found=False,
    )


@app.route("/s/<school_slug>")
def school_board(school_slug):
    db = get_db()
    schools = get_all_schools(db)
    school = get_school_by_slug(school_slug, db)
    if not school:
        return (
            render_template(
                "index.html",
                selector_mode=False,
                schools=schools,
                school=None,
                school_not_found=True,
            ),
            404,
        )

    return render_template(
        "index.html",
        selector_mode=False,
        schools=schools,
        school=school,
        school_not_found=False,
    )


@app.route("/borrow")
def borrow_selector():
    db = get_db()
    schools = get_all_schools(db)
    requested_slug = (request.args.get("school") or "").strip().lower()
    school = get_school_by_slug(requested_slug, db) or (schools[0] if schools else None)
    if not school:
        return redirect(url_for("home"))
    return redirect(url_for("school_borrow", school_slug=school["slug"]))


@app.route("/s/<school_slug>/borrow")
def school_borrow(school_slug):
    db = get_db()
    schools = get_all_schools(db)
    school = get_school_by_slug(school_slug, db)
    if not school:
        return redirect(url_for("home"))
    return render_template("borrow.html", school=school, schools=schools)


@app.route("/student", methods=["GET", "POST"])
def student_portal():
    db = get_db()
    schools = get_all_schools(db)
    default_slug = schools[0]["slug"] if schools else "greenwood-high"

    selected_slug = (
        request.form.get("school")
        or request.args.get("school")
        or default_slug
    ).strip().lower()
    mode = (request.form.get("mode") or request.args.get("mode") or "login").strip().lower()
    next_view = (request.form.get("next") or request.args.get("next") or "").strip().lower()

    school = get_school_by_slug(selected_slug, db) or get_school_by_slug(default_slug, db)
    if school:
        selected_slug = school["slug"]

    error_msg = None
    info_msg = None
    must_change = mode == "change_password"
    stu_sess = get_student_session(selected_slug)
    logged_in_admission = (
        request.form.get("admission_no")
        or request.args.get("admission_no")
        or (stu_sess["admission_no"] if stu_sess else "")
    ).strip().upper()

    if request.method == "POST":
        if not school:
            error_msg = "Please select a valid school."
        else:
            adm_no = (request.form.get("admission_no") or "").strip().upper()
            logged_in_admission = adm_no

            student = db.execute(
                "SELECT * FROM students WHERE school_id = ? AND UPPER(admission_no) = ?",
                (school["id"], adm_no),
            ).fetchone()

            if mode == "change_password":
                must_change = True
                current_pw = request.form.get("current_password") or ""
                new_pw = request.form.get("new_password") or ""
                confirm_pw = request.form.get("confirm_password") or ""

                if not student or not check_password_hash(student["password_hash"], current_pw):
                    error_msg = "Invalid admission number or current password."
                elif len(new_pw) < 6:
                    error_msg = "New password must be at least 6 characters."
                elif new_pw != confirm_pw:
                    error_msg = "New passwords do not match."
                else:
                    db.execute(
                        """
                        UPDATE students
                        SET password_hash = ?, must_change_password = 0
                        WHERE id = ?
                        """,
                        (generate_password_hash(new_pw), student["id"]),
                    )
                    db.commit()
                    updated_student = db.execute(
                        "SELECT * FROM students WHERE id = ?", (student["id"],)
                    ).fetchone()
                    set_student_session(selected_slug, dict(updated_student))
                    target_url = (
                        url_for("school_borrow", school_slug=selected_slug)
                        if next_view == "borrow"
                        else url_for("school_board", school_slug=selected_slug)
                    )
                    return redirect(target_url)
            else:
                password = request.form.get("password") or ""
                if not student or not check_password_hash(student["password_hash"], password):
                    error_msg = "Invalid school, admission number, or password."
                else:
                    set_student_session(selected_slug, dict(student))
                    if student["must_change_password"]:
                        must_change = True
                        info_msg = "Please set a personal password before continuing."
                    else:
                        target_url = (
                            url_for("school_borrow", school_slug=selected_slug)
                            if next_view == "borrow"
                            else url_for("school_board", school_slug=selected_slug)
                        )
                        return redirect(target_url)

    template_name = "student.html" if os.path.isfile(os.path.join(TEMPLATES_DIR, "student.html")) else "index.html"
    return render_template(
        template_name,
        selector_mode=template_name == "index.html",
        schools=schools,
        school=school,
        school_not_found=False,
        selected_slug=selected_slug,
        mode=mode,
        next_view=next_view,
        must_change=must_change,
        logged_in_admission=logged_in_admission,
        default_student_password=DEFAULT_STUDENT_PASSWORD,
        error_msg=error_msg,
        info_msg=info_msg,
    )


@app.route("/staff", methods=["GET", "POST"])
def staff_portal():
    db = get_db()
    schools = get_all_schools(db)
    default_slug = schools[0]["slug"] if schools else "greenwood-high"

    selected_slug = (
        request.form.get("school")
        or request.args.get("school")
        or default_slug
    ).strip().lower()
    mode = (request.form.get("mode") or request.args.get("mode") or "login").strip().lower()
    if mode not in ("login", "register"):
        mode = "login"

    school = get_school_by_slug(selected_slug, db) or get_school_by_slug(default_slug, db)
    if school:
        selected_slug = school["slug"]

    error_msg = None
    info_msg = None

    if request.method == "POST":
        action = (request.form.get("action") or mode).strip().lower()
        if not school:
            error_msg = "Please select a valid school."
        elif action == "register":
            mode = "register"
            staff_id = (request.form.get("staff_id") or "").strip().upper()
            staff_name = (request.form.get("staff_name") or "").strip() or staff_id
            reg_code = request.form.get("registration_code") or ""
            password = request.form.get("password") or ""
            confirm_pw = request.form.get("confirm_password") or ""

            if not staff_id:
                error_msg = "Staff ID is required."
            elif not verify_staff_registration_code(school, reg_code):
                error_msg = "Invalid school staff passcode."
            elif len(password) < 6:
                error_msg = "Password must be at least 6 characters."
            elif password != confirm_pw:
                error_msg = "Passwords do not match."
            else:
                existing = db.execute(
                    "SELECT id FROM staff_accounts WHERE school_id = ? AND UPPER(staff_id) = ?",
                    (school["id"], staff_id),
                ).fetchone()
                if existing:
                    error_msg = f"Staff ID '{staff_id}' is already registered for {school['name']}."
                else:
                    db.execute(
                        """
                        INSERT INTO staff_accounts (school_id, staff_id, full_name, password_hash, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            school["id"],
                            staff_id,
                            staff_name,
                            generate_password_hash(password),
                            datetime.utcnow().isoformat(),
                        ),
                    )
                    db.commit()
                    set_school_admin(selected_slug, staff_id)
                    return redirect(url_for("school_board", school_slug=selected_slug))
        else:
            mode = "login"
            staff_id = (request.form.get("staff_id") or "").strip().upper()
            password = request.form.get("password") or ""

            staff_acc = db.execute(
                "SELECT * FROM staff_accounts WHERE school_id = ? AND UPPER(staff_id) = ?",
                (school["id"], staff_id),
            ).fetchone()

            if staff_acc and check_password_hash(staff_acc["password_hash"], password):
                set_school_admin(selected_slug, staff_acc["staff_id"])
                return redirect(url_for("school_board", school_slug=selected_slug))
            elif verify_staff_registration_code(school, password) and staff_id:
                set_school_admin(selected_slug, staff_id)
                return redirect(url_for("school_board", school_slug=selected_slug))
            else:
                error_msg = "Invalid staff ID or password for this school."

    template_name = "staff.html" if os.path.isfile(os.path.join(TEMPLATES_DIR, "staff.html")) else "index.html"
    return render_template(
        template_name,
        selector_mode=template_name == "index.html",
        schools=schools,
        school=school,
        school_not_found=False,
        selected_slug=selected_slug,
        mode=mode,
        error_msg=error_msg,
        info_msg=info_msg,
    )


@app.route("/school-admin")
def school_admin():
    db = get_db()
    schools = get_all_schools(db)
    slug = (request.args.get("school") or (schools[0]["slug"] if schools else "greenwood-high")).strip().lower()
    school = get_school_by_slug(slug, db)
    students = []
    if school and is_school_admin(school["slug"]):
        rows = db.execute(
            """
            SELECT id, admission_no, full_name, class_section, must_change_password
            FROM students
            WHERE school_id = ?
            ORDER BY admission_no ASC
            """,
            (school["id"],),
        ).fetchall()
        students = [dict(r) for r in rows]

    template_name = (
        "school_admin.html"
        if os.path.isfile(os.path.join(TEMPLATES_DIR, "school_admin.html"))
        else "index.html"
    )
    return render_template(
        template_name,
        selector_mode=template_name == "index.html",
        schools=schools,
        school=school,
        school_not_found=False,
        is_admin=bool(school and is_school_admin(school["slug"])),
        students=students,
    )


@app.route("/api/auth/status")
def api_auth_status():
    slug = (request.args.get("school") or "").strip().lower()
    school = get_school_by_slug(slug) if slug else None
    valid_slug = school["slug"] if school else slug

    staff_ids = session.get("staff_ids") if isinstance(session.get("staff_ids"), dict) else {}
    stu = get_student_session(valid_slug) if valid_slug else None

    stu_adm = stu["admission_no"] if stu else ""
    stu_name_class = (
        f"{stu['full_name']}, {stu['class_section']}"
        if stu and stu.get("full_name") and stu.get("class_section")
        else (stu["full_name"] if stu else "")
    )

    return jsonify(
        {
            "school": valid_slug,
            "is_admin": is_school_admin(valid_slug) if valid_slug else False,
            "staff_id": staff_ids.get(valid_slug, ""),
            "admin_schools": get_admin_schools(),
            "student_admission_no": stu_adm,
            "student_name_class": stu_name_class,
        }
    )


@app.route("/api/logout", methods=["POST"])
def api_logout():
    data = request.get_json(silent=True) or {}
    slug = (data.get("school") or request.args.get("school") or "").strip().lower()
    if slug:
        clear_school_admin(slug)
        clear_student_session(slug)
    else:
        session.pop("admin_schools", None)
        session.pop("staff_ids", None)
        session.pop("students", None)
    return jsonify({"ok": True})


@app.route("/api/items", methods=["GET", "POST"])
def api_items():
    db = get_db()
    if request.method == "GET":
        slug = (request.args.get("school") or "").strip().lower()
        school = get_school_by_slug(slug, db)
        if not school:
            return jsonify([])

        rows = db.execute(
            """
            SELECT id, status, title, category, location, description, contact, image_url, date_label AS date
            FROM items
            WHERE school_id = ?
            ORDER BY id DESC
            """,
            (school["id"],),
        ).fetchall()
        return jsonify([dict(r) for r in rows])

    slug = (request.form.get("school") or request.args.get("school") or "").strip().lower()
    school = get_school_by_slug(slug, db)
    if not school:
        return jsonify({"error": "School not found."}), 404

    staff_mode = is_school_admin(school["slug"])
    status = (request.form.get("status") or ("found" if staff_mode else "lost")).strip().lower()
    if not staff_mode:
        status = "lost"
    elif status not in ("found", "lost"):
        status = "found"

    title = (request.form.get("title") or "").strip()
    category = (request.form.get("category") or "Other").strip()
    location = (request.form.get("location") or "").strip()
    description = (request.form.get("description") or "").strip()
    contact = (request.form.get("contact") or "").strip()

    if not title or not location or not description or not contact:
        return jsonify({"error": "All required fields must be filled."}), 400

    image_url = None
    photo = request.files.get("photo")
    if staff_mode and status == "found" and photo and photo.filename:
        try:
            image_url = save_uploaded_photo(photo)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    now = datetime.utcnow()
    date_label = now.strftime("%b %d")

    cur = db.execute(
        """
        INSERT INTO items
        (school_id, status, title, category, location, description, contact, image_url, date_label, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            school["id"],
            status,
            title,
            category,
            location,
            description,
            contact,
            image_url,
            date_label,
            now.isoformat(),
        ),
    )
    db.commit()

    created = db.execute(
        """
        SELECT id, status, title, category, location, description, contact, image_url, date_label AS date
        FROM items WHERE id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return jsonify(dict(created)), 201


@app.route("/api/items/<int:item_id>/claim", methods=["POST"])
def api_claim_item(item_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    slug = (data.get("school") or request.args.get("school") or "").strip().lower()

    row = db.execute(
        """
        SELECT i.id, s.slug AS school_slug
        FROM items i
        JOIN schools s ON s.id = i.school_id
        WHERE i.id = ?
        """,
        (item_id,),
    ).fetchone()
    if not row:
        return jsonify({"error": "Item not found."}), 404

    target_slug = slug or row["school_slug"]
    if not is_school_admin(target_slug):
        return jsonify({"error": "Staff login required to mark item returned."}), 403

    db.execute("UPDATE items SET status = 'claimed' WHERE id = ?", (item_id,))
    db.commit()
    return jsonify({"ok": True, "id": item_id, "status": "claimed"})


@app.route("/api/items/<int:item_id>", methods=["DELETE"])
def api_delete_item(item_id):
    db = get_db()
    slug = (request.args.get("school") or "").strip().lower()

    row = db.execute(
        """
        SELECT i.id, i.image_url, s.slug AS school_slug
        FROM items i
        JOIN schools s ON s.id = i.school_id
        WHERE i.id = ?
        """,
        (item_id,),
    ).fetchone()
    if not row:
        return jsonify({"error": "Item not found."}), 404

    target_slug = slug or row["school_slug"]
    if not is_school_admin(target_slug):
        return jsonify({"error": "Staff login required to delete item."}), 403

    if row["image_url"] and row["image_url"].startswith("/uploads/"):
        file_path = os.path.join(UPLOAD_FOLDER, os.path.basename(row["image_url"]))
        if os.path.isfile(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass

    db.execute("DELETE FROM items WHERE id = ?", (item_id,))
    db.commit()
    return jsonify({"ok": True, "id": item_id})


@app.route("/api/borrow", methods=["GET", "POST"])
def api_borrow():
    db = get_db()
    if request.method == "GET":
        slug = (request.args.get("school") or "").strip().lower()
        school = get_school_by_slug(slug, db)
        if not school:
            return jsonify([])

        rows = db.execute(
            """
            SELECT
                id,
                post_type,
                status,
                title,
                category,
                duration,
                condition,
                description,
                owner_admission_no,
                owner_info,
                claimed_by,
                image_url,
                date_label AS date
            FROM borrow_items
            WHERE school_id = ?
            ORDER BY id DESC
            """,
            (school["id"],),
        ).fetchall()
        return jsonify([dict(r) for r in rows])

    slug = (request.form.get("school") or request.args.get("school") or "").strip().lower()
    school = get_school_by_slug(slug, db)
    if not school:
        return jsonify({"error": "School not found."}), 404

    stu_sess = get_student_session(school["slug"])
    admin_mode = is_school_admin(school["slug"])
    if not stu_sess and not admin_mode:
        return jsonify({"error": "Please sign in as a student or staff member to post."}), 401

    post_type = (request.form.get("post_type") or "giveaway").strip().lower()
    if post_type not in ("giveaway", "lend", "request"):
        post_type = "giveaway"

    title = (request.form.get("title") or "").strip()
    category = (request.form.get("category") or "Other").strip()
    duration = (request.form.get("duration") or ("Keep Forever" if post_type == "giveaway" else "2 Weeks")).strip()
    condition = (request.form.get("condition") or "Good").strip()
    description = (request.form.get("description") or "").strip()

    default_owner = (
        f"{stu_sess['admission_no']} | {stu_sess['full_name']}, {stu_sess['class_section']}"
        if stu_sess
        else f"{school['name']} Staff"
    )
    owner_info = (request.form.get("owner_info") or "").strip() or default_owner
    owner_adm = stu_sess["admission_no"] if stu_sess else ""

    if not title or not description:
        return jsonify({"error": "Title and details are required."}), 400

    image_url = None
    photo = request.files.get("photo")
    if photo and photo.filename:
        try:
            image_url = save_uploaded_photo(photo)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    now = datetime.utcnow()
    date_label = now.strftime("%b %d")

    cur = db.execute(
        """
        INSERT INTO borrow_items
        (school_id, post_type, status, title, category, duration, condition, description,
         owner_admission_no, owner_info, claimed_by, image_url, date_label, created_at)
        VALUES (?, ?, 'available', ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
        """,
        (
            school["id"],
            post_type,
            title,
            category,
            duration,
            condition,
            description,
            owner_adm,
            owner_info,
            image_url,
            date_label,
            now.isoformat(),
        ),
    )
    db.commit()

    created = db.execute(
        """
        SELECT
            id, post_type, status, title, category, duration, condition, description,
            owner_admission_no, owner_info, claimed_by, image_url, date_label AS date
        FROM borrow_items WHERE id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return jsonify(dict(created)), 201


@app.route("/api/borrow/<int:item_id>/action", methods=["POST"])
def api_borrow_action(item_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    slug = (data.get("school") or request.args.get("school") or "").strip().lower()
    action = (data.get("action") or "claim").strip().lower()

    row = db.execute(
        """
        SELECT b.*, s.slug AS school_slug
        FROM borrow_items b
        JOIN schools s ON s.id = b.school_id
        WHERE b.id = ?
        """,
        (item_id,),
    ).fetchone()
    if not row:
        return jsonify({"error": "Listing not found."}), 404

    target_slug = slug or row["school_slug"]
    stu_sess = get_student_session(target_slug)
    admin_mode = is_school_admin(target_slug)

    if not stu_sess and not admin_mode:
        return jsonify({"error": "Please sign in first."}), 401

    actor_label = (
        f"{stu_sess['admission_no']} | {stu_sess['full_name']}, {stu_sess['class_section']}"
        if stu_sess
        else "School Staff"
    )

    if action == "return":
        is_owner = bool(stu_sess) and stu_sess["admission_no"].lower() == (row["owner_admission_no"] or "").lower()
        if not (is_owner or admin_mode):
            return jsonify({"error": "Only the poster or staff can mark this returned."}), 403
        db.execute(
            "UPDATE borrow_items SET status = 'available', claimed_by = '' WHERE id = ?",
            (item_id,),
        )
        db.commit()
        return jsonify({"ok": True, "status": "available"})

    if row["status"] != "available":
        return jsonify({"error": "This item is no longer open."}), 400

    next_status = "borrowed" if row["post_type"] == "lend" else "claimed"
    db.execute(
        "UPDATE borrow_items SET status = ?, claimed_by = ? WHERE id = ?",
        (next_status, actor_label, item_id),
    )
    db.commit()
    return jsonify({"ok": True, "status": next_status, "claimed_by": actor_label})


@app.route("/api/borrow/<int:item_id>", methods=["DELETE"])
def api_delete_borrow(item_id):
    db = get_db()
    slug = (request.args.get("school") or "").strip().lower()

    row = db.execute(
        """
        SELECT b.id, b.owner_admission_no, b.image_url, s.slug AS school_slug
        FROM borrow_items b
        JOIN schools s ON s.id = b.school_id
        WHERE b.id = ?
        """,
        (item_id,),
    ).fetchone()
    if not row:
        return jsonify({"error": "Listing not found."}), 404

    target_slug = slug or row["school_slug"]
    stu_sess = get_student_session(target_slug)
    admin_mode = is_school_admin(target_slug)
    is_owner = bool(stu_sess) and stu_sess["admission_no"].lower() == (row["owner_admission_no"] or "").lower()

    if not (is_owner or admin_mode):
        return jsonify({"error": "Not allowed to delete this listing."}), 403

    if row["image_url"] and row["image_url"].startswith("/uploads/"):
        file_path = os.path.join(UPLOAD_FOLDER, os.path.basename(row["image_url"]))
        if os.path.isfile(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass

    db.execute("DELETE FROM borrow_items WHERE id = ?", (item_id,))
    db.commit()
    return jsonify({"ok": True, "id": item_id})


@app.cli.command("add-school")
def add_school_cli():
    """Usage: flask add-school <slug> "<School Name>" [passcode]"""
    import sys

    args = sys.argv[2:]
    if len(args) < 2:
        print('Usage: flask add-school <slug> "<School Name>" [passcode]')
        return
    slug = slugify_school(args[0])
    name = args[1].strip()
    passcode = args[2].strip() if len(args) >= 3 else DEFAULT_ADMIN_PASSWORD

    init_db()
    conn = sqlite3.connect(DB_PATH)
    existing = conn.execute("SELECT id FROM schools WHERE slug = ?", (slug,)).fetchone()
    if existing:
        conn.execute(
            "UPDATE schools SET name = ?, admin_password_hash = ? WHERE slug = ?",
            (name, generate_password_hash(passcode), slug),
        )
        print(f"Updated school '{name}' ({slug}).")
    else:
        conn.execute(
            """
            INSERT INTO schools (slug, name, admin_password_hash, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (slug, name, generate_password_hash(passcode), datetime.utcnow().isoformat()),
        )
        print(f"Added school '{name}' ({slug}).")
    conn.commit()
    conn.close()


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)