from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import CustomUser, WebAuthnCredential, FaceProfile


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'role', 'is_active_account', 'registered_at')
    list_filter = ('role', 'is_active_account')
    search_fields = ('username', 'email')
    ordering = ('-registered_at',)
    fieldsets = UserAdmin.fieldsets + (
        ('Role & Department', {'fields': ('role', 'department', 'device_fingerprint')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Role & Department', {'fields': ('role', 'department', 'device_fingerprint')}),
    )


@admin.register(WebAuthnCredential)
class WebAuthnCredentialAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('name', 'user__username')
    ordering = ('-created_at',)


@admin.register(FaceProfile)
class FaceProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'created_at')
    search_fields = ('user__username',)
    ordering = ('-created_at',)

