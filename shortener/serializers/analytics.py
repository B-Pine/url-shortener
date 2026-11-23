from rest_framework import serializers


class AnalyticsQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(min_value=1, max_value=365, default=30)


class DailyClicksSerializer(serializers.Serializer):
    date = serializers.DateField()
    clicks = serializers.IntegerField()


class CountryClicksSerializer(serializers.Serializer):
    country = serializers.CharField()
    clicks = serializers.IntegerField()


class URLAnalyticsSerializer(serializers.Serializer):
    short_code = serializers.CharField()
    days = serializers.IntegerField()
    total_clicks = serializers.IntegerField()
    clicks_in_period = serializers.IntegerField()
    daily = DailyClicksSerializer(many=True)
    by_country = CountryClicksSerializer(many=True)
