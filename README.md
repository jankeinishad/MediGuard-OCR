# MediGuard

**OCR-Based Prescription Tracking with Cumulative Drug Interaction Detection**
CMR Technical Campus — Dept. of CSE — Batch 09, Project Stage 1

## What it does

Most prescription apps only check for drug interactions *within one
prescription slip*. If a patient sees three independent doctors, none of
whom share records, a dangerous combination can go completely undetected —
because no single visit ever sees the full picture.

MediGuard fixes this by keeping a **persistent medication stack** per
patient. Every time a new drug is scanned, it's checked against *everything
currently active in the stack* — regardless of which doctor or visit
prescribed it.

## Modules (matches the project's proposed system)

| Module | File |
|---|---|
| OCR + fuzzy drug-name correction | `ocr_module.py` |
| Persistent medication stack (DB) | `models.py` |
| Cumulative interaction checker (RxNav + offline fallback) | `interaction_checker.py` |
| Reminder / auto-expiry scheduler | `scheduler.py` |
| Flask web app (routes, upload/review/confirm flow) | `app.py` |
| Static drug vocabulary + offline fallback interactions | `drug_data.py` |

## Setup

```bash
# 1. System dependency: Tesseract OCR
sudo apt-get install tesseract-ocr

# 2. Python dependencies
pip install -r requirements.txt

# 3. Run the app
python3 app.py
```

Then open **http://localhost:5000**.

## Try it without a real prescription

Generate three synthetic prescription slips (simulating three doctors on
three different visits, including a cross-visit interaction):

```bash
python3 sample_data/generate_samples.py
```

This creates `sample_data/visit1_cardiology.png`,
`visit2_dermatology.png`, and `visit3_orthopedic.png`. Upload them to the
same patient, in order, through the web UI — the third upload (Ibuprofen)
will trigger a **severe** interaction alert against the Warfarin started at
visit 1, even though visit 2 had nothing to do with either drug.

## Reproduce the Analysis slide's baseline comparison

```bash
python3 analysis.py
```

This runs the same three-visit scenario twice — once as a naive baseline
(checks each slip only against itself) and once through MediGuard's
cumulative-stack logic — and prints how many additional cross-visit
interactions MediGuard catches that the baseline misses.

## How the pieces fit together

1. **Upload** (`/patients/<id>/upload`) — user uploads a photo of a
   prescription.
2. **OCR** (`ocr_module.py`) — Tesseract extracts raw text; each line is
   parsed for a drug name (fuzzy-matched against `KNOWN_DRUGS` to correct
   misreads like "Warfarln" → "Warfarin"), dosage, frequency, and duration.
3. **Review** (`/patients/<id>/upload` → review screen) — extracted rows
   are shown for the user to correct or uncheck before anything is saved.
4. **Confirm** (`/patients/<id>/confirm`) — for each confirmed drug:
   - Resolve its RxNorm ID (`get_rxcui`)
   - Check it against every *currently active* drug in the patient's
     stack (`check_new_drug_against_stack`) — via RxNav's interaction API
     first, falling back to the small curated offline dataset if RxNav is
     unreachable
   - Save the medication row (with start date + duration → auto-computed
     expiry) and log any alerts
5. **Dashboard** (`/patients/<id>`) — shows the active stack (as a visual
   "stack" of cards), today's dose/refill reminders, and recent alerts.
6. **Scheduler** (`scheduler.py`) — a background job sweeps the stack daily
   so "active" status stays accurate without manual bookkeeping.

## Notes on the interaction data

- **RxNav** (NIH, free, no API key) is the primary source — it doesn't
  return a numeric severity, so MediGuard infers a rough severity band
  (`mild` / `moderate` / `severe`) from the language of its interaction
  description.
- A small **offline fallback dataset** (`drug_data.FALLBACK_INTERACTIONS`)
  covers ~10 well-known interaction pairs so the demo still works without
  internet access or if RxNav is down.
- This is a student project demo, **not a certified clinical decision
  tool** — real deployment would need a licensed drug-interaction database
  (e.g. full DrugBank) and clinical sign-off.

## Possible extensions for later stages

- OCR accuracy metrics against a labeled handwriting dataset
- Multi-user auth (currently single-clinician demo, no login)
- Push/SMS reminders instead of in-app only
- Doctor-facing view showing which *other* doctors prescribed what
