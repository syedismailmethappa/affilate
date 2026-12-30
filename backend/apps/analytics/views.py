from django.db import transaction
from django.db.models import Sum
from django.http import HttpResponse
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AuditLog, Workspace
from apps.automation.models import AutomationJob, PublishedPost, ScheduledPost
from apps.commerce.models import AffiliateAccount, AffiliateNetwork, Product
from apps.content.models import MediaAsset
from apps.core.permissions import IsWorkspaceMember
from .models import ClickEvent, CommissionRecord, Notification, NotificationChannel
from .serializers import CommissionRecordSerializer, NotificationChannelSerializer, NotificationSerializer
from .services import export_commissions_csv_safe, generate_pdf_report, import_commissions_csv


class DashboardSummaryView(APIView):
    """Returns genuine database-backed metrics; reports 'Unavailable' when a provider does not expose a metric."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get(self, request):
        workspace_id = request.query_params.get("workspace")
        ws = Workspace.objects.filter(
            id=workspace_id,
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not ws:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)

        pending = (
            CommissionRecord.objects.filter(workspace=ws, status=CommissionRecord.Status.PENDING)
            .aggregate(total=Sum("commission_amount"))["total"]
        )
        confirmed = (
            CommissionRecord.objects.filter(workspace=ws, status=CommissionRecord.Status.APPROVED)
            .aggregate(total=Sum("commission_amount"))["total"]
        )
        has_merchant_clicks = CommissionRecord.objects.filter(
            workspace=ws, reported_clicks__isnull=False
        ).exists()

        from datetime import timedelta
        from zoneinfo import ZoneInfo
        from django.utils import timezone

        ist_now = timezone.now().astimezone(ZoneInfo("Asia/Kolkata"))
        ist_start = ist_now.replace(hour=0, minute=0, second=0, microsecond=0)
        ist_end = ist_start + timedelta(days=1)

        live_published_qs = PublishedPost.objects.filter(workspace=ws, is_dry_run=False)
        dry_run_jobs_qs = AutomationJob.objects.filter(
            workspace=ws,
            job_type=AutomationJob.JobType.PUBLISH_POST,
            status=AutomationJob.Status.COMPLETED,
            payload__simulated=True,
        )

        return Response(
            {
                "workspace": str(ws.id),
                "preview_mode": ws.preview_mode,
                "active_products": Product.objects.filter(workspace=ws, status=Product.Status.APPROVED).count(),
                "networks_connected": AffiliateAccount.objects.filter(
                    workspace=ws, status=AffiliateAccount.Status.CONNECTED
                ).count(),
                "posts_published_today": live_published_qs.filter(
                    published_at__gte=ist_start, published_at__lt=ist_end
                ).count(),
                "live_published_total": live_published_qs.count(),
                "dry_run_simulations_today": dry_run_jobs_qs.filter(
                    updated_at__gte=ist_start, updated_at__lt=ist_end
                ).count(),
                "dry_run_simulations_total": dry_run_jobs_qs.count(),
                "scheduled_posts": ScheduledPost.objects.filter(
                    workspace=ws, status__in=[ScheduledPost.Status.PLANNED, ScheduledPost.Status.READY]
                ).count(),
                "reconciliation_required": AutomationJob.objects.filter(
                    workspace=ws, requires_reconciliation=True
                ).count(),
                "rendered_reels": MediaAsset.objects.filter(
                    workspace=ws, asset_type=MediaAsset.AssetType.VIDEO
                ).count(),
                "failed_jobs": AutomationJob.objects.filter(
                    workspace=ws, status=AutomationJob.Status.FAILED
                ).count(),
                "outbound_link_clicks_local": ClickEvent.objects.filter(workspace=ws).count(),
                "reported_clicks_merchant": (
                    CommissionRecord.objects.filter(workspace=ws).aggregate(t=Sum("reported_clicks"))["t"]
                    if has_merchant_clicks
                    else "Unavailable"
                ),
                "reported_conversions": CommissionRecord.objects.filter(workspace=ws).count(),
                "pending_commissions": str(pending or "0.00"),
                "confirmed_commissions": str(confirmed or "0.00"),
            }
        )


class CommissionViewSet(viewsets.ModelViewSet):
    serializer_class = CommissionRecordSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return CommissionRecord.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).select_related("network").distinct()

    @action(detail=False, methods=["post"], url_path="import-csv")
    def import_csv(self, request):
        ws = Workspace.objects.filter(
            id=request.data.get("workspace"),
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        csv_file = request.FILES.get("file")
        network_slug = request.data.get("network_slug", "custom")
        if not ws or not csv_file:
            return Response({"detail": "workspace and file required."}, status=status.HTTP_400_BAD_REQUEST)
        network, _ = AffiliateNetwork.objects.get_or_create(
            slug=network_slug, defaults={"name": network_slug.title()}
        )
        try:
            result = import_commissions_csv(ws, network, csv_file)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], url_path="export-csv")
    def export_csv(self, request):
        content = export_commissions_csv_safe(self.get_queryset())
        response = HttpResponse(content, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="commissions.csv"'
        return response

    @action(detail=False, methods=["get"], url_path="export-pdf")
    def export_pdf(self, request):
        ws = Workspace.objects.filter(
            memberships__user=request.user, memberships__is_active=True
        ).first()
        if not ws:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        qs = self.get_queryset().filter(workspace=ws)
        summary = {
            "Active Products": Product.objects.filter(workspace=ws, status=Product.Status.APPROVED).count(),
            "Local Outbound Clicks": ClickEvent.objects.filter(workspace=ws).count(),
            "Reported Conversions": qs.count(),
            "Pending Commissions (INR)": str(
                qs.filter(status=CommissionRecord.Status.PENDING).aggregate(t=Sum("commission_amount"))["t"] or "0.00"
            ),
            "Confirmed Commissions (INR)": str(
                qs.filter(status=CommissionRecord.Status.APPROVED).aggregate(t=Sum("commission_amount"))["t"] or "0.00"
            ),
        }
        pdf_bytes = generate_pdf_report(ws, summary)
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        resp["Content-Disposition"] = 'attachment; filename="affiliatepilot-report.pdf"'
        return resp


class NotificationViewSet(viewsets.ModelViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return Notification.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()


def _mask_destination(raw_dest: str) -> str:
    cleaned = (raw_dest or "").strip()
    if not cleaned:
        return ""
    return f"•••{cleaned[-4:]}" if len(cleaned) > 4 else "••••"


class NotificationChannelViewSet(viewsets.ModelViewSet):
    serializer_class = NotificationChannelSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def get_queryset(self):
        qs = NotificationChannel.objects.filter(
            workspace__memberships__user=self.request.user,
            workspace__memberships__is_active=True,
            workspace__memberships__role__in=["admin", "owner"],
        ).distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        channel_type = self.request.query_params.get("channel_type")
        if channel_type:
            qs = qs.filter(channel_type=channel_type)
        return qs.order_by("-is_enabled", "-updated_at")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ws = serializer.validated_data["workspace"]
        channel_type = serializer.validated_data.get("channel_type", NotificationChannel.ChannelType.TELEGRAM)

        if channel_type == NotificationChannel.ChannelType.TELEGRAM:
            with transaction.atomic():
                # Lock workspace row so concurrent saves never create duplicate Telegram channels.
                Workspace.objects.select_for_update().get(id=ws.id)
                existing = (
                    NotificationChannel.objects.filter(
                        workspace=ws,
                        channel_type=NotificationChannel.ChannelType.TELEGRAM,
                    )
                    .order_by("-is_enabled", "-updated_at")
                    .first()
                )
                if existing:
                    update_serializer = self.get_serializer(existing, data=request.data, partial=True)
                    update_serializer.is_valid(raise_exception=True)
                    obj = update_serializer.save()
                    AuditLog.objects.create(
                        workspace=ws,
                        actor=request.user,
                        action="notification.telegram.updated",
                        resource_type="NotificationChannel",
                        resource_id=str(obj.id),
                        summary=(
                            f"Updated Telegram destination ({_mask_destination(obj.destination_id)}), "
                            f"enabled={obj.is_enabled}, report_time={obj.daily_report_time_ist} IST."
                        ),
                    )
                    return Response(update_serializer.data, status=status.HTTP_200_OK)

                obj = serializer.save()
                AuditLog.objects.create(
                    workspace=ws,
                    actor=request.user,
                    action="notification.telegram.configured",
                    resource_type="NotificationChannel",
                    resource_id=str(obj.id),
                    summary=(
                        f"Configured Telegram destination ({_mask_destination(obj.destination_id)}), "
                        f"enabled={obj.is_enabled}, report_time={obj.daily_report_time_ist} IST."
                    ),
                )
                return Response(self.get_serializer(obj).data, status=status.HTTP_201_CREATED)

        obj = serializer.save()
        return Response(self.get_serializer(obj).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        obj = serializer.save()
        if obj.channel_type == NotificationChannel.ChannelType.TELEGRAM:
            AuditLog.objects.create(
                workspace=obj.workspace,
                actor=self.request.user,
                action="notification.telegram.updated",
                resource_type="NotificationChannel",
                resource_id=str(obj.id),
                summary=(
                    f"Updated Telegram destination ({_mask_destination(obj.destination_id)}), "
                    f"enabled={obj.is_enabled}, report_time={obj.daily_report_time_ist} IST."
                ),
            )
