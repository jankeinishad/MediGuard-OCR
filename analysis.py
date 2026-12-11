"""
analysis.py
-----------
Reproduces the comparison described in the project's "Analysis" slide:

    Three sequential prescriptions are scanned, simulating visits to three
    different doctors. A baseline system (checks only within one
    prescription) is compared against MediGuard's cumulative-stack
    approach. The baseline misses the interaction between a drug from
    visit 1 and a new drug from visit 3; MediGuard catches it.

This script runs standalone (no Flask/server needed) against the sample
images in sample_data/, using the same OCR + interaction-checking modules
the web app uses.

Run:
    python3 sample_data/generate_samples.py   # creates the 3 sample images
    python3 analysis.py
"""
import os
from datetime import date, timedelta
from dataclasses import dataclass, field

from ocr_module import process_prescription_image
from interaction_checker import get_rxcui, check_pair

SAMPLE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_data")
VISIT_ORDER = ["visit1_cardiology.png", "visit2_dermatology.png", "visit3_orthopedic.png"]


@dataclass
class SimpleMed:
    drug_name: str
    rxcui: str = None
    start_offset_days: int = 0
    duration_days: int = 30

    def is_active_at(self, day_offset):
        return self.start_offset_days <= day_offset <= self.start_offset_days + self.duration_days


def run_ocr_on_visits():
    """Runs the real OCR pipeline on each sample slip, returns parsed meds per visit."""
    visits = []
    for i, filename in enumerate(VISIT_ORDER):
        path = os.path.join(SAMPLE_DIR, filename)
        if not os.path.exists(path):
            raise SystemExit(f"Missing {path} - run sample_data/generate_samples.py first.")
        result = process_prescription_image(path)
        meds = [
            SimpleMed(drug_name=c["drug_name"], start_offset_days=i * 3,
                      duration_days=c["duration_days"])
            for c in result["candidates"]
        ]
        visits.append(meds)
        print(f"\n[{filename}] OCR extracted: {[m.drug_name for m in meds]}")
    return visits


def baseline_check(visit_meds):
    """Baseline: only checks drugs against others ON THE SAME slip."""
    alerts = []
    for i, drug_a in enumerate(visit_meds):
        for drug_b in visit_meds[i + 1:]:
            result = check_pair(drug_a.drug_name, drug_b.drug_name)
            if result:
                alerts.append((drug_a.drug_name, drug_b.drug_name, result))
    return alerts


def cumulative_check(new_visit_meds, stack_so_far, visit_day_offset):
    """MediGuard approach: checks each new drug against everything ACTIVE in the
    full historical stack, regardless of which visit/doctor it came from."""
    alerts = []
    active_stack = [m for m in stack_so_far if m.is_active_at(visit_day_offset)]
    for new_drug in new_visit_meds:
        for existing in active_stack:
            if existing.drug_name.lower() == new_drug.drug_name.lower():
                continue
            result = check_pair(new_drug.drug_name, existing.drug_name)
            if result:
                alerts.append((new_drug.drug_name, existing.drug_name, result))
        # also check against other drugs on the same new slip
        for other_new in new_visit_meds:
            if other_new is new_drug:
                continue
            result = check_pair(new_drug.drug_name, other_new.drug_name)
            if result:
                pair = tuple(sorted([new_drug.drug_name, other_new.drug_name]))
                if (pair[0], pair[1], result) not in [(a, b, r) for a, b, r in alerts]:
                    alerts.append((new_drug.drug_name, other_new.drug_name, result))
    return alerts


def main():
    visits = run_ocr_on_visits()

    print("\n" + "=" * 70)
    print("BASELINE (single-prescription checking)")
    print("=" * 70)
    baseline_total = 0
    for i, visit_meds in enumerate(visits):
        alerts = baseline_check(visit_meds)
        baseline_total += len(alerts)
        label = VISIT_ORDER[i]
        if alerts:
            for a, b, (severity, desc, source) in alerts:
                print(f"  [{label}] {a} x {b}: {severity} — {desc}")
        else:
            print(f"  [{label}] no interactions found (checked in isolation)")

    print("\n" + "=" * 70)
    print("MEDIGUARD (cumulative persistent-stack checking)")
    print("=" * 70)
    stack = []
    cumulative_total = 0
    for i, visit_meds in enumerate(visits):
        day_offset = i * 3
        alerts = cumulative_check(visit_meds, stack, day_offset)
        cumulative_total += len(alerts)
        label = VISIT_ORDER[i]
        if alerts:
            for a, b, (severity, desc, source) in alerts:
                print(f"  [{label}] {a} x {b}: {severity} — {desc}")
        else:
            print(f"  [{label}] no interactions found against active stack")
        stack.extend(visit_meds)

    print("\n" + "=" * 70)
    print("RESULT")
    print("=" * 70)
    print(f"  Baseline detected:   {baseline_total} interaction(s)")
    print(f"  MediGuard detected:  {cumulative_total} interaction(s)")
    if cumulative_total > baseline_total:
        print(f"  --> MediGuard caught {cumulative_total - baseline_total} additional "
              f"cross-visit interaction(s) the baseline missed.")


if __name__ == "__main__":
    main()
