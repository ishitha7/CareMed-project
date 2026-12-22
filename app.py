
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from functools import wraps

import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

from flask import (
    Flask, render_template, request,
    redirect, url_for, session, flash
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)


# Load environment variables
load_dotenv()

app = Flask(__name__)

app.secret_key = os.environ.get(
    "SECRET_KEY",
    "caremed-development-secret-key"
)

IST = ZoneInfo("Asia/Kolkata")


# Database connection
def get_db():

    database_url = (
        os.environ.get("DATABASE_URL_POOLED")
        or os.environ.get("DATABASE_URL")
    )

    if not database_url:
        raise RuntimeError("Database URL is not configured.")

    return psycopg.connect(
        database_url,
        row_factory=dict_row,
        sslmode="require"
    )


# Create database tables
def init_db():

    with get_db() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS staff (
                id SERIAL PRIMARY KEY,
                username VARCHAR(100) UNIQUE NOT NULL,
                password TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS residents (
                id SERIAL PRIMARY KEY,
                name VARCHAR(150) NOT NULL,
                age INTEGER,
                room_number VARCHAR(50),
                contact VARCHAR(50),
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            ALTER TABLE residents
            ADD COLUMN IF NOT EXISTS is_archived BOOLEAN DEFAULT FALSE
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS medications (
                id SERIAL PRIMARY KEY,
                resident_id INTEGER REFERENCES residents(id)
                    ON DELETE CASCADE,
                medicine_name VARCHAR(150) NOT NULL,
                purpose TEXT,
                dosage VARCHAR(100),
                schedule_time TIME NOT NULL,
                instructions TEXT,
                active BOOLEAN DEFAULT TRUE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS administration_logs (
                id SERIAL PRIMARY KEY,
                medication_id INTEGER REFERENCES medications(id)
                    ON DELETE CASCADE,
                log_date DATE NOT NULL,
                scheduled_time TIME NOT NULL,
                status VARCHAR(20) NOT NULL,
                staff_name VARCHAR(100),
                note TEXT,
                recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (medication_id, log_date, scheduled_time)
            )
        """)

# Login protection
def login_required(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        if "staff_id" not in session:
            return redirect(url_for("login"))

        return function(*args, **kwargs)

    return wrapper


# Check whether an administrator exists
def staff_exists():

    with get_db() as conn:
        result = conn.execute(
            "SELECT id FROM staff LIMIT 1"
        ).fetchone()

    return result is not None


# Home page
@app.route("/")
def home():

    if not staff_exists():
        return redirect(url_for("setup"))

    if "staff_id" in session:
        return redirect(url_for("dashboard"))

    return redirect(url_for("login"))


# Administrator setup
@app.route("/setup", methods=["GET", "POST"])
def setup():

    if staff_exists():
        return redirect(url_for("login"))

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or len(password) < 8:
            flash("Enter a username and a password of at least 8 characters.")
            return redirect(url_for("setup"))

        hashed_password = generate_password_hash(password)

        with get_db() as conn:
            conn.execute("""
                INSERT INTO staff (username, password)
                VALUES (%s, %s)
            """, (username, hashed_password))

        flash("Administrator account created successfully.")
        return redirect(url_for("login"))

    return render_template("setup.html")


# Staff login
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        with get_db() as conn:
            staff = conn.execute("""
                SELECT * FROM staff
                WHERE username = %s
            """, (username,)).fetchone()

        if staff and check_password_hash(
            staff["password"], password
        ):

            session["staff_id"] = staff["id"]
            session["username"] = staff["username"]

            return redirect(url_for("dashboard"))

        flash("Invalid username or password.")

    return render_template("login.html")


# Logout
@app.route("/logout")
def logout():

    session.clear()
    return redirect(url_for("login"))


# Dashboard
@app.route("/dashboard")
@app.route("/home")
@login_required
def dashboard():

    today = datetime.now(IST).date()
    now = datetime.now(IST)
    upcoming_limit = now + timedelta(minutes=10)

    with get_db() as conn:

        residents = conn.execute("""
            SELECT * FROM residents
            WHERE is_archived = FALSE
            ORDER BY name
        """).fetchall()
        schedules = conn.execute("""
            SELECT
                m.*,
                r.name AS resident_name,
                l.status AS today_status
            FROM medications m
            JOIN residents r
                ON m.resident_id = r.id
            LEFT JOIN administration_logs l
                ON l.medication_id = m.id
                AND l.log_date = %s
                AND l.scheduled_time = m.schedule_time
            WHERE m.active = TRUE
            AND r.is_archived = FALSE
            ORDER BY m.schedule_time
        """, (today,)).fetchall()

    reminders = []

    for medicine in schedules:

        if medicine["today_status"]:
            continue

        scheduled_at = datetime.combine(
            today,
            medicine["schedule_time"],
            tzinfo=IST
        )

        if scheduled_at <= now:
            status = "Overdue"

        elif scheduled_at <= upcoming_limit:
            status = "Due Soon"

        else:
            continue

        reminders.append({
            "medicine": medicine["medicine_name"],
            "resident": medicine["resident_name"],
            "time": medicine["schedule_time"],
            "status": status
        })

    return render_template(
        "dashboard.html",
        residents=residents,
        schedules=schedules,
        reminders=reminders,
        today=today
    )


# Add resident
@app.route("/resident/add", methods=["GET", "POST"])
@login_required
def add_resident():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        age = request.form.get("age") or None
        room_number = request.form.get("room_number", "")
        contact = request.form.get("contact", "")
        notes = request.form.get("notes", "")

        if not name:
            flash("Resident name is required.")
            return redirect(url_for("add_resident"))

        with get_db() as conn:
            conn.execute("""
                INSERT INTO residents
                (name, age, room_number, contact, notes)
                VALUES (%s, %s, %s, %s, %s)
            """, (
                name, age, room_number, contact, notes
            ))

        flash("Resident added successfully.")
        return redirect(url_for("dashboard"))

    return render_template("resident_form.html")


# Resident details
@app.route("/resident/<int:resident_id>")
@login_required
def resident_detail(resident_id):

    with get_db() as conn:

        resident = conn.execute("""
            SELECT * FROM residents
            WHERE id = %s AND is_archived = FALSE
         """, (resident_id,)).fetchone()

        if not resident:
            flash("Resident not found.")
            return redirect(url_for("dashboard"))

        medications = conn.execute("""
            SELECT * FROM medications
            WHERE resident_id = %s
            ORDER BY schedule_time
        """, (resident_id,)).fetchall()

        history = conn.execute("""
            SELECT
                l.*,
                m.medicine_name
            FROM administration_logs l
            JOIN medications m
                ON l.medication_id = m.id
            WHERE m.resident_id = %s
            ORDER BY l.recorded_at DESC
        """, (resident_id,)).fetchall()

    return render_template(
        "resident_detail.html",
        resident=resident,
        medications=medications,
        history=history
    )
# Archive Resident
@app.route("/resident/<int:resident_id>/archive", methods=["POST"])
@login_required
def archive_resident(resident_id):

    with get_db() as conn:
        resident = conn.execute("""
            SELECT id FROM residents
            WHERE id = %s AND is_archived = FALSE
        """, (resident_id,)).fetchone()

        if not resident:
            flash("Resident not found.")
            return redirect(url_for("dashboard"))

        conn.execute("""
            UPDATE residents
            SET is_archived = TRUE
            WHERE id = %s
        """, (resident_id,))

    flash("Resident archived successfully. Medication history is preserved.")
    return redirect(url_for("dashboard"))

# Add medication
@app.route(
    "/resident/<int:resident_id>/medicine/add",
    methods=["POST"]
)
@login_required
def add_medicine(resident_id):

    medicine_name = request.form.get(
        "medicine_name", ""
    ).strip()

    purpose = request.form.get("purpose", "")
    dosage = request.form.get("dosage", "")
    schedule_time = request.form.get("schedule_time", "")
    instructions = request.form.get("instructions", "")

    if not medicine_name or not schedule_time:
        flash("Medicine name and schedule time are required.")
        return redirect(
            url_for("resident_detail", resident_id=resident_id)
        )

    try:
        schedule_time = time.fromisoformat(schedule_time)
    except ValueError:
        flash("Please enter a valid schedule time.")
        return redirect(
            url_for("resident_detail", resident_id=resident_id)
        )

    with get_db() as conn:

        resident = conn.execute("""
            SELECT id FROM residents
            WHERE id = %s AND is_archived = FALSE
        """, (resident_id,)).fetchone()

        if not resident:
            flash("Resident not found.")
            return redirect(url_for("dashboard"))

        conn.execute("""
            INSERT INTO medications
            (resident_id, medicine_name, purpose,
             dosage, schedule_time, instructions)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            resident_id,
            medicine_name,
            purpose,
            dosage,
            schedule_time,
            instructions
        ))

    flash("Medication added successfully.")

    return redirect(
        url_for("resident_detail", resident_id=resident_id)
    )


# Record medication status
@app.route(
    "/medicine/<int:medication_id>/record",
    methods=["POST"]
)
@login_required
def record_medicine(medication_id):

    status = request.form.get("status")
    note = request.form.get("note", "")

    if status not in ["Given", "Missed"]:
        flash("Invalid medication status.")
        return redirect(url_for("dashboard"))

    today = datetime.now(IST).date()

    with get_db() as conn:

        medicine = conn.execute("""
            SELECT * FROM medications
            WHERE id = %s
        """, (medication_id,)).fetchone()

        if not medicine:
            flash("Medication not found.")
            return redirect(url_for("dashboard"))

        conn.execute("""
            INSERT INTO administration_logs
            (medication_id, log_date, scheduled_time,
             status, staff_name, note)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT
            (medication_id, log_date, scheduled_time)
            DO NOTHING
        """, (
            medication_id,
            today,
            medicine["schedule_time"],
            status,
            session.get("username"),
            note
        ))

    flash("Medication status recorded.")

    return redirect(
        url_for(
            "resident_detail",
            resident_id=medicine["resident_id"]
        )
    )


# Initialize database when a database URL is available
if (
    os.environ.get("DATABASE_URL_POOLED")
    or os.environ.get("DATABASE_URL")
):
    init_db()


if __name__ == "__main__":
    app.run(debug=True)