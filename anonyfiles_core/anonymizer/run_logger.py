# anonyfiles/anonymizer/run_logger.py

"""
Module utilitaire pour centraliser le logging des sessions (runs) d'anonymisation
Utilisable aussi bien dans le CLI que l'API pour garantir une structure de log cohérente.

CONFIDENTIALITÉ : ce journal est persistant (``~/.anonyfiles/logs``) et n'est
pas couvert par la purge des jobs. Il ne doit donc contenir AUCUNE valeur
détectée en clair (noms, e-mails…) ni aucune paire original → remplacement,
qui reconstituerait la table de correspondance. Les chemins, les arguments
et le détail des erreurs restent hors de ce journal.
"""

import re
from collections import Counter
from contextlib import suppress
from typing import Any
from uuid import UUID

UNLABELED_ENTITY_KEY = "SANS_TYPE"
_BUILTIN_LABELS = {
    "ADDRESS",
    "DATE",
    "EMAIL",
    "IBAN",
    "LOC",
    "MISC",
    "ORG",
    "PER",
    "PHONE",
}
_RULE_TYPES = {"custom_regex", "custom_text"} | {
    f"spacy_{label}" for label in _BUILTIN_LABELS
}


def summarize_entities(entities_detected: list | None) -> dict[str, int]:
    """Compte les entités par type, sans conserver leur texte.

    Accepte les tuples/listes ``(texte, label)`` du moteur d'anonymisation et
    les simples chaînes (codes) du moteur de désanonymisation.
    """
    counts: Counter[str] = Counter()
    for entity in entities_detected or []:
        if isinstance(entity, (tuple, list)) and len(entity) >= 2:
            label = str(entity[1])
            counts[label if label in _BUILTIN_LABELS else "AUTRE"] += 1
        else:
            counts[UNLABELED_ENTITY_KEY] += 1
    return dict(sorted(counts.items()))


def summarize_audit_log(audit_log: list | None) -> dict[str, int]:
    """Agrège le journal d'audit en nombre de remplacements par type de règle.

    Les champs ``pattern``, ``replacement`` et ``original_text_for_custom_rule``
    contiennent les valeurs d'origine et leurs remplaçants : ils sont écartés.
    """
    counts: Counter[str] = Counter()
    for entry in audit_log or []:
        if not isinstance(entry, dict):
            continue
        rule_type = str(entry.get("type") or UNLABELED_ENTITY_KEY)
        if rule_type not in _RULE_TYPES and rule_type != UNLABELED_ENTITY_KEY:
            rule_type = "AUTRE"
        try:
            counts[rule_type] += int(entry.get("count", 0) or 0)
        except (TypeError, ValueError):
            continue
    return dict(sorted(counts.items()))


def log_run_event(
    logger: Any,
    run_id: str,
    entities_detected: list | None,
    total_replacements: int,
    audit_log: list | None,
    status: str,
    command: str,
) -> None:
    """Journalise les comptages et le résultat d'une opération."""
    entities_by_type = summarize_entities(entities_detected)
    success = status in {"success", "success_with_warnings"}
    entry: dict[str, Any] = {
        "entities_detected_count": sum(entities_by_type.values()),
        "entities_by_type": entities_by_type,
        "total_replacements": int(total_replacements),
        "replacements_by_rule_type": summarize_audit_log(audit_log),
        "success": success,
        "error_code": None if success else "processing_error",
    }
    if command in {"anonymize", "deanonymize"}:
        entry["command"] = command
    if re.fullmatch(r"[0-9]{8}-[0-9]{6}", run_id):
        entry["run_id"] = run_id
    else:
        with suppress(ValueError):
            entry["run_id"] = str(UUID(run_id))
    logger.log_run(entry)
