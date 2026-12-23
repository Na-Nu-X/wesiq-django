import logging

from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.utils.translation import gettext as _

from app.models import Users

logger = logging.getLogger("django.request")

# Function For Check If It Is An Action Request
def isActionRequest(request):
    return request.method == "POST" and bool(request.headers.get("X-Requested-Action"))

# Middleware For Forget A Logged In User Whose Account No Longer Exists
class StaleSessionUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        logged_in_user_id = request.session.get("logged_in_user_id") # Gets The Logged In User ID

        if logged_in_user_id and not Users.objects.filter(id = logged_in_user_id).exists():
            del request.session["logged_in_user_id"] # Deletes The Logged In User ID

        return self.get_response(request)

# Middleware For Keep Page Actions (X-Requested-Action) Answered With JSON
class ActionJsonResponseMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request) # Gets The Response

        if not isActionRequest(request) or "application/json" in response.get("Content-Type", ""):
            return response # Returns The Response

        if not request.session.get("logged_in_user_id"):
            return JsonResponse({
                "success": False,
                "message": _("Zdá sa, že nie ste prihlásený.")
            }, status = 401)

        if response.status_code == 404:
            return JsonResponse({
                "success": False,
                "message": _("Stránka sa nenašla")
            }, status = 404)

        return JsonResponse({
            "success": False,
            "message": _("Niečo sa pokazilo")
        }, status = response.status_code if response.status_code >= 400 else 400)

    def process_exception(self, request, exception):
        if not isActionRequest(request):
            return None

        if isinstance(exception, Http404):
            return JsonResponse({
                "success": False,
                "message": _("Stránka sa nenašla")
            }, status = 404)

        if isinstance(exception, PermissionDenied):
            return JsonResponse({
                "success": False,
                "message": _("Niečo sa pokazilo")
            }, status = 403)

        logger.exception("Unhandled exception in page action %s on %s", request.headers.get("X-Requested-Action"), request.path) # Keeps The Traceback In The Logs

        return JsonResponse({
            "success": False,
            "message": _("Niečo sa pokazilo")
        }, status = 500)