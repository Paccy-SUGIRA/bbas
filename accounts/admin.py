from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import CustomUser


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
	list_display = ('username', 'email', 'role', 'is_active_account', 'registered_at')
	list_filter = ('role', 'is_active_account')
	search_fields = ('username', 'email')
	ordering = ('-registered_at',)

