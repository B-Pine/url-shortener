from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsPremium
from shortener.models import ShortURL
from shortener.serializers import AnalyticsQuerySerializer, URLAnalyticsSerializer
from shortener.services.analytics import get_url_analytics


class URLAnalyticsView(APIView):
    """Premium-only click analytics for one of the user's URLs.

    Anonymous: 401. Free: 403, before any lookup. Premium but not the owner:
    404, because the lookup starts from for_owner(), like the URL API.
    Accepts a short code or a custom alias.
    """

    permission_classes = [IsAuthenticated, IsPremium]

    @extend_schema(
        tags=["analytics"],
        parameters=[AnalyticsQuerySerializer],
        responses=URLAnalyticsSerializer,
    )
    def get(self, request, short_code):
        query = AnalyticsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        url = ShortURL.objects.for_owner(request.user).by_code(short_code)
        if url is None:
            raise Http404
        analytics = get_url_analytics(url, days=query.validated_data["days"])
        return Response(URLAnalyticsSerializer(analytics).data)
