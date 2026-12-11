"""
ocr_module.py
--------------
Reads a prescription image (printed or handwritten), extracts raw text via
Tesseract OCR, then parses it into structured medication candidates:
    drug name, dosage, frequency, duration (days)

Misread drug names (e.g. "Warfarln", "Amoxycilin") are corrected with
fuzzy string matching against a known-drug vocabulary (drug_data.KNOWN_DRUGS).
"""
import re
from PIL import Image, ImageOps, ImageFilter
import pytesseract
from rapidfuzz import process, fuzz

from drug_data import KNOWN_DRUGS

# --- Regex patterns to catch common prescription shorthand -----------------
DOSAGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(mg|mcg|g|ml|iu)\b", re.IGNORECASE)

FREQUENCY_PATTERNS = [
    (re.compile(r"\bonce\s+daily|od\b|qd\b", re.IGNORECASE), "once daily"),
    (re.compile(r"\btwice\s+daily|bid\b|bd\b", re.IGNORECASE), "twice daily"),
    (re.compile(r"\bthrice\s+daily|three\s+times|tid\b|td\b", re.IGNORECASE), "three times daily"),
    (re.compile(r"\bfour\s+times|qid\b", re.IGNORECASE), "four times daily"),
    (re.compile(r"\bat\s+night|hs\b|qhs\b", re.IGNORECASE), "at night"),
    (re.compile(r"\bas\s+needed|prn\b", re.IGNORECASE), "as needed"),
]

# duration shorthand -> days
DURATION_RE = re.compile(
    r"(?:for\s+)?(\d+)\s*(day|days|week|weeks|month|months)\b", re.IGNORECASE
)
DURATION_UNIT_DAYS = {"day": 1, "days": 1, "week": 7, "weeks": 7, "month": 30, "months": 30}

FUZZY_MATCH_THRESHOLD = 78  # 0-100, tuned for short pharma-word OCR noise


def preprocess_image(image_path):
    """Light preprocessing to help Tesseract on photographed/handwritten scripts."""
    img = Image.open(image_path)
    img = ImageOps.grayscale(img)
    img = ImageOps.autocontrast(img)
    img = img.filter(ImageFilter.SHARPEN)
    # Upscale small images - helps OCR pick up thin handwriting strokes
    if img.width < 1200:
        scale = 1200 / img.width
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    return img


def extract_raw_text(image_path):
    img = preprocess_image(image_path)
    # psm 6: assume a uniform block of text - works well for prescription pads
    config = "--psm 6"
    return pytesseract.image_to_string(img, config=config)


def correct_drug_name(candidate_word):
    """Fuzzy-match a noisy OCR token against the known-drug vocabulary."""
    if not candidate_word:
        return None, 0
    match = process.extractOne(
        candidate_word, KNOWN_DRUGS, scorer=fuzz.WRatio
    )
    if match and match[1] >= FUZZY_MATCH_THRESHOLD:
        return match[0], match[1]
    return None, 0


def parse_prescription_text(raw_text):
    """
    Parse OCR'd prescription text into a list of medication candidates.
    Each line is treated as a potential drug entry - typical prescription
    layout is one drug per line, e.g.:
        "Tab. Warfarln 5mg  OD  x 10 days"
    """
    candidates = []
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    for line in lines:
        # Strip common prescription prefixes (Tab., Cap., Syp., Inj.)
        cleaned = re.sub(r"^(tab\.?|cap\.?|syp\.?|inj\.?|tablet|capsule)\s*",
                          "", line, flags=re.IGNORECASE).strip()
        if len(cleaned) < 3:
            continue

        # First alphabetic token is the likely drug name
        tokens = re.findall(r"[A-Za-z][A-Za-z\-]{2,}", cleaned)
        if not tokens:
            continue
        raw_drug_token = tokens[0]

        matched_name, score = correct_drug_name(raw_drug_token)
        if not matched_name:
            continue  # skip lines that don't resemble any known drug

        dosage_match = DOSAGE_RE.search(cleaned)
        dosage = f"{dosage_match.group(1)}{dosage_match.group(2).lower()}" if dosage_match else None

        frequency = None
        for pattern, label in FREQUENCY_PATTERNS:
            if pattern.search(cleaned):
                frequency = label
                break

        duration_days = None
        dur_match = DURATION_RE.search(cleaned)
        if dur_match:
            n, unit = dur_match.groups()
            duration_days = int(n) * DURATION_UNIT_DAYS[unit.lower()]

        candidates.append({
            "raw_line": line,
            "drug_name": matched_name,
            "match_confidence": score,
            "dosage": dosage,
            "frequency": frequency,
            "duration_days": duration_days or 7,  # sensible default if not stated
        })

    return candidates


def process_prescription_image(image_path):
    """Full pipeline: image -> raw text -> structured medication candidates."""
    raw_text = extract_raw_text(image_path)
    candidates = parse_prescription_text(raw_text)
    return {
        "raw_text": raw_text,
        "candidates": candidates,
    }
