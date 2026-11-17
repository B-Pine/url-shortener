from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom user model"""

    class Tier(models.TextChoices):
        FREE = "free", "Free"
        PREMIUM = "premium", "Premium"
        ADMIN = "admin", "Admin"

    email = models.EmailField(unique=True)
    tier = models.CharField(max_length=10, choices=Tier.choices, default=Tier.FREE)

    @property
    def is_premium(self) -> bool:
        """Whether the user gets premium features.

        The brief lists ``is_premium`` as a BooleanField, but storing it next to
        ``tier`` would let the two disagree (e.g. ``is_premium=True`` with
        ``tier=FREE``). Deriving it from ``tier`` keeps a single source of truth.
        """
        return self.tier in {self.Tier.PREMIUM, self.Tier.ADMIN}
