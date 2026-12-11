"""
app.py
------
MediGuard Flask application entrypoint.

Routes:
    GET  /                          dashboard (patient list)
    POST /patients                  create a patient
    GET  /patients/<id>             patient's medication stack + reminders
    GET  /patients/<id>/upload      upload-prescription form
    POST /patients/<id>/upload      run OCR -> review candidates
    POST /patients/<id>/confirm     confirm reviewed candidates -> save to stack
                                     -> run cumulative interaction check
    GET  /patients/<id>/alerts      interaction alert history
    GET  /patients/<id>/reports     printable/exportable patient report
    GET  /patients/<id>/reminders   Today/Upcoming/Completed/Missed timeline
    POST /patients/<id>/delete      permanently delete a patient + all their data
    POST /medications/<id>/delete   remove a mistaken entry
"""
import io
import os
import re
import uuid
from datetime import date, datetime, timedelta

from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session, send_file
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash

from models import db, Patient, Medication, InteractionAlert, User
from ocr_module import process_prescription_image
from interaction_checker import (
    get_rxcui,
    check_new_drug_against_stack,
    overall_risk_level,
    get_clinical_recommendation,
)
from scheduler import get_today_reminders, init_scheduler
from pdf_report import build_patient_pdf

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{os.path.join(BASE_DIR, 'data', 'mediguard.db')}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
# Secret key: read from the environment so a real deployment isn't signing
# sessions with a value that's sitting in source control. Falls back to a
# random key for local/dev use (os.urandom regenerates each restart, which
# just means existing sessions are invalidated on restart in dev - fine for
# local work; set SECRET_KEY explicitly for anything long-lived).
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or os.urandom(32)
# Session expiration: sessions are "permanent" (see login(), where
# session.permanent = True is set) with a bounded lifetime, rather than
# lasting indefinitely for as long as the browser tab happens to stay open.
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # 8MB upload cap

os.makedirs(os.path.join(BASE_DIR, "data"), exist_ok=True)
db.init_app(app)


@app.errorhandler(413)
def handle_upload_too_large(_e):
    """
    Friendly error for MAX_CONTENT_LENGTH being exceeded, instead of
    Flask's default plain error page. A phone-camera photo can easily
    exceed the 8MB cap, so this is a realistic, likely-to-happen case,
    not a hypothetical one. Redirects back to the specific patient's
    upload form when the URL clearly was one (so "try again" lands
    somewhere useful), otherwise falls back to the dashboard.
    """
    match = re.match(r"^/patients/(\d+)/upload", request.path)
    flash("That image is too large (max 8MB). Try a smaller photo or a screenshot.", "error")
    if match:
        return redirect(url_for("upload_form", patient_id=int(match.group(1))))
    return redirect(url_for("dashboard"))


with app.app_context():
    db.create_all()

    # ------------------------------------------------------------------
    # Safe, additive-only column migration for SQLite.
    #
    # db.create_all() only CREATES tables that don't exist yet - it never
    # alters an existing table's columns. Since models.Medication just
    # gained `source_image` (to persist which scanned prescription image
    # each medication row came from), anyone with an existing
    # data/mediguard.db from before this change would hit "no such
    # column: medications.source_image" on the very first query that
    # touches it. This checks the real on-disk schema and adds any
    # missing column with ALTER TABLE ... ADD COLUMN - which in SQLite
    # only ever adds a new, nullable column and never touches existing
    # rows/data. No existing table is dropped or rewritten; this is not
    # a replacement for a real migration tool, just enough to keep a
    # single evolving SQLite file working across model changes.
    # ------------------------------------------------------------------
    def _ensure_columns_exist():
        inspector_sql = "PRAGMA table_info(medications)"
        existing_cols = {row[1] for row in db.session.execute(db.text(inspector_sql)).all()}
        required = {"source_image": "VARCHAR(255)"}
        for col_name, col_type in required.items():
            if col_name not in existing_cols:
                db.session.execute(db.text(f"ALTER TABLE medications ADD COLUMN {col_name} {col_type}"))
        db.session.commit()

    _ensure_columns_exist()

    init_scheduler(app, db, Medication)


# --------------------------------------------------------------------------
# Authentication (real accounts, Werkzeug password hashing, no plain text)
# --------------------------------------------------------------------------
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Endpoints reachable without being logged in.
PUBLIC_ENDPOINTS = {"login", "signup", "logout", "static"}


@app.before_request
def require_login():
    """
    Additive-only auth guard: does not touch any existing route function.
    Any request whose endpoint isn't in PUBLIC_ENDPOINTS requires
    session["user_id"] to be set, otherwise it's sent to /login.
    This is what protects the dashboard, patient pages, OCR upload,
    confirm, alerts, and the JSON API without changing any of their code.
    """
    if request.endpoint in PUBLIC_ENDPOINTS or request.endpoint is None:
        return None
    if not session.get("user_id"):
        return redirect(url_for("login"))
    return None


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    error = None
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not full_name or not email or not password or not confirm_password:
            error = "All fields are required."
        elif not EMAIL_RE.match(email):
            error = "Please enter a valid email address."
        elif len(password) < 8:
            error = "Password must be at least 8 characters long."
        elif password != confirm_password:
            error = "Passwords do not match."
        elif User.query.filter_by(email=email).first():
            error = "An account with this email already exists."

        if error is None:
            user = User(
                full_name=full_name,
                email=email,
                password_hash=generate_password_hash(password),
            )
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                # Defensive backstop for the (rare) race where two signups
                # with the same email land within the same window between
                # the User.query check above and this commit - the
                # pre-check already handles the normal case, this just
                # makes sure the DB-level unique constraint on email
                # can't produce an unhandled 500 if that race is hit.
                db.session.rollback()
                error = "An account with this email already exists."
            else:
                flash("Account created successfully. Please log in.", "success")
                return redirect(url_for("login"))

    return render_template(
        "signup.html",
        error=error,
        full_name=request.form.get("full_name", "") if error else "",
        email=request.form.get("email", "") if error else "",
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    # Already logged in -> no need to see the login page again.
    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = User.query.filter_by(email=email).first()
        if user and check_password_hash(user.password_hash, password):
            session.permanent = True  # enables PERMANENT_SESSION_LIFETIME (8h) instead of an unbounded browser-session cookie
            session["user_id"] = user.id
            session["user_name"] = user.full_name
            return redirect(url_for("dashboard"))

        error = "Incorrect email or password."

    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# --------------------------------------------------------------------------
# Dashboard / patients
# --------------------------------------------------------------------------
@app.route("/")
def dashboard():
    patients = Patient.query.order_by(Patient.created_at.desc()).all()
    return render_template("dashboard.html", patients=patients)


@app.route("/patients/new")
def new_patient_page():
    # Presentation-only route: renders the dedicated registration page.
    # No query, no business logic - the form on this page still submits
    # to the existing, unmodified POST /patients route below.
    return render_template("add_patient.html")


@app.route("/patients", methods=["POST"])
def create_patient():
    name = request.form.get("name", "").strip()
    age = request.form.get("age", "").strip()
    if not name:
        flash("Patient name is required.", "error")
        return redirect(url_for("dashboard"))
    patient = Patient(name=name, age=int(age) if age.isdigit() else None)
    db.session.add(patient)
    db.session.commit()
    return redirect(url_for("patient_detail", patient_id=patient.id))


@app.route("/patients/<int:patient_id>")
def patient_detail(patient_id):
    patient = Patient.query.get_or_404(patient_id)
    active_meds = patient.active_medications()
    expired_meds = [m for m in patient.medications if not m.is_active()]
    reminders = get_today_reminders(patient)
    recent_alerts = patient.alerts[:10]
    return render_template(
        "patient.html",
        patient=patient,
        active_meds=active_meds,
        expired_meds=expired_meds,
        reminders=reminders,
        recent_alerts=recent_alerts,
        today=date.today(),
    )


# --------------------------------------------------------------------------
# Upload + OCR review flow
# --------------------------------------------------------------------------
@app.route("/patients/<int:patient_id>/upload", methods=["GET"])
def upload_form(patient_id):
    patient = Patient.query.get_or_404(patient_id)
    return render_template("upload.html", patient=patient)


@app.route("/patients/<int:patient_id>/upload", methods=["POST"])
def upload_prescription(patient_id):
    patient = Patient.query.get_or_404(patient_id)
    file = request.files.get("prescription_image")
    doctor = request.form.get("doctor", "").strip()
    visit_label = request.form.get("visit_label", "").strip()

    if not file or file.filename == "":
        flash("Please choose a prescription image.", "error")
        return redirect(url_for("upload_form", patient_id=patient_id))

    ext = os.path.splitext(file.filename)[1].lower() or ".png"
    saved_name = f"{uuid.uuid4().hex}{ext}"
    saved_path = os.path.join(UPLOAD_DIR, saved_name)

    # ------------------------------------------------------------------
    # Error handling only - the OCR algorithm itself (process_prescription_
    # image / extract_raw_text / parse_prescription_text in ocr_module.py)
    # is untouched. This just makes sure a bad photo, an unreadable file,
    # or a missing Tesseract binary produces a friendly, recoverable error
    # instead of an unhandled 500. On failure we also remove the file we
    # just saved, so a failed scan doesn't leave an orphaned image with no
    # matching record (same spirit as the persistence cleanup done
    # elsewhere - a failed upload should leave no trace).
    # ------------------------------------------------------------------
    try:
        file.save(saved_path)
        result = process_prescription_image(saved_path)
    except Exception:
        if os.path.exists(saved_path):
            try:
                os.remove(saved_path)
            except OSError:
                pass
        app.logger.exception("Prescription processing failed for patient %s", patient_id)
        flash(
            "Couldn't process that image. Make sure it's a clear, "
            "well-lit photo of the prescription (JPG or PNG) and try again.",
            "error",
        )
        return redirect(url_for("upload_form", patient_id=patient_id))

    return render_template(
        "review.html",
        patient=patient,
        raw_text=result["raw_text"],
        candidates=result["candidates"],
        doctor=doctor,
        visit_label=visit_label,
        image_url=url_for("static", filename=f"uploads/{saved_name}"),
        image_path=f"uploads/{saved_name}",
    )


@app.route("/patients/<int:patient_id>/confirm", methods=["POST"])
def confirm_medications(patient_id):
    """
    Save reviewer-confirmed medications to the persistent stack, then run
    the cumulative interaction check for each new drug against everything
    already active in the stack (this is what makes MediGuard different
    from single-prescription checkers).
    """
    patient = Patient.query.get_or_404(patient_id)
    doctor = request.form.get("doctor", "")
    visit_label = request.form.get("visit_label", "")
    image_path = request.form.get("image_path", "").strip() or None

    confirmed_indices = request.form.getlist("confirm")
    new_alerts_by_drug = {}
    results_payload = []  # structured per-drug results, used for the JSON/AJAX response
    saved_count = 0

    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )

    try:
        # Snapshot the CURRENT active stack before adding anything new this visit,
        # so drugs from the same visit are also cross-checked against each other.
        #
        # Bug fix: patient.active_medications() reads the ORM relationship
        # patient.medications, which does NOT automatically pick up rows
        # added earlier in THIS SAME loop (med.patient_id is set as a plain
        # column, not via patient.medications.append(...), so the already-
        # loaded in-memory collection doesn't see them yet even after
        # flush()). Previously this meant two interacting drugs entered
        # together on one prescription slip were never checked against each
        # other - confirmed by testing warfarin+aspirin in one submission.
        # Fix: track what's been confirmed so far in this request in a
        # plain Python list and include it alongside the DB-backed active
        # stack. No change to the interaction algorithm itself (still the
        # same check_new_drug_against_stack / check_pair / RxNav+fallback
        # logic in interaction_checker.py) - only what stack gets passed in.
        confirmed_this_request = []
        for idx in confirmed_indices:
            drug_name = request.form.get(f"drug_name_{idx}", "").strip()
            dosage = request.form.get(f"dosage_{idx}", "").strip() or None
            frequency = request.form.get(f"frequency_{idx}", "").strip() or None
            duration_days = request.form.get(f"duration_{idx}", "7")
            duration_days = int(duration_days) if duration_days.isdigit() else 7

            if not drug_name:
                continue

            raw_line = request.form.get(f"raw_line_{idx}", "").strip() or None

            rxcui = get_rxcui(drug_name)
            active_before = patient.active_medications() + confirmed_this_request

            alerts = check_new_drug_against_stack(drug_name, rxcui, active_before)

            med = Medication(
                patient_id=patient.id,
                drug_name=drug_name,
                rxcui=rxcui,
                dosage=dosage,
                frequency=frequency,
                duration_days=duration_days,
                start_date=date.today(),
                prescribing_doctor=doctor,
                source_visit=visit_label or f"Visit {datetime.now().strftime('%Y-%m-%d')}",
                source_image=image_path,
                raw_ocr_text=raw_line,
            )
            db.session.add(med)
            db.session.flush()  # get med.id before commit, for logging alerts
            confirmed_this_request.append(med)

            for alert in alerts:
                record = InteractionAlert(
                    patient_id=patient.id,
                    new_drug=drug_name,
                    conflicting_drug=alert["conflicting_drug"],
                    severity=alert["severity"],
                    description=alert["description"],
                    source=alert["source"],
                )
                db.session.add(record)

            saved_count += 1
            if alerts:
                new_alerts_by_drug[drug_name] = alerts
                results_payload.append({
                    "new_drug": drug_name,
                    "alerts": [
                        {
                            "conflicting_drug": a["conflicting_drug"],
                            "severity": a["severity"],
                            "description": a["description"],
                            "recommendation": get_clinical_recommendation(a["severity"]),
                            "source": a["source"],
                        }
                        for a in alerts
                    ],
                })

        db.session.commit()
    except Exception as exc:  # noqa: BLE001 - surface a clean error instead of a raw 500 page
        db.session.rollback()
        if wants_json:
            return jsonify({"status": "error", "message": str(exc)}), 500
        flash(f"Could not save medications: {exc}", "error")
        return redirect(url_for("upload_form", patient_id=patient.id))

    if wants_json:
        return jsonify({
            "status": "ok",
            "patient_id": patient.id,
            "patient_name": patient.name,
            "saved_count": saved_count,
            "interactions_found": bool(new_alerts_by_drug),
            "results": results_payload,
            "redirect_url": url_for("patient_detail", patient_id=patient.id),
            "alert_history_url": url_for("alerts_history", patient_id=patient.id),
        })

    # Non-JS fallback: original flash + redirect behavior, unchanged.
    if new_alerts_by_drug:
        flash(f"Saved. Interaction risks found for: {', '.join(new_alerts_by_drug.keys())}.", "warning")
    else:
        flash("Medications saved. No interactions detected against the active stack.", "success")

    return redirect(url_for("patient_detail", patient_id=patient.id))


@app.route("/patients/<int:patient_id>/alerts")
def alerts_history(patient_id):
    patient = Patient.query.get_or_404(patient_id)
    return render_template("alerts.html", patient=patient, alerts=patient.alerts)


def _gather_report_data(patient):
    """
    Single source of truth for the Reports page (patient_reports() below)
    AND the PDF download (patient_reports_pdf() below) - both need
    identical data, so this is the one place it's computed. Extracted
    unchanged from what patient_reports() already did; the HTML route's
    output is byte-for-byte the same as before this refactor.
    """
    all_meds = patient.medications
    active_meds = patient.active_medications()
    expired_meds = [m for m in all_meds if not m.is_active()]
    alerts = patient.alerts

    visits_by_label = {}
    for m in all_meds:
        key = m.source_visit or "Unspecified visit"
        if key not in visits_by_label:
            visits_by_label[key] = {
                "label": key,
                "doctor": m.prescribing_doctor,
                "date": m.start_date,
                "medications": [],
            }
        visits_by_label[key]["medications"].append(m)
    visit_list = sorted(
        visits_by_label.values(),
        key=lambda v: v["date"] or date.min,
        reverse=True,
    )

    severity_counts = {"severe": 0, "moderate": 0, "mild": 0, "none": 0}
    for a in alerts:
        severity_counts[a.severity] = severity_counts.get(a.severity, 0) + 1

    return {
        "all_meds": all_meds,
        "active_meds": active_meds,
        "expired_meds": expired_meds,
        "alerts": alerts,
        "visit_list": visit_list,
        "severity_counts": severity_counts,
    }


@app.route("/patients/<int:patient_id>/reports")
def patient_reports(patient_id):
    """
    Presentation-only route (same pattern as new_patient_page above):
    builds the printable/exportable Reports page purely from data the rest
    of the app already exposes - patient.active_medications(), the full
    medication list, and patient.alerts. No new columns, no writes, no
    change to how medications/alerts/interactions are computed or stored.
    """
    patient = Patient.query.get_or_404(patient_id)
    data = _gather_report_data(patient)

    return render_template(
        "reports.html",
        patient=patient,
        active_meds=data["active_meds"],
        expired_meds=data["expired_meds"],
        all_meds=data["all_meds"],
        alerts=data["alerts"],
        visit_list=data["visit_list"],
        severity_counts=data["severity_counts"],
        today=date.today(),
        generated_at=datetime.now(),
    )


@app.route("/patients/<int:patient_id>/reports/download")
def patient_reports_pdf(patient_id):
    """
    Real, structured PDF download (see pdf_report.py) - not a screenshot
    of the reports.html page. Uses the exact same data as the on-screen
    report via _gather_report_data() above, so the two never drift apart.
    """
    patient = Patient.query.get_or_404(patient_id)
    data = _gather_report_data(patient)

    try:
        pdf_bytes = build_patient_pdf(
            patient=patient,
            active_meds=data["active_meds"],
            expired_meds=data["expired_meds"],
            all_meds=data["all_meds"],
            alerts=data["alerts"],
            visit_list=data["visit_list"],
            get_clinical_recommendation=get_clinical_recommendation,
        )
    except Exception:
        app.logger.exception("PDF report generation failed for patient %s", patient_id)
        return jsonify({"status": "error", "message": "Unable to generate the report. Please try again."}), 500

    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", patient.name).strip("_") or "Patient"
    filename = f"MediGuard_{safe_name}_Medication_Report.pdf"

    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
    )


@app.route("/patients/<int:patient_id>/reminders")
def patient_reminders(patient_id):
    """
    Presentation-only route: reshapes the existing active-medication stack
    into a Today / Upcoming / Completed / Missed timeline. Reuses the same
    frequency text ("once daily", "twice daily", ...) the OCR/review flow
    already writes to Medication.frequency - no new fields, no "mark as
    taken" write-back, nothing persisted. If a patient has no medication
    data at all to build a timeline from, professional demo reminders are
    shown instead (clearly labeled), same idea as the dashboard's existing
    roster-wide demo reminder preview.
    """
    patient = Patient.query.get_or_404(patient_id)
    active_meds = patient.active_medications()
    now = datetime.now()

    SLOT_TIMES = {
        "morning": (8, 0, "Morning"),
        "afternoon": (14, 0, "Afternoon"),
        "evening": (18, 0, "Evening"),
        "night": (21, 0, "Night"),
    }
    FREQ_SLOTS = {
        "once daily": ["morning"],
        "twice daily": ["morning", "evening"],
        "three times daily": ["morning", "afternoon", "evening"],
        "four times daily": ["morning", "afternoon", "evening", "night"],
        "at night": ["night"],
    }

    today_items, upcoming_items, completed_items = [], [], []

    for m in active_meds:
        freq_key = (m.frequency or "").strip().lower()
        slots = FREQ_SLOTS.get(freq_key)
        if slots:
            for slot in slots:
                hour, minute, label = SLOT_TIMES[slot]
                slot_dt = datetime.combine(date.today(), datetime.min.time()).replace(hour=hour, minute=minute)
                entry = {
                    "drug_name": m.drug_name,
                    "dosage": m.dosage,
                    "frequency": m.frequency or "as directed",
                    "slot_label": label,
                    "time_label": slot_dt.strftime("%I:%M %p").lstrip("0"),
                    "med_id": m.id,
                    "is_upcoming": slot_dt > now,
                }
                today_items.append(entry)
                (upcoming_items if entry["is_upcoming"] else completed_items).append(entry)
        else:
            entry = {
                "drug_name": m.drug_name,
                "dosage": m.dosage,
                "frequency": m.frequency or "as directed",
                "slot_label": "As needed",
                "time_label": "Anytime today",
                "med_id": m.id,
                "is_upcoming": True,
            }
            today_items.append(entry)
            upcoming_items.append(entry)

    # "Missed" = a course that ended in the last few days with nothing
    # newer covering the same drug - the most recent real signal available
    # without an explicit adherence log.
    missed_items = []
    cutoff = date.today() - timedelta(days=3)
    for m in patient.medications:
        if not m.is_active() and cutoff <= m.expiry_date() < date.today():
            missed_items.append({
                "drug_name": m.drug_name,
                "dosage": m.dosage,
                "frequency": m.frequency or "as directed",
                "expiry_date": m.expiry_date(),
                "med_id": m.id,
            })

    has_real_data = bool(today_items or missed_items)

    return render_template(
        "reminders.html",
        patient=patient,
        today_items=today_items,
        upcoming_items=upcoming_items,
        completed_items=completed_items,
        missed_items=missed_items,
        has_real_data=has_real_data,
        today=date.today(),
        yesterday=date.today() - timedelta(days=1),
        generated_at=now,
    )


@app.route("/patients/<int:patient_id>/delete", methods=["POST"])
def delete_patient(patient_id):
    """
    Permanently remove a patient and everything tied to them.

    Patient.medications and Patient.alerts are both declared with
    cascade="all, delete-orphan" in models.py, so a single
    db.session.delete(patient) already cascades to every Medication and
    InteractionAlert row for this patient - there is no separate
    "reminder" table to clean up (reminders are computed on the fly by
    scheduler.get_today_reminders() from Medication rows, not stored),
    and no other table references patients.id. Nothing new is created;
    this just uses the relationships that already existed.
    """
    patient = Patient.query.get_or_404(patient_id)
    patient_name = patient.name
    try:
        db.session.delete(patient)
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Unable to delete patient. Please try again.", "error")
        return redirect(url_for("patient_detail", patient_id=patient_id))
    return redirect(url_for("dashboard", deleted=patient_name))


@app.route("/medications/<int:med_id>/delete", methods=["POST"])
def delete_medication(med_id):
    med = Medication.query.get_or_404(med_id)
    patient_id = med.patient_id
    db.session.delete(med)
    db.session.commit()
    return redirect(url_for("patient_detail", patient_id=patient_id))


# --------------------------------------------------------------------------
# Small JSON API (useful for the analysis / baseline-comparison script)
# --------------------------------------------------------------------------
@app.route("/api/patients/<int:patient_id>/stack")
def api_stack(patient_id):
    patient = Patient.query.get_or_404(patient_id)
    return jsonify([m.to_dict() for m in patient.medications])


@app.route("/api/patients/<int:patient_id>/alerts")
def api_alerts(patient_id):
    patient = Patient.query.get_or_404(patient_id)
    return jsonify([a.to_dict() for a in patient.alerts])


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
