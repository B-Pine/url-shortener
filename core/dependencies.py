from django.db import connection
from django_redis import get_redis_connection
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import RedisError

# What a Redis outage looks like: django-redis wraps connection failures in
# ConnectionInterrupted; anything else raised by the redis client is a RedisError.
REDIS_ERRORS = (ConnectionInterrupted, RedisError)


def check_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


def check_redis():
    get_redis_connection("default").ping()
