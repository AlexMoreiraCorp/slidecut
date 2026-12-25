"""Plano de edição não destrutiva. O projeto referencia os originais, nunca os temporários."""

from __future__ import annotations

import json
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from . import analyze, convert, core, preview, split, titles
from .errors import SlidecutError

SLIDES = {".ppt", ".pptx"}


@dataclass(frozen=True)
class Page:
    source: Path
    index: int
    title: str
    cut: bool = False
    keep: bool = True
    matrix: bool = False


@dataclass(frozen=True)
class State:
    pages: tuple[Page, ...]
    prefix: str = ""
    suffix: str = ""
    numbered: bool = False

    def edit(self, action: str, index: int, target: int | None = None) -> State:
        pages = list(self.pages)
        if action == "move" and target is not None and 0 <= target < len(pages):
            pages.insert(target, pages.pop(index))
        elif action == "duplicate":
            pages.insert(index + 1, replace(pages[index], matrix=False, cut=False))
        elif action == "delete":
            if len(pages) == 1:
                raise ValueError("Mantenha ao menos uma página no projeto.")
            pages.pop(index)
        else:
            raise ValueError("Movimento inválido.")
        return replace(self, pages=tuple(pages))


@dataclass(frozen=True)
class Project:
    source: Path
    slides: bool
    state: State
    per_sheet: int
    ascii_only: bool

    @property
    def sources(self) -> list[Path]:
        return list(dict.fromkeys([self.source, *(p.source for p in self.state.pages)]))

    def save(self, path: Path) -> None:
        if any(p.drive.startswith("\\\\") for p in self.sources):
            raise ValueError("Salve os originais em uma unidade local antes de criar o projeto.")
        if path.suffix.lower() != ".slidecut":
            raise ValueError("Use a extensão .slidecut para o projeto.")
        data = {"version": 1, **asdict(self)}
        data["files"] = {str(p): stamp(p) for p in self.sources}
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8",
                                         delete=False) as handle:
            temp = Path(handle.name)
            try:
                json.dump(data, handle, default=str, ensure_ascii=False, indent=2)
            except Exception:
                handle.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path) -> Project:
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("Arquivo de projeto grande demais.")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (data["version"] != 1 or type(data["per_sheet"]) is not int
                    or data["per_sheet"] not in (1, 2, 3, 4)):
                raise ValueError
            state = data["state"]
            pages = tuple(Page(**{**p, "source": Path(p["source"])}) for p in state["pages"])
            if not pages or len(pages) > 20000 or sum(p.matrix is True for p in pages) > 1:
                raise ValueError
            for p in pages:
                if (type(p.index) is not int or p.index < 0 or not isinstance(p.title, str)
                        or not all(type(b) is bool for b in (p.keep, p.cut, p.matrix))):
                    raise ValueError
            if (not all(type(b) is bool for b in
                        (data["slides"], data["ascii_only"], state["numbered"]))
                    or not all(isinstance(state[k], str) for k in ("prefix", "suffix"))):
                raise ValueError
            plan = cls(Path(data["source"]), data["slides"], State(**{**state, "pages": pages}),
                       data["per_sheet"], data["ascii_only"])
            for file in plan.sources:
                if (not file.is_absolute() or file.drive.startswith("\\\\")
                        or file.suffix.lower() not in (SLIDES if plan.slides else convert.SUPPORTED_INPUTS)):
                    raise ValueError
                if data["files"][str(file)] != stamp(file):
                    raise SlidecutError(f"O original foi alterado desde a gravação do projeto.\n{file}")
            return plan
        except (TypeError, KeyError, ValueError, RecursionError) as exc:
            raise ValueError("Projeto Slidecut inválido ou de versão incompatível.") from exc


def stamp(path: Path) -> list[int]:
    info = path.stat()
    return [info.st_size, info.st_mtime_ns]


@dataclass
class Asset:
    document: object
    thumbs: list[preview.Thumbnail]
    original: list[int]

    def pages(self) -> tuple[Page, ...]:
        marked = set(self.document.suggested_dividers)
        return tuple(Page(self.document.source, t.index, t.title, t.index in marked)
                     for t in self.thumbs)


def prepare(source: Path, workdir: Path, slides: bool, width: int, progress) -> Asset:
    before = stamp(source)
    folder = Path(tempfile.mkdtemp(dir=workdir))
    if slides:
        from . import powerpoint
        doc = powerpoint.prepare(source, folder, on_progress=progress)
        thumbs = [powerpoint.render_page(doc, i, width) for i in range(doc.page_count)]
    else:
        doc = core.prepare(source, folder, on_progress=progress)
        thumbs = list(preview.render_thumbnails(doc.pdf_path, width))
    if not thumbs:
        raise SlidecutError(f"{source.name} não tem páginas.")
    if before != stamp(source):
        raise SlidecutError(f"{source.name} foi alterado durante a leitura. Abra de novo.")
    return Asset(doc, thumbs, before)


def colors_for(pages, assets):
    return [replace(assets[p.source].document.colors[p.index], index=i)
            for i, p in enumerate(pages)]


def suggested(pages, assets):
    colors = colors_for(pages, assets)
    return analyze.find_dividers(pages[0].source, colors=colors)


def export(plan: Project, assets: dict[Path, Asset], outdir: Path, progress,
           single: bool = False) -> core.ProcessResult:
    """Exporta uma cópia única ou por cortes, na ordem em que a grade é exibida."""
    pages = plan.state.pages
    for file in plan.sources:
        if stamp(file) != assets[file].original:
            raise SlidecutError(f"O original mudou. Abra novamente antes de exportar.\n{file}")
    dividers = [0] if single else [i for i, p in enumerate(pages) if p.cut]
    excluded = {i for i, p in enumerate(pages) if not p.keep}
    if not dividers or len(excluded) == len(pages):
        raise SlidecutError("Marque um corte e mantenha ao menos uma página.")
    names = {}
    for i in dividers:
        p = pages[i]
        names[i] = (f"{plan.source.stem} - editado" if single else
                    p.title.strip() or assets[p.source].thumbs[p.index].title)
    state = plan.state
    color = assets[plan.source].document.divider_color_hex
    if plan.slides:
        from . import powerpoint
        chapters = split.build_chapters(dividers, len(pages), [
            titles.decorate(name, state.prefix, state.suffix, plan.ascii_only)
            for name in names.values()
        ], excluded)
        files = powerpoint.write_chapters([(p.source, p.index) for p in pages], chapters,
                                          outdir, numbered=state.numbered and not single,
                                          on_progress=progress, extension=plan.source.suffix.lower())
        return core.ProcessResult(color, chapters, outdir, files)

    source = assets[plan.source].document
    with tempfile.TemporaryDirectory(prefix="slidecut-ordem-") as temp:
        if (len(pages) != source.page_count or
                any(p.source != plan.source or p.index != i for i, p in enumerate(pages))):
            from contextlib import ExitStack

            from pypdf import PdfReader, PdfWriter
            progress("Montando as páginas na ordem escolhida…")
            path = Path(temp) / "montagem.pdf"
            with ExitStack() as stack:
                readers = {file: PdfReader(stack.enter_context(
                    assets[file].document.pdf_path.open("rb"))) for file in plan.sources}
                writer = PdfWriter()
                for page in pages:
                    writer.add_page(readers[page.source].pages[page.index])
                writer.write(str(path))
            source = core.PreparedDocument(plan.source, path, len(pages), dividers, color)
        return core.cut_at(source, dividers, outdir=outdir, ascii_only=plan.ascii_only,
                           custom_titles=names, per_sheet=plan.per_sheet,
                           prefix=state.prefix, suffix=state.suffix, excluded_pages=excluded,
                           numbered=state.numbered and not single, on_progress=progress)


def batch_slides(files, folder, prefix, suffix, numbered, progress, item):
    """Cada apresentação gera seus próprios cortes no formato original."""
    from . import powerpoint
    results = []
    for n, source in enumerate(files, 1):
        item(n, len(files), source)
        try:
            with tempfile.TemporaryDirectory(prefix="slidecut-ppt-") as temp:
                deck = powerpoint.prepare(source, Path(temp), on_progress=progress)
                if not deck.suggested_dividers:
                    raise SlidecutError("Sem divisores por cor. Abra no modo individual para marcar.")
                chapters = split.build_chapters(deck.suggested_dividers, deck.page_count, [
                    titles.decorate(deck.titles[i], prefix, suffix) for i in deck.suggested_dividers
                ])
                outputs = powerpoint.write_chapters([(source, i) for i in range(deck.page_count)],
                    chapters, folder / source.stem, numbered=numbered, on_progress=progress)
                results.append(core.BatchItemResult(source, ok=True, written=outputs))
        except Exception as exc:
            results.append(core.BatchItemResult(source, ok=False, error=str(exc)))
    return results
