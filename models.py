"""
models.py
---------
Database models for MediGuard.

Patient            - a single patient profile.
Medication         - one entry in the patient's persistent medication stack.
                      Each row = one drug prescribed at some visit, with a
                      start date + duration, so the app can tell what is
                      CURRENTLY ACTIVE vs EXPIRED at any point in time.
InteractionAlert    - a logged alert produced when a new medication was
                      checked against the active stack.
"""
from datetime import date, timedelta
from flask_sqlalchemy import SQLAlchemy
from scheduler import REFILL_WARNING_WINDOW_DAYS

db = SQLAlchemy()


class Patient(db.Model):
    __tablename__ = "patients"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    age = db.Column(db.Integer)
    created_at = db.Column(db.Date, default=date.today)

    medications = db.relationship(
        "Medication", backref="patient", lazy=True,
        order_by="Medication.start_date.desc()", cascade="all, delete-orphan"
    )
    alerts = db.relationship(
        "InteractionAlert", backref="patient", lazy=True,
        order_by="InteractionAlert.created_at.desc()", cascade="all, delete-orphan"
    )

    def active_medications(self, on_date=None):
        on_date = on_date or date.today()
        return [m for m in self.medications if m.is_active(on_date)]

    def to_dict(self):
        return {"id": self.id, "name": self.name, "age": self.age}


class Medication(db.Model):
    __tablename__ = "medications"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False)

    drug_name = db.Column(db.String(150), nullable=False)
    rxcui = db.Column(db.String(20))          # RxNorm concept id, if resolved
    dosage = db.Column(db.String(80))         # e.g. "500mg"
    frequency = db.Column(db.String(80))      # e.g. "twice daily"
    duration_days = db.Column(db.Integer, default=7)
    start_date = db.Column(db.Date, default=date.today)
    prescribing_doctor = db.Column(db.String(120))
    source_visit = db.Column(db.String(120))  # free-text label for the visit/upload
    source_image = db.Column(db.String(255))  # relative static path to the scanned prescription image this row came from
    raw_ocr_text = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=db.func.now())

    def expiry_date(self):
        return self.start_date + timedelta(days=self.duration_days or 0)

    def is_active(self, on_date=None):
        on_date = on_date or date.today()
        return self.start_date <= on_date <= self.expiry_date()

    def status(self, on_date=None):
        """
        Three-state UI status layered on top of is_active() - does NOT
        change what counts as "active" for interaction checking.
        active_medications() / is_active() keep their exact existing
        meaning (true for both "active" and "expiring_soon" below, false
        for "expired"), so drug-interaction logic is unaffected.

        Uses the same REFILL_WARNING_WINDOW_DAYS already used by
        scheduler.py's refill reminders, so "expiring soon" means the
        same thing everywhere in the app rather than two different
        thresholds drifting apart.
        """
        on_date = on_date or date.today()
        if not self.is_active(on_date):
            return "expired"
        days_left = (self.expiry_date() - on_date).days
        if days_left <= REFILL_WARNING_WINDOW_DAYS:
            return "expiring_soon"
        return "active"

    def to_dict(self):
        return {
            "id": self.id,
            "drug_name": self.drug_name,
            "rxcui": self.rxcui,
            "dosage": self.dosage,
            "frequency": self.frequency,
            "duration_days": self.duration_days,
            "start_date": self.start_date.isoformat(),
            "expiry_date": self.expiry_date().isoformat(),
            "is_active": self.is_active(),
            "status": self.status(),
            "prescribing_doctor": self.prescribing_doctor,
            "source_visit": self.source_visit,
            "source_image": self.source_image,
        }


class InteractionAlert(db.Model):
    __tablename__ = "interaction_alerts"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False)
    new_drug = db.Column(db.String(150), nullable=False)
    conflicting_drug = db.Column(db.String(150), nullable=False)
    severity = db.Column(db.String(20), nullable=False)  # none/mild/moderate/severe
    description = db.Column(db.Text)
    source = db.Column(db.String(20), default="rxnav")   # rxnav | fallback
    created_at = db.Column(db.DateTime, default=db.func.now())

    def to_dict(self):
        return {
            "id": self.id,
            "new_drug": self.new_drug,
            "conflicting_drug": self.conflicting_drug,
            "severity": self.severity,
            "description": self.description,
            "source": self.source,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class User(db.Model):
    """
    Real user accounts for authentication (Sign Up / Login).
    New table only — does not touch Patient, Medication, or
    InteractionAlert in any way. Passwords are never stored in plain
    text; only a Werkzeug password hash is kept.
    """
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=db.func.now())

    def to_dict(self):
        return {
            "id": self.id,
            "full_name": self.full_name,
            "email": self.email,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
