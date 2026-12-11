# anonyfiles/anonymizer/run_logger.py

"""
Module utilitaire pour centraliser le logging des sessions (runs) d'anonymisation
Utilisable aussi bien dans le CLI que l'API pour garantir une structure de log cohérente.

CONFIDENTIALITÉ : ce journal est persistant (``~/.anonyfiles/logs``) et n'est
pas couvert par la purge des jobs. Il ne doit donc contenir AUCUNE valeur
détectée en clair (noms, e-mails…) ni aucune paire original → remplacement,
qui reconstituerait la table de correspondance. Seuls des comptages par type
sont journalisés.
"""

from collections import Counter
from typing import Any

UNLABELED_ENTITY_KEY = "SANS_TYPE"


def summarize_entities(entities_detected: list | None) -> dict[str, int]:
    """Compte les entités par type, sans conserver leur texte.

    Accepte les tuples/listes ``(texte, label)`` du moteur d'anonymisation et
    les simples chaînes (codes) du moteur de désanonymisation.
    """
    counts: Counter[str] = Counter()
    for entity in entities_detected or []:
        if isinstance(entity, (tuple, list)) and len(entity) >= 2:
            counts[str(entity[1])] += 1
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
        try:
            counts[rule_type] += int(entry.get("count", 0) or 0)
        except (TypeError, ValueError):
            continue
    return dict(sorted(counts.items()))


def log_run_event(
    logger: Any,
    run_id: str,
    input_file: str,
    output_file: str,
    mapping_file: str,
    log_entities_file: str,
    entities_detected: list | None,
    total_replacements: int,
    audit_log: list | None,
    status: str,
    error: str | None = None,
    command: str | None = None,
    args: dict[str, Any] | None = None,
) -> None:
    """
    Log une session (run) d'anonymisation/désanonymisation de façon centralisée et cohérente.

    Les entités et le journal d'audit sont réduits à des comptages par type
    avant écriture (voir l'en-tête du module).

    :param logger: Instance de logger (ex : CLIUsageLogger ou autre)
    :param run_id: Identifiant de session (timestamp ou UUID)
    :param input_file: Chemin du fichier source
    :param output_file: Chemin du fichier anonymisé/restauré
    :param mapping_file: Chemin du mapping utilisé/généré
    :param log_entities_file: Chemin du log des entités détectées
    :param entities_detected: Liste des entités détectées
    :param total_replacements: Nombre total de remplacements effectués
    :param audit_log: Log détaillé des règles appliquées (audit)
    :param status: Statut de l'opération ("success", "error", etc.)
    :param error: Message d'erreur éventuel
    """
    entities_by_type = summarize_entities(entities_detected)
    logger.log_run(
        {
            "timestamp": run_id,
            "input_file": str(input_file),
            "output_file": str(output_file),
            "mapping_file": str(mapping_file),
            "log_entities_file": str(log_entities_file),
            "entities_detected_count": sum(entities_by_type.values()),
            "entities_by_type": entities_by_type,
            "total_replacements": total_replacements,
            "replacements_by_rule_type": summarize_audit_log(audit_log),
            "success": status == "success",
            "error": error,
            "command": command,
            "arguments": args or {},
        }
    )
