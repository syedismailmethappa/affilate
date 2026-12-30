"""Analytics services: commission CSV import, formula-safe CSV export, PDF report, and Telegram routing."""
from __future__ import annotations

import csv
import io
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
import requests

from apps.commerce.models import AffiliateNetwork
from apps.core.security import csv_safe_cell
from .models import CommissionRecord, ConversionReport, NotificationChannel


STATUS_MAP = {
    "pending": CommissionRecord.Status.PENDING,
    "approved": CommissionRecord.Status.APPROVED,
    "confirmed": CommissionRecord.Status.APPROVED,
    "rejected": CommissionRecord.Status.REJECTED,
    "reversed": CommissionRecord.Status.REVERSED,
    "cancelled": CommissionRecord.Status.REJECTED,
}


def import_commissions_csv(workspace, network: AffiliateNetwork, file_obj) -> dict[str, Any]:
    raw = file_obj.read()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else str(raw)
    reader = csv.DictReader(io.StringIO(text))
    required = {"transaction_id", "commission_amount", "status"}
    headers = {(h or "").strip().lower() for h in (reader.fieldnames or [])}
    missing = required - headers
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")

    today = timezone.now().date()
    report = ConversionReport.objects.create(
        workspace=workspace,
        network=network,
        report_period_start=today,
        report_period_end=today,
        source="csv",
    )

    imported = 0
    errors: list[dict[str, Any]] = []
    for idx, row in enumerate(reader, start=2):
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        try:
            tx_id = norm["transaction_id"]
            if not tx_id:
                raise ValueError("Empty transaction_id.")
            amount = Decimal(norm["commission_amount"].replace(",", ""))
            order_val = Decimal(norm.get("order_value", "0").replace(",", "") or "0")
            status_key = STATUS_MAP.get(norm["status"].lower())
            if not status_key:
                raise ValueError(f"Unknown status '{norm['status']}'.")
            tx_dt = parse_datetime(norm.get("transaction_date", "")) or timezone.now()
            CommissionRecord.objects.update_or_create(
                workspace=workspace,
                network=network,
                external_transaction_id=tx_id,
                defaults={
                    "report": report,
                    "order_value": order_val,
                    "commission_amount": amount,
                    "currency": norm.get("currency") or "INR",
                    "status": status_key,
                    "transaction_date": tx_dt,
                },
            )
            imported += 1
        except Exception as exc:
            errors.append({"row": idx, "error": str(exc)})

    report.row_count = imported
    report.save(update_fields=["row_count"])
    return {"imported": imported, "errors": errors, "report_id": str(report.id)}


def export_commissions_csv_safe(queryset) -> str:
    """Export commissions with formula-injection neutralization (=, +, -, @, tab, CR)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Transaction ID", "Network", "Order Value", "Commission", "Currency", "Status", "Date"])
    for rec in queryset:
        writer.writerow(
            [
                csv_safe_cell(rec.external_transaction_id),
                csv_safe_cell(rec.network.name),
                csv_safe_cell(rec.order_value),
                csv_safe_cell(rec.commission_amount),
                csv_safe_cell(rec.currency),
                csv_safe_cell(rec.status),
                csv_safe_cell(rec.transaction_date.isoformat()),
            ]
        )
    return buf.getvalue()


def generate_pdf_report(workspace, summary: dict[str, Any]) -> bytes:
    """Build a concise PDF analytics summary using ReportLab."""
    from reportlab.lib.pagesizes import A4  # type: ignore
    from reportlab.pdfgen import canvas  # type: ignore

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    pdf.setTitle(f"AffiliatePilot AI Report - {workspace.name}")
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(48, 790, f"AffiliatePilot AI — Performance Report")
    pdf.setFont("Helvetica", 11)
    pdf.drawString(48, 768, f"Workspace: {workspace.name} | Timezone: {workspace.timezone}")
    y = 730
    for key, value in summary.items():
        pdf.drawString(48, y, f"{key}: {value}")
        y -= 20
        if y < 60:
            pdf.showPage()
            y = 780
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def send_workspace_telegram_message(workspace, text: str) -> bool:
    """Send a Telegram notification strictly scoped to the target workspace's configured chat."""
    channel = NotificationChannel.objects.filter(
        workspace=workspace,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        is_enabled=True,
    ).first()
    if not channel:
        return False

    token = channel.get_token() if channel.encrypted_token else settings.TELEGRAM_BOT_TOKEN
    chat_id = channel.destination_id
    if not token or not chat_id:
        return False

    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": f"[{workspace.name}]\n{text}"},
        timeout=15,
    )
    return resp.status_code == 200
