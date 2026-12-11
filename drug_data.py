"""
drug_data.py
------------
Static reference data used by MediGuard:

1. KNOWN_DRUGS - a vocabulary of common drug names used to fuzzy-correct
   OCR misreads (e.g. "Warfarln" -> "Warfarin").
2. FALLBACK_INTERACTIONS - a small curated offline dataset used ONLY when
   the live RxNav API cannot be reached (no internet / API downtime), so
   the app still demos correctly. In production, RxNav is the source of
   truth (see interaction_checker.py).
"""

KNOWN_DRUGS = [
    "Warfarin", "Aspirin", "Ibuprofen", "Paracetamol", "Acetaminophen",
    "Metformin", "Amlodipine", "Atorvastatin", "Simvastatin", "Lisinopril",
    "Losartan", "Omeprazole", "Pantoprazole", "Clopidogrel", "Amoxicillin",
    "Azithromycin", "Ciprofloxacin", "Doxycycline", "Metronidazole",
    "Prednisone", "Prednisolone", "Insulin", "Glipizide", "Glimepiride",
    "Sertraline", "Fluoxetine", "Escitalopram", "Alprazolam", "Diazepam",
    "Tramadol", "Codeine", "Morphine", "Furosemide", "Spironolactone",
    "Hydrochlorothiazide", "Levothyroxine", "Digoxin", "Enalapril",
    "Ramipril", "Rosuvastatin", "Diclofenac", "Naproxen", "Celecoxib",
    "Gabapentin", "Pregabalin", "Amitriptyline", "Metoprolol", "Propranolol",
    "Verapamil", "Diltiazem", "Clonazepam", "Lorazepam", "Zolpidem",
    "Cetirizine", "Loratadine", "Montelukast", "Salbutamol", "Budesonide",
    "Domperidone", "Ondansetron", "Ranitidine", "Famotidine", "Allopurinol",
    "Methotrexate", "Sildenafil", "Tadalafil", "Finasteride", "Isotretinoin",
    "Ketoconazole", "Fluconazole", "Rifampicin", "Isoniazid", "Ethambutol",
    "Nifedipine", "Carvedilol", "Bisoprolol", "Clarithromycin", "Erythromycin",
]

# Fallback dataset: pairs are stored as frozenset({drugA, drugB}) -> dict
# Only used if RxNav is unreachable. Real-time severity/description in
# production always comes from RxNav's interaction API.
FALLBACK_INTERACTIONS = {
    frozenset({"warfarin", "aspirin"}): {
        "severity": "severe",
        "description": "Combined use significantly increases the risk of bleeding."
    },
    frozenset({"warfarin", "ibuprofen"}): {
        "severity": "severe",
        "description": "NSAIDs like ibuprofen increase bleeding risk when combined with warfarin."
    },
    frozenset({"warfarin", "amoxicillin"}): {
        "severity": "moderate",
        "description": "Some antibiotics can potentiate warfarin's blood-thinning effect."
    },
    frozenset({"simvastatin", "clarithromycin"}): {
        "severity": "severe",
        "description": "Clarithromycin raises simvastatin levels, increasing risk of muscle damage (rhabdomyolysis)."
    },
    frozenset({"metformin", "furosemide"}): {
        "severity": "mild",
        "description": "Furosemide may affect blood glucose control when combined with metformin."
    },
    frozenset({"lisinopril", "spironolactone"}): {
        "severity": "moderate",
        "description": "Combination can raise potassium to dangerous levels (hyperkalemia)."
    },
    frozenset({"sertraline", "tramadol"}): {
        "severity": "severe",
        "description": "Increases risk of serotonin syndrome."
    },
    frozenset({"clopidogrel", "omeprazole"}): {
        "severity": "moderate",
        "description": "Omeprazole may reduce the antiplatelet effectiveness of clopidogrel."
    },
    frozenset({"digoxin", "furosemide"}): {
        "severity": "moderate",
        "description": "Furosemide-induced low potassium can increase digoxin toxicity risk."
    },
    frozenset({"amlodipine", "simvastatin"}): {
        "severity": "mild",
        "description": "Amlodipine can raise simvastatin levels; higher doses increase muscle-related side effects."
    },
}

SEVERITY_RANK = {"none": 0, "mild": 1, "moderate": 2, "severe": 3}
