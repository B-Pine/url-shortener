from django.contrib.auth.hashers import Argon2PasswordHasher


class OWASPArgon2PasswordHasher(Argon2PasswordHasher):
    """Argon2id with OWASP's baseline: 19 MiB of memory, 2 iterations, 1 lane.

    Django's defaults are 100 MiB, 2 iterations, 8 lanes. OWASP rates its
    settings as strong enough while using about a fifth of the memory, and
    memory per hash is what a login flood multiplies (Finding 3).

    Same algorithm name ("argon2"), so hashes made with Django's defaults still
    verify (the parameters are stored inside each hash). must_update() sees the
    old parameters, so Django re-hashes with these at the user's next login.
    """

    time_cost = 2
    memory_cost = 19 * 1024  # in KiB
    parallelism = 1
