"""Persistência, integridade dos originais e destinos de exportação."""

import json

import pytest
from pypdf import PdfReader

from slidecut import core, project, split
from slidecut.errors import SlidecutError


def test_existing_pdf_is_preserved_for_conversion_and_cuts(deck):
    original = deck.read_bytes()
    copy = core.convert_document(deck, deck.parent, per_sheet=2)
    assert copy.name == "deck (2).pdf"
    assert len(PdfReader(str(copy)).pages) == 4
    files = split.write_chapters(deck, [split.Chapter(1, 2, "deck")], deck.parent, numbered=False)
    assert files[0].name == "deck (3).pdf"
    assert deck.read_bytes() == original


@pytest.mark.parametrize("bad", [True, 1.0, 0, 9, "2"])
def test_invalid_project_layout_is_rejected(deck, tmp_path, bad):
    path = tmp_path / "teste.slidecut"
    plan = project.Project(deck, False, project.State((project.Page(deck, 0, "Capa"),)), 2, False)
    plan.save(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["per_sheet"] = bad
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="inválido"):
        project.Project.load(path)


def test_project_detects_changed_source(deck, tmp_path):
    path = tmp_path / "teste.slidecut"
    plan = project.Project(deck, False, project.State((project.Page(deck, 0, "Capa"),)), 2, False)
    plan.save(path)
    assert project.Project.load(path) == plan
    deck.write_bytes(b"outra versao")
    with pytest.raises(SlidecutError, match="alterado"):
        project.Project.load(path)


def test_cannot_remove_last_page(deck):
    state = project.State((project.Page(deck, 0, "Capa"),))
    with pytest.raises(ValueError, match="uma página"):
        state.edit("delete", 0)


def test_native_batch_keeps_going_after_a_bad_source(tmp_path, monkeypatch):
    from slidecut import powerpoint
    files = [tmp_path / "invalido.pdf", tmp_path / "ok.pptx"]

    def prepare(path, *args, **kwargs):
        if path.suffix == ".pdf":
            raise SlidecutError("formato inválido")
        return powerpoint.Deck(path, [tmp_path / "thumb.png"], ["Aula"], [], [0], None)

    def write(pages, chapters, folder, **kwargs):
        assert pages == [(files[1], 0)]
        assert chapters[0].title == "Turma Aula"
        return [folder / "Turma Aula.pptx"]

    monkeypatch.setattr(powerpoint, "prepare", prepare)
    monkeypatch.setattr(powerpoint, "write_chapters", write)
    results = project.batch_slides(files, tmp_path, "Turma", "", False, None, lambda *args: None)
    assert not results[0].ok
    assert results[1].written == [tmp_path / "ok" / "Turma Aula.pptx"]
