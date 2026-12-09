from django.http import JsonResponse


def error_response(status_code, message, errors=None):
    """Same error envelope as the main app: {status_code, message, errors}."""
    return JsonResponse(
        {"status_code": status_code, "message": message, "errors": errors or {}},
        status=status_code,
    )
