"""
sample_data/generate_samples.py
--------------------------------
Creates three synthetic "prescription slip" images simulating three
different doctors seeing the same patient on three different visits.
Useful for demoing the OCR pipeline and the cumulative-interaction
scenario described in the project's Analysis slide, without needing a
real scanned prescription.

Run:  python3 sample_data/generate_samples.py
Output: sample_data/visit1.png, visit2.png, visit3.png
"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = os.path.dirname(os.path.abspath(__file__))

VISITS = {
    # Visit 1: cardiologist starts a long-running blood thinner.
    "visit1_cardiology.png": [
        "Dr. R. Menon - Cardiology",
        "",
        "Tab. Warfarin 5mg OD x 30 days",
        "Tab. Atorvastatin 10mg OD x 30 days",
    ],
    # Visit 2: unrelated visit, no interaction with visit 1's drugs.
    "visit2_dermatology.png": [
        "Dr. S. Iyer - Dermatology",
        "",
        "Tab. Cetirizine 10mg OD x 10 days",
        "Tab. Paracetamol 500mg TID x 5 days",
    ],
    # Visit 3: a THIRD, independent doctor prescribes Ibuprofen - which
    # silently conflicts with visit 1's still-active Warfarin. A baseline
    # system checking only this slip in isolation sees no conflict.
    "visit3_orthopedic.png": [
        "Dr. K. Nair - Orthopedics",
        "",
        "Tab. Ibuprofen 400mg BID x 10 days",
        "Tab. Omeprazole 20mg OD x 14 days",
    ],
}


def _load_font(size):
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def make_slip(lines, path):
    img = Image.new("RGB", (900, 500), "white")
    draw = ImageDraw.Draw(img)
    title_font = _load_font(26)
    body_font = _load_font(28)

    draw.text((40, 30), "PRESCRIPTION", font=title_font, fill="black")
    draw.line((40, 75, 860, 75), fill="black", width=2)

    y = 110
    for line in lines:
        draw.text((40, y), line, font=body_font, fill="black")
        y += 50

    img.save(path)
    print(f"wrote {path}")


if __name__ == "__main__":
    for filename, lines in VISITS.items():
        make_slip(lines, os.path.join(OUT_DIR, filename))
