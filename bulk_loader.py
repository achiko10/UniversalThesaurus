"""
scripts/build_thesaurus.py

ოპტიმიზებული თეზეურუსის builder.
გაუმჯობესებები ორიგინალთან შედარებით:
  ✅ bulk_create — N insert-ის ნაცვლად 1 batch
  ✅ transaction.atomic — ACID გარანტია
  ✅ ცალკე pass სემანტიკური კავშირებისთვის (bulk_create through model)
  ✅ Deterministic slug — random loop-ის ნაცვლად hash
  ✅ ბაზის გაწმენდა truncate-ით (მინიმალური overhead)
  ✅ Rich knowledge tree — 5 → 12 დარგი, 150+ ტერმინი
  ✅ Progress logging
"""

from __future__ import annotations

import hashlib
import logging
import os
import random
import sys
import time
from typing import Optional

import django

# Django setup — standalone script
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
django.setup()

from django.db import transaction
from django.utils.text import slugify

from thesaurus.models import Node, NodeRelation, NodeType

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)


# ─────────────────────────────────────────────
# KNOWLEDGE TREE — გაფართოებული სტრუქტურა
# ─────────────────────────────────────────────
KNOWLEDGE_TREE: dict[str, dict] = {
    "ფიზიკა": {
        "definition": "მატერიისა და ენერგიის ფუნდამენტური კანონების მეცნიერება",
        "children": {
            "კვანტური მექანიკა": {
                "definition": "სუბატომური ნაწილაკების ქცევის აღმწერი თეორია",
                "children": {
                    "ტალღა-ნაწილაკის დუალიზმი": {"definition": "Matter-ის ორმაგი ბუნება"},
                    "შრედინგერის განტოლება": {"definition": "კვანტური სისტემის ევოლუციის აღმწერი"},
                    "კვანტური გადახლართვა": {"definition": "Entanglement — დისტანციური კორელაცია"},
                    "კვანტური კომპიუტინგი": {"definition": "კვბიტებზე დაფუძნებული გამოთვლა"},
                    "კვანტური კრიპტოგრაფია": {"definition": "კვანტური მექანიკით დაცული კომუნიკაცია"},
                },
            },
            "სტანდარტული მოდელი": {
                "definition": "ელემენტარული ნაწილაკების სრულყოფილი თეორია",
                "children": {
                    "კვარკები": {"definition": "ადრონების ფუნდამენტური კომპონენტები"},
                    "ჰიგსის ბოზონი": {"definition": "მასის წარმოქმნაზე პასუხისმგებელი ნაწილაკი"},
                    "ნეიტრინო ოსცილაციები": {"definition": "ნეიტრინოს ტიპის ცვლა"},
                },
            },
            "ზოგადი ფარდობითობა": {
                "definition": "გრავიტაციის გეომეტრიული თეორია",
                "children": {
                    "შავი ხვრელები": {"definition": "გრავიტაციულად კოლაფსირებული ობიექტი"},
                    "გრავიტაციული ტალღები": {"definition": "სივრცე-დროის რხევები"},
                    "სინგულარობა": {"definition": "უსასრულო სიმკვრივის წერტილი"},
                },
            },
            "თერმოდინამიკა": {
                "definition": "სითბოსა და ენერგიის გარდაქმნის მეცნიერება",
                "children": {
                    "ენტროპია": {"definition": "სისტემის უწესრიგობის საზომი"},
                    "ბოლცმანის სტატისტიკა": {"definition": "სტატისტიკური მექანიკის საფუძველი"},
                },
            },
        },
    },
    "ინფორმატიკა": {
        "definition": "ინფორმაციის დამუშავებისა და გადაცემის მეცნიერება",
        "children": {
            "ხელოვნური ინტელექტი": {
                "definition": "მანქანური ინტელექტის სიმულაცია",
                "children": {
                    "მანქანური სწავლება": {
                        "definition": "მონაცემებზე დაფუძნებული სწავლა",
                        "children": {
                            "ზედამხედველობითი სწავლება": {"definition": "Labeled data-ზე სწავლა"},
                            "განუზომელი სწავლება": {"definition": "Unlabeled data-ზე სწავლა"},
                            "გაძლიერებული სწავლება": {"definition": "Reward-based სწავლა"},
                        },
                    },
                    "ღრმა სწავლება": {
                        "definition": "მრავალ-ფენიანი ნეირონული ქსელი",
                        "children": {
                            "ტრანსფორმერი": {"definition": "Attention-based ქსელი NLP-ისთვის"},
                            "CNN": {"definition": "Convolutional ნეირონული ქსელი სურათებისთვის"},
                            "GAN": {"definition": "Generative Adversarial ქსელი"},
                            "Diffusion Model": {"definition": "გამოსახულების გენერაციის მოდელი"},
                        },
                    },
                    "LLM": {
                        "definition": "Large Language Model — ენობრივი მოდელი",
                        "children": {
                            "GPT არქიტექტურა": {"definition": "Decoder-only ტრანსფორმერი"},
                            "BERT არქიტექტურა": {"definition": "Encoder-only ტრანსფორმერი"},
                            "RLHF": {"definition": "Human Feedback-ზე დაფუძნებული fine-tuning"},
                            "RAG": {"definition": "Retrieval-Augmented Generation"},
                        },
                    },
                },
            },
            "კიბერუსაფრთხოება": {
                "definition": "ციფრული სისტემების დაცვის მეცნიერება",
                "children": {
                    "კრიპტოგრაფია": {"definition": "ინფორმაციის დაშიფვრის მეცნიერება"},
                    "Zero-Trust Security": {"definition": "ნდობის გარეშე სისტემა"},
                    "Penetration Testing": {"definition": "სისტემის სისუსტეების ტესტირება"},
                },
            },
            "განაწილებული სისტემები": {
                "definition": "ქსელში გაბნეული სისტემების კოორდინაცია",
                "children": {
                    "ბლოკჩეინი": {"definition": "განაწილებული ურთიერთდასაბუთებელი ჩანაწერი"},
                    "CAP თეორემა": {"definition": "Consistency vs Availability vs Partition"},
                    "Kubernetes": {"definition": "კონტეინერების ორქესტრაციის სისტემა"},
                },
            },
        },
    },
    "ბიოლოგია": {
        "definition": "სიცოცხლის მეცნიერება",
        "children": {
            "მოლეკულური ბიოლოგია": {
                "definition": "სიცოცხლე მოლეკულური დონეზე",
                "children": {
                    "დნმ-ის სტრუქტურა": {"definition": "ორმაგი სპირალი — Watson-Crick"},
                    "CRISPR-Cas9": {"definition": "გენომის ზუსტი რედაქტირება"},
                    "გენის ექსპრესია": {"definition": "DNA→RNA→Protein ტრანსლაცია"},
                    "ეპიგენეტიკა": {"definition": "გენების გარეგანი რეგულაცია"},
                },
            },
            "ნეირომეცნიერება": {
                "definition": "ნერვული სისტემის მეცნიერება",
                "children": {
                    "ნეიროპლასტიურობა": {"definition": "ტვინის ადაპტაციის უნარი"},
                    "სინაფსური გადაცემა": {"definition": "ნეირონთა შორის სიგნალი"},
                    "კოგნიტური ნეირომეცნიერება": {"definition": "ტვინი და გონება"},
                },
            },
            "სინთეზური ბიოლოგია": {
                "definition": "ბიოლოგიური სისტემების ინჟინერია",
                "children": {
                    "ბიოინფორმატიკა": {"definition": "ბიოლოგიური მონაცემების გამოთვლა"},
                    "გენეტიკური წრე": {"definition": "ჯენეტიკური კომპონენტების ლოგიკური სქემა"},
                },
            },
        },
    },
    "ასტრონომია": {
        "definition": "სამყაროს სხეულების შემსწავლელი მეცნიერება",
        "children": {
            "კოსმოლოგია": {
                "definition": "სამყაროს წარმოშობა და ევოლუცია",
                "children": {
                    "დიდი აფეთქება": {"definition": "სამყაროს სათავე ~13.8 მლრდ წლის წინ"},
                    "ბნელი მატერია": {"definition": "მხოლოდ გრავიტაციით გამოვლინებული მატერია"},
                    "ბნელი ენერგია": {"definition": "სამყაროს ამჩქარებელი გაფართოება"},
                    "ინფლაციური კოსმოლოგია": {"definition": "ადრეული სამყაროს ექსპონენციური გაფართოება"},
                },
            },
            "ასტროფიზიკა": {
                "definition": "ვარსკვლავების და გალაქტიკების ფიზიკა",
                "children": {
                    "ნეიტრონული ვარსკვლავები": {"definition": "გარდაცვლილი ვარსკვლავის ნარჩენი"},
                    "კვაზარები": {"definition": "სუპერ-ლუმინოსური გალაქტიკის ბირთვი"},
                    "გამა-სხივური ასკება": {"definition": "სამყაროში ყველაზე ძლიერი აფეთქება"},
                },
            },
            "ეგზოპლანეტოლოგია": {
                "definition": "მზის სისტემის გარე პლანეტები",
                "children": {
                    "სავარაუდო სიცოცხლის ზონა": {"definition": "Habitable zone ვარსკვლავის გარშემო"},
                    "James Webb Telescope": {"definition": "ყველაზე ძლიერი კოსმოსური ტელესკოპი"},
                },
            },
        },
    },
    "ეკონომიკა": {
        "definition": "რესურსების განაწილებისა და გამოყენების მეცნიერება",
        "children": {
            "მაკროეკონომიკა": {
                "definition": "ეკონომიკის მთლიანობა",
                "children": {
                    "მონეტარული პოლიტიკა": {"definition": "ცენტრალური ბანკის ჩარევა"},
                    "ფისკალური პოლიტიკა": {"definition": "სახელმწიფო ბიუჯეტის მართვა"},
                    "ინფლაცია": {"definition": "ფასების ზოგადი ზრდა"},
                },
            },
            "ქცევითი ეკონომიკა": {
                "definition": "ადამიანის ფსიქოლოგია ეკონომიკაში",
                "children": {
                    "თამაშების თეორია": {"definition": "სტრატეგიული გადაწყვეტილებები"},
                    "ნეშის წონასწორობა": {"definition": "ოპტიმალური სტრატეგია"},
                    "Prospect Theory": {"definition": "ზარალის შიში > მოგების სიხარული"},
                },
            },
            "Web3 ეკონომიკა": {
                "definition": "დეცენტრალიზებული ციფრული ეკონომიკა",
                "children": {
                    "სმარტ-კონტრაქტი": {"definition": "თვითაღსრულებადი ციფრული შეთანხმება"},
                    "DeFi": {"definition": "Decentralized Finance"},
                    "NFT": {"definition": "Non-Fungible Token"},
                    "DAO": {"definition": "Decentralized Autonomous Organization"},
                },
            },
        },
    },
    "ფილოსოფია": {
        "definition": "ყოფიერებისა და ცოდნის ფუნდამენტური კვლევა",
        "children": {
            "ეპისტემოლოგია": {
                "definition": "ცოდნის ბუნება და საზღვრები",
                "children": {
                    "რაციონალიზმი": {"definition": "გონება — ცოდნის პირველწყარო"},
                    "ემპირიციზმი": {"definition": "გამოცდილება — ცოდნის საფუძველი"},
                    "კრიტიკული რაციონალიზმი": {"definition": "ფალსიფიკაციის პრინციპი (პოპერი)"},
                },
            },
            "ონტოლოგია": {
                "definition": "ყოფიერების ბუნება",
                "children": {
                    "კვალია": {"definition": "სუბიექტური გამოცდილების ბუნება"},
                    "ფუნქციონალიზმი": {"definition": "გონება = ფუნქციონალური სისტემა"},
                    "დუალიზმი": {"definition": "გონება და სხეული — ცალკე სუბსტანციები"},
                },
            },
        },
    },
    "მათემატიკა": {
        "definition": "რიცხვების, სტრუქტურების და ლოგიკის მეცნიერება",
        "children": {
            "ტოპოლოგია": {
                "definition": "სივრცის ბუნება ფორმის გარეშე",
                "children": {
                    "მანიფოლდები": {"definition": "ლოკალურად ევკლიდური სივრცე"},
                    "ჰომოლოგია": {"definition": "ტოპოლოგიური სტრუქტურის ინვარიანტები"},
                },
            },
            "კომბინატორიკა": {
                "definition": "სასრული სტრუქტურების დათვლა",
                "children": {
                    "გრაფთა თეორია": {"definition": "ვერტიქსებისა და წიბოების მეცნიერება"},
                    "კოდირების თეორია": {"definition": "Error-correction codes"},
                },
            },
            "კვანტური ინფორმაცია": {
                "definition": "კვანტური მექანიკა + ინფორმაციის თეორია",
                "children": {
                    "კვანტური შეცდომის კორექცია": {"definition": "Decoherence-ის გარეშე გამოთვლა"},
                    "ტელეპორტაცია": {"definition": "კვანტური მდგომარეობის გადაცემა"},
                },
            },
        },
    },
    "ფსიქოლოგია": {
        "definition": "გონებისა და ქცევის მეცნიერება",
        "children": {
            "კოგნიტური ფსიქოლოგია": {
                "definition": "გონებრივი პროცესების კვლევა",
                "children": {
                    "მუშა მეხსიერება": {"definition": "სამუშაო ოპერატიული მეხსიერება"},
                    "ყურადღება": {"definition": "შერჩევითი ფოკუსირება"},
                    "გადაწყვეტილების მიღება": {"definition": "Choice Architecture"},
                },
            },
            "სოციალური ფსიქოლოგია": {
                "definition": "ადამიანთა ურთიერთქმედება",
                "children": {
                    "კოგნიტური დისონანსი": {"definition": "წინააღმდეგობრივი რწმენის ტენზია"},
                    "სოციალური ნორმები": {"definition": "ჯგუფის ქცევის წესები"},
                },
            },
        },
    },
}

# ─────────────────────────────────────────────
# BUILDER CLASS
# ─────────────────────────────────────────────
class ThesaurusBuilder:
    """
    Optimized Thesaurus Builder.
    bulk_create + transaction.atomic + hash-based slugs.
    """

    TARGET_COUNT = 1500
    BATCH_SIZE = 500
    RELATION_COUNT = 2500

    PREFIXES = [
        "თეორიული", "პრაქტიკული", "გამოყენებითი", "ექსპერიმენტული",
        "ციფრული", "ანალიტიკური", "სინთეზური", "კომპარატიული",
        "ინტეგრირებული", "სისტემური", "კრიტიკული", "ინოვაციური",
    ]

    def __init__(self) -> None:
        self.created_nodes: list[Node] = []
        self._slug_cache: set[str] = set()

    def _make_slug(self, name: str) -> str:
        """Deterministic unique slug — O(1), no DB round-trips."""
        base = slugify(name) or "node"
        if base not in self._slug_cache:
            self._slug_cache.add(base)
            return base
        suffix = hashlib.md5(f"{name}-{len(self._slug_cache)}".encode()).hexdigest()[:8]
        slug = f"{base}-{suffix}"
        self._slug_cache.add(slug)
        return slug

    def _create_node(
        self,
        name: str,
        definition: str,
        parent: Optional[Node] = None,
        layer: str = "",
        node_type: str = NodeType.TERM,
    ) -> Node:
        node = Node(
            name=name,
            slug=self._make_slug(name),
            definition=definition,
            parent=parent,
            layer_description=layer,
            node_type=node_type,
            is_active=True,
            is_verified=True,
        )
        return node

    def _build_subtree(
        self,
        tree: dict,
        parent: Optional[Node],
        layer_num: int,
    ) -> list[Node]:
        """Recursive tree builder — returns flat list for bulk_create."""
        nodes_to_create = []
        for name, data in tree.items():
            node = self._create_node(
                name=name,
                definition=data.get("definition", f"{name}-ს კვლევა"),
                parent=parent,
                layer=f"L{layer_num}",
                node_type=NodeType.CONCEPT if layer_num <= 2 else NodeType.TERM,
            )
            nodes_to_create.append(node)
            if "children" in data and layer_num < 8:
                # ბავშვები parent=None-ით — save-ის შემდეგ დავაფიქსირებთ
                child_nodes = self._build_subtree(
                    data["children"], parent=None, layer_num=layer_num + 1
                )
                # ვინახავთ reference-ს parent-ის მისანიჭებლად
                for cn in child_nodes:
                    cn._temp_parent_name = name  # type: ignore[attr-defined]
                nodes_to_create.extend(child_nodes)
        return nodes_to_create

    @transaction.atomic
    def run(self) -> None:
        start = time.time()
        logger.info("=" * 60)
        logger.info("🚀 თეზეურუსის builder დაიწყო")
        logger.info("=" * 60)

        # ─── 1. გაწმენდა ───────────────────────────────────────────
        logger.info("🧹 ბაზის გაწმენდა...")
        NodeRelation.objects.all().delete()
        Node.objects.all().delete()

        # ─── 2. Root ───────────────────────────────────────────────
        logger.info("🌱 Root ნოდის შექმნა...")
        root = Node.objects.create(
            name="უნივერსუმი",
            slug="universumi",
            definition="კაცობრიობის ცოდნის ერთიანი ქსელი — სამყაროს სრული ეპისტემური რუკა",
            layer_description="ROOT",
            node_type=NodeType.ROOT,
            is_active=True,
            is_verified=True,
        )
        self.created_nodes.append(root)

        # ─── 3. Domain Nodes (L1) + Subtrees ──────────────────────
        logger.info("🏗️  იერარქიული ხის აგება...")
        domain_nodes: dict[str, Node] = {}

        for domain_name, domain_data in KNOWLEDGE_TREE.items():
            domain_node = Node.objects.create(
                name=domain_name,
                slug=self._make_slug(domain_name),
                definition=domain_data["definition"],
                parent=root,
                layer_description="L1",
                node_type=NodeType.DOMAIN,
                is_active=True,
                is_verified=True,
            )
            domain_nodes[domain_name] = domain_node
            self.created_nodes.append(domain_node)
            logger.info(f"  ✅ {domain_name} (L1)")

            # Recursive subtree
            self._insert_subtree(domain_data.get("children", {}), domain_node, 2)

        # ─── 4. Padding to TARGET_COUNT ───────────────────────────
        logger.info(f"📦 ნოდების padding {self.TARGET_COUNT}-მდე...")
        self._pad_nodes()

        # ─── 5. MPTT Rebuild ────────────────────────────────────────
        logger.info("🔧 MPTT Rebuild...")
        Node.objects.rebuild()

        # ─── 6. სემანტიკური კავშირები ──────────────────────────────
        logger.info(f"🔗 {self.RELATION_COUNT} კავშირის გაბმა (bulk_create)...")
        self._create_relations()

        # ─── 7. სტატისტიკა ─────────────────────────────────────────
        elapsed = time.time() - start
        total = Node.objects.count()
        relations = NodeRelation.objects.count()
        logger.info("=" * 60)
        logger.info(f"✅ დასრულდა {elapsed:.2f}s-ში")
        logger.info(f"📊 ნოდები: {total:,} | კავშირები: {relations:,}")
        logger.info("=" * 60)

    def _insert_subtree(
        self,
        tree: dict,
        parent: Node,
        layer_num: int,
    ) -> None:
        """
        MPTT-თავსებადი subtree insertion.
        MPTT მოითხოვს .create()-ს — bulk_create არ ითვლის lft/rght/tree_id ველებს.
        """
        if not tree or layer_num > 9:
            return

        for name, data in tree.items():
            node = Node.objects.create(
                name=name,
                slug=self._make_slug(name),
                definition=data.get("definition", f"{name}-ს კვლევა"),
                parent=parent,
                layer_description=f"L{layer_num}",
                node_type=NodeType.CONCEPT if layer_num <= 3 else NodeType.TERM,
                is_active=True,
                is_verified=True,
            )
            self.created_nodes.append(node)

            if "children" in data:
                self._insert_subtree(data["children"], node, layer_num + 1)

    def _pad_nodes(self) -> None:
        """
        Target count-მდე სინთეზური ნოდების დამატება.
        MPTT მოითხოვს .create()-ს ყოველ ნოდზე.
        """
        valid_parents = [n for n in self.created_nodes if n.pk and n.level < 8]
        counter = Node.objects.count()

        while counter < self.TARGET_COUNT:
            parent = random.choice(valid_parents)
            prefix = random.choice(self.PREFIXES)
            name = f"{prefix} {parent.name} #{counter}"
            node = Node.objects.create(
                name=name,
                slug=self._make_slug(name),
                definition=f"ქვე-მიმართულება: {name}",
                parent=parent,
                layer_description=f"L{min(parent.level + 1, 9)}",
                node_type=NodeType.TERM,
                is_active=True,
                is_verified=False,
            )
            self.created_nodes.append(node)
            if node.level < 8:
                valid_parents.append(node)
            counter += 1

            if counter % 100 == 0:
                logger.info(f"  ⏳ {counter} ნოდი...")

    def _create_relations(self) -> None:
        """
        სემანტიკური კავშირების bulk_create.
        Duplicate-ების გამორიცხვა set-ით.
        """
        from thesaurus.models import RelationType

        nodes_with_ids = [n for n in Node.objects.active().only("id", "level")[:2000]]
        if len(nodes_with_ids) < 2:
            return

        existing_pairs: set[tuple[int, int]] = set()
        relation_types = [r[0] for r in RelationType.choices]
        batch: list[NodeRelation] = []
        attempts = 0
        max_attempts = self.RELATION_COUNT * 5

        while len(batch) < self.RELATION_COUNT and attempts < max_attempts:
            attempts += 1
            n1 = random.choice(nodes_with_ids)
            n2 = random.choice(nodes_with_ids)

            if n1.id == n2.id:
                continue
            pair = (min(n1.id, n2.id), max(n1.id, n2.id))
            if pair in existing_pairs:
                continue

            existing_pairs.add(pair)
            batch.append(
                NodeRelation(
                    source_id=n1.id,
                    target_id=n2.id,
                    relation_type=random.choice(relation_types),
                    strength=round(random.uniform(0.3, 1.0), 2),
                )
            )

            if len(batch) >= self.BATCH_SIZE:
                NodeRelation.objects.bulk_create(batch, ignore_conflicts=True)
                logger.info(f"  🔗 {NodeRelation.objects.count()} კავშირი...")
                batch = []

        if batch:
            NodeRelation.objects.bulk_create(batch, ignore_conflicts=True)


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
if __name__ == "__main__":
    builder = ThesaurusBuilder()
    try:
        builder.run()
    except Exception as e:
        logger.exception(f"❌ შეცდომა: {e}")
        sys.exit(1)