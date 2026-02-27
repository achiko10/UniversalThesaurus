"""
core/urls.py

Versioned URL routing — v1 API + main graph view.
"""

from django.contrib import admin
from django.urls import include, path
from thesaurus import views

# ── API v1 Endpoints ──────────────────────────────────────────────────────────
api_v1_patterns = [
    # Graph
    path("graph/",              views.api_graph,       name="api-graph"),
    path("stats/",              views.api_stats,       name="api-stats"),

    # Search
    path("search/",             views.api_search,      name="api-search"),

    # Node Detail
    path("node/<slug:slug>/",   views.api_node_detail, name="api-node-detail"),

    # Relations (write)
    path("relate/",             views.api_relate_nodes, name="api-relate"),
]

# ── Main URL Patterns ─────────────────────────────────────────────────────────
urlpatterns = [
    # Admin
    path("admin/",              admin.site.urls),

    # Main Graph View
    path("",                    views.index,           name="index"),

    # API v1 namespace
    path("api/v1/",             include((api_v1_patterns, "api"), namespace="api")),
]

# ── URL Reference ─────────────────────────────────────────────────────────────
# GET  /                           -> Knowledge Graph UI
# GET  /api/v1/graph/              -> Full graph JSON
# GET  /api/v1/graph/?level_max=3  -> Filtered graph JSON
# GET  /api/v1/stats/              -> System statistics
# GET  /api/v1/search/?q=AI        -> Full-text search
# GET  /api/v1/node/<slug>/        -> Node detail
# POST /api/v1/relate/             -> Create relation (auth required)
# GET  /admin/                     -> Django Admin