import os
import sqlite3
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    flash,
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

BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = os.environ.get("DATABASE_PATH", str(BASE_DIR / "backtrack.db"))
UPLOAD_FOLDER = Path(os.environ.get("UPLOAD_FOLDER", str(BASE_DIR / "static" / "uploads")))
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}

SCHOOL_NAME = "Billabong High International School, Noida"
SCHOOL_SLUG = "billabong-high-noida"
DEFAULT_STAFF_PASSCODE = os.environ.get("STAFF_PASSCODE", "backtrack-staff-2026")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "backtrack-bhis-noida-secret-2026")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # 8 MB upload limit


# ---------------------------------------------------------------------------
# Database Helpers & Automatic Migration
# ---------------------------------------------------------------------------


def get_db():
    if "db" not in g:
        db_dir = os.path.dirname(os.path.abspath(DATABASE_PATH))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        conn = sqlite3.connect(DATABASE_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _table_columns(conn, table_name):
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def _ensure_column(conn, table_name, column_name, column_def):
    cols = _table_columns(conn, table_name)
    if cols and column_name not in cols:
        conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")


def init_db():
    db_dir = os.path.dirname(os.path.abspath(DATABASE_PATH))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    # 1. Schools table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schools (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE,
            city TEXT DEFAULT 'Noida',
            admin_password_hash TEXT NOT NULL DEFAULT '',
            staff_passcode TEXT NOT NULL DEFAULT 'backtrack-staff-2026',
            created_at TEXT NOT NULL
        )
        """
    )
    _ensure_column(conn, "schools", "city", "TEXT DEFAULT 'Noida'")
    _ensure_column(conn, "schools", "admin_password_hash", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(
        conn, "schools", "staff_passcode", f"TEXT NOT NULL DEFAULT '{DEFAULT_STAFF_PASSCODE}'"
    )
    _ensure_column(conn, "schools", "created_at", "TEXT NOT NULL DEFAULT ''")

    # 2. Students table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            admission_no TEXT NOT NULL,
            full_name TEXT NOT NULL DEFAULT '',
            grade_section TEXT NOT NULL DEFAULT '',
            password_hash TEXT NOT NULL,
            must_change_password INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE(school_id, admission_no),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        )
        """
    )
    _ensure_column(conn, "students", "full_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "students", "grade_section", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "students", "must_change_password", "INTEGER NOT NULL DEFAULT 1")

    # 3. Staff table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS staff (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            staff_id TEXT NOT NULL,
            full_name TEXT NOT NULL DEFAULT '',
            role_title TEXT NOT NULL DEFAULT 'Staff',
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(school_id, staff_id),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        )
        """
    )
    _ensure_column(conn, "staff", "full_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "staff", "role_title", "TEXT NOT NULL DEFAULT 'Staff'")

    # 4. Lost & Found Items table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT 'found',
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Other',
            description TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            date_reported TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            image_url TEXT NOT NULL DEFAULT '',
            reporter_name TEXT NOT NULL DEFAULT '',
            reporter_contact TEXT NOT NULL DEFAULT '',
            claimant_name TEXT NOT NULL DEFAULT '',
            claimant_admission TEXT NOT NULL DEFAULT '',
            claim_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        )
        """
    )
    _ensure_column(conn, "items", "kind", "TEXT NOT NULL DEFAULT 'found'")
    _ensure_column(conn, "items", "category", "TEXT NOT NULL DEFAULT 'Other'")
    _ensure_column(conn, "items", "image_url", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "items", "reporter_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "items", "reporter_contact", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "items", "claimant_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "items", "claimant_admission", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "items", "claim_notes", "TEXT NOT NULL DEFAULT ''")

    # 5. Borrow & Pass On Posts table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS borrow_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            post_type TEXT NOT NULL DEFAULT 'borrow',
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Books & Study',
            description TEXT NOT NULL DEFAULT '',
            condition_label TEXT NOT NULL DEFAULT 'Good',
            duration_label TEXT NOT NULL DEFAULT '1 Week',
            owner_name TEXT NOT NULL DEFAULT '',
            owner_grade TEXT NOT NULL DEFAULT '',
            owner_contact TEXT NOT NULL DEFAULT '',
            image_url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'available',
            requester_name TEXT NOT NULL DEFAULT '',
            requester_grade TEXT NOT NULL DEFAULT '',
            requester_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        )
        """
    )
    _ensure_column(conn, "borrow_posts", "post_type", "TEXT NOT NULL DEFAULT 'borrow'")
    _ensure_column(conn, "borrow_posts", "condition_label", "TEXT NOT NULL DEFAULT 'Good'")
    _ensure_column(conn, "borrow_posts", "duration_label", "TEXT NOT NULL DEFAULT '1 Week'")
    _ensure_column(conn, "borrow_posts", "owner_grade", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "borrow_posts", "owner_contact", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "borrow_posts", "image_url", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "borrow_posts", "requester_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "borrow_posts", "requester_grade", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "borrow_posts", "requester_note", "TEXT NOT NULL DEFAULT ''")

    # Remove any old demo schools so ONLY Billabong High International School, Noida exists
    conn.execute("DELETE FROM schools WHERE slug != ?", (SCHOOL_SLUG,))

    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
    existing = conn.execute("SELECT id FROM schools WHERE slug = ?", (SCHOOL_SLUG,)).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO schools (name, slug, city, admin_password_hash, staff_passcode, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                SCHOOL_NAME,
                SCHOOL_SLUG,
                "Noida",
                generate_password_hash(DEFAULT_STAFF_PASSCODE),
                DEFAULT_STAFF_PASSCODE,
                now_iso,
            ),
        )
    else:
        conn.execute(
            "UPDATE schools SET name = ?, city = ? WHERE slug = ?",
            (SCHOOL_NAME, "Noida", SCHOOL_SLUG),
        )

    # Zero fake items, zero fake reports, and zero fake borrow posts are inserted.
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# General & Auth Helpers
# ---------------------------------------------------------------------------


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def save_uploaded_image(file_storage):
    if not file_storage or not file_storage.filename:
        return ""
    if not allowed_file(file_storage.filename):
        return ""
    ext = file_storage.filename.rsplit(".", 1)[1].lower()
    safe_stem = secure_filename(file_storage.filename.rsplit(".", 1)[0])[:32] or "upload"
    unique_name = f"{safe_stem}_{uuid.uuid4().hex[:10]}.{ext}"
    dest = UPLOAD_FOLDER / unique_name
    file_storage.save(str(dest))
    return f"/static/uploads/{unique_name}"


def get_primary_school():
    db = get_db()
    school = db.execute("SELECT * FROM schools WHERE slug = ?", (SCHOOL_SLUG,)).fetchone()
    if school is None:
        init_db()
        school = db.execute("SELECT * FROM schools WHERE slug = ?", (SCHOOL_SLUG,)).fetchone()
    return school


def current_student():
    sid = session.get("student_id")
    if not sid:
        return None
    return get_db().execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()


def current_staff():
    staff_pk = session.get("staff_pk")
    if not staff_pk:
        return None
    return get_db().execute("SELECT * FROM staff WHERE id = ?", (staff_pk,)).fetchone()


def is_signed_in():
    return bool(session.get("student_id") or session.get("staff_pk"))


def require_signed_in(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not is_signed_in():
            flash("Please sign in first to continue.", "error")
            return redirect(url_for("index"))
        return fn(*args, **kwargs)

    return wrapper


@app.context_processor
def inject_globals():
    school = get_primary_school()
    all_schools = get_db().execute("SELECT * FROM schools ORDER BY name ASC").fetchall()
    return {
        "school": school,
        "schools": all_schools,
        "default_school": school,
        "student_user": current_student(),
        "staff_user": current_staff(),
        "current_year": datetime.now().year,
    }


# ---------------------------------------------------------------------------
# PWA / Service Worker Routes
# ---------------------------------------------------------------------------


@app.route("/sw.js")
def service_worker():
    sw_path = BASE_DIR / "static" / "sw.js"
    if sw_path.exists():
        return send_from_directory(str(BASE_DIR / "static"), "sw.js", mimetype="application/javascript")
    js = """
self.addEventListener('install', (event) => { self.skipWaiting(); });
self.addEventListener('activate', (event) => { event.waitUntil(self.clients.claim()); });
"""
    return app.response_class(js, mimetype="application/javascript")


@app.route("/manifest.json")
def manifest():
    manifest_path = BASE_DIR / "static" / "manifest.json"
    if manifest_path.exists():
        return send_from_directory(
            str(BASE_DIR / "static"), "manifest.json", mimetype="application/manifest+json"
        )
    return jsonify(
        {
            "name": f"BACKTRACK — {SCHOOL_NAME}",
            "short_name": "BACKTRACK",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#D8EBFF",
            "theme_color": "#0F2547",
        }
    )


# ---------------------------------------------------------------------------
# Main Homepage & Lost & Found Routes
# ---------------------------------------------------------------------------


@app.route("/")
@app.route("/s/<school_slug>")
def index(school_slug=None):
    db = get_db()
    school = get_primary_school()
    if school_slug and school_slug != school["slug"]:
        return redirect(url_for("index"))

    q = (request.args.get("q") or "").strip()
    category = (request.args.get("category") or "").strip()
    kind = (request.args.get("kind") or "").strip()
    status = (request.args.get("status") or "").strip()

    sql = "SELECT * FROM items WHERE school_id = ?"
    params = [school["id"]]

    if q:
        sql += " AND (title LIKE ? OR description LIKE ? OR location LIKE ? OR category LIKE ?)"
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q, like_q])
    if category and category.lower() != "all":
        sql += " AND category = ?"
        params.append(category)
    if kind in ("found", "lost"):
        sql += " AND kind = ?"
        params.append(kind)
    if status in ("open", "claimed", "returned"):
        sql += " AND status = ?"
        params.append(status)

    sql += " ORDER BY id DESC"
    items = db.execute(sql, params).fetchall()

    found_items = [row for row in items if row["kind"] == "found"]
    lost_items = [row for row in items if row["kind"] == "lost"]

    total_found = db.execute(
        "SELECT COUNT(*) FROM items WHERE school_id = ? AND kind = 'found'", (school["id"],)
    ).fetchone()[0]
    total_lost = db.execute(
        "SELECT COUNT(*) FROM items WHERE school_id = ? AND kind = 'lost'", (school["id"],)
    ).fetchone()[0]
    total_returned = db.execute(
        "SELECT COUNT(*) FROM items WHERE school_id = ? AND status IN ('claimed', 'returned')",
        (school["id"],),
    ).fetchone()[0]
    total_borrow = db.execute(
        "SELECT COUNT(*) FROM borrow_posts WHERE school_id = ? AND status = 'available'",
        (school["id"],),
    ).fetchone()[0]

    stats = {
        "found": total_found,
        "lost": total_lost,
        "returned": total_returned,
        "borrow": total_borrow,
    }

    return render_template(
        "index.html",
        school=school,
        items=items,
        found_items=found_items,
        lost_items=lost_items,
        stats=stats,
        q=q,
        selected_category=category,
        selected_kind=kind,
        selected_status=status,
    )


@app.route("/report", methods=["POST"])
@app.route("/found", methods=["POST"])
@app.route("/items/new", methods=["POST"])
@require_signed_in
def create_item():
    db = get_db()
    school = get_primary_school()

    kind = (request.form.get("kind") or "found").strip().lower()
    if kind not in ("found", "lost"):
        kind = "found"

    title = (request.form.get("title") or "").strip()
    category = (request.form.get("category") or "Other").strip()
    description = (request.form.get("description") or "").strip()
    location = (request.form.get("location") or "").strip()
    date_reported = (
        request.form.get("date_reported") or datetime.now().strftime("%Y-%m-%d")
    ).strip()
    reporter_name = (request.form.get("reporter_name") or "").strip()
    reporter_contact = (request.form.get("reporter_contact") or "").strip()

    if not title:
        flash("Please enter an item name before posting.", "error")
        return redirect(url_for("index"))

    image_url = save_uploaded_image(request.files.get("image"))
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")

    db.execute(
        """
        INSERT INTO items (
            school_id, kind, title, category, description, location,
            date_reported, status, image_url, reporter_name, reporter_contact, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)
        """,
        (
            school["id"],
            kind,
            title,
            category,
            description,
            location,
            date_reported,
            image_url,
            reporter_name,
            reporter_contact,
            now_iso,
        ),
    )
    db.commit()
    label = "Found item" if kind == "found" else "Lost item report"
    flash(f"{label} '{title}' posted to {school['name']}.", "success")
    return redirect(url_for("index"))


@app.route("/claim/<int:item_id>", methods=["POST"])
@app.route("/items/<int:item_id>/claim", methods=["POST"])
@require_signed_in
def claim_item(item_id):
    db = get_db()
    school = get_primary_school()
    item = db.execute(
        "SELECT * FROM items WHERE id = ? AND school_id = ?", (item_id, school["id"])
    ).fetchone()
    if not item:
        flash("Item not found.", "error")
        return redirect(url_for("index"))

    claimant_name = (request.form.get("claimant_name") or "").strip()
    claimant_admission = (request.form.get("claimant_admission") or "").strip()
    claim_notes = (request.form.get("claim_notes") or "").strip()

    if not claimant_name:
        flash("Please enter your name to submit a claim.", "error")
        return redirect(url_for("index"))

    db.execute(
        """
        UPDATE items
        SET status = 'claimed',
            claimant_name = ?,
            claimant_admission = ?,
            claim_notes = ?
        WHERE id = ?
        """,
        (claimant_name, claimant_admission, claim_notes, item_id),
    )
    db.commit()
    flash(f"Claim submitted for '{item['title']}'. Please verify at the school desk.", "success")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Borrow & Pass On Board Routes
# ---------------------------------------------------------------------------


@app.route("/borrow")
@app.route("/s/<school_slug>/borrow")
@require_signed_in
def borrow_board(school_slug=None):
    db = get_db()
    school = get_primary_school()
    if school_slug and school_slug != school["slug"]:
        return redirect(url_for("borrow_board"))

    q = (request.args.get("q") or "").strip()
    post_type = (request.args.get("type") or "").strip()
    category = (request.args.get("category") or "").strip()

    sql = "SELECT * FROM borrow_posts WHERE school_id = ?"
    params = [school["id"]]

    if q:
        sql += " AND (title LIKE ? OR description LIKE ? OR category LIKE ? OR owner_name LIKE ?)"
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q, like_q])
    if post_type in ("borrow", "pass_on"):
        sql += " AND post_type = ?"
        params.append(post_type)
    if category and category.lower() != "all":
        sql += " AND category = ?"
        params.append(category)

    sql += " ORDER BY id DESC"
    posts = db.execute(sql, params).fetchall()

    borrow_items = [p for p in posts if p["post_type"] == "borrow"]
    pass_on_items = [p for p in posts if p["post_type"] == "pass_on"]

    return render_template(
        "borrow.html",
        school=school,
        posts=posts,
        borrow_items=borrow_items,
        pass_on_items=pass_on_items,
        q=q,
        selected_type=post_type,
        selected_category=category,
    )


@app.route("/borrow/add", methods=["POST"])
@app.route("/s/<school_slug>/borrow/add", methods=["POST"])
@require_signed_in
def create_borrow_post(school_slug=None):
    db = get_db()
    school = get_primary_school()

    post_type = (request.form.get("post_type") or "borrow").strip().lower()
    if post_type not in ("borrow", "pass_on"):
        post_type = "borrow"

    title = (request.form.get("title") or "").strip()
    category = (request.form.get("category") or "Books & Study").strip()
    description = (request.form.get("description") or "").strip()
    condition_label = (request.form.get("condition_label") or "Good").strip()
    duration_label = (
        "Keep / Pass On"
        if post_type == "pass_on"
        else (request.form.get("duration_label") or "1 Week").strip()
    )
    owner_name = (request.form.get("owner_name") or "").strip()
    owner_grade = (request.form.get("owner_grade") or "").strip()
    owner_contact = (request.form.get("owner_contact") or "").strip()

    if not title or not owner_name:
        flash("Please provide both the item name and your name.", "error")
        return redirect(url_for("borrow_board"))

    image_url = save_uploaded_image(request.files.get("image"))
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")

    db.execute(
        """
        INSERT INTO borrow_posts (
            school_id, post_type, title, category, description,
            condition_label, duration_label, owner_name, owner_grade,
            owner_contact, image_url, status, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'available', ?)
        """,
        (
            school["id"],
            post_type,
            title,
            category,
            description,
            condition_label,
            duration_label,
            owner_name,
            owner_grade,
            owner_contact,
            image_url,
            now_iso,
        ),
    )
    db.commit()
    flash(f"'{title}' is now listed on Borrow & Pass On.", "success")
    return redirect(url_for("borrow_board"))


@app.route("/borrow/<int:post_id>/request", methods=["POST"])
@require_signed_in
def request_borrow_post(post_id):
    db = get_db()
    school = get_primary_school()
    post = db.execute(
        "SELECT * FROM borrow_posts WHERE id = ? AND school_id = ?", (post_id, school["id"])
    ).fetchone()
    if not post:
        flash("Listing not found.", "error")
        return redirect(url_for("borrow_board"))

    requester_name = (request.form.get("requester_name") or "").strip()
    requester_grade = (request.form.get("requester_grade") or "").strip()
    requester_note = (request.form.get("requester_note") or "").strip()

    if not requester_name:
        flash("Please enter your name to request this item.", "error")
        return redirect(url_for("borrow_board"))

    db.execute(
        """
        UPDATE borrow_posts
        SET status = 'requested',
            requester_name = ?,
            requester_grade = ?,
            requester_note = ?
        WHERE id = ?
        """,
        (requester_name, requester_grade, requester_note, post_id),
    )
    db.commit()
    flash(f"Request sent for '{post['title']}'.", "success")
    return redirect(url_for("borrow_board"))


@app.route("/borrow/<int:post_id>/status", methods=["POST"])
@require_signed_in
def update_borrow_status(post_id):
    db = get_db()
    school = get_primary_school()
    new_status = (request.form.get("status") or "available").strip()
    if new_status not in ("available", "requested", "handed_over"):
        new_status = "available"

    if new_status == "available":
        db.execute(
            """
            UPDATE borrow_posts
            SET status = 'available', requester_name = '', requester_grade = '', requester_note = ''
            WHERE id = ? AND school_id = ?
            """,
            (post_id, school["id"]),
        )
    else:
        db.execute(
            "UPDATE borrow_posts SET status = ? WHERE id = ? AND school_id = ?",
            (new_status, post_id, school["id"]),
        )
    db.commit()
    flash("Listing status updated.", "success")
    return redirect(url_for("borrow_board"))


# ---------------------------------------------------------------------------
# Student Portal Routes
# ---------------------------------------------------------------------------


@app.route("/student", methods=["GET", "POST"])
def student_portal():
    db = get_db()
    school = get_primary_school()
    mode = (request.args.get("mode") or request.form.get("mode") or "login").strip()
    form_admission = ""
    form_name = ""
    form_grade = ""

    if request.method == "POST":
        action = (request.form.get("action") or mode).strip()
        admission_no = (request.form.get("admission_no") or "").strip().upper()
        password = request.form.get("password") or ""
        form_admission = admission_no

        if action == "register":
            mode = "register"
            full_name = (request.form.get("full_name") or "").strip()
            grade_section = (request.form.get("grade_section") or "").strip()
            confirm_password = request.form.get("confirm_password") or ""
            form_name = full_name
            form_grade = grade_section

            if not admission_no or not full_name or not password:
                flash("Please fill in Admission Number, Full Name, and Password.", "error")
            elif len(password) < 6:
                flash("Password must be at least 6 characters.", "error")
            elif confirm_password and password != confirm_password:
                flash("Passwords do not match.", "error")
            else:
                exists = db.execute(
                    "SELECT id FROM students WHERE school_id = ? AND admission_no = ?",
                    (school["id"], admission_no),
                ).fetchone()
                if exists:
                    flash("That Admission Number is already registered. Please sign in.", "error")
                    mode = "login"
                else:
                    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
                    cur = db.execute(
                        """
                        INSERT INTO students (
                            school_id, admission_no, full_name, grade_section,
                            password_hash, must_change_password, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            school["id"],
                            admission_no,
                            full_name,
                            grade_section,
                            generate_password_hash(password),
                            now_iso,
                        ),
                    )
                    db.commit()
                    session.pop("staff_pk", None)
                    session["student_id"] = cur.lastrowid
                    flash(f"Welcome to BACKTRACK, {full_name}! Choose how you'd like to continue.", "success")
                    return redirect(url_for("index"))

        elif action == "change_password":
            student = current_student()
            new_password = request.form.get("new_password") or ""
            confirm_password = request.form.get("confirm_password") or ""
            if not student:
                flash("Please sign in first.", "error")
            elif len(new_password) < 6:
                flash("New password must be at least 6 characters.", "error")
            elif new_password != confirm_password:
                flash("New passwords do not match.", "error")
            else:
                db.execute(
                    "UPDATE students SET password_hash = ?, must_change_password = 0 WHERE id = ?",
                    (generate_password_hash(new_password), student["id"]),
                )
                db.commit()
                flash("Your password has been updated.", "success")
                return redirect(url_for("student_portal"))

        else:
            mode = "login"
            if not admission_no or not password:
                flash("Enter both your Admission Number and password.", "error")
            else:
                student = db.execute(
                    "SELECT * FROM students WHERE school_id = ? AND admission_no = ?",
                    (school["id"], admission_no),
                ).fetchone()
                if not student or not check_password_hash(student["password_hash"], password):
                    flash("Invalid Admission Number or password.", "error")
                else:
                    session.pop("staff_pk", None)
                    session["student_id"] = student["id"]
                    flash(
                        f"Signed in as {student['full_name'] or student['admission_no']}. Choose how you'd like to continue.",
                        "success",
                    )
                    return redirect(url_for("index"))

    student = current_student()
    my_items = []
    my_borrow = []
    if student:
        my_items = db.execute(
            "SELECT * FROM items WHERE school_id = ? ORDER BY id DESC LIMIT 20", (school["id"],)
        ).fetchall()
        my_borrow = db.execute(
            "SELECT * FROM borrow_posts WHERE school_id = ? ORDER BY id DESC LIMIT 20",
            (school["id"],),
        ).fetchall()

    return render_template(
        "student.html",
        school=school,
        student=student,
        mode=mode,
        my_items=my_items,
        my_borrow=my_borrow,
        form_admission=form_admission,
        form_name=form_name,
        form_grade=form_grade,
    )


@app.route("/student/logout", methods=["POST", "GET"])
def student_logout():
    session.pop("student_id", None)
    flash("Signed out of student portal.", "success")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Staff Portal & Moderation Routes
# ---------------------------------------------------------------------------


@app.route("/staff", methods=["GET", "POST"])
def staff_portal():
    db = get_db()
    school = get_primary_school()
    mode = (request.args.get("mode") or request.form.get("mode") or "login").strip()
    form_staff_id = ""
    form_name = ""
    form_role = ""

    if request.method == "POST":
        action = (request.form.get("action") or mode).strip()
        staff_id_code = (request.form.get("staff_id") or "").strip().upper()
        password = request.form.get("password") or ""
        form_staff_id = staff_id_code

        if action == "register":
            mode = "register"
            full_name = (request.form.get("full_name") or "").strip()
            role_title = (request.form.get("role_title") or "Staff").strip()
            passcode = (request.form.get("passcode") or "").strip()
            confirm_password = request.form.get("confirm_password") or ""
            form_name = full_name
            form_role = role_title

            expected_passcode = school["staff_passcode"] or DEFAULT_STAFF_PASSCODE
            if passcode != expected_passcode:
                flash("Incorrect school staff passcode.", "error")
            elif not staff_id_code or not full_name or not password:
                flash("Please complete Staff ID, Full Name, and Password.", "error")
            elif len(password) < 6:
                flash("Password must be at least 6 characters.", "error")
            elif confirm_password and password != confirm_password:
                flash("Passwords do not match.", "error")
            else:
                exists = db.execute(
                    "SELECT id FROM staff WHERE school_id = ? AND staff_id = ?",
                    (school["id"], staff_id_code),
                ).fetchone()
                if exists:
                    flash("That Staff ID is already registered. Please sign in.", "error")
                    mode = "login"
                else:
                    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
                    cur = db.execute(
                        """
                        INSERT INTO staff (school_id, staff_id, full_name, role_title, password_hash, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            school["id"],
                            staff_id_code,
                            full_name,
                            role_title,
                            generate_password_hash(password),
                            now_iso,
                        ),
                    )
                    db.commit()
                    session.pop("student_id", None)
                    session["staff_pk"] = cur.lastrowid
                    flash(f"Staff account created for {full_name}. Choose how you'd like to continue.", "success")
                    return redirect(url_for("index"))

        else:
            mode = "login"
            if not staff_id_code or not password:
                flash("Enter both your Staff ID and password.", "error")
            else:
                staff_row = db.execute(
                    "SELECT * FROM staff WHERE school_id = ? AND staff_id = ?",
                    (school["id"], staff_id_code),
                ).fetchone()
                if not staff_row or not check_password_hash(staff_row["password_hash"], password):
                    flash("Invalid Staff ID or password.", "error")
                else:
                    session.pop("student_id", None)
                    session["staff_pk"] = staff_row["id"]
                    flash(
                        f"Signed in as {staff_row['full_name'] or staff_row['staff_id']}. Choose how you'd like to continue.",
                        "success",
                    )
                    return redirect(url_for("index"))

    staff_row = current_staff()
    all_items = []
    all_borrow = []
    students_list = []
    if staff_row:
        all_items = db.execute(
            "SELECT * FROM items WHERE school_id = ? ORDER BY id DESC", (school["id"],)
        ).fetchall()
        all_borrow = db.execute(
            "SELECT * FROM borrow_posts WHERE school_id = ? ORDER BY id DESC", (school["id"],)
        ).fetchall()
        students_list = db.execute(
            "SELECT * FROM students WHERE school_id = ? ORDER BY admission_no ASC", (school["id"],)
        ).fetchall()

    return render_template(
        "staff.html",
        school=school,
        staff_user=staff_row,
        mode=mode,
        all_items=all_items,
        all_borrow=all_borrow,
        students_list=students_list,
        form_staff_id=form_staff_id,
        form_name=form_name,
        form_role=form_role,
    )


@app.route("/staff/logout", methods=["POST", "GET"])
def staff_logout():
    session.pop("staff_pk", None)
    flash("Signed out of staff portal.", "success")
    return redirect(url_for("index"))


@app.route("/staff/items/<int:item_id>/status", methods=["POST"])
@require_signed_in
def staff_update_item_status(item_id):
    if not current_staff():
        flash("Staff sign-in required.", "error")
        return redirect(url_for("staff_portal"))
    db = get_db()
    school = get_primary_school()
    new_status = (request.form.get("status") or "open").strip()
    if new_status not in ("open", "claimed", "returned"):
        new_status = "open"
    db.execute(
        "UPDATE items SET status = ? WHERE id = ? AND school_id = ?",
        (new_status, item_id, school["id"]),
    )
    db.commit()
    flash("Item status updated.", "success")
    return redirect(url_for("staff_portal"))


@app.route("/staff/borrow/<int:post_id>/delete", methods=["POST"])
@require_signed_in
def staff_delete_borrow(post_id):
    if not current_staff():
        flash("Staff sign-in required.", "error")
        return redirect(url_for("staff_portal"))
    db = get_db()
    school = get_primary_school()
    db.execute(
        "DELETE FROM borrow_posts WHERE id = ? AND school_id = ?", (post_id, school["id"])
    )
    db.commit()
    flash("Borrow post removed.", "success")
    return redirect(url_for("staff_portal"))


@app.route("/staff/students/add", methods=["POST"])
@require_signed_in
def staff_add_student():
    if not current_staff():
        flash("Staff sign-in required.", "error")
        return redirect(url_for("staff_portal"))
    db = get_db()
    school = get_primary_school()
    admission_no = (request.form.get("admission_no") or "").strip().upper()
    full_name = (request.form.get("full_name") or "").strip()
    grade_section = (request.form.get("grade_section") or "").strip()
    temp_password = (request.form.get("password") or DEFAULT_STAFF_PASSCODE).strip()

    if not admission_no or not full_name:
        flash("Admission Number and Full Name are required.", "error")
        return redirect(url_for("staff_portal"))

    exists = db.execute(
        "SELECT id FROM students WHERE school_id = ? AND admission_no = ?",
        (school["id"], admission_no),
    ).fetchone()
    if exists:
        flash("A student with that Admission Number already exists.", "error")
        return redirect(url_for("staff_portal"))

    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
    db.execute(
        """
        INSERT INTO students (
            school_id, admission_no, full_name, grade_section,
            password_hash, must_change_password, created_at
        )
        VALUES (?, ?, ?, ?, ?, 1, ?)
        """,
        (
            school["id"],
            admission_no,
            full_name,
            grade_section,
            generate_password_hash(temp_password),
            now_iso,
        ),
    )
    db.commit()
    flash(f"Added student {full_name} ({admission_no}).", "success")
    return redirect(url_for("staff_portal"))


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)