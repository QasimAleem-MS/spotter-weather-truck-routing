from django.urls import include, path, re_path

from routing.spa import spa_index

urlpatterns = [
    path("api/", include("routing.urls")),
    # Everything else is the single-page app (client-side routes included).
    re_path(r"^(?!api/).*$", spa_index),
]
