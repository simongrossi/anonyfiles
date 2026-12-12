from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from anonyfiles_core.anonymizer.word_processor import DocxProcessor


def _append_revision(properties, tag: str) -> None:
    marker = OxmlElement(tag)
    marker.set(qn("w:id"), "1")
    marker.set(qn("w:author"), "Éditeur de test")
    properties.append(marker)


def _round_trip(source: Path, destination: Path) -> list[str]:
    processor = DocxProcessor()
    blocks = processor.extract_blocks(source)
    processor.reconstruct_and_write_anonymized_file(destination, blocks, source)
    return blocks


def test_docx_preserves_only_retained_table_rows(tmp_path):
    source = tmp_path / "draft.docx"
    destination = tmp_path / "final.docx"
    document = Document()
    table = document.add_table(rows=3, cols=1)
    table.cell(0, 0).text = "Ligne actuelle"
    table.cell(1, 0).text = "Ligne obsolète"
    table.cell(2, 0).text = "Ligne ajoutée"
    _append_revision(table.rows[1]._tr.get_or_add_trPr(), "w:del")
    _append_revision(table.rows[2]._tr.get_or_add_trPr(), "w:ins")
    document.save(source)

    blocks = _round_trip(source, destination)

    assert blocks == ["Ligne actuelle", "Ligne ajoutée"]
    result = Document(destination)
    assert [row.cells[0].text for row in result.tables[0].rows] == blocks
    with ZipFile(destination) as package:
        document_xml = package.read("word/document.xml").decode("utf-8")
    assert "Ligne obsolète" not in document_xml
    assert "Éditeur de test" not in document_xml


def test_docx_removes_table_when_its_only_row_is_deleted(tmp_path):
    source = tmp_path / "draft.docx"
    destination = tmp_path / "final.docx"
    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "Ancien tableau"
    _append_revision(table.rows[0]._tr.get_or_add_trPr(), "w:del")
    document.add_paragraph("Texte conservé")
    document.save(source)

    assert _round_trip(source, destination) == ["Texte conservé"]
    assert Document(destination).tables == []


@pytest.mark.parametrize("tag", ["w:cellDel", "w:cellMerge"])
def test_docx_rejects_unsupported_cell_revisions(tmp_path, tag):
    source = tmp_path / "draft.docx"
    document = Document()
    table = document.add_table(rows=1, cols=2)
    _append_revision(table.cell(0, 0)._tc.get_or_add_tcPr(), tag)
    document.save(source)

    with pytest.raises(ValueError, match="structure d'une cellule Word"):
        DocxProcessor().extract_blocks(source)


def test_docx_rejects_tracked_row_deletion_when_it_changes_a_vertical_merge(tmp_path):
    source = tmp_path / "draft.docx"
    document = Document()
    table = document.add_table(rows=2, cols=1)
    table.cell(0, 0).merge(table.cell(1, 0))
    _append_revision(table.rows[0]._tr.get_or_add_trPr(), "w:del")
    document.save(source)

    with pytest.raises(ValueError, match="Suppression suivie de ligne Word"):
        DocxProcessor().extract_blocks(source)
