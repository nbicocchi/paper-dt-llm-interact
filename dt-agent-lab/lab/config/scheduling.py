"""Explicit task/condition identities, independent of repetition and scenario."""
from ..variants import VARIANTS

_SCHEDULE_VARIANTS = frozenset((*VARIANTS, "reference"))


def make_schedule(tasks, conditions, variants, repetitions):
    return [{"repetition": rep, "task_id": task, "condition_id": condition, "variant": variant}
            for rep in range(repetitions) for task in tasks
            for condition in conditions[task] for variant in variants]


def validate_schedule(schedule):
    required = {"repetition", "task_id", "condition_id", "variant"}
    identities = set()
    for row in schedule:
        if not isinstance(row, dict) or not required <= set(row):
            raise ValueError("Schedule entries require explicit task, condition, variant and repetition")
        if (type(row["repetition"]) is not int or row["repetition"] < 0
                or any(not isinstance(row[k], str) or not row[k]
                       for k in ("task_id", "condition_id", "variant"))):
            raise ValueError("Invalid trial identity types")
        if row["variant"] not in _SCHEDULE_VARIANTS:
            raise ValueError(f"Unknown variant: {row['variant']}")
        identity = tuple(row[key] for key in ("repetition", "task_id", "condition_id", "variant"))
        if identity in identities:
            raise ValueError("Duplicate trial identity or missing condition")
        identities.add(identity)
    return schedule
