from django.contrib.auth.models import AbstractUser
from django.db import models


class CustomUser(AbstractUser):
    """
    Extended user model with role and device fingerprinting support
    """
    ROLE_CHOICES = [
        ('ADMIN', 'Administrator'),
        ('LECTURER', 'Lecturer'),
        ('STUDENT', 'Student'),
    ]
    
    role = models.CharField(
        max_length=10,
        choices=ROLE_CHOICES,
        default='STUDENT',
        help_text="User role in the system"
    )
    
    device_fingerprint = models.TextField(
        blank=True,
        null=True,
        help_text="Browser/device fingerprint for device binding"
    )

    department = models.ForeignKey(
        'attendance.AcademicDepartment',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='users',
        help_text="Department assignment for lecturers and admins"
    )
    
    registered_at = models.DateTimeField(
        auto_now_add=True,
        help_text="Timestamp when user registered"
    )
    
    is_active_account = models.BooleanField(
        default=True,
        help_text="Whether the account is currently active"
    )
    
    class Meta:
        verbose_name = "Custom User"
        verbose_name_plural = "Custom Users"
        ordering = ['-registered_at']
    
    def __str__(self):
        return f"{self.get_full_name()} ({self.role}) - {self.username}"
    
    def get_role_display_short(self):
        """Return shortened role name"""
        return self.role[0]  # A, L, S
