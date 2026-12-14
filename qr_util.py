import io
from typing import Any, Dict, List, Tuple

from PIL import Image
import qrcode
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdf_canvas


def _make_pure_qr_pil(payload: str, size_px: int = 240) -> Image.Image:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=1,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    return img.resize((size_px, size_px), Image.Resampling.NEAREST)


def export_qr_strip_pdf(
    employees: List[Dict[str, Any]],
    pdf_path: str,
    tape_mm: float = 12.0,
    gap_mm: float = 10.0,
) -> Tuple[bool, str]:
    valid_emps = []
    for emp in employees:
        pos_nr = (emp.get("pos_nr") or "").strip()
        nachname = (emp.get("nachname") or "").strip()
        vorname = (emp.get("vorname") or "").strip()
        payload = pos_nr if pos_nr else f"{nachname}_{vorname}".strip()
        if payload:
            valid_emps.append((emp, payload))

    if not valid_emps:
        return False, "Keine gültigen Mitarbeiter (Personal-Nr.) für den QR-Streifen ausgewählt."

    try:
        tape_w = max(6.0, min(36.0, float(tape_mm or 12.0)))
        gap = max(2.0, min(50.0, float(gap_mm or 10.0)))
        qr_size_mm = round(tape_w * 0.68, 2)
        margin_x = 4.0
        total_length_mm = (
            margin_x * 2
            + len(valid_emps) * qr_size_mm
            + max(0, len(valid_emps) - 1) * gap
        )

        c = pdf_canvas.Canvas(pdf_path, pagesize=(total_length_mm * mm, tape_w * mm))
        y_pos = ((tape_w - qr_size_mm) / 2.0) * mm
        x_pos = margin_x * mm

        for _, payload in valid_emps:
            pil_img = _make_pure_qr_pil(payload, size_px=240)
            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            buf.seek(0)
            c.drawImage(
                ImageReader(buf),
                x_pos,
                y_pos,
                width=qr_size_mm * mm,
                height=qr_size_mm * mm,
            )
            x_pos += (qr_size_mm + gap) * mm

        c.showPage()
        c.save()
        return (
            True,
            f"QR-Streifen PDF mit {len(valid_emps)} Code(s) ({tape_w:.0f} mm Band, {gap:.0f} mm Abstand) gespeichert unter:\n{pdf_path}",
        )
    except Exception as exc:
        return False, f"Fehler beim Erstellen des QR-Streifen-PDFs: {exc}"


def generate_qr_label_image(
    emp: Dict[str, Any],
    tape_mm: int = 12,
) -> Tuple[bool, str, bytes]:
    pos_nr = (emp.get("pos_nr") or "").strip()
    nachname = (emp.get("nachname") or "").strip()
    vorname = (emp.get("vorname") or "").strip()
    payload = pos_nr if pos_nr else f"{nachname}_{vorname}".strip()
    if not payload:
        return False, "Keine Personalnummer oder Name für QR-Code vorhanden.", b""

    tape_mm = max(12, min(36, int(tape_mm or 12)))
    px_per_mm = 14
    strip_h = tape_mm * px_per_mm
    pad = max(8, int(strip_h * 0.16))
    qr_size = max(48, strip_h - 2 * pad)
    qr_img = _make_pure_qr_pil(payload, size_px=qr_size)

    canvas_img = Image.new("RGB", (strip_h, strip_h), "white")
    canvas_img.paste(qr_img, ((strip_h - qr_size) // 2, (strip_h - qr_size) // 2))

    buf = io.BytesIO()
    canvas_img.save(buf, format="PNG", dpi=(360, 360))
    return True, "OK", buf.getvalue()


def export_single_qr_png(emp: Dict[str, Any], out_path: str, tape_mm: int = 12) -> Tuple[bool, str]:
    ok, msg, png_bytes = generate_qr_label_image(emp, tape_mm=tape_mm)
    if not ok:
        return False, msg
    try:
        with open(out_path, "wb") as f:
            f.write(png_bytes)
        return True, f"QR-Code gespeichert unter:\n{out_path}"
    except Exception as exc:
        return False, f"Fehler beim Speichern des QR-Codes: {exc}"
