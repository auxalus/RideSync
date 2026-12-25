from .models import Notification


def ridesync_shell_context(request):
    """Provide global shell notifications and active counts to all authenticated templates."""
    if not request.user.is_authenticated:
        return {
            "shell_notifications": [],
            "unread_notifications_count": 0,
        }
    recent = list(
        Notification.objects.filter(user=request.user).order_by("-created_at")[:8]
    )
    unread_count = Notification.objects.filter(user=request.user, is_read=False).count()
    return {
        "shell_notifications": recent,
        "unread_notifications_count": unread_count,
    }
