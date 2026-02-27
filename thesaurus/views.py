"""
thesaurus/views.py

სრულად ოპტიმიზებული views.
მხარდაჭერა: Caching, Pagination, REST-style API endpoints, Error Handling.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import cache_page
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.vary import vary_on_headers

from .models import Node, NodeRelation, NodeAuditLog, RelationType

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────
GRAPH_CACHE_TTL = 60 * 30       # 30 წუთი Graph-ისთვის
DETAIL_CACHE_TTL = 60 * 15      # 15 წუთი Detail-ისთვის
SEARCH_CACHE_TTL = 60 * 5       # 5 წუთი ძებნისთვის
DEFAULT_PAGE_SIZE = 50


# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def _serialize_node_for_graph(node: Node) -> dict[str, Any]:
    """
    Node → JSON-serializable dict D3.js-ისთვის.
    მხოლოდ საჭირო ველები — payload მინიმუმამდე.
    """
    return {
        "id": str(node.pk),
        "name": node.name,
        "slug": node.slug,
        "parent": str(node.parent_id) if node.parent_id else None,
        "level": node.level,
        "type": node.node_type,
        "desc": node.definition[:200] if node.definition else "",
        "layer": node.layer_description,
        "rel": [str(r.pk) for r in node.related_nodes.all()],
        "verified": node.is_verified,
    }


def _get_graph_data_cached() -> list[dict]:
    """Graph მონაცემები კეშით. Cache-miss-ზე lazy rebuild."""
    cache_key = "thesaurus:graph_json:v3"
    data = cache.get(cache_key)
    if data is None:
        logger.info("Cache miss: rebuilding graph JSON")
        nodes_qs = Node.objects.all().order_by("tree_id", "lft")
        data = [_serialize_node_for_graph(n) for n in nodes_qs]
        cache.set(cache_key, data, GRAPH_CACHE_TTL)
    return data


# ─────────────────────────────────────────────
# MAIN GRAPH VIEW
# ─────────────────────────────────────────────
@require_GET
def index(request: HttpRequest) -> HttpResponse:
    """
    მთავარი გვერდი — D3.js Knowledge Graph.
    ბაზაზე მხოლოდ 1 query (კეშირებული).
    """
    graph_data = _get_graph_data_cached()
    stats = _get_stats_cached()

    context = {
        "graph_data_json": json.dumps(graph_data, ensure_ascii=False),
        "total_nodes": stats["total_nodes"],
        "total_relations": stats["total_relations"],
        "max_depth": stats["max_depth"],
    }
    return render(request, "thesaurus/index.html", context)


def _get_stats_cached() -> dict[str, Any]:
    cache_key = "thesaurus:stats:v1"
    stats = cache.get(cache_key)
    if stats is None:
        active_qs = Node.objects.all()
        stats = {
            "total_nodes": active_qs.count(),
            "total_relations": NodeRelation.objects.count(),
            "max_depth": active_qs.aggregate(
                max_level=__import__("django.db.models", fromlist=["Max"]).Max("level")
            )["max_level"] or 0,
        }
        cache.set(cache_key, stats, GRAPH_CACHE_TTL)
    return stats


# ─────────────────────────────────────────────
# REST API ENDPOINTS
# ─────────────────────────────────────────────
@require_GET
def api_graph(request: HttpRequest) -> JsonResponse:
    """
    GET /api/graph/
    სრული graph მონაცემები JSON-ში. D3.js client-side-ისთვის.
    Optional: ?level_max=3 — მხოლოდ გარკვეულ სიღრმემდე.
    """
    level_max = request.GET.get("level_max")
    data = _get_graph_data_cached()

    if level_max is not None:
        try:
            lvl = int(level_max)
            data = [n for n in data if n["level"] <= lvl]
        except (ValueError, TypeError):
            return JsonResponse({"error": "level_max must be integer"}, status=400)

    return JsonResponse({"nodes": data, "count": len(data)}, safe=True)


@require_GET
def api_search(request: HttpRequest) -> JsonResponse:
    """
    GET /api/search/?q=<query>&type=<node_type>&page=<n>
    Full-text ძებნა pagination-ით.
    """
    query = request.GET.get("q", "").strip()
    node_type = request.GET.get("type", "")
    page_num = request.GET.get("page", 1)

    if len(query) < 2:
        return JsonResponse({"error": "მინიმუმ 2 სიმბოლო საჭიროა"}, status=400)

    cache_key = f"search:{hashlib.md5(f'{query}:{node_type}:{page_num}'.encode()).hexdigest()}"

    # Local import to avoid circular
    import hashlib
    cache_key = f"search:{hashlib.md5(f'{query}:{node_type}:{page_num}'.encode()).hexdigest()}"
    cached = cache.get(cache_key)
    if cached:
        return JsonResponse(cached)

    qs = Node.objects.search(query).with_counts()
    if node_type:
        qs = qs.filter(node_type=node_type)

    paginator = Paginator(qs, DEFAULT_PAGE_SIZE)
    try:
        page_obj = paginator.page(page_num)
    except (PageNotAnInteger, EmptyPage):
        page_obj = paginator.page(1)

    result = {
        "query": query,
        "count": paginator.count,
        "pages": paginator.num_pages,
        "page": page_obj.number,
        "results": [
            {
                "id": str(n.pk),
                "name": n.name,
                "slug": n.slug,
                "type": n.node_type,
                "level": n.level,
                "desc": n.definition[:150],
                "children_count": n.children_count,  # type: ignore[attr-defined]
                "related_count": n.related_count,     # type: ignore[attr-defined]
            }
            for n in page_obj.object_list
        ],
    }
    cache.set(cache_key, result, SEARCH_CACHE_TTL)
    return JsonResponse(result)


@require_GET
def api_node_detail(request: HttpRequest, slug: str) -> JsonResponse:
    """
    GET /api/node/<slug>/
    სრული ნოდის დეტალები — ancestors, children, relations.
    """
    cache_key = f"node_detail:{slug}"
    cached = cache.get(cache_key)
    if cached:
        return JsonResponse(cached)

    node = get_object_or_404(
        Node.objects.all()
        .select_related("parent", "created_by")
        .prefetch_related("related_nodes", "children"),
        slug=slug,
    )
    node.increment_view()

    ancestors = [
        {"id": str(a.pk), "name": a.name, "slug": a.slug}
        for a in node.get_ancestors(include_self=False)
    ]
    children = [
        {
            "id": str(c.pk),
            "name": c.name,
            "slug": c.slug,
            "type": c.node_type,
            "has_children": c.get_children().exists(),
        }
        for c in node.get_children().active()
    ]
    relations = [
        {
            "id": str(r.pk),
            "name": r.name,
            "slug": r.slug,
            "type": r.node_type,
            "relation_type": NodeRelation.objects.filter(
                source=node, target=r
            ).values_list("relation_type", flat=True).first(),
        }
        for r in node.related_nodes.active()
    ]

    result = {
        "id": str(node.pk),
        "name": node.name,
        "slug": node.slug,
        "type": node.node_type,
        "type_display": node.get_node_type_display(),
        "definition": node.definition,
        "layer": node.layer_description,
        "aliases": node.aliases_list,
        "source": node.source_reference,
        "verified": node.is_verified,
        "level": node.level,
        "full_path": node.full_path,
        "ancestors": ancestors,
        "children": children,
        "children_count": len(children),
        "relations": relations,
        "related_count": len(relations),
        "view_count": node.view_count,
        "created_at": node.created_at.isoformat(),
        "updated_at": node.updated_at.isoformat(),
    }
    cache.set(cache_key, result, DETAIL_CACHE_TTL)
    return JsonResponse(result)


@require_GET
def api_stats(request: HttpRequest) -> JsonResponse:
    """GET /api/stats/ — სისტემის სტატისტიკა."""
    from django.db.models import Max, Avg, Count

    cache_key = "thesaurus:api_stats:v2"
    stats = cache.get(cache_key)
    if stats is None:
        qs = Node.objects.all()
        stats = {
            "total_nodes": qs.count(),
            "total_relations": NodeRelation.objects.count(),
            "nodes_by_type": dict(
                qs.values("node_type").annotate(count=Count("id")).values_list("node_type", "count")
            ),
            "max_depth": qs.aggregate(m=Max("level"))["m"] or 0,
            "avg_related": round(
                qs.annotate(rc=Count("related_nodes")).aggregate(a=Avg("rc"))["a"] or 0, 2
            ),
            "verified_count": qs.filter(is_verified=True).count(),
        }
        cache.set(cache_key, stats, GRAPH_CACHE_TTL)
    return JsonResponse(stats)


# ─────────────────────────────────────────────
# ADMIN / WRITE ENDPOINTS (Login Required)
# ─────────────────────────────────────────────
@login_required
@require_POST
def api_relate_nodes(request: HttpRequest) -> JsonResponse:
    """
    POST /api/relate/
    Body: {"source_slug": "...", "target_slug": "...", "type": "SEM", "strength": 0.8}
    """
    try:
        body = json.loads(request.body)
        source = get_object_or_404(Node.objects.all(), slug=body["source_slug"])
        target = get_object_or_404(Node.objects.all(), slug=body["target_slug"])

        if source == target:
            return JsonResponse({"error": "Source და Target ერთი და იგივეა"}, status=400)

        rel, created = NodeRelation.objects.get_or_create(
            source=source,
            target=target,
            defaults={
                "relation_type": body.get("type", RelationType.RELATED),
                "strength": float(body.get("strength", 1.0)),
                "note": body.get("note", ""),
            },
        )
        Node.objects.invalidate_tree_cache()

        return JsonResponse(
            {
                "created": created,
                "source": source.name,
                "target": target.name,
                "type": rel.relation_type,
                "strength": rel.strength,
            },
            status=201 if created else 200,
        )
    except (KeyError, json.JSONDecodeError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    except Exception as e:
        logger.exception("Error in api_relate_nodes")
        return JsonResponse({"error": "Server error"}, status=500)