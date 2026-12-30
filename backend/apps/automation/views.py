from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import IsWorkerOrAdmin, IsWorkspaceMember
from .models import AutomationJob, PublishedPost, PublishingSlot, ScheduledPost
from .queue import claim_next_job, recover_stale_jobs, seed_default_schedule
from .serializers import (
    AutomationJobSerializer,
    PublishedPostSerializer,
    PublishingSlotSerializer,
    ScheduledPostSerializer,
)


class PublishingSlotViewSet(viewsets.ModelViewSet):
    serializer_class = PublishingSlotSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return PublishingSlot.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()

    @action(detail=False, methods=["post"], url_path="seed-default")
    def seed_default(self, request):
        from apps.accounts.models import Workspace

        ws = Workspace.objects.filter(
            id=request.data.get("workspace"),
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not ws:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        slots = seed_default_schedule(ws)
        return Response(PublishingSlotSerializer(slots, many=True).data)


class AutomationJobViewSet(viewsets.ModelViewSet):
    serializer_class = AutomationJobSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return AutomationJob.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        job = self.get_object()
        job.status = AutomationJob.Status.CANCELLED
        job.save(update_fields=["status", "updated_at"])
        return Response(AutomationJobSerializer(job).data)

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        job = self.get_object()
        if job.requires_reconciliation:
            return Response(
                {"detail": "Job requires manual reconciliation before retrying publication."},
                status=status.HTTP_409_CONFLICT,
            )
        job.status = AutomationJob.Status.QUEUED
        job.scheduled_for = timezone.now()
        job.save(update_fields=["status", "scheduled_for", "updated_at"])
        return Response(AutomationJobSerializer(job).data)


class ScheduledPostViewSet(viewsets.ModelViewSet):
    serializer_class = ScheduledPostSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return ScheduledPost.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).select_related("product").distinct()


class PublishedPostViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PublishedPostSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return PublishedPost.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).select_related("product").distinct()


class WorkerTickView(APIView):
    """Protected endpoint invoked by Cloudflare Scheduler Worker or GitHub Actions."""

    permission_classes = [IsWorkerOrAdmin]

    def post(self, request):
        recovered = recover_stale_jobs()
        worker_id = request.data.get("worker_id", "cloudflare-cron")
        claimed = claim_next_job(worker_id=worker_id)
        return Response(
            {
                "recovered_stale_jobs": recovered,
                "claimed_job": AutomationJobSerializer(claimed).data if claimed else None,
            }
        )
