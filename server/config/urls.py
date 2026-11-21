from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.console.urls")),
    path("api/gateway/v1/", include("apps.gateway_api.urls")),
]
