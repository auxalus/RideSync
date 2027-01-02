"""HTTP response caching and logout hardening middleware."""

from django.conf import settings
from django.utils.cache import add_never_cache_headers, patch_vary_headers


class NoCacheAuthMiddleware:
    """Prevent browser and proxy caching or bfcache retention of dynamic views."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        static_url = settings.STATIC_URL or "/static/"
        media_url = settings.MEDIA_URL or "/media/"
        if request.path.startswith(static_url) or request.path.startswith(media_url):
            return response

        add_never_cache_headers(response)
        response.headers.setdefault("Pragma", "no-cache")
        patch_vary_headers(response, ("Cookie",))

        if request.method == "POST" and request.path.rstrip("/") == "/admin/logout":
            response.headers.setdefault("Clear-Site-Data", '"cookies", "storage", "cache"')
        return response
