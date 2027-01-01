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


def get_telegram_workspace_status(workspace) -> dict[str, Any]:
    """Return workspace-scoped Telegram readiness without exposing tokens."""
    channel = (
        NotificationChannel.objects.filter(
            workspace=workspace,
            channel_type=NotificationChannel.ChannelType.TELEGRAM,
        )
        .order_by("-is_enabled", "-updated_at")
        .first()
    )
    has_server_token = bool((settings.TELEGRAM_BOT_TOKEN or "").strip())
    has_workspace_token = bool(channel and channel.encrypted_token)
    has_destination = bool(channel and (channel.destination_id or "").strip())
    token_source = (
        "workspace_override"
        if has_workspace_token
        else "server_default"
        if has_server_token
        else "missing"
    )
    enabled = bool(channel and channel.is_enabled)
    ready = enabled and has_destination and token_source != "missing"
    # Mask chat ID partially so status is recognizable without exposing full internal ID.
    masked_dest = ""
    if channel and channel.destination_id:
        raw = channel.destination_id.strip()
        masked_dest = f"•••{raw[-4:]}" if len(raw) > 4 else "••••"
    return {
        "channel_id": str(channel.id) if channel else None,
        "configured": token_source != "missing",
        "destination_configured": has_destination,
        "masked_destination": masked_dest,
        "enabled": enabled,
        "ready": ready,
        "token_source": token_source,
        "daily_report_time_ist": channel.daily_report_time_ist if channel else "22:00",
    }


def send_workspace_telegram_message(workspace, text: str) -> bool:
    """Send a Telegram notification strictly scoped to the target workspace's configured chat."""
    channel = (
        NotificationChannel.objects.filter(
            workspace=workspace,
            channel_type=NotificationChannel.ChannelType.TELEGRAM,
            is_enabled=True,
        )
        .order_by("-updated_at")
        .first()
    )
    if not channel:
        return False

    token = channel.get_token() if channel.encrypted_token else settings.TELEGRAM_BOT_TOKEN
    chat_id = (channel.destination_id or "").strip()
    if not token or not chat_id:
        return False

    from apps.core.security import sanitize_error_message

    cleaned_text = (text or "").replace(token, "[REDACTED]")
    safe_text = sanitize_error_message(cleaned_text, max_length=3500)
    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": f"[{workspace.name}]\n{safe_text}"},
        timeout=15,
    )
    return resp.status_code == 200


def _get_workspace_telegram_target(workspace) -> tuple[str, str] | None:
    """Resolve enabled Telegram (bot_token, chat_id) scoped strictly to workspace."""
    channel = (
        NotificationChannel.objects.filter(
            workspace=workspace,
            channel_type=NotificationChannel.ChannelType.TELEGRAM,
            is_enabled=True,
        )
        .order_by("-updated_at")
        .first()
    )
    if not channel:
        return None
    token = channel.get_token() if channel.encrypted_token else settings.TELEGRAM_BOT_TOKEN
    chat_id = (channel.destination_id or "").strip()
    if not token or not chat_id:
        return None
    return token, chat_id


def _sanitize_telegram_text(workspace, text: str, token: str, *, max_length: int = 1000) -> str:
    from apps.core.security import sanitize_error_message

    cleaned_text = (text or "").replace(token, "[REDACTED]")
    safe_text = sanitize_error_message(cleaned_text, max_length=max_length)
    return f"[{workspace.name}]\n{safe_text}"


def send_workspace_telegram_video(workspace, video_url: str, caption: str) -> bool:
    """Send a downloadable/streamable MP4 preview via Telegram sendVideo, falling back to text link."""
    url = str(video_url or "").strip()
    if not url.startswith("https://"):
        return send_workspace_telegram_message(workspace, caption)
    target = _get_workspace_telegram_target(workspace)
    if not target:
        return False
    token, chat_id = target
    safe_caption = _sanitize_telegram_text(workspace, caption, token, max_length=950)
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendVideo",
            json={
                "chat_id": chat_id,
                "video": url,
                "caption": safe_caption,
                "supports_streaming": True,
            },
            timeout=25,
        )
        if resp.status_code == 200:
            return True
    except Exception:
        pass
    return send_workspace_telegram_message(workspace, caption)


def send_workspace_telegram_media_group(workspace, photo_urls: list[str], caption: str) -> bool:
    """Send 1-10 HTTPS carousel/image previews via Telegram sendPhoto/sendMediaGroup with text fallback."""
    valid_urls = [str(u).strip() for u in (photo_urls or []) if str(u).strip().startswith("https://")][:10]
    if not valid_urls:
        return send_workspace_telegram_message(workspace, caption)
    target = _get_workspace_telegram_target(workspace)
    if not target:
        return False
    token, chat_id = target
    safe_caption = _sanitize_telegram_text(workspace, caption, token, max_length=950)
    try:
        if len(valid_urls) == 1:
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                json={
                    "chat_id": chat_id,
                    "photo": valid_urls[0],
                    "caption": safe_caption,
                },
                timeout=25,
            )
            if resp.status_code == 200:
                return True
        else:
            media = []
            for idx, url in enumerate(valid_urls):
                item: dict[str, Any] = {"type": "photo", "media": url}
                if idx == 0:
                    item["caption"] = safe_caption
                media.append(item)
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendMediaGroup",
                json={"chat_id": chat_id, "media": media},
                timeout=30,
            )
            if resp.status_code == 200:
                return True
    except Exception:
        pass
    return send_workspace_telegram_message(workspace, caption)


def send_workspace_telegram_test(workspace) -> dict[str, Any]:
    """Send a harmless workspace-isolated connectivity test message via Telegram Bot API."""
    from apps.core.security import sanitize_error_message

    channel = (
        NotificationChannel.objects.filter(
            workspace=workspace,
            channel_type=NotificationChannel.ChannelType.TELEGRAM,
            is_enabled=True,
        )
        .order_by("-updated_at")
        .first()
    )
    if not channel or not (channel.destination_id or "").strip():
        return {
            "ok": False,
            "status": "not_configured",
            "message": "No enabled Telegram destination is configured for this workspace.",
        }
    token = channel.get_token() if channel.encrypted_token else settings.TELEGRAM_BOT_TOKEN
    if not token:
        return {
            "ok": False,
            "status": "missing_token",
            "message": "TELEGRAM_BOT_TOKEN is not configured for this server or workspace.",
        }
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": channel.destination_id.strip(),
                "text": f"[{workspace.name}] AffiliatePilot AI connectivity test succeeded. No live social media posts were triggered.",
            },
            timeout=15,
        )
        if resp.status_code == 200:
            return {
                "ok": True,
                "status": "sent",
                "sent_at": timezone.now().isoformat(),
                "message": "Test message delivered strictly to this workspace's Telegram destination.",
            }
        return {
            "ok": False,
            "status": "error",
            "message": sanitize_error_message(f"Telegram API returned HTTP {resp.status_code}."),
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "message": sanitize_error_message(f"Telegram delivery failed: {exc}"),
        }
