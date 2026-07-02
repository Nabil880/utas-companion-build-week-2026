from django.core.management.base import BaseCommand

from apps.ejada.models import EjadaKeyResultTemplate, EjadaObjectiveTemplate, EjadaRoleTemplate
from apps.ejada.seed_data import ROLE_TEMPLATE_SEED, SEED_ROLE_TEMPLATE_KEYS


class Command(BaseCommand):
    help = "Seed predefined Ejada role templates with objectives and key results (idempotent)."

    def handle(self, *args, **options):
        role_created = 0
        role_updated = 0
        obj_created = 0
        obj_updated = 0
        kr_created = 0
        kr_updated = 0

        for role_seed in ROLE_TEMPLATE_SEED:
            role_data = dict(role_seed)
            objectives = list(role_data.pop("objectives", []))
            role, created = EjadaRoleTemplate.objects.update_or_create(
                key=role_data["key"],
                defaults={
                    "title": role_data["title"],
                    "description": role_data.get("description", ""),
                    "active": role_data.get("active", True),
                    "sort_order": role_data.get("sort_order", 0),
                },
            )
            if created:
                role_created += 1
            else:
                role_updated += 1

            for obj_seed in objectives:
                obj_data = dict(obj_seed)
                key_results = list(obj_data.pop("key_results", []))
                obj, obj_was_created = EjadaObjectiveTemplate.objects.update_or_create(
                    role_template=role,
                    code=obj_data["code"],
                    defaults={
                        "title": obj_data["title"],
                        "intended_weight": obj_data["intended_weight"],
                        "selection_mode": obj_data["selection_mode"],
                        "required_selected_weight": obj_data["required_selected_weight"],
                        "sort_order": obj_data.get("sort_order", 0),
                        "active": obj_data.get("active", True),
                    },
                )
                if obj_was_created:
                    obj_created += 1
                else:
                    obj_updated += 1

                for kr_data in key_results:
                    _, kr_was_created = EjadaKeyResultTemplate.objects.update_or_create(
                        objective_template=obj,
                        code=kr_data["code"],
                        defaults={
                            "title": kr_data["title"],
                            "weight": kr_data["weight"],
                            "evidence_mode": kr_data["evidence_mode"],
                            "reviewer_role_key": kr_data.get("reviewer_role_key", ""),
                            "is_optional": kr_data.get("is_optional", False),
                            "contributes_to_optional_pool": kr_data.get(
                                "contributes_to_optional_pool", False
                            ),
                            "sort_order": kr_data.get("sort_order", 0),
                            "active": kr_data.get("active", True),
                        },
                    )
                    if kr_was_created:
                        kr_created += 1
                    else:
                        kr_updated += 1

        deactivated = (
            EjadaRoleTemplate.objects.exclude(key__in=SEED_ROLE_TEMPLATE_KEYS)
            .filter(active=True)
            .update(active=False)
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Seeded Ejada role templates "
                f"(roles +{role_created}/~{role_updated}, "
                f"objectives +{obj_created}/~{obj_updated}, "
                f"key results +{kr_created}/~{kr_updated}, "
                f"deactivated {deactivated} legacy role template(s))."
            )
        )
