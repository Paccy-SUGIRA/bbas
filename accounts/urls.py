
from django.urls import path
from . import views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('explorer/', views.explorer_view, name='explorer'),
    path('manage/', views.admin_manage_view, name='manage'),
    path('analytics/', views.admin_analytics_view, name='analytics'),
    path('explorer/api/users/', views.ExplorerUsersAPI.as_view(), name='explorer_api_users'),
    path('explorer/api/lecturers/', views.ExplorerLecturersAPI.as_view(), name='explorer_api_lecturers'),
    path('dashboard/api/', views.DashboardAPI.as_view(), name='dashboard_api'),
    path('dashboard/metrics/', views.DashboardMetricsAPI.as_view(), name='dashboard_metrics'),
    # ── NEW: real-time live session snapshot (polled every 15 s by templates) ──
    path('dashboard/live/', views.LiveSessionsAPI.as_view(), name='dashboard_live'),
    path('dashboard/schedules/api/', views.AdminSchedulesAPI.as_view(), name='dashboard_schedules_api'),
    path('dashboard/schedules/create/', views.admin_create_schedule, name='dashboard_schedules_create'),
    path('dashboard/schedules/generate/preview/', views.admin_generate_sessions_preview, name='dashboard_schedules_generate_preview'),
    path('dashboard/schedules/generate/run/', views.admin_generate_sessions_run, name='dashboard_schedules_generate_run'),
    path('dashboard/attendance/analytics/', views.AdminAttendanceAnalyticsAPI.as_view(), name='dashboard_attendance_analytics_api'),
    path('dashboard/attendance/export/csv/', views.admin_attendance_export_csv, name='dashboard_attendance_export_csv'),
    path('dashboard/attendance/integrity/', views.integrity_audit_view, name='dashboard_attendance_integrity'),
    path('dashboard/attendance/verify/batch/', views.AttendanceIntegrityBatchAPI.as_view(), name='dashboard_attendance_verify_batch'),
    path('dashboard/attendance/verify/<str:record_id>/', views.AttendanceIntegrityCheckAPI.as_view(), name='dashboard_attendance_verify_record'),
    path('dashboard/export/attendance/pdf/', views.student_attendance_pdf, name='dashboard_attendance_pdf'),
    path('admin/users/', views.AdminUserCreateView.as_view(), name='admin_create_user'),
    path('admin/users/manage/', views.AdminUsersAPI.as_view(), name='admin_users_manage'),
    path('admin/users/manage/<int:user_id>/', views.AdminUsersAPI.as_view(), name='admin_users_detail'),
    path('admin/users/import-csv/', views.AdminUserCsvImportView.as_view(), name='admin_users_import_csv'),
    path('webauthn/register/', views.webauthn_register_view, name='webauthn_register'),
    path('webauthn/register/begin/', views.webauthn_register_begin, name='webauthn_register_begin'),
    path('webauthn/register/complete/', views.webauthn_register_complete, name='webauthn_register_complete'),
    path('webauthn/login/begin/', views.webauthn_login_begin, name='webauthn_login_begin'),
    path('webauthn/login/complete/', views.webauthn_login_complete, name='webauthn_login_complete'),
    path('face/enroll/', views.face_enroll_view, name='face_enroll'),
    path('', views.landing_redirect, name='landing'),
]