import io
import os
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session, joinedload
from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from app.models import Doctor, Appointment
from app.clinic_catalog import (
    DEVICE_STUDY_DAYS,
    DEVICE_STUDY_MAX_PER_DAY,
    get_device_study_type,
)
from app.waitlist_service import get_confirmed_device_appointments_for_date

TZ = ZoneInfo(os.getenv("TIMEZONE", "America/Caracas"))
FULL_DAYS_ES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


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
    """Devuelve únicamente al Dr. Gabriel Arrieche y la Dra. Itziar Zorroza (en orden)."""
    doctors = db.query(Doctor).filter(Doctor.is_active == True).order_by(Doctor.id).all()
    filtered = [
        d for d in doctors
        if "gabriel" in d.full_name.lower() or "itziar" in d.full_name.lower()
    ]
    filtered.sort(key=lambda d: 0 if "gabriel" in d.full_name.lower() else 1)
    return filtered


def get_upcoming_mondays() -> list[date]:
    """Devuelve el lunes en curso (si hoy es lunes) y el siguiente lunes."""
    today = datetime.now(TZ).date()
    days_until_monday = (0 - today.weekday()) % 7
    first_monday = today + timedelta(days=days_until_monday)
    second_monday = first_monday + timedelta(days=7)
    return [first_monday, second_monday]


def get_upcoming_device_days(limit: int = 7) -> list[date]:
    """Devuelve los próximos días de colocación MAPA/Holter (Lunes a Jueves), incluyendo hoy."""
    today = datetime.now(TZ).date()
    result: list[date] = []
    for offset in range(0, 28):
        candidate = today + timedelta(days=offset)
        if candidate.weekday() in DEVICE_STUDY_DAYS:
            result.append(candidate)
            if len(result) >= limit:
                break
    return result


def _build_confirm_label(appt: Appointment) -> str:
    if appt.confirmed_1d_at is not None:
        return "Sí (1d)"
    if appt.confirmed_5d_at is not None:
        return "Sí (5d)"
    if appt.confirmed_10d_at is not None:
        return "Sí (10d)"
    if appt.patient_confirmed:
        return "Sí"
    return "Pendiente"


def _split_appointment_notes(raw_notes: str | None) -> tuple[str, str, str]:
    """
    Parsea notes en formato:
    - 'Estudio | Condición: Silla de ruedas | Pago: Pago Móvil'
    - 'Estudio | Pago: Pago Móvil' (registros anteriores)
    Devuelve (estudio, condición_especial, forma_pago).
    """
    parts = [p.strip() for p in (raw_notes or "Consulta").split(" | ") if p.strip()]
    study = parts[0] if parts else "Consulta"
    special_condition = "Ninguna"
    pay_method = "No especificado"

    for seg in parts[1:]:
        low = seg.lower()
        if low.startswith("condición:") or low.startswith("condicion:"):
            val = seg.split(":", 1)[1].strip()
            if val:
                special_condition = val
        elif low.startswith("pago:"):
            val = seg.split(":", 1)[1].strip()
            if val:
                pay_method = val

    return study, special_condition, pay_method


def get_walk_in_report_rows(db: Session, doctor_id: int, target_date: date) -> list[dict]:
    day_start = datetime.combine(target_date, time(0, 0), tzinfo=TZ)
    day_end = day_start + timedelta(days=1)

    appointments = (
        db.query(Appointment)
        .options(joinedload(Appointment.patient))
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
        study, special_condition, pay_method = _split_appointment_notes(appt.symptoms_notes)

        rows.append(
            {
                "order": idx,
                "full_name": patient.full_name,
                "document_id": patient.document_id,
                "phone": f"+{patient.phone_number}",
                "secondary_phone": getattr(patient, "secondary_phone", None) or "-",
                "address": getattr(patient, "address", None) or "-",
                "study": study,
                "special_condition": special_condition,
                "payment": pay_method,
                "confirmed_status": _build_confirm_label(appt),
            }
        )
    return rows


def get_mapa_holter_report_rows(db: Session, target_date: date) -> list[dict]:
    appointments = get_confirmed_device_appointments_for_date(db, target_date)
    rows = []
    for idx, appt in enumerate(appointments, start=1):
        patient = appt.patient
        study, _, pay_method = _split_appointment_notes(appt.symptoms_notes)
        study_code = get_device_study_type(study)
        short_study = "Holter de Ritmo" if study_code == "HOLTER" else "MAPA de Tensión"

        rows.append(
            {
                "order": idx,
                "study_type": study_code or "ESTUDIO",
                "study_label": short_study,
                "full_name": patient.full_name,
                "document_id": patient.document_id,
                "phone": f"+{patient.phone_number}",
                "secondary_phone": getattr(patient, "secondary_phone", None) or "-",
                "address": getattr(patient, "address", None) or "-",
                "payment": pay_method,
                "confirmed_status": _build_confirm_label(appt),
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


def build_combined_patients_pdf(target_date: date, sections: list[tuple[str, list[dict]]]) -> bytes:
    """Genera una sola planilla PDF horizontal con Dr. Gabriel y Dra. Itziar juntos."""
    pdf = FPDF(orientation="L", unit="mm", format="Letter")
    pdf.set_margins(10, 8, 10)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    total_patients = sum(len(rows) for _, rows in sections)
    total_capacity = len(sections) * 10

    pdf.set_fill_color(20, 61, 89)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(
        0,
        9,
        _latin1("POLICLÍNICA SAN FELIPE - CONSULTORIO 5"),
        border=0,
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
        fill=True,
    )

    pdf.set_text_color(20, 61, 89)
    pdf.set_font("Helvetica", "B", 10.5)
    pdf.ln(1)
    pdf.cell(
        0,
        6,
        _latin1("LISTADO CONJUNTO DE PACIENTES POR ORDEN DE LLEGADA"),
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
    )

    pdf.set_text_color(60, 60, 60)
    pdf.set_font("Helvetica", "", 9)
    now_str = datetime.now(TZ).strftime("%d/%m/%Y %I:%M %p")
    pdf.cell(
        0,
        5,
        _latin1(
            f"Fecha de consulta: Lunes {target_date.strftime('%d/%m/%Y')}  |  "
            f"Horario: 8:30 AM - 12:00 PM  |  Total cupos: {total_patients} / {total_capacity}  |  Emitido: {now_str}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
    )
    pdf.ln(2.5)

    # Suma exacta: 259 mm
    col_widths = [8, 44, 22, 38, 48, 29, 28, 22, 20]
    headers = ["#", "Paciente", "Cédula", "Teléfonos", "Estudio / Motivo", "Cond. Esp.", "Forma Pago", "Confirmó", "Asistió"]

    for sec_idx, (doctor_name, rows) in enumerate(sections):
        if sec_idx > 0 and pdf.get_y() > 165:
            pdf.add_page()

        pdf.set_fill_color(222, 236, 244)
        pdf.set_text_color(20, 61, 89)
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(
            259,
            7,
            _latin1(f"  {doctor_name.upper()}   -   Cupos ocupados: {len(rows)} / 10"),
            border=1,
            new_x="LMARGIN",
            new_y="NEXT",
            align="L",
            fill=True,
        )

        pdf.set_fill_color(34, 94, 132)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 8.5)
        for w, h in zip(col_widths, headers):
            pdf.cell(w, 6.5, _latin1(h), border=1, align="C", fill=True)
        pdf.ln()

        pdf.set_text_color(20, 20, 20)
        pdf.set_font("Helvetica", "", 8)

        if not rows:
            pdf.set_font("Helvetica", "I", 8)
            pdf.set_text_color(100, 100, 100)
            pdf.cell(
                259,
                7,
                _latin1("Sin pacientes agendados para este lunes."),
                border=1,
                new_x="LMARGIN",
                new_y="NEXT",
                align="C",
            )
        else:
            for idx, r in enumerate(rows):
                fill = idx % 2 == 1
                pdf.set_fill_color(244, 248, 251)
                phones_txt = r["phone"]
                if r["secondary_phone"] and r["secondary_phone"] != "-":
                    phones_txt += f" / {r['secondary_phone']}"

                pay_txt = (r["payment"] or "").replace("Transferencia Bancaria", "Transferencia")

                values = [
                    str(r["order"]),
                    r["full_name"][:26],
                    r["document_id"][:13],
                    phones_txt[:23],
                    r["study"][:29],
                    r["special_condition"][:17],
                    pay_txt[:16],
                    r["confirmed_status"][:11],
                    "[   ]",
                ]
                aligns = ["C", "L", "C", "C", "L", "C", "C", "C", "C"]

                for w, val, al in zip(col_widths, values, aligns):
                    pdf.cell(w, 6.0, _latin1(val), border=1, align=al, fill=fill)
                pdf.ln()

        pdf.ln(3.5)

    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(90, 90, 90)
    pdf.cell(
        0,
        5,
        _latin1(
            "Nota: Atención por estricto orden de llegada (máx. 10 pacientes por especialista). No contamos con punto de venta."
        ),
        align="L",
    )

    return bytes(pdf.output())


def build_mapa_holter_daily_pdf(target_date: date, rows: list[dict]) -> bytes:
    """Genera la planilla PDF diaria exclusiva de MAPA y Holter (máx. 3 grabadoras compartidas)."""
    pdf = FPDF(orientation="L", unit="mm", format="Letter")
    pdf.set_margins(10, 8, 10)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    holter_count = sum(1 for r in rows if r["study_type"] == "HOLTER")
    mapa_count = sum(1 for r in rows if r["study_type"] == "MAPA")
    day_name = FULL_DAYS_ES[target_date.weekday()]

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
    pdf.ln(1.5)
    pdf.cell(
        0,
        7,
        _latin1("REPORTE DIARIO - COLOCACIÓN DE MAPA Y HOLTER (ENFERMERÍA)"),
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
            f"Fecha: {day_name} {target_date.strftime('%d/%m/%Y')}  |  "
            f"Hora: 7:00 AM (Orden de llegada, llegar 5 min antes)  |  "
            f"Grabadoras: {len(rows)} / {DEVICE_STUDY_MAX_PER_DAY} (Holter: {holter_count} | MAPA: {mapa_count})  |  "
            f"Emitido: {now_str}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
    )
    pdf.ln(3)

    # Suma exacta: 259 mm
    col_widths = [9, 28, 45, 23, 42, 43, 24, 23, 22]
    headers = ["#", "Estudio", "Paciente", "Cédula", "Teléfonos", "Domicilio", "Pago", "Confirmó", "Asistió"]

    pdf.set_fill_color(34, 94, 132)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8.5)
    for w, h in zip(col_widths, headers):
        pdf.cell(w, 8, _latin1(h), border=1, align="C", fill=True)
    pdf.ln()

    pdf.set_text_color(20, 20, 20)
    pdf.set_font("Helvetica", "", 8)

    for idx, r in enumerate(rows):
        fill = idx % 2 == 1
        pdf.set_fill_color(244, 248, 251)
        phones_txt = r["phone"]
        if r["secondary_phone"] and r["secondary_phone"] != "-":
            phones_txt += f" / {r['secondary_phone']}"

        values = [
            str(r["order"]),
            r["study_label"][:18],
            r["full_name"][:27],
            r["document_id"][:14],
            phones_txt[:25],
            r["address"][:27],
            r["payment"][:15],
            r["confirmed_status"][:12],
            "[   ]",
        ]
        aligns = ["C", "C", "L", "C", "C", "L", "C", "C", "C"]

        for w, val, al in zip(col_widths, values, aligns):
            pdf.cell(w, 9.5, _latin1(val), border=1, align=al, fill=fill)
        pdf.ln()

    # Bloque práctico de control de equipos para enfermería
    pdf.ln(7)
    pdf.set_fill_color(222, 236, 244)
    pdf.set_text_color(20, 61, 89)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(
        259,
        7,
        _latin1("  CONTROL DE ENTREGA Y DEVOLUCIÓN DE GRABADORAS (USO DE ENFERMERÍA)"),
        border=1,
        new_x="LMARGIN",
        new_y="NEXT",
        align="L",
        fill=True,
    )

    ctrl_widths = [10, 35, 50, 35, 32, 32, 65]
    ctrl_headers = ["#", "Equipo / Serie", "Paciente", "Orden Médica / RIF", "Colocado", "Devuelto", "Observaciones"]
    pdf.set_fill_color(34, 94, 132)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8.5)
    for w, h in zip(ctrl_widths, ctrl_headers):
        pdf.cell(w, 7, _latin1(h), border=1, align="C", fill=True)
    pdf.ln()

    pdf.set_text_color(40, 40, 40)
    pdf.set_font("Helvetica", "", 8.5)
    for slot_num in range(1, DEVICE_STUDY_MAX_PER_DAY + 1):
        p_name = rows[slot_num - 1]["full_name"][:29] if slot_num <= len(rows) else ""
        vals = [str(slot_num), "", p_name, "[  ] Sí   [  ] N/A", "[   ] 7:00 AM", "[   ] Fecha: ___", ""]
        aligns = ["C", "C", "L", "C", "C", "C", "L"]
        for w, val, al in zip(ctrl_widths, vals, aligns):
            pdf.cell(w, 10, _latin1(val), border=1, align=al)
        pdf.ln()

    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(90, 90, 90)
    pdf.cell(
        0,
        5,
        _latin1(
            "Nota: 3 grabadoras compartidas por día (12 por semana, Lun a Jue 7:00 AM). "
            "Estudios de Dra. Damiana Arrieche colocados por enfermería. No contamos con punto de venta."
        ),
        align="L",
    )

    return bytes(pdf.output())


_EXCEL_COLUMNS = [
    ("Orden (#)", 11),
    ("Nombre y Apellido", 28),
    ("Cédula", 15),
    ("Teléfono WhatsApp", 19),
    ("Teléfono Alternativo", 19),
    ("Domicilio", 30),
    ("Estudio / Motivo", 32),
    ("Condición Especial", 22),
    ("Forma de Pago", 20),
    ("Confirmó", 14),
    ("Asistencia / Obs.", 22),
]


def _setup_excel_styles():
    thin_side = Side(style="thin", color="CBD5E0")
    return {
        "header_fill": PatternFill(start_color="143D59", end_color="143D59", fill_type="solid"),
        "section_fill": PatternFill(start_color="225E84", end_color="225E84", fill_type="solid"),
        "sub_fill": PatternFill(start_color="E8F1F5", end_color="E8F1F5", fill_type="solid"),
        "zebra_fill": PatternFill(start_color="F7FAFC", end_color="F7FAFC", fill_type="solid"),
        "white_bold": Font(name="Calibri", size=11, bold=True, color="FFFFFF"),
        "section_font": Font(name="Calibri", size=11, bold=True, color="FFFFFF"),
        "title_font": Font(name="Calibri", size=13, bold=True, color="143D59"),
        "sub_font": Font(name="Calibri", size=10, bold=True, color="225E84"),
        "regular_font": Font(name="Calibri", size=10, color="1A202C"),
        "italic_font": Font(name="Calibri", size=10, italic=True, color="64748B"),
        "border": Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side),
    }


def _apply_column_widths(ws):
    for col_idx, (_, col_width) in enumerate(_EXCEL_COLUMNS, start=1):
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        ws.column_dimensions[col_letter].width = col_width


def _write_excel_table(ws, start_row: int, rows: list[dict], styles: dict) -> int:
    ws.row_dimensions[start_row].height = 22
    for col_idx, (col_title, _) in enumerate(_EXCEL_COLUMNS, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=col_title)
        cell.font = styles["white_bold"]
        cell.fill = styles["header_fill"]
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = styles["border"]

    cur_row = start_row + 1
    if not rows:
        ws.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=len(_EXCEL_COLUMNS))
        empty_cell = ws.cell(row=cur_row, column=1, value="Sin pacientes agendados para este lunes.")
        empty_cell.font = styles["italic_font"]
        empty_cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[cur_row].height = 20
        for col_idx in range(1, len(_EXCEL_COLUMNS) + 1):
            ws.cell(row=cur_row, column=col_idx).border = styles["border"]
        return cur_row + 1

    for idx, r in enumerate(rows):
        ws.row_dimensions[cur_row].height = 20
        vals = [
            r["order"],
            r["full_name"],
            r["document_id"],
            r["phone"],
            r["secondary_phone"],
            r["address"],
            r["study"],
            r["special_condition"],
            r["payment"],
            r["confirmed_status"],
            "",
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=cur_row, column=c_idx, value=val)
            cell.font = styles["regular_font"]
            cell.border = styles["border"]
            if idx % 2 == 1:
                cell.fill = styles["zebra_fill"]
            cell.alignment = Alignment(
                horizontal="center" if c_idx in (1, 3, 4, 5, 8, 9, 10) else "left",
                vertical="center",
            )
        cur_row += 1

    return cur_row


def build_combined_patients_excel(target_date: date, sections: list[tuple[str, list[dict]]]) -> bytes:
    """
    Genera un solo archivo Excel (.xlsx) con:
    - Hoja 1: 'Listado Conjunto' (Dr. Gabriel y Dra. Itziar juntos)
    - Hojas 2 y 3: una pestaña individual por especialista
    """
    wb = Workbook()
    styles = _setup_excel_styles()

    total_patients = sum(len(rows) for _, rows in sections)
    total_capacity = len(sections) * 10

    ws_all = wb.active
    ws_all.title = "Listado Conjunto"
    _apply_column_widths(ws_all)

    ws_all.merge_cells("A1:K1")
    ws_all["A1"] = "POLICLÍNICA SAN FELIPE (CONSULTORIO 5) - LISTADO CONJUNTO"
    ws_all["A1"].font = styles["title_font"]
    ws_all["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws_all.row_dimensions[1].height = 24

    ws_all.merge_cells("A2:K2")
    ws_all["A2"] = (
        f"Fecha: Lunes {target_date.strftime('%d/%m/%Y')} | Horario: 8:30 AM - 12:00 PM "
        f"(Orden de llegada) | Total: {total_patients} / {total_capacity} pacientes"
    )
    ws_all["A2"].font = styles["sub_font"]
    ws_all["A2"].fill = styles["sub_fill"]
    ws_all["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_all.row_dimensions[2].height = 20

    cur_row = 4
    for doctor_name, rows in sections:
        ws_all.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=len(_EXCEL_COLUMNS))
        sec_cell = ws_all.cell(
            row=cur_row,
            column=1,
            value=f"{doctor_name.upper()}  —  Cupos ocupados: {len(rows)} / 10",
        )
        sec_cell.font = styles["section_font"]
        sec_cell.fill = styles["section_fill"]
        sec_cell.alignment = Alignment(horizontal="left", vertical="center")
        ws_all.row_dimensions[cur_row].height = 22
        for col_idx in range(1, len(_EXCEL_COLUMNS) + 1):
            ws_all.cell(row=cur_row, column=col_idx).border = styles["border"]

        cur_row = _write_excel_table(ws_all, cur_row + 1, rows, styles) + 1

    for doctor_name, rows in sections:
        ws = wb.create_sheet(title=doctor_name[:31])
        _apply_column_widths(ws)

        ws.merge_cells("A1:K1")
        ws["A1"] = f"POLICLÍNICA SAN FELIPE (CONSULTORIO 5) - {doctor_name.upper()}"
        ws["A1"].font = styles["title_font"]
        ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 24

        ws.merge_cells("A2:K2")
        ws["A2"] = (
            f"Fecha: Lunes {target_date.strftime('%d/%m/%Y')} | Horario: 8:30 AM - 12:00 PM "
            f"(Orden de llegada) | Total: {len(rows)} / 10 pacientes"
        )
        ws["A2"].font = styles["sub_font"]
        ws["A2"].fill = styles["sub_fill"]
        ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[2].height = 20

        _write_excel_table(ws, 4, rows, styles)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()