"""
thesaurus/models.py

სრულად ოპტიმიზებული და სკალირებული თეზეურუსის მოდელი.
მხარდაჭერა: MPTT, Caching, Full-Text Search, Soft Delete, Audit Trail.
"""

from __future__ import annotations

import hashlib
import logging
from typing import TYPE_CHECKING

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from mptt.managers import TreeManager
from mptt.models import MPTTModel, TreeForeignKey
from mptt.querysets import TreeQuerySet

if TYPE_CHECKING:
    from django.db.models import QuerySet

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────
CACHE_TTL_SHORT = 60 * 5        # 5 წუთი
CACHE_TTL_MEDIUM = 60 * 60      # 1 საათი
CACHE_TTL_LONG = 60 * 60 * 24  # 24 საათი

MAX_DEPTH = 10
MAX_RELATED = 50  # ერთი ტერმინის მაქსიმალური კავშირების რაოდენობა


# ─────────────────────────────────────────────
# ENUMS / CHOICES
# ─────────────────────────────────────────────
class NodeType(models.TextChoices):
    ROOT       = "ROOT",    _("ძირი")
    DOMAIN     = "DOMAIN",  _("დარგი")
    CONCEPT    = "CONCEPT", _("კონცეფცია")
    TERM       = "TERM",    _("ტერმინი")
    SYNONYM    = "SYN",     _("სინონიმი")
    ANTONYM    = "ANT",     _("ანტონიმი")


class RelationType(models.TextChoices):
    SEMANTIC   = "SEM",  _("სემანტიკური")
    RELATED    = "REL",  _("მონათესავე")
    CROSS      = "CRS",  _("ჯვარ-კვეთა")
    OPPOSITION = "OPP",  _("დაპირისპირება")


# ─────────────────────────────────────────────
# CUSTOM QUERYSET & MANAGER
# ─────────────────────────────────────────────
class NodeQuerySet(TreeQuerySet):
    """Custom QuerySet — ხშირად გამოყენებული ფილტრები ჯაჭვური გამოძახებებისთვის."""

    def active(self) -> "NodeQuerySet":
        return self.all()

    def roots(self) -> "NodeQuerySet":
        return self.filter(parent__isnull=True)

    def by_domain(self, domain_slug: str) -> "NodeQuerySet":
        return self.filter(
            Q(slug=domain_slug) | Q(parent__slug=domain_slug)
        )

    def with_counts(self) -> "NodeQuerySet":
        return self.annotate(
            children_count=Count("children", distinct=True),
            related_count=Count("related_nodes", distinct=True),
        )

    def optimized(self) -> "NodeQuerySet":
        """სტანდარტული optimized fetch — views-ში გამოსაყენებელი."""
        return (
            self.active()
            .select_related("parent", "created_by")
            .prefetch_related(
                Prefetch(
                    "related_nodes",
                    queryset=NodeManager().get_queryset().active().only(
                        "id", "name", "slug", "node_type"
                    ),
                )
            )
            .order_by("tree_id", "lft")
        )

    def search(self, query: str) -> "NodeQuerySet":
        """სრული ტექსტური ძებნა სახელზე, სლაგსა და განმარტებაზე."""
        return self.filter(
            Q(name__icontains=query)
            | Q(slug__icontains=query)
            | Q(definition__icontains=query)
            | Q(aliases__icontains=query)
        ).distinct()

    def for_graph(self) -> "NodeQuerySet":
        """D3.js graph-ისთვის საჭირო მინიმალური ველები."""
        return self.active().only(
            "id", "name", "slug", "parent_id",
            "node_type", "layer_description", "definition", "level"
        ).prefetch_related(
            Prefetch(
                "related_nodes",
                queryset=NodeManager().get_queryset().only("id"),
            )
        ).order_by("tree_id", "lft")


class NodeManager(TreeManager):
    """Custom Manager — NodeQuerySet-ის ინტეგრაცია TreeManager-თან."""

    def get_queryset(self) -> NodeQuerySet:
        return NodeQuerySet(self.model, using=self._db)

    def active(self) -> NodeQuerySet:
        return self.get_queryset().active()

    def search(self, query: str) -> NodeQuerySet:
        return self.get_queryset().search(query)

    def for_graph(self) -> NodeQuerySet:
        return self.get_queryset().for_graph()

    def get_cached_tree(self) -> list:
        """სრული ხის კეშირებული მიღება."""
        cache_key = "thesaurus:full_tree:v2"
        result = cache.get(cache_key)
        if result is None:
            result = list(self.for_graph())
            cache.set(cache_key, result, CACHE_TTL_MEDIUM)
            logger.debug("Cache miss: full_tree rebuilt")
        return result

    def invalidate_tree_cache(self) -> None:
        cache.delete_many([
            "thesaurus:full_tree:v2",
            "thesaurus:stats:v1",
        ])


# ─────────────────────────────────────────────
# MAIN MODEL
# ─────────────────────────────────────────────
class Node(MPTTModel):
    """
    თეზეურუსის ძირითადი ერთეული.

    იერარქია: MPTTModel (Nested Set Trees)
    კავშირები: ManyToMany -> NodeRelation through model
    სკალირება: Custom Manager + QuerySet + Caching
    """

    # ── ძირითადი ველები ──────────────────────
    name = models.CharField(
        max_length=255,
        db_index=True,
        verbose_name=_("ტერმინი/სიტყვა"),
    )
    slug = models.SlugField(
        max_length=300,
        unique=True,
        db_index=True,
        blank=True,
        default="",
        verbose_name=_("URL სლაგი"),
    )
    node_type = models.CharField(
        max_length=10,
        choices=NodeType.choices,
        default=NodeType.TERM,
        db_index=True,
        verbose_name=_("ტერმინის ტიპი"),
    )

    # ── იერარქია ─────────────────────────────
    parent = TreeForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
        db_index=True,
        verbose_name=_("მშობელი"),
    )

    # ── კავშირები (Through Model) ─────────────
    related_nodes = models.ManyToManyField(
        "self",
        through="NodeRelation",
        through_fields=("source", "target"),
        symmetrical=False,
        blank=True,
        verbose_name=_("დაკავშირებული ტერმინები"),
    )

    # ── კონტენტი ─────────────────────────────
    definition = models.TextField(
        blank=True,
        verbose_name=_("განმარტება"),
    )
    layer_description = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("ფენა (L0–L9)"),
    )
    aliases = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_("მეტსახელები (comma-separated)"),
        help_text=_("მაგ: AI, ხელოვნური გონება, Artificial Intelligence"),
    )
    source_reference = models.URLField(
        blank=True,
        verbose_name=_("წყარო (URL)"),
    )

    # ── სტატუსი ──────────────────────────────
    is_active = models.BooleanField(default=True, db_index=True, verbose_name=_("აქტიური"))
    is_verified = models.BooleanField(default=False, verbose_name=_("ვერიფიცირებული"))
    deleted_at = models.DateTimeField(null=True, blank=True, verbose_name=_("წაშლის დრო"))

    # ── ავტო-ველები ──────────────────────────
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_nodes",
        verbose_name=_("შემქმნელი"),
    )

    # ── სტატისტიკა (denormalized for performance) ──
    view_count = models.PositiveIntegerField(default=0, editable=False)
    search_rank = models.FloatField(default=0.0, editable=False, db_index=True)

    # ── Manager ──────────────────────────────
    objects: NodeManager = NodeManager()

    # ── MPTT Config ──────────────────────────
    class MPTTMeta:
        order_insertion_by = ["name"]

    class Meta:
        verbose_name = _("თეზეურუსის ერთეული")
        verbose_name_plural = _("თეზეურუსის ერთეულები")
        indexes = [
            models.Index(fields=["name", "is_active"], name="idx_node_name_active"),
            models.Index(fields=["node_type", "is_active"], name="idx_node_type_active"),
            models.Index(fields=["tree_id", "lft", "rght"], name="idx_mptt_tree"),
            models.Index(fields=["-created_at"], name="idx_node_created_desc"),
            models.Index(fields=["-search_rank"], name="idx_node_rank"),
        ]
        ordering = ["tree_id", "lft"]

    # ─────────────────────────────────────────
    # VALIDATION
    # ─────────────────────────────────────────
    def clean(self) -> None:
        super().clean()
        if self.parent and self.parent.level >= MAX_DEPTH:
            raise ValidationError(
                _("მაქსიმალური სიღრმე %(max)d დონეა.") % {"max": MAX_DEPTH}
            )
        if self.parent_id and self.pk and self.parent_id == self.pk:
            raise ValidationError(_("ტერმინი საკუთარი თავის მშობელი ვერ იქნება."))

    # ─────────────────────────────────────────
    # SLUG GENERATION
    # ─────────────────────────────────────────
    @staticmethod
    def _generate_unique_slug(name: str, instance_pk=None) -> str:
        """
        Unique slug გენერაცია hash-ის საფუძველზე.
        DB-ზე loop-ის ნაცვლად — deterministic + fast.
        """
        base = slugify(name) or "node"
        if not Node.objects.filter(slug=base).exclude(pk=instance_pk).exists():
            return base
        # hash-based suffix — O(1) collision resolution
        suffix = hashlib.md5(f"{name}-{timezone.now().isoformat()}".encode()).hexdigest()[:8]
        return f"{base}-{suffix}"

    # ─────────────────────────────────────────
    # LIFECYCLE HOOKS
    # ─────────────────────────────────────────
    def save(self, *args, **kwargs) -> None:
        if not self.slug:
            self.slug = self._generate_unique_slug(self.name, self.pk)
        self.full_clean()
        super().save(*args, **kwargs)
        # კეშის ინვალიდაცია
        self.__class__.objects.invalidate_tree_cache()

    def delete(self, using=None, keep_parents=False):  # type: ignore[override]
        """Soft delete — ბაზიდან არ ამოვშლით, მხოლოდ ვნიშნავთ."""
        self.deleted_at = timezone.now()
        self.is_active = False
        self.save(update_fields=["deleted_at", "is_active", "updated_at"])
        self.__class__.objects.invalidate_tree_cache()

    def hard_delete(self) -> None:
        """სრული წაშლა — admin-only."""
        super().delete()

    # ─────────────────────────────────────────
    # PROPERTIES & HELPERS
    # ─────────────────────────────────────────
    @property
    def full_path(self) -> str:
        """ნოდის სრული იერარქიული გზა. კეშირებული."""
        cache_key = f"node:{self.pk}:full_path"
        result = cache.get(cache_key)
        if result is None:
            result = " > ".join(
                self.get_ancestors(include_self=True).values_list("name", flat=True)
            )
            cache.set(cache_key, result, CACHE_TTL_MEDIUM)
        return result

    @property
    def aliases_list(self) -> list[str]:
        """მეტსახელების სია."""
        return [a.strip() for a in self.aliases.split(",") if a.strip()]

    @property
    def related_count(self) -> int:
        cache_key = f"node:{self.pk}:related_count"
        result = cache.get(cache_key)
        if result is None:
            result = self.related_nodes.filter(is_active=True).count()
            cache.set(cache_key, result, CACHE_TTL_SHORT)
        return result

    def increment_view(self) -> None:
        """View counter — atomic increment."""
        Node.objects.filter(pk=self.pk).update(view_count=models.F("view_count") + 1)

    def get_related_by_type(self, relation_type: str) -> "QuerySet":
        return Node.objects.filter(
            incoming_relations__source=self,
            incoming_relations__relation_type=relation_type,
        )

    def __str__(self) -> str:
        return f"{self.name} [{self.get_node_type_display()}]"

    def __repr__(self) -> str:
        return f"<Node pk={self.pk} slug='{self.slug}' level={self.level}>"


# ─────────────────────────────────────────────
# THROUGH MODEL — კავშირების ტიპიზაცია
# ─────────────────────────────────────────────
class NodeRelation(models.Model):
    """
    ManyToMany Through Model.
    ყოველ კავშირს აქვს ტიპი, სიძლიერე და კონტექსტი.
    """

    source = models.ForeignKey(
        Node,
        on_delete=models.CASCADE,
        related_name="outgoing_relations",
        verbose_name=_("წყარო"),
    )
    target = models.ForeignKey(
        Node,
        on_delete=models.CASCADE,
        related_name="incoming_relations",
        verbose_name=_("სამიზნე"),
    )
    relation_type = models.CharField(
        max_length=10,
        choices=RelationType.choices,
        default=RelationType.RELATED,
        db_index=True,
        verbose_name=_("კავშირის ტიპი"),
    )
    strength = models.FloatField(
        default=1.0,
        verbose_name=_("კავშირის სიძლიერე (0.0–1.0)"),
    )
    note = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("შენიშვნა"),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("source", "target")
        verbose_name = _("ტერმინთა კავშირი")
        verbose_name_plural = _("ტერმინთა კავშირები")
        indexes = [
            models.Index(fields=["source", "relation_type"], name="idx_rel_source_type"),
            models.Index(fields=["target", "relation_type"], name="idx_rel_target_type"),
        ]

    def clean(self) -> None:
        if self.source_id == self.target_id:
            raise ValidationError(_("ტერმინი საკუთარ თავს ვერ დაუკავშირდება."))
        if not (0.0 <= self.strength <= 1.0):
            raise ValidationError(_("სიძლიერე უნდა იყოს 0.0-დან 1.0-მდე."))

    def __str__(self) -> str:
        return f"{self.source} —[{self.relation_type}]→ {self.target}"


# ─────────────────────────────────────────────
# AUDIT LOG MODEL
# ─────────────────────────────────────────────
class NodeAuditLog(models.Model):
    """ყველა ცვლილების ავტომატური ჩაწერა."""

    ACTION_CREATE = "CREATE"
    ACTION_UPDATE = "UPDATE"
    ACTION_DELETE = "DELETE"
    ACTION_CHOICES = [
        (ACTION_CREATE, _("შექმნა")),
        (ACTION_UPDATE, _("განახლება")),
        (ACTION_DELETE, _("წაშლა")),
    ]

    node = models.ForeignKey(
        Node,
        on_delete=models.SET_NULL,
        null=True,
        related_name="audit_logs",
    )
    action = models.CharField(max_length=10, choices=ACTION_CHOICES, db_index=True)
    actor = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="node_audit_logs",
    )
    diff = models.JSONField(default=dict, verbose_name=_("ცვლილებები"))
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-timestamp"]
        verbose_name = _("ოდიტის ჩანაწერი")
        verbose_name_plural = _("ოდიტის ჩანაწერები")
        indexes = [
            models.Index(fields=["node", "action"], name="idx_audit_node_action"),
        ]

    def __str__(self) -> str:
        return f"[{self.action}] Node#{self.node_id} @ {self.timestamp:%Y-%m-%d %H:%M}"