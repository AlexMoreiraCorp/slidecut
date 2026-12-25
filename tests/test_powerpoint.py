"""Cortes nativos não dependem do conversor nem escrevem nos originais."""

from pathlib import Path

import pytest

from slidecut import office, powerpoint, split
from slidecut.errors import SlidecutError


def test_powerpoint_rejects_pdf_and_empty_selections(tmp_path):
    with pytest.raises(SlidecutError, match="PPT"):
        powerpoint.prepare(tmp_path / "aula.pdf", tmp_path)
    with pytest.raises(SlidecutError, match="slide"):
        powerpoint.export([], tmp_path / "aula.pptx")


def test_never_overwrites_a_source_or_an_existing_target(tmp_path):
    source, target = tmp_path / "a.pptx", tmp_path / "b.pptx"
    for path in source, target:
        path.write_bytes(b"original")
        with pytest.raises(SlidecutError, match="existe"):
            powerpoint.export([(source, 0)], path)
        assert path.read_bytes() == b"original"


def test_missing_powerpoint_explains_the_requirement(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "is_available", lambda _: False)
    source = tmp_path / "a.pptx"
    source.touch()
    with pytest.raises(SlidecutError, match="PowerPoint"):
        powerpoint.prepare(source, tmp_path)


def test_never_opens_a_presentation_without_macro_protection(monkeypatch, tmp_path):
    class UserSession:
        AutomationSecurity = 2

        @property
        def Presentations(self):
            assert self.AutomationSecurity == 3
            raise RuntimeError("Falha de abertura")

    app = UserSession()
    monkeypatch.setattr(office, "is_available", lambda _: True)
    monkeypatch.setattr(office, "_running_instance", lambda _: app)
    source = tmp_path / "a.ppt"
    source.touch()
    with pytest.raises(SlidecutError, match="Falha de abertura"):
        powerpoint.prepare(source, tmp_path)
    assert app.AutomationSecurity == 2


def _slides(path: Path) -> list[str]:
    from pptx import Presentation

    return [slide.shapes[0].text for slide in Presentation(path).slides]


@pytest.mark.slow
@pytest.mark.real_office
def test_native_powerpoint_round_trip_in_both_formats(tmp_path, monkeypatch):
    if not office.is_available(".pptx"):
        pytest.skip("Microsoft PowerPoint não instalado")
    pptx = pytest.importorskip("pptx")
    from tests.test_integration import _build_pptx

    monkeypatch.setattr(office, "to_pdf", lambda *_: pytest.fail("não deveria converter"))
    source = _build_pptx(tmp_path / "original.pptx")
    data = pptx.Presentation(source)
    data.slides[1].notes_slide.notes_text_frame.text = "Nota do apresentador"
    data.save(source)
    original = source.read_bytes()
    work = tmp_path / "prévia"
    deck = powerpoint.prepare(source, work)
    assert deck.suggested_dividers == [0, 3]
    assert deck.divider_color_hex == "#B06E03"
    assert deck.page_count == 5
    assert powerpoint.render_page(deck, 3, width=240).width == 240
    assert deck.titles[0] == "Conceito"
    pages = [(source, i) for i in [3, 1, 1, 0]]
    chapters = split.build_chapters([0, 2], 4, ["Aula", "Aula"])
    out = tmp_path / "cortes"
    out.mkdir()
    (out / "Aula.pptx").write_bytes(b"reservado")
    written = powerpoint.write_chapters(pages, chapters, out, numbered=False)
    assert [path.name for path in written] == ["Aula (2).pptx", "Aula (3).pptx"]
    assert [_slides(path) for path in written] == [
        ["Fontes", "conteudo um"], ["conteudo um", "Conceito"]
    ]
    assert (out / "Aula.pptx").read_bytes() == b"reservado"

    # A cópia segue editável, inclusive depois de duplicar e combinar origens.
    another = _build_pptx(tmp_path / "outro.pptx")
    data = pptx.Presentation(another)
    data.slides[0].shapes[0].text = "Outro"
    data.save(another)
    merged = powerpoint.export([*pages, (another, 0), (source, 3)], out / "mescla.pptx")
    assert _slides(merged) == [
        "Fontes", "conteudo um", "conteudo um", "Conceito", "Outro", "Fontes"
    ]
    editable = pptx.Presentation(merged)
    for index in (1, 2):
        assert editable.slides[index].notes_slide.notes_text_frame.text == "Nota do apresentador"

    legacy = powerpoint.export(pages, out / "legado.ppt")
    expected = ["Fontes", "conteudo um", "conteudo um", "Conceito"]
    assert powerpoint.prepare(legacy, work).titles == expected
    result = powerpoint.write_chapters([(legacy, 3), (legacy, 1)],
                                       [split.Chapter(0, 2, "Parte")], out)
    assert result[0].name == "01 - Parte.ppt"
    assert powerpoint.prepare(result[0], work).titles == ["Conceito", "conteudo um"]
    assert source.read_bytes() == original
    assert not list(tmp_path.rglob("*.pdf"))
