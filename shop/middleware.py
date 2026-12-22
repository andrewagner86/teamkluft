from django.http import HttpResponse

HEALTH_PATH = "/healthz"


class HealthCheckMiddleware:
    """Antwortet auf den Health-Check von Docker, bevor der Host geprüft wird.

    Docker fragt über 127.0.0.1 an, das nicht in ALLOWED_HOSTS steht.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == HEALTH_PATH:
            return HttpResponse("ok", content_type="text/plain")
        return self.get_response(request)
