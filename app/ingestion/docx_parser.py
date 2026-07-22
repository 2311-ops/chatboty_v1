"""DOCX text extraction using python-docx.

DOCX has no fixed page layout, so there is no real page number to preserve -
callers get a paragraph/table index instead. Table rows and paragraph order
are preserved exactly as they appear in the document body.
"""

from dataclasses import dataclass

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph


@dataclass
class DocxBlock:
    index: int
    kind: str  # "paragraph" | "table_row"
    text: str
    table_index: int | None = None
    row_index: int | None = None


@dataclass
class ParsedDocx:
    source_path: str
    blocks: list[DocxBlock]


def _iter_block_items(document: docx.Document):
    """Yield paragraphs and tables in the order they appear in the document body."""
    parent_elm = document.element.body
    for child in parent_elm.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, document)
        elif child.tag.endswith("}tbl"):
            yield Table(child, document)


def parse_docx(path: str) -> ParsedDocx:
    document = docx.Document(path)
    blocks: list[DocxBlock] = []
    index = 0
    table_counter = 0

    for item in _iter_block_items(document):
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if text:
                blocks.append(DocxBlock(index=index, kind="paragraph", text=text))
                index += 1
        elif isinstance(item, Table):
            for row_index, row in enumerate(item.rows):
                cells_text = [cell.text.strip() for cell in row.cells]
                row_text = " | ".join(c for c in cells_text if c)
                if row_text:
                    blocks.append(
                        DocxBlock(
                            index=index,
                            kind="table_row",
                            text=row_text,
                            table_index=table_counter,
                            row_index=row_index,
                        )
                    )
                    index += 1
            table_counter += 1

    return ParsedDocx(source_path=path, blocks=blocks)
