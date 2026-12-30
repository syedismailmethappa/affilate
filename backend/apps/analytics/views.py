from django.db.models import Sum
from django.http import HttpResponse
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Workspace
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

        return Response(
            {
                "workspace": str(ws.id),
                "preview_mode": ws.preview_mode,
                "active_products": Product.objects.filter(workspace=ws, status=Product.Status.APPROVED).count(),
                "networks_connected": AffiliateAccount.objects.filter(
                    workspace=ws, status=AffiliateAccount.Status.CONNECTED
                ).count(),
                "posts_published_today": PublishedPost.objects.filter(workspace=ws).count(),
                "scheduled_posts": ScheduledPost.objects.filter(
                    workspace=ws, status__in=[ScheduledPost.Status.PLANNED, ScheduledPost.Status.READY]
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


class NotificationChannelViewSet(viewsets.ModelViewSet):
    serializer_class = NotificationChannelSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def get_queryset(self):
        return NotificationChannel.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()
