"""
scheduler.py
------------
Background job (APScheduler) that:
  1. Sweeps the medication stack daily and flags anything whose expiry_date
     has passed (so "active stack" queries stay accurate without a cron job
     external to the app).
  2. Builds today's dose-reminder / refill-alert list, exposed via
     get_today_reminders() for the dashboard.

This runs in-process for the demo. In production this logic would move to
a proper task queue (Celery/RQ) so it survives app restarts independently.
"""
from datetime import date, timedelta
from apscheduler.schedulers.background import BackgroundScheduler

REFILL_WARNING_WINDOW_DAYS = 2  # warn when a medication will expire within N days


def sweep_expired_medications(db, Medication):
    """No hard delete - is_active() is computed on the fly from dates - but
    this hook is where you'd notify a patient their course just ended."""
    today = date.today()
    all_meds = Medication.query.all()
    just_expired = [m for m in all_meds if m.expiry_date() == today - timedelta(days=1)]
    return just_expired


def get_today_reminders(patient):
    """
    Build a simple list of reminders for a patient's dashboard:
      - dose reminders for every currently active medication
      - refill/course-ending alerts for meds expiring soon
    """
    today = date.today()
    reminders = []
    for med in patient.active_medications(today):
        days_left = (med.expiry_date() - today).days
        reminders.append({
            "type": "dose",
            "drug_name": med.drug_name,
            "dosage": med.dosage,
            "frequency": med.frequency or "as directed",
            "days_left": days_left,
        })
        if 0 <= days_left <= REFILL_WARNING_WINDOW_DAYS:
            reminders.append({
                "type": "refill",
                "drug_name": med.drug_name,
                "days_left": days_left,
            })
    return reminders


def init_scheduler(app, db, Medication):
    """Attach a daily background sweep job to the Flask app."""
    scheduler = BackgroundScheduler(daemon=True)

    def job():
        with app.app_context():
            sweep_expired_medications(db, Medication)

    scheduler.add_job(job, "interval", hours=24, id="expiry_sweep", replace_existing=True)
    scheduler.start()
    return scheduler
