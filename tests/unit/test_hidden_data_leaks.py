"""Données personnelles cachées hors du texte visible (journal, métadonnées,
révisions, commentaires, annotations…) : elles ne doivent pas survivre."""

import json
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest

from anonyfiles_api import core_config
from anonyfiles_api.job_utils import Job
from anonyfiles_api.routers.anonymization import _handle_job_error
from anonyfiles_cli.cli_logger import CLIUsageLogger
from anonyfiles_core.anonymizer.run_logger import log_run_event

SECRET = "Dupont"


# --- Journal persistant -----------------------------------------------------


def test_run_log_contains_counts_but_no_detected_values(tmp_path, monkeypatch):
    monkeypatch.setattr(CLIUsageLogger, "LOG_BASE_DIR", tmp_path)
    run_id = str(uuid4())
    log_run_event(
        logger=CLIUsageLogger,
        run_id=run_id,
        entities_detected=[
            ("Jean Dupont", "PER"),
            ("Marie Dupont", "PER"),
            ("Paris", "LOC"),
            ("Libellé de test", SECRET),
        ],
        total_replacements=4,
        audit_log=[
            {
                "pattern": "Jean Dupont",
                "replacement": "NOM001",
                "type": "spacy_PER",
                "count": 2,
            },
            {
                "pattern": "Dupont SA",
                "replacement": "ORG001",
                "type": "custom_text",
                "count": 1,
                "original_text_for_custom_rule": "Dupont SA",
            },
            {"type": f"spacy_{SECRET}", "count": 1},
        ],
        status="success",
        command="anonymize",
    )
    line = next(tmp_path.rglob("cli_audit_log.jsonl")).read_text(encoding="utf-8")
    assert SECRET not in line
    assert "NOM001" not in line
    entry = json.loads(line)
    assert entry["run_id"] == run_id
    assert entry["entities_by_type"] == {"AUTRE": 1, "LOC": 1, "PER": 2}
    assert entry["entities_detected_count"] == 4
    assert entry["replacements_by_rule_type"] == {
        "AUTRE": 1,
        "custom_text": 1,
        "spacy_PER": 2,
    }


def test_run_log_accepts_plain_codes_from_deanonymization(tmp_path, monkeypatch):
    monkeypatch.setattr(CLIUsageLogger, "LOG_BASE_DIR", tmp_path)
    log_run_event(
        logger=CLIUsageLogger,
        run_id="20261212-120000",
        entities_detected=["NOM001", "NOM002"],
        total_replacements=2,
        audit_log=None,
        status="success_with_warnings",
        command="deanonymize",
    )
    entry = CLIUsageLogger.get_last_runs(1)[0]
    assert entry["entities_by_type"] == {"SANS_TYPE": 2}
    assert entry["success"] is True


def test_persistent_audit_uses_error_codes_for_api_and_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(CLIUsageLogger, "LOG_BASE_DIR", tmp_path / "logs")
    monkeypatch.setattr(core_config, "JOBS_DIR", tmp_path / "jobs")
    job = Job(str(uuid4()))
    source_name = "document-interne.txt"
    error = FileNotFoundError(2, "fichier de test manquant", source_name)

    _handle_job_error(job, error, "Lecture du document")
    CLIUsageLogger.log_error(error)

    assert source_name in job.status_file_path.read_text(encoding="utf-8")
    audit = next((tmp_path / "logs").rglob("cli_audit_log.jsonl"))
    lines = audit.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(source_name not in line and str(error) not in line for line in lines)
    api_event, cli_event = map(json.loads, lines)
    assert api_event["run_id"] == job.job_id
    assert api_event["error_code"] == "processing_error"
    assert set(cli_event) == {"timestamp", "success", "error_code"}
    assert cli_event["error_code"] == "file_error"


# --- Word ---------------------------------------------------------------------

docx = pytest.importorskip("docx")
from docx.oxml import parse_xml

from anonyfiles_core.anonymizer.word_processor import DocxProcessor

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx_xml_text(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        return "\n".join(
            zf.read(name).decode("utf-8", errors="replace")
            for name in zf.namelist()
            if name.endswith((".xml", ".rels"))
        )


def _make_docx_with_hidden_data(path: Path) -> None:
    doc = docx.Document()
    p = doc.add_paragraph("Rapport sur ")
    # Révision : texte inséré (invisible pour Paragraph.text) et texte supprimé.
    p._p.append(
        parse_xml(
            f'<w:ins {_W} w:id="1" w:author="{SECRET} Relecteur" '
            f'w:date="2026-01-01T00:00:00Z"><w:r><w:t>Jean {SECRET}</w:t></w:r></w:ins>'
        )
    )
    p._p.append(
        parse_xml(
            f'<w:del {_W} w:id="2" w:author="{SECRET} Relecteur" '
            f'w:date="2026-01-01T00:00:00Z"><w:r><w:delText> et Paul {SECRET}'
            "</w:delText></w:r></w:del>"
        )
    )
    p.add_run(".")
    commented = doc.add_paragraph("Paragraphe commenté.")
    doc.add_comment(
        commented.runs, text=f"Voir avec Mme {SECRET}", author=f"A. {SECRET}"
    )
    props = doc.core_properties
    props.author = f"Jean {SECRET}"
    props.last_modified_by = f"Jean {SECRET}"
    props.title = f"Dossier {SECRET}"
    props.comments = f"Note {SECRET}"
    doc.save(path)


def test_docx_tracked_changes_are_accepted_before_extraction(tmp_path):
    src = tmp_path / "in.docx"
    _make_docx_with_hidden_data(src)

    blocks = DocxProcessor().extract_blocks(src)

    assert any(f"Jean {SECRET}" in b for b in blocks), blocks
    assert not any("Paul" in b for b in blocks), blocks


def test_docx_output_has_no_hidden_personal_data(tmp_path):
    src = tmp_path / "in.docx"
    out = tmp_path / "out.docx"
    _make_docx_with_hidden_data(src)
    assert SECRET in _docx_xml_text(src)

    processor = DocxProcessor()
    blocks = processor.extract_blocks(src)
    final_blocks = [b.replace(f"Jean {SECRET}", "NOM001") for b in blocks]
    processor.reconstruct_and_write_anonymized_file(out, final_blocks, src)

    xml = _docx_xml_text(out)
    assert SECRET not in xml
    assert "Paul" not in xml
    assert "NOM001" in xml
    with zipfile.ZipFile(out) as zf:
        assert not any("comments" in name for name in zf.namelist())
    result = docx.Document(str(out))
    assert result.core_properties.author == ""
    assert result.core_properties.title == ""


# --- PDF ------------------------------------------------------------------------

fitz = pytest.importorskip("fitz")

from anonyfiles_core.anonymizer.pdf_processor import PdfProcessor


def _make_pdf_with_hidden_data(path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), f"Jean {SECRET} habite a Paris")
    page.add_text_annot((72, 120), f"Appeler Jean {SECRET}")
    doc.embfile_add("piece.txt", f"Jean {SECRET}".encode(), filename="piece.txt")
    doc.set_metadata({"author": f"Jean {SECRET}", "title": f"Dossier {SECRET}"})
    doc.set_toc([[1, f"Dossier de Jean {SECRET}", 1]])
    doc.save(path)


def _assert_pdf_clean(path: Path) -> None:
    doc = fitz.open(path)
    try:
        assert SECRET not in repr(doc.metadata)
        assert SECRET not in (doc.get_xml_metadata() or "")
        assert doc.embfile_count() == 0
        assert SECRET not in repr(doc.get_toc())
        for page in doc:
            assert SECRET not in page.get_text("text")
            assert list(page.annots()) == []
    finally:
        doc.close()


def test_pdf_redaction_strips_metadata_annotations_attachments(tmp_path):
    src = tmp_path / "in.pdf"
    out = tmp_path / "out.pdf"
    _make_pdf_with_hidden_data(src)

    processor = PdfProcessor()
    blocks = processor.extract_blocks(src)
    processor.reconstruct_and_write_anonymized_file(
        out,
        [b.replace(f"Jean {SECRET}", "NOM001") for b in blocks],
        src,
        spacy_replacements_map={f"Jean {SECRET}": "NOM001"},
    )

    _assert_pdf_clean(out)
    toc = fitz.open(out).get_toc()
    assert toc and "NOM001" in toc[0][1]


def test_pdf_text_reconstruction_has_no_metadata(tmp_path):
    src = tmp_path / "in.pdf"
    out = tmp_path / "out.pdf"
    _make_pdf_with_hidden_data(src)

    processor = PdfProcessor()
    blocks = processor.extract_blocks(src)
    processor.reconstruct_and_write_anonymized_file(
        out, [b.replace(f"Jean {SECRET}", "NOM001") for b in blocks], src
    )

    _assert_pdf_clean(out)


def test_docx_hyperlink_text_is_replaced(tmp_path):
    src = tmp_path / "in.docx"
    out = tmp_path / "out.docx"
    doc = docx.Document()
    p = doc.add_paragraph("Contact : ")
    p._p.append(
        parse_xml(
            f'<w:hyperlink {_W} w:anchor="x"><w:r><w:t>Jean {SECRET}</w:t></w:r>'
            "</w:hyperlink>"
        )
    )
    p.add_run(" merci.")
    doc.save(src)

    processor = DocxProcessor()
    blocks = processor.extract_blocks(src)
    processor.reconstruct_and_write_anonymized_file(
        out, [b.replace(f"Jean {SECRET}", "NOM001") for b in blocks], src
    )

    assert docx.Document(str(out)).paragraphs[0].text == "Contact : NOM001 merci."
    assert SECRET not in _docx_xml_text(out)
