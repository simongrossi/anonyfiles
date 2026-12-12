from pathlib import Path

import fitz
import pytest
from pypdf import PdfReader

from anonyfiles_core.anonymizer.pdf_processor import PdfProcessor

COVERED_TEXT = "Editor-only paragraph"
PUBLIC_TEXT = "Visible public paragraph"
OLD_REFERENCE = "REFERENCE_123"
NEW_REFERENCE = "REF001"
XMP = """<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" rdf:about="">
      <dc:title>Internal metadata</dc:title>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>"""


def _write_source(path: Path) -> fitz.Rect:
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), COVERED_TEXT)
        page.insert_text((72, 144), PUBLIC_TEXT)
        region = page.search_for(COVERED_TEXT)[0]
        page.add_redact_annot(region, fill=(0, 0, 0), cross_out=False)
        page = document.new_page()
        page.insert_text((72, 72), OLD_REFERENCE)
        document.set_xml_metadata(XMP)
        document.save(path)
    return region


@pytest.mark.parametrize("with_mapping", [False, True], ids=["text", "in-place"])
def test_source_redactions_are_applied_before_export(tmp_path, with_mapping):
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    region = _write_source(source)

    processor = PdfProcessor()
    blocks = processor.extract_blocks(source)
    assert PUBLIC_TEXT in blocks[0]
    assert COVERED_TEXT not in blocks[0]
    expected_reference = OLD_REFERENCE
    replacements = {}
    if with_mapping:
        expected_reference = NEW_REFERENCE
        replacements = {OLD_REFERENCE: NEW_REFERENCE}
        blocks[1] = blocks[1].replace(OLD_REFERENCE, NEW_REFERENCE)

    processor.reconstruct_and_write_anonymized_file(
        output, blocks, source, spacy_replacements_map=replacements
    )

    with fitz.open(output) as document:
        assert PUBLIC_TEXT in document[0].get_text("text")
        assert COVERED_TEXT not in document[0].get_text("text")
        assert expected_reference in document[1].get_text("text")
        assert list(document[0].annots()) == []
        assert not document.get_xml_metadata()
        interior = region + (1, 1, -1, -1)
        rendered = document[0].get_pixmap(clip=interior)
        assert set(rendered.samples) == ({0} if with_mapping else {255})

    assert COVERED_TEXT not in PdfReader(output).pages[0].extract_text()


def test_text_export_refuses_blocks_unrelated_to_the_redacted_page(tmp_path):
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    _write_source(source)

    with pytest.raises(ValueError, match="page caviardée"):
        PdfProcessor().reconstruct_and_write_anonymized_file(
            output, ["Independently composed paragraph", OLD_REFERENCE], source
        )

    assert not output.exists()
