"""Validações de edição local, posicionamento, compactação e janela Tk."""

from __future__ import annotations

import random
import time
from types import SimpleNamespace

import pymupdf as pdf
import pytest

from slidecut import pdf_editor as editor
from slidecut.pdf_editor import Edit, PdfSession


@pytest.fixture
def session(deck):
    result = PdfSession(deck)
    yield result
    result.doc.close()


def image_bytes():
    pix = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 120, 60))
    pix.clear_with(70)
    return pix.tobytes("png")


@pytest.mark.parametrize("rotation", range(4))
def test_text_and_signature_on_rotated_pages(session, tmp_path, rotation):
    for _ in range(rotation):
        session.add(Edit(0, "rotate"))
    session.add(Edit(0, "text", ((35, 40),), text="Revisão"))
    session.add(Edit(0, "image", ((200, 150), (100, 100)), image=image_bytes()))
    output = tmp_path / "resultado.pdf"
    assert session.save_copy(output) == output.stat().st_size
    with pdf.open(output) as doc:
        assert len(doc) == len(session.doc)
        page = doc[0]
        assert page.rotation == rotation * 90
        location = page.search_for("Revisão")[0] * page.rotation_matrix
        assert (location.x0, location.y0) == pytest.approx((35, 40), abs=0.1)
        image = pdf.Rect(page.get_image_info()[0]["bbox"]) * page.rotation_matrix
        assert tuple(image) == pytest.approx((100, 100, 200, 150), abs=0.1)
        assert "Capa" in page.get_text()
    assert session.source.read_bytes() == session.original


def test_signature_highlight_and_history_roundtrip(session, tmp_path):
    session.add(Edit(2, "pen", ((60, 45), (80, 50), (90, 30))))
    session.add(Edit(1, "highlight", ((10, 10), (200, 20))))
    assert session.undo() == 1
    assert session.redo() == 1
    copy = tmp_path / "copia.pdf"
    session.save_copy(copy)
    with pdf.open(copy) as result:
        assert len(result[2].get_drawings()[-1]["items"]) == 2
        assert result[1].get_drawings()[-1]["fill_opacity"] == pytest.approx(.34)
    assert tuple(session.history) == session.saved
    session.undo()
    session.add(Edit(0, "rotate"))
    assert not session.future
    assert tuple(session.history) != session.saved


@pytest.mark.parametrize("invalid", [
    Edit(0, "text", ((0, 0),), text=" "),
    Edit(0, "text", ((710, 100),), text="Excede a largura"),
    Edit(0, "text", ((-1, 5),), text="Fora"),
    Edit(0, "text", ((33, 5),), text="Tamanho", size=99),
    Edit(0, "pen", ((55, 33),)),
    Edit(0, "highlight", ((20, 20), (21, 21))),
])
def test_rejects_invalid_edits_and_preserves_state(session, invalid):
    session.add(Edit(0, "rotate"))
    with pytest.raises(ValueError):
        session.add(invalid)
    assert len(session.history) == 1
    assert session.doc[0].rotation == 90


def test_save_protects_original_and_existing_files(session, tmp_path):
    existing = tmp_path / "exists.pdf"
    existing.write_bytes(b"important")
    for path in (session.source, existing):
        with pytest.raises(FileExistsError):
            session.save_copy(path)
    with pytest.raises(ValueError):
        session.save_copy(tmp_path / "errado.txt")
    assert session.source.read_bytes() == session.original
    assert existing.read_bytes() == b"important"


def test_copy_optimizes_pdf_without_dropping_text(tmp_path):
    path = tmp_path / "large.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        for row in range(60):
            page.insert_text((10, 15 + row * 12), "Exemplo " * 10)
        doc.save(path)
    session = PdfSession(path)
    out = tmp_path / "small.pdf"
    assert session.save_copy(out) <= len(session.original)
    with pdf.open(out) as result:
        assert result[0].get_text() == session.doc[0].get_text()
    session.doc.close()


@pytest.mark.skipif(not editor.HAS_REWRITE, reason="PyMuPDF anterior a rewrite_images")
def test_image_compression_on_copy_preserves_full_resolution_preview(tmp_path):
    original = tmp_path / "scan.pdf"
    pixels = random.Random(12).randbytes(500 * 500 * 3)
    pix = pdf.Pixmap(pdf.csRGB, 500, 500, pixels, False)
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_image(pdf.Rect(0, 0, 72, 72), pixmap=pix)
        doc.save(original)
    session = PdfSession(original)
    copy = tmp_path / "compact.pdf"
    assert session.save_copy(copy, compress_images=True) < len(session.original)
    with pdf.open(copy) as result:
        assert result[0].get_image_info()[0]["width"] < 500
    assert session.doc[0].get_image_info()[0]["width"] == 500
    session.doc.close()


def test_tk_click_draw_undo_and_save(root, deck, tmp_path, monkeypatch):
    root.withdraw()
    try:
        editor.theme.apply(root, editor.theme.Fonts(root))
        parent_closed = []
        root.protocol("WM_DELETE_WINDOW", lambda: parent_closed.append(True))
        close_parent = root.protocol("WM_DELETE_WINDOW")
        window = editor.PdfEditor(root, PdfSession(deck), tmp_path / "pasta não criada")
        assert window.outdir == tmp_path
        window.transient("")
        window.geometry("860x610+5000+5000")
        window.deiconify()
        root.update()
        window.tool.set("text")
        window._select_tool()
        window.content.insert(0, "Exemplo")
        root.update()
        window._render()
        click = SimpleNamespace(x=window.offset[0] + 50, y=window.offset[1] + 50)
        window._press(click)
        window._release(click)
        assert "Exemplo" in window.session.doc[0].get_text()
        monkeypatch.setattr(editor.messagebox, "askyesno", lambda *args, **kwargs: False)
        root.tk.call(root.protocol("WM_DELETE_WINDOW"))
        assert not parent_closed and window.winfo_exists()
        window._navigate(1)
        window.tool.set("pen")
        window._select_tool()
        window._press(click)
        window._motion(SimpleNamespace(x=click.x+5, y=click.y+10))
        window._release(SimpleNamespace(x=click.x+20, y=click.y+5))
        window.undo.invoke()
        assert len(window.session.history) == 1
        window.redo.invoke()
        assert len(window.session.history) == 2
        destination = tmp_path / "tk.pdf"
        monkeypatch.setattr(editor.filedialog, "asksaveasfilename", lambda **kw: str(destination))
        old_view = window.photo
        window._resize(None)
        assert window._resize_job
        window._save()
        assert window._saving and window._resize_job is None
        # A janela ainda aceita eventos de redimensionamento durante a compactação.
        window._resize(None)
        window._render()
        window._navigate(1)
        window._zoom(1.25)
        assert window._resize_job is None
        assert window.page == 1 and window.zoom == 1
        assert window.photo is old_view
        deadline = time.monotonic() + 5
        while window._saving and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        assert destination.is_file() and window.photo is not old_view
        window._close()
        assert root.protocol("WM_DELETE_WINDOW") == close_parent
    finally:
        for child in root.winfo_children():
            child.destroy()
