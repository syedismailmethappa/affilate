from rest_framework import permissions


ROLE_RANK = {
    "viewer": 1,
    "editor": 2,
    "admin": 3,
    "owner": 4,
}


def get_workspace_role(user, workspace_id):
    """Return member role for user in workspace or None if not a member."""
    if not user or not user.is_authenticated or not workspace_id:
        return None
    from apps.accounts.models import WorkspaceMember

    membership = WorkspaceMember.objects.filter(
        user=user, workspace_id=workspace_id, is_active=True
    ).first()
    return membership.role if membership else None


class IsWorkspaceMember(permissions.BasePermission):
    """Enforce strict workspace isolation for every private resource."""

    required_role = "viewer"

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        workspace_id = (
            view.kwargs.get("workspace_id")
            or request.headers.get("X-Workspace-Id")
            or request.query_params.get("workspace")
            or request.data.get("workspace")
        )
        if not workspace_id:
            return True  # List/create views must filter by request.user memberships
        role = get_workspace_role(request.user, workspace_id)
        if not role:
            return False
        min_rank = ROLE_RANK.get(getattr(view, "required_role", self.required_role), 1)
        return ROLE_RANK.get(role, 0) >= min_rank

    def has_object_permission(self, request, view, obj):
        workspace_id = getattr(obj, "workspace_id", None) or getattr(obj, "id", None)
        role = get_workspace_role(request.user, workspace_id)
        if not role:
            return False
        if request.method in permissions.SAFE_METHODS:
            return True
        min_rank = ROLE_RANK.get(getattr(view, "required_role", "editor"), 2)
        return ROLE_RANK.get(role, 0) >= min_rank


class IsWorkerOrAdmin(permissions.BasePermission):
    """Allow authenticated Cloudflare/GitHub workers via constant-time service token."""

    def has_permission(self, request, view):
        import hmac
        from django.conf import settings

        expected = settings.WORKER_SERVICE_TOKEN
        provided = request.headers.get("X-Worker-Token", "")
        if expected and provided and hmac.compare_digest(expected, provided):
            return True
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)
