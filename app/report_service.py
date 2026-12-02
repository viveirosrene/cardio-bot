import io
import os
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import text
from sqlalchemy.orm import Session
from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from app.models import Doctor, Appointment

TZ = ZoneInfo(os.getenv("TIMEZONE", "America/Caracas"))


def _clean_digits(phone: str) -> str:
    return "".join(ch for ch in (phone or "") if ch.isdigit())


def _parse_phone_list(env_var_name: str) -> set[str]:
    raw = os.getenv(env_var_name, "")
    result = set()
    for part in raw.split(","):
        digits = _clean_digits(part)
        if digits:
            result.add(digits)
    return result


def get_authorized_report_role(sender_phone: str) -> str | None:
    """
    Devuelve:
    - 'GABRIEL' si escribe el Dr. Gabriel Arrieche
    - 'ITZIAR' si escribe la Dra. Itziar Zorroza
    - 'ADMIN' si escribe la secretaria o administrador
    - None si no está autorizado (pacientes comunes)
    """
    sender = _clean_digits(sender_phone)
    if not sender:
        return None

    admin_phones = _parse_phone_list("SECRETARY_PHONE") | _parse_phone_list("REPORT_ADMIN_PHONES")
    gabriel_phones = _parse_phone_list("DOCTOR_GABRIEL_PHONE")
    itziar_phones = _parse_phone_list("DOCTOR_ITZIAR_PHONE")

    if sender in admin_phones:
        return "ADMIN"
    if sender in gabriel_phones:
        return "GABRIEL"
    if sender in itziar_phones:
        return "ITZIAR"
    return None


def get_walk_in_doctors(db: Session) -> list[Doctor]:
    """Devuelve únicamente al Dr. Gabriel Arrieche y la Dra. Itziar Zorroza."""
    doctors = db.query(Doctor).filter(Doctor.is_active == True).order_by(Doctor.id).all()
    return [
        d for d in doctors
        if "gabriel" in d.full_name.lower() or "itziar" in d.full_name.lower()
    ]


def get_upcoming_mondays() -> list[date]:
    """Devuelve el lunes en curso (si hoy es lunes) y los próximos lunes."""
    today = datetime.now(TZ).date()
    days_until_monday = (0 - today.weekday()) % 7
    first_monday = today + timedelta(days=days_until_monday)
    second_monday = first_monday + timedelta(days=7)
    return [first_monday, second_monday]


def get_walk_in_report_rows(db: Session, doctor_id: int, target_date: date) -> list[dict]:
    day_start = datetime.combine(target_date, time(0, 0), tzinfo=TZ)
    day_end = day_start + timedelta(days=1)

    appointments = (
        db.query(Appointment)
        .filter(
            Appointment.doctor_id == doctor_id,
            Appointment.status == "CONFIRMED",
            Appointment.start_time >= day_start,
            Appointment.start_time < day_end,
        )
        .order_by(Appointment.start_time.asc(), Appointment.id.asc())
        .all()
    )

    rows = []
    for idx, appt in enumerate(appointments, start=1):
        patient = appt.patient
        raw_notes = appt.symptoms_notes or "Consulta"
        if " | Pago: " in raw_notes:
            study, pay_method = raw_notes.split(" | Pago: ", 1)
        else:
            study, pay_method = raw_notes, "No especificado"

        confirmed_flag = db.execute(
            text("SELECT COALESCE(patient_confirmed, FALSE) FROM appointments WHERE id = :id"),
            {"id": appt.id},
        ).scalar()

        rows.append(
            {
                "order": idx,
                "full_name": patient.full_name,
                "document_id": patient.document_id,
                "phone": f"+{patient.phone_number}",
                "secondary_phone": getattr(patient, "secondary_phone", None) or "-",
                "address": getattr(patient, "address", None) or "-",
                "visit_type": "Primera Vez" if appt.visit_type == "PRIMERA_VEZ" else "Control",
                "study": study.strip(),
                "payment": pay_method.strip(),
                "confirmed_48h": "Sí" if confirmed_flag else "Pendiente",
            }
        )
    return rows


def _latin1(value: str) -> str:
    clean_val = (
        (value or "")
        .replace("—", "-")
        .replace("–", "-")
        .replace("•", "*")
        .replace("“", '"')
        .replace("”", '"')
        .replace("’", "'")
    )
    return clean_val.encode("latin-1", "ignore").decode("latin-1")


def build_patients_pdf(doctor_name: str, target_date: date, rows: list[dict]) -> bytes:
    """Genera planilla PDF horizontal lista para imprimir en recepción."""
    pdf = FPDF(orientation="L", unit="mm", format="Letter")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Encabezado institucional
    pdf.set_fill_color(20, 61, 89)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(
        0,
        10,
        _latin1("POLICLÍNICA SAN FELIPE - CONSULTORIO 5"),
        border=0,
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
        fill=True,
    )

    pdf.set_text_color(20, 61, 89)
    pdf.set_font("Helvetica", "B", 11)
    pdf.ln(2)
    pdf.cell(
        0,
        7,
        _latin1(
            f"LISTADO DE PACIENTES POR ORDEN DE LLEGADA - {doctor_name.upper()}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
    )

    pdf.set_text_color(60, 60, 60)
    pdf.set_font("Helvetica", "", 9.5)
    now_str = datetime.now(TZ).strftime("%d/%m/%Y %I:%M %p")
    pdf.cell(
        0,
        6,
        _latin1(
            f"Fecha de consulta: Lunes {target_date.strftime('%d/%m/%Y')}  |  "
            f"Horario: 8:30 AM - 12:00 PM  |  Cupos ocupados: {len(rows)} / 10  |  Emitido: {now_str}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
    )
    pdf.ln(3)

    # Cabecera de tabla (Ancho útil carta horizontal ~259 mm)
    col_widths = [10, 56, 26, 48, 60, 33, 26]
    headers = ["#", "Paciente", "Cédula", "Teléfonos", "Estudio / Motivo", "Forma Pago", "Asistió"]

    pdf.set_fill_color(34, 94, 132)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 9)
    for w, h in zip(col_widths, headers):
        pdf.cell(w, 8, _latin1(h), border=1, align="C", fill=True)
    pdf.ln()

    pdf.set_text_color(20, 20, 20)
    pdf.set_font("Helvetica", "", 8.5)

    for idx, r in enumerate(rows):
        fill = idx % 2 == 1
        pdf.set_fill_color(242, 247, 250)
        phones_txt = r["phone"]
        if r["secondary_phone"] and r["secondary_phone"] != "-":
            phones_txt += f" / {r['secondary_phone']}"

        values = [
            str(r["order"]),
            r["full_name"][:34],
            r["document_id"][:16],
            phones_txt[:28],
            r["study"][:36],
            r["payment"][:20],
            "[   ]",
        ]
        aligns = ["C", "L", "C", "C", "L", "C", "C"]

        for w, val, al in zip(col_widths, values, aligns):
            pdf.cell(w, 8, _latin1(val), border=1, align=al, fill=fill)
        pdf.ln()

    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 8.5)
    pdf.set_text_color(90, 90, 90)
    pdf.cell(
        0,
        6,
        _latin1(
            "Nota: Atención por estricto orden de llegada (máx. 10 pacientes). No contamos con punto de venta."
        ),
        align="L",
    )

    return bytes(pdf.output())


def build_patients_excel(doctor_name: str, target_date: date, rows: list[dict]) -> bytes:
    """Genera archivo Excel (.xlsx) administrativo con todos los datos del paciente."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Pacientes"

    header_fill = PatternFill(start_color="143D59", end_color="143D59", fill_type="solid")
    sub_fill = PatternFill(start_color="E8F1F5", end_color="E8F1F5", fill_type="solid")
    zebra_fill = PatternFill(start_color="F7FAFC", end_color="F7FAFC", fill_type="solid")
    white_bold = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    title_font = Font(name="Calibri", size=13, bold=True, color="143D59")
    sub_font = Font(name="Calibri", size=10, bold=True, color="225E84")
    regular_font = Font(name="Calibri", size=10, color="1A202C")

    thin_side = Side(style="thin", color="CBD5E0")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.merge_cells("A1:K1")
    ws["A1"] = f"POLICLÍNICA SAN FELIPE (CONSULTORIO 5) - {doctor_name.upper()}"
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    ws.merge_cells("A2:K2")
    ws["A2"] = (
        f"Fecha: Lunes {target_date.strftime('%d/%m/%Y')} | Horario: 8:30 AM - 12:00 PM "
        f"(Orden de llegada) | Total: {len(rows)} / 10 pacientes"
    )
    ws["A2"].font = sub_font
    ws["A2"].fill = sub_fill
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20

    columns = [
        ("Orden (#)", 11),
        ("Nombre y Apellido", 30),
        ("Cédula", 16),
        ("Teléfono WhatsApp", 20),
        ("Teléfono Alternativo", 20),
        ("Domicilio", 34),
        ("Tipo Consulta", 16),
        ("Estudio / Motivo", 34),
        ("Forma de Pago", 22),
        ("Confirmó 48h", 15),
        ("Asistencia / Obs.", 22),
    ]

    header_row = 4
    ws.row_dimensions[header_row].height = 24
    for col_idx, (col_title, col_width) in enumerate(columns, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=col_title)
        cell.font = white_bold
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
        col_letter = ws.cell(row=header_row, column=col_idx).column_letter
        ws.column_dimensions[col_letter].width = col_width

    for r_idx, r in enumerate(rows, start=header_row + 1):
        ws.row_dimensions[r_idx].height = 20
        vals = [
            r["order"],
            r["full_name"],
            r["document_id"],
            r["phone"],
            r["secondary_phone"],
            r["address"],
            r["visit_type"],
            r["study"],
            r["payment"],
            r["confirmed_48h"],
            "",
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.font = regular_font
            cell.border = border
            if r_idx % 2 == 0:
                cell.fill = zebra_fill
            cell.alignment = Alignment(
                horizontal="center" if c_idx in (1, 3, 4, 5, 7, 9, 10) else "left",
                vertical="center",
            )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()