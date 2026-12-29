"""Bound full-cell scans without relying on wall-clock timing."""

import zipfile
from xml.etree import ElementTree as ET

from agent_core import documents


def test_textbox_search_does_not_rescan_cell_per_paragraph(tmp_path, monkeypatch):
    scans = []

    class CountingElement(ET.Element):
        def iter(self, tag=None):
            if self.tag == documents.W + "tc":
                scans.append(tag)
            return super().iter(tag)

    parse = ET.fromstring

    def counted_parse(data):
        tree = ET.TreeBuilder(element_factory=CountingElement)
        return parse(data, parser=ET.XMLParser(target=tree))

    monkeypatch.setattr(ET, "fromstring", counted_parse)
    path = tmp_path / "cell.docx"
    visible = "<w:p><w:r><w:t>visible</w:t></w:r></w:p>"
    box = "<w:txbxContent><w:p><w:r><w:t>hidden</w:t></w:r></w:p></w:txbxContent>"
    drawing = f"<w:p><w:r><w:drawing>{box}</w:drawing></w:r></w:p>"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{documents.W_NS}"><w:body><w:tbl><w:tr><w:tc>'
            f"{visible * 10}{drawing}<w:tbl><w:tr><w:tc>{visible}</w:tc></w:tr></w:tbl>"
            f"</w:tc></w:tr></w:tbl>{visible}</w:body></w:document>",
        )

    loaded = documents.load_text(path)
    assert loaded.text == "| " + "visible " * 11 + "|\nvisible"
    assert loaded.meta["textbox_paragraphs_skipped"] == 1
    assert loaded.locate(2) == "段落 13"
    assert len(scans) <= 2
