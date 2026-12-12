# anonymizer/docx_sanitizer.py
"""Nettoyage des éléments cachés d'un .docx qui peuvent contenir des données
personnelles sans apparaître dans le texte des paragraphes.

* Révisions (suivi des modifications) : le texte supprimé (``w:del``) reste
  dans le fichier, et le texte inséré (``w:ins``) n'est pas vu par
  ``Paragraph.text`` / ``Paragraph.runs`` de python-docx, donc il n'est ni
  analysé ni remplacé. On applique les révisions prises en charge AVANT
  l'extraction pour que l'anonymisation porte sur le texte final.
* Commentaires : texte et auteurs des commentaires de relecture.
* Propriétés du document : auteur, « modifié par », titre, société…
"""

from __future__ import annotations

import re
from typing import Any

from docx.oxml.ns import qn

_TABLE = qn("w:tbl")
_TABLE_ROW = qn("w:tr")
_VERTICAL_MERGE = qn("w:vMerge")

# Contenu supprimé ou déplacé (ancienne position) : à retirer entièrement.
_REMOVED_REVISION_TAGS = ("w:del", "w:moveFrom")
# Contenu inséré ou déplacé (nouvelle position) : à conserver sans l'enveloppe.
_UNWRAPPED_REVISION_TAGS = ("w:ins", "w:moveTo")
# Historique de mise en forme et marqueurs de révision (portent l'auteur).
_DROPPED_REVISION_MARKERS = (
    "w:rPrChange",
    "w:pPrChange",
    "w:sectPrChange",
    "w:tblPrChange",
    "w:tblGridChange",
    "w:tcPrChange",
    "w:trPrChange",
    "w:tblPrExChange",
    "w:numberingChange",
    "w:cellIns",
    "w:moveFromRangeStart",
    "w:moveFromRangeEnd",
    "w:moveToRangeStart",
    "w:moveToRangeEnd",
    "w:customXmlDelRangeStart",
    "w:customXmlDelRangeEnd",
    "w:customXmlInsRangeStart",
    "w:customXmlInsRangeEnd",
)
_COMMENT_MARKERS = ("w:commentRangeStart", "w:commentRangeEnd")

# Parties liées aux commentaires (y compris les extensions Word 2013+ et la
# liste des auteurs « people.xml »).
_COMMENT_RELTYPE_SUFFIXES = (
    "/comments",
    "/commentsExtended",
    "/commentsIds",
    "/commentsExtensible",
    "/people",
)
_CUSTOM_PROPERTIES_RELTYPE_SUFFIX = "/custom-properties"

_CORE_TEXT_PROPERTIES = (
    "author",
    "category",
    "comments",
    "content_status",
    "identifier",
    "keywords",
    "language",
    "last_modified_by",
    "subject",
    "title",
    "version",
)
_APP_PROPERTY_TAGS = ("Company", "Manager", "HyperlinkBase")


def _xml_parts(doc: Any) -> list[Any]:
    """Parties XML du document principal : corps, en-têtes, pieds, notes…"""
    parts = []
    for part in doc.part.package.iter_parts():
        element = getattr(part, "_element", None)
        if element is not None and hasattr(element, "xpath"):
            parts.append(part)
    return parts


def _remove(element: Any) -> None:
    parent = element.getparent()
    if parent is not None:
        parent.remove(element)


def _unwrap(element: Any) -> None:
    parent = element.getparent()
    if parent is None:
        return
    index = parent.index(element)
    for child in list(element):
        parent.insert(index, child)
        index += 1
    parent.remove(element)


def _remove_deleted_table_rows(root: Any) -> int:
    deleted_rows = set(root.xpath(".//w:tr[w:trPr/w:del]"))
    affected_tables = set()
    for row in deleted_rows:
        if any(parent in deleted_rows for parent in row.iterancestors(_TABLE_ROW)):
            continue
        table = next(row.iterancestors(_TABLE), None)
        if table is None or any(
            next(merge.iterancestors(_TABLE_ROW), None) is row
            for merge in row.iter(_VERTICAL_MERGE)
        ):
            raise ValueError("Suppression suivie de ligne Word non prise en charge.")
        affected_tables.add(table)
        _remove(row)

    for table in affected_tables:
        if not any(
            next(row.iterancestors(_TABLE), None) is table
            for row in table.iter(_TABLE_ROW)
        ):
            _remove(table)

    return len(deleted_rows)


def accept_tracked_changes(doc: Any) -> int:
    """Applique les révisions prises en charge dans les parties Word lues."""
    changed = 0
    for part in _xml_parts(doc):
        root = part._element
        # Le marqueur w:del dans w:trPr supprime la ligne entière.
        changed += _remove_deleted_table_rows(root)
        for tag in _REMOVED_REVISION_TAGS:
            for el in root.xpath(f".//{tag}"):
                _remove(el)
                changed += 1
        for tag in _DROPPED_REVISION_MARKERS:
            for el in root.xpath(f".//{tag}"):
                _remove(el)
                changed += 1
        # Les marques « paragraphe inséré/supprimé » sont dans w:rPr de w:pPr.
        for tag in _UNWRAPPED_REVISION_TAGS:
            # Du plus profond au moins profond pour gérer les imbrications.
            for el in reversed(root.xpath(f".//{tag}")):
                if el.getparent() is not None and el.getparent().tag == qn("w:rPr"):
                    _remove(el)
                else:
                    _unwrap(el)
                changed += 1
        if root.xpath(".//w:tcPr/w:cellDel | .//w:tcPr/w:cellMerge"):
            raise ValueError(
                "Révision de structure d'une cellule Word non prise en charge."
            )
    return changed


def remove_comments(doc: Any) -> int:
    """Supprime les commentaires (marqueurs dans le texte + parties liées)."""
    removed = 0
    for part in _xml_parts(doc):
        root = part._element
        for tag in _COMMENT_MARKERS:
            for el in root.xpath(f".//{tag}"):
                _remove(el)
                removed += 1
        for ref in root.xpath(".//w:commentReference"):
            run = ref.getparent()
            _remove(ref)
            removed += 1
            # Le run ne contenait que la référence (et son style) : on l'enlève.
            if (
                run is not None
                and run.tag == qn("w:r")
                and not [c for c in run if c.tag != qn("w:rPr")]
            ):
                _remove(run)

    for part in [doc.part, *_xml_parts(doc)]:
        for r_id, rel in list(part.rels.items()):
            if rel.reltype.endswith(_COMMENT_RELTYPE_SUFFIXES):
                part.rels.pop(r_id)
                removed += 1
    return removed


def clear_document_properties(doc: Any) -> None:
    """Vide les propriétés du fichier (auteur, titre, société…)."""
    props = doc.core_properties
    for name in _CORE_TEXT_PROPERTIES:
        try:
            setattr(props, name, "")
        except (AttributeError, ValueError, TypeError):
            continue
    try:
        props.revision = 1
    except (AttributeError, ValueError, TypeError):
        pass

    package = doc.part.package
    for r_id, rel in list(package.rels.items()):
        if rel.reltype.endswith(_CUSTOM_PROPERTIES_RELTYPE_SUFFIX):
            package.rels.pop(r_id)

    for part in package.iter_parts():
        if str(part.partname) != "/docProps/app.xml":
            continue
        blob = part.blob
        if not isinstance(blob, (bytes, bytearray)):
            continue
        text = blob.decode("utf-8", errors="replace")
        for tag in _APP_PROPERTY_TAGS:
            text = re.sub(
                rf"<{tag}>.*?</{tag}>", f"<{tag}></{tag}>", text, flags=re.DOTALL
            )
        part._blob = text.encode("utf-8")


def sanitize_hidden_content(doc: Any) -> None:
    """Révisions et commentaires : à appeler juste après l'ouverture."""
    accept_tracked_changes(doc)
    remove_comments(doc)
