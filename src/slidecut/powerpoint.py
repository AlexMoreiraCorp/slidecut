"""Corte editável de PPT/PPTX pelo PowerPoint instalado, sem PDF intermediário.

As prévias são PNGs temporários. Para gravar, o PowerPoint manipula cópias
sem título das apresentações originais, preservando os objetos dos slides.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, TypeVar

import pymupdf

from . import analyze, office, preview, split, titles
from .errors import SlidecutError

FORMATS = {".ppt": 1, ".pptx": 24}  # ppSaveAsPresentation, ppSaveAsOpenXMLPresentation
_SESSION_LOCK = Lock()
_T = TypeVar("_T")
Page = tuple[Path, int]  # arquivo de origem, índice começando em zero
Progress = Callable[[str], None]


@dataclass(frozen=True)
class Deck:
    source: Path
    pngs: list[Path]
    titles: list[str]
    colors: list[analyze.PageColor]
    suggested_dividers: list[int]
    divider_color_hex: str | None

    @property
    def page_count(self) -> int:
        return len(self.pngs)


def _source(path: str | Path) -> Path:
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() not in FORMATS:
        raise SlidecutError("Para cortar slides editáveis, escolha um arquivo PPT ou PPTX.")
    if not path.is_file():
        raise SlidecutError(f"Apresentação não encontrada: {path}")
    return path


def _run(operation: Callable[[Any], _T]) -> _T:
    """Libera todas as referências COM na mesma thread que as criou."""
    if not office.is_available(".pptx"):
        raise SlidecutError(
            "O corte editável requer Microsoft PowerPoint instalado no Windows. "
            "Para gerar PDFs, use a opção de converter e cortar."
        )
    failure = None
    with _SESSION_LOCK, office._com_initialised():
        app = None
        try:
            app = office._running_instance(office.POWERPOINT)
            if app is None:
                app = office._dispatch(office.POWERPOINT)
            return operation(app)
        except Exception as exc:
            # O traceback manteria referências a slides vivos até depois de CoUninitialize.
            failure = str(exc)
        finally:
            # PowerPoint é de instância única. Liberar a referência encerra a
            # instância oculta ociosa, sem pedir Quit na sessão do usuário.
            app = None
    raise SlidecutError(f"Não foi possível concluir a operação no PowerPoint. {failure}")


def _open_copy(app, path: Path):
    with office._no_macros(app):
        return app.Presentations.Open(str(path), ReadOnly=True, Untitled=True, WithWindow=False)


def _slide_title(slide) -> str:
    shapes = slide.Shapes
    if shapes.HasTitle:
        title = titles.clean_title(shapes.Title.TextFrame.TextRange.Text)
        if title:
            return title
    for shape in shapes:
        if shape.HasTextFrame and shape.TextFrame.HasText:
            title = titles.clean_title(shape.TextFrame.TextRange.Text)
            if title:
                return title
    return ""


def _scaled(png: Path, width: int) -> pymupdf.Pixmap:
    image = pymupdf.Pixmap(str(png))
    return pymupdf.Pixmap(image, width, max(1, round(width * image.height / image.width)))


def prepare(source: str | Path, workdir: str | Path, on_progress: Progress | None = None) -> Deck:
    """Prepara PNGs no diretório de trabalho do chamador e detecta divisores."""
    source = _source(source)
    root = Path(workdir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="slides-", dir=root))
    pngs: list[Path] = []
    names: list[str] = []
    colors: list[analyze.PageColor] = []

    def read(app) -> None:
        deck = _open_copy(app, source)
        try:
            total = deck.Slides.Count
            if not total:
                raise SlidecutError("A apresentação não possui slides.")
            ratio = deck.PageSetup.SlideHeight / deck.PageSetup.SlideWidth
            for index in range(total):
                if on_progress:
                    on_progress(f"Preparando slide {index + 1} de {total}…")
                slide = deck.Slides.Item(index + 1)
                path = folder / f"{index}.png"
                slide.Export(str(path), "PNG", 1600, round(1600 * ratio))
                pngs.append(path)
                names.append(_slide_title(slide))
                rgb, coverage = analyze.dominant_color(_scaled(path, 144))
                colors.append(analyze.PageColor(index, rgb, coverage))
        finally:
            deck.Close()

    _run(read)
    color = analyze.find_divider_color(colors)
    dividers = analyze.find_dividers(source, color=color, colors=colors) if color else []
    hex_color = "#{:02X}{:02X}{:02X}".format(*color) if color else None
    return Deck(source, pngs, names, colors, dividers, hex_color)


def render_page(deck: Deck, index: int, width: int = preview.INSPECT_WIDTH) -> preview.Thumbnail:
    if not 0 <= index < deck.page_count:
        raise IndexError(index)
    image = _scaled(deck.pngs[index], width)
    name = deck.titles[index]
    return preview.Thumbnail(index, image.tobytes("png"), image.width, image.height,
                             preview.page_caption(name), titles.safe_filename(name))


def _arrange(app, slides, pages: Sequence[Page]) -> None:
    """Importa cada apresentação adicional só uma vez e move os objetos nativos."""
    offsets = {pages[0][0]: (0, slides.Count)}
    order: list[int] = []
    for path, index in pages:
        if path not in offsets:
            start = slides.Count
            with office._no_macros(app):
                count = slides.InsertFromFile(str(path), start)
            offsets[path] = start, count
        start, count = offsets[path]
        if not 0 <= index < count:
            raise SlidecutError(f"Slide {index + 1} fora de {path.name}.")
        order.append(start + index + 1)

    # Uma única exclusão em lote evita uma chamada COM por slide descartado.
    wanted = set(order)
    remove = tuple(n for n in range(1, slides.Count + 1) if n not in wanted)
    if remove:
        slides.Range(remove).Delete()
    if order == sorted(wanted):
        return

    # A identidade do slide permanece mesmo quando a posição muda.
    ids = {n: slides.Item(i).SlideID for i, n in enumerate(sorted(wanted), 1)}
    seen: set[int] = set()
    for position, number in enumerate(order, 1):
        slide = slides.FindBySlideID(ids[number])
        if number in seen:
            slide = slide.Duplicate().Item(1)
        seen.add(number)
        if slide.SlideIndex != position:
            slide.MoveTo(position)


def _save(app, pages: Sequence[Page], target: Path) -> None:
    deck = _open_copy(app, pages[0][0])
    try:
        _arrange(app, deck.Slides, pages)
        if deck.Slides.Count != len(pages):
            raise SlidecutError("A quantidade de slides gerada diverge da seleção.")
        deck.SaveCopyAs(str(target), FORMATS[target.suffix.lower()])
    finally:
        deck.Close()
    if not target.is_file() or not target.stat().st_size:
        raise SlidecutError(f"O PowerPoint não gravou {target.name}.")


def _write(jobs: list[tuple[list[Page], Path]], on_progress: Progress | None) -> list[Path]:
    """Gera tudo em área temporária antes de publicar, sempre com criação exclusiva."""
    sources = {path: _source(path) for path in {p for pages, _ in jobs for p, _ in pages}}
    for pages, target in jobs:
        if not pages:
            raise SlidecutError("Selecione pelo menos um slide para salvar.")
        if target.suffix.lower() not in FORMATS:
            raise SlidecutError("Use a extensão PPT ou PPTX para salvar.")
        if target.exists():
            raise SlidecutError(f"O arquivo {target.name} já existe. Escolha outro nome.")

    outdir = jobs[0][1].parent
    outdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=outdir) as directory:
        staging = Path(directory)

        def save_all(app) -> None:
            for i, (pages, target) in enumerate(jobs, 1):
                if on_progress:
                    on_progress(f"Salvando {i} de {len(jobs)} · {target.name}")
                normalized = [(sources[p], index) for p, index in pages]
                _save(app, normalized, staging / target.name)

        _run(save_all)
        for _, target in jobs:
            # O PowerPoint COM é exclusivo do Windows. No mesmo volume o
            # rename no Windows é atômico e recusa um destino que já exista.
            (staging / target.name).rename(target)
    return [target for _, target in jobs]


def export(pages: Sequence[Page], target: str | Path) -> Path:
    """Salva uma apresentação editável em um novo arquivo PPT ou PPTX."""
    return _write([(list(pages), Path(target).expanduser().absolute())], None)[0]


def write_chapters(
    pages: Sequence[Page],
    chapters: Sequence[split.Chapter],
    outdir: str | Path,
    numbered: bool = True,
    on_progress: Progress | None = None,
    extension: str | None = None,
) -> list[Path]:
    """Grava um arquivo por corte, com a extensão da primeira apresentação."""
    if not pages or not chapters:
        raise SlidecutError("Selecione pelo menos um slide para salvar.")
    folder = Path(outdir).expanduser().resolve()
    extension = extension or Path(pages[0][0]).suffix.lower()
    if extension not in FORMATS:
        raise SlidecutError("Use a extensão PPT ou PPTX.")
    width = max(2, len(str(len(chapters))))
    jobs = []
    taken: set[str] = set()
    for index, chapter in enumerate(chapters, 1):
        prefix = f"{index:0{width}d} - " if numbered else ""
        stem = prefix + titles.safe_filename(chapter.title)
        target = folder / f"{stem}{extension}"
        serial = 2
        while target.name.casefold() in taken or target.exists():
            target = folder / f"{stem} ({serial}){extension}"
            serial += 1
        taken.add(target.name.casefold())
        jobs.append(([pages[i] for i in chapter.page_numbers], target))
    return _write(jobs, on_progress)
