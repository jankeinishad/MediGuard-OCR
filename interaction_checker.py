"""
interaction_checker.py
-----------------------
The core novelty of MediGuard: checks a NEW drug against EVERY currently
active drug in the patient's persistent medication stack (not just the
drugs on the same prescription).

Primary source: RxNav / RxNorm + Interaction API (NIH, free, no key needed)
    https://rxnav.nlm.nih.gov/
Fallback: a small curated offline dataset (drug_data.FALLBACK_INTERACTIONS),
used only if RxNav is unreachable, so the app still demos without internet.

Circuit breaker: a single "Save & Check Interactions" submission can trigger
several RxNav calls back-to-back (one rxcui lookup per drug, plus one
pairwise check per drug-vs-stack combination). If the network/API is
unreachable, waiting out the full timeout on *every one* of those calls
made the UI hang for a long time. As soon as one call fails, we assume
RxNav is down for a short cooldown window and go straight to the offline
fallback for the rest of that window, instead of re-attempting and
re-waiting on every subsequent call.
"""
import time
import requests
from drug_data import FALLBACK_INTERACTIONS, SEVERITY_RANK

RXNAV_BASE = "https://rxnav.nlm.nih.gov/REST"
# (connect timeout, read timeout) in seconds - fail fast rather than hang the UI
REQUEST_TIMEOUT = (2, 3)

RXNAV_COOLDOWN_SECONDS = 60  # after a failure, skip live calls for this long
_last_rxnav_failure = None


def _rxnav_on_cooldown():
    if _last_rxnav_failure is None:
        return False
    return (time.time() - _last_rxnav_failure) < RXNAV_COOLDOWN_SECONDS


def _record_rxnav_failure():
    global _last_rxnav_failure
    _last_rxnav_failure = time.time()


def get_rxcui(drug_name):
    """Resolve a drug name to its RxNorm concept id (RxCUI)."""
    if _rxnav_on_cooldown():
        return None
    try:
        resp = requests.get(
            f"{RXNAV_BASE}/rxcui.json",
            params={"name": drug_name, "search": 1},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        ids = resp.json().get("idGroup", {}).get("rxnormId")
        return ids[0] if ids else None
    except (requests.RequestException, ValueError):
        # ValueError also catches resp.json() failing on a malformed/
        # non-JSON response body (e.g. an HTML error page from a proxy) -
        # requests.RequestException alone doesn't cover that case, and an
        # uncaught decode error here would abort the whole confirm/save
        # request instead of gracefully falling back to the offline
        # dataset like every other RxNav failure mode already does.
        _record_rxnav_failure()
        return None


def check_pair_rxnav(rxcui_a, rxcui_b):
    """
    Query RxNav's interaction API for a pair of RxCUIs.
    Returns (severity, description, source) or None if no interaction / unreachable.
    """
    if _rxnav_on_cooldown():
        return None
    try:
        resp = requests.get(
            f"{RXNAV_BASE}/interaction/list.json",
            params={"rxcuis": f"{rxcui_a}+{rxcui_b}"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        groups = data.get("fullInteractionTypeGroup", [])
        if not groups:
            return None

        # RxNav doesn't return a numeric severity, so we infer a rough
        # severity band from the interaction description's language.
        for group in groups:
            for itype in group.get("fullInteractionType", []):
                for pair in itype.get("interactionPair", []):
                    description = pair.get("description", "")
                    severity = _infer_severity_from_text(description)
                    return severity, description, "rxnav"
        return None
    except (requests.RequestException, ValueError):
        # Same reasoning as get_rxcui() above - also catch a malformed/
        # non-JSON response, not just network-level failures.
        _record_rxnav_failure()
        return None


def _infer_severity_from_text(description):
    text = description.lower()
    if any(w in text for w in ["contraindicated", "life-threatening", "fatal", "severe"]):
        return "severe"
    if any(w in text for w in ["increase", "risk", "caution", "monitor"]):
        return "moderate"
    return "mild"


def check_pair_fallback(drug_a, drug_b):
    key = frozenset({drug_a.lower(), drug_b.lower()})
    entry = FALLBACK_INTERACTIONS.get(key)
    if entry:
        return entry["severity"], entry["description"], "fallback"
    return None


def check_pair(drug_a, drug_b, rxcui_a=None, rxcui_b=None):
    """
    Check a single pair of drugs for interaction.
    Tries RxNav first (needs resolvable RxCUIs); falls back to the
    offline curated dataset if RxNav is unreachable or has no RxCUI match.
    """
    if rxcui_a and rxcui_b:
        result = check_pair_rxnav(rxcui_a, rxcui_b)
        if result:
            return result

    fallback = check_pair_fallback(drug_a, drug_b)
    if fallback:
        return fallback

    return None


def check_new_drug_against_stack(new_drug_name, new_rxcui, active_medications):
    """
    THE CORE FUNCTION: compares one new drug against every drug currently
    active in the patient's persistent stack - regardless of which doctor
    or visit prescribed each one.

    active_medications: list of Medication ORM objects (must have
                         .drug_name and .rxcui attributes)

    Returns a list of alert dicts: [{conflicting_drug, severity, description, source}, ...]
    """
    alerts = []
    for med in active_medications:
        if med.drug_name.lower() == new_drug_name.lower():
            continue  # same drug, not an interaction
        result = check_pair(new_drug_name, med.drug_name, new_rxcui, med.rxcui)
        if result:
            severity, description, source = result
            alerts.append({
                "conflicting_drug": med.drug_name,
                "severity": severity,
                "description": description,
                "source": source,
            })

    alerts.sort(key=lambda a: SEVERITY_RANK.get(a["severity"], 0), reverse=True)
    return alerts


CLINICAL_RECOMMENDATIONS = {
    "severe": (
        "Do not combine these medications without direct physician oversight. "
        "Contact the prescribing doctor before the next dose and confirm whether "
        "an alternative drug or dose adjustment is needed."
    ),
    "moderate": (
        "Combined use requires monitoring. Inform the prescribing doctor at the "
        "next opportunity and watch for unusual symptoms in the meantime."
    ),
    "mild": (
        "Generally manageable together, but mention this combination at the "
        "next check-up so it's on record."
    ),
    "none": (
        "No known interaction between these medications at this time."
    ),
}


def get_clinical_recommendation(severity):
    return CLINICAL_RECOMMENDATIONS.get(severity, CLINICAL_RECOMMENDATIONS["moderate"])


def overall_risk_level(alerts):
    if not alerts:
        return "none"
    top = max(alerts, key=lambda a: SEVERITY_RANK.get(a["severity"], 0))
    return top["severity"]