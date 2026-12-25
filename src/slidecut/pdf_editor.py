"""Editor local de PDF. As coordenadas das ações são as da página exibida, em pontos."""

from __future__ import annotations

import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from inspect import signature
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Literal

import pymupdf as pdf

from . import resources, theme

Point = tuple[float, float]
INK = (0.06, 0.16, 0.34)
HAS_REWRITE = hasattr(pdf.Document, "rewrite_images")
HAS_OBJSTMS = "use_objstms" in signature(pdf.Document.save).parameters


@dataclass(frozen=True)
class Edit:
    page: int
    tool: Literal["rotate", "highlight", "pen", "image", "text"]
    points: tuple[Point, ...] = ()
    text: str = ""
    size: int = 14
    image: bytes = b""

    def apply(self, doc: pdf.Document) -> None:
        page = doc[self.page]
        if self.tool == "rotate":
            page.set_rotation((page.rotation + 90) % 360)
            return
        inverse = page.derotation_matrix
        if not self.points or any(not page.rect.contains(pdf.Point(p)) for p in self.points):
            raise ValueError("Comece e termine dentro da página.")
        if self.tool == "text":
            if not self.text.strip():
                raise ValueError("Digite o texto antes de posicioná-lo na página.")
            if not 6 <= self.size <= 96:
                raise ValueError("Escolha um tamanho entre 6 e 96 pontos.")
            if not self.text.isprintable() or not all(ord(c) <= 255 for c in self.text):
                raise ValueError("Use uma linha de texto com caracteres do alfabeto latino.")
            x, y = self.points[0]
            width = pdf.get_text_length(self.text, fontsize=self.size)
            if x + width > page.rect.width or y + 1.4 * self.size > page.rect.height:
                raise ValueError("O texto não cabe aqui. Reduza a fonte ou clique mais à esquerda e acima.")
            origin = pdf.Point(x, y + 1.075 * self.size) * inverse
            page.insert_text(origin, self.text, fontsize=self.size, color=INK, rotate=page.rotation)
        elif self.tool == "pen":
            if len(self.points) < 2:
                raise ValueError("Arraste a caneta para desenhar a assinatura.")
            page.draw_polyline([pdf.Point(p) * inverse for p in self.points], color=INK,
                               width=1.6, lineCap=1, lineJoin=1, closePath=False)
        elif self.tool in {"highlight", "image"}:
            rect = pdf.Rect(*self.points[0], *self.points[-1]).normalize() * inverse
            if min(rect.width, rect.height) < 2:
                raise ValueError("Arraste o mouse para delimitar uma área maior.")
            if self.tool == "image":
                page.insert_image(rect, stream=self.image, rotate=page.rotation, keep_proportion=True)
            else:
                page.draw_rect(rect, color=None, fill=(1, 0.8, 0), fill_opacity=0.34)
        else:
            raise ValueError("Ferramenta desconhecida.")


class PdfSession:
    """Guarda as ações, sem duplicar o PDF inteiro a cada pincelada."""

    def __init__(self, source: Path):
        self.source = source
        self.original = source.read_bytes()
        self.doc = pdf.open(stream=self.original, filetype="pdf")
        if (not self.doc.is_pdf or self.doc.needs_pass or not self.doc.page_count
                or not self.doc.permissions & pdf.PDF_PERM_MODIFY):
            self.doc.close()
            raise ValueError("Escolha um PDF com páginas, sem senha e com permissão de edição.")
        self.history: list[Edit] = []
        self.future: list[Edit] = []
        self.saved: tuple[Edit, ...] = ()

    def add(self, action: Edit) -> None:
        try:
            action.apply(self.doc)
        except Exception:
            # Uma operação nativa pode ter escrito parte do conteúdo antes de falhar.
            self._rebuild()
            raise
        self.history.append(action)
        self.future.clear()

    def _rebuild(self) -> None:
        self.doc.close()
        self.doc = pdf.open(stream=self.original, filetype="pdf")
        for action in self.history:
            action.apply(self.doc)

    def undo(self) -> int:
        action = self.history.pop()
        self.future.append(action)
        self._rebuild()
        return action.page

    def redo(self) -> int:
        action = self.future[-1]
        action.apply(self.doc)
        self.future.pop()
        self.history.append(action)
        return action.page

    def save_copy(self, target: Path, *, compress_images: bool = False) -> int:
        """Grava uma cópia validada sem substituir arquivos nem degradar a prévia."""
        if target.suffix.lower() != ".pdf":
            raise ValueError("Use a extensão .pdf para a cópia.")
        if target.resolve() == self.source.resolve() or target.exists():
            raise FileExistsError("Esse nome já existe. Escolha outro para preservar o arquivo.")
        options = dict(garbage=3, deflate=True, deflate_images=True, deflate_fonts=True)
        if HAS_OBJSTMS:
            options["use_objstms"] = 1
        edits = tuple(self.history)
        with pdf.open(stream=self.original, filetype="pdf") as doc:
            for edit in edits:
                edit.apply(doc)
            count = doc.page_count
            output = doc.tobytes(**options)
            if compress_images:
                if not HAS_REWRITE:
                    raise ValueError("Esta versão do PyMuPDF não suporta reduzir imagens.")
                doc.rewrite_images(dpi_threshold=180, dpi_target=144, quality=78, bitonal=False)
                compact = doc.tobytes(**options)
                if len(compact) < len(output):
                    output = compact
        if not edits and len(self.original) <= len(output):
            output = self.original
        with pdf.open(stream=output, filetype="pdf") as check:
            if check.page_count != count or check.is_repaired:
                raise ValueError("Falha ao verificar as páginas da cópia.")
        stream = target.open("xb")
        try:
            with stream:
                stream.write(output)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        self.saved = edits
        return len(output)


def _size(size: int) -> str:
    amount = size / 1024
    label = f"{amount:.1f} KB" if amount < 1024 else f"{amount / 1024:.2f} MB"
    return label.replace(".", ",")


TOOLS = {
    "pan": ("Mover a prévia", "Arraste a página ampliada ou use a roda do mouse para navegar."),
    "text": ("Inserir texto", "Digite uma linha e clique onde deseja inserir o texto."),
    "highlight": ("Realçar trecho", "Arraste sobre a área que quer destacar em amarelo."),
    "pen": ("Desenhar assinatura", "Arraste sobre a página para assinar à mão livre, traço a traço."),
    "image": ("Assinar com imagem", "Escolha uma imagem e arraste na página para definir o tamanho."),
}


class PdfEditor(tk.Toplevel):
    def __init__(self, parent: tk.Misc, session: PdfSession, outdir: Path | None):
        super().__init__(parent, background=theme.PAPER)
        self.session = session
        requested = Path(outdir) if outdir else session.source.parent
        self.outdir = next((path for path in (requested, *requested.parents) if path.is_dir()),
                           Path.home())
        self.fonts = theme.Fonts(self)
        self.title(f"Editar PDF  ·  {session.source.name}  —  Slidecut")
        with suppress(tk.TclError):
            self.iconbitmap(default=str(resources.icon_path()))
        self.geometry(f"{min(1200, self.winfo_screenwidth()-60)}x{min(810, self.winfo_screenheight()-100)}")
        self.minsize(770, 520)
        self.transient(parent.winfo_toplevel())
        self.page = 0
        self.zoom = 1.0
        self.tool = tk.StringVar(self, "pan")
        self.compress = tk.BooleanVar(self, False)
        self.signature = b""
        self.points: list[Point] = []
        self._resize_job = None
        self._saving = False
        self._build_bar()
        self._build_tools()
        self._build_preview()
        self._select_tool()
        self.protocol("WM_DELETE_WINDOW", self._close)
        # O grab bloqueia cliques no conteúdo, mas o Windows ainda pode enviar
        # um pedido de fechamento diretamente à janela principal pela barra de tarefas.
        owner = parent.winfo_toplevel()
        on_close = owner.protocol("WM_DELETE_WINDOW")
        owner.protocol("WM_DELETE_WINDOW", self.register(self._close))

        def restore_owner(event):
            if event.widget is self and owner.winfo_exists():
                owner.protocol("WM_DELETE_WINDOW", on_close)

        self.bind("<Destroy>", restore_owner)
        self.bind("<Control-z>", lambda _: self._history(False))
        self.bind("<Control-y>", lambda _: self._history(True))
        self.bind("<Control-s>", lambda _: self._save())
        self.bind("<Escape>", lambda _: self._cancel_tool())
        self.grab_set()

    def _build_bar(self) -> None:
        top = tk.Frame(self, bg=theme.INK, padx=16, pady=11)
        top.pack(fill="x")
        tk.Label(top, text="Editor de PDF", bg=theme.INK, fg=theme.SURFACE,
                 font=self.fonts.brand).pack(side="left")
        theme.RoundedButton(top, "Salvar cópia…", self._save, "primary", self.fonts,
                            theme.INK).pack(side="right")
        self.redo = theme.RoundedButton(top, "Refazer", lambda: self._history(True),
                                       fonts=self.fonts, background=theme.INK)
        self.undo = theme.RoundedButton(top, "Desfazer", lambda: self._history(False),
                                       fonts=self.fonts, background=theme.INK)
        self.redo.pack(side="right", padx=(6, 18))
        self.undo.pack(side="right")
        foot = tk.Frame(self, bg=theme.SURFACE_SUNK, padx=14, pady=9)
        foot.pack(side="bottom", fill="x")
        self.notice = tk.Label(foot, bg=theme.SURFACE_SUNK, fg=theme.INK,
                               font=self.fonts.small, anchor="w")
        self.notice.pack(side="left", fill="x", expand=True)
        tk.Label(foot, text=f"Original   {_size(len(self.session.original))}",
                 bg=theme.SURFACE_SUNK, fg=theme.SLATE, font=self.fonts.small).pack(side="right")

    def _build_tools(self) -> None:
        panel = tk.Frame(self, bg=theme.SURFACE)
        panel.pack(side="left", fill="y")
        view = tk.Canvas(panel, bg=theme.SURFACE, bd=0, highlightthickness=0)
        scrollbar = ttk.Scrollbar(panel, command=view.yview)
        view.configure(yscrollcommand=scrollbar.set)
        view.pack(side="left", fill="y")
        sidebar = tk.Frame(view, bg=theme.SURFACE, padx=15, pady=13)
        view.create_window(0, 0, anchor="nw", window=sidebar)

        def fit(_event):
            height = sidebar.winfo_reqheight()
            view.configure(width=sidebar.winfo_reqwidth(), scrollregion=view.bbox("all"))
            if view.winfo_height() < height:
                scrollbar.pack(side="left", fill="y")
            else:
                scrollbar.pack_forget()
                view.yview_moveto(0)

        def scroll(event):
            if scrollbar.winfo_ismapped():
                view.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"

        def reveal(event):
            if scrollbar.winfo_ismapped():
                y = event.widget.winfo_y()
                if y < view.canvasy(0) or y + event.widget.winfo_height() > view.canvasy(view.winfo_height()):
                    view.yview_moveto(y / sidebar.winfo_reqheight())

        def label(caption, section=False):
            tk.Label(sidebar, bg=theme.SURFACE, text=caption, anchor="w", justify="left",
                     fg=theme.INK if section else theme.SLATE, wraplength=225,
                     font=self.fonts.chapter if section else self.fonts.small).pack(fill="x", pady=3)

        label("FERRAMENTAS", True)
        for key, (title, _) in TOOLS.items():
            tk.Radiobutton(sidebar, text=title, value=key, variable=self.tool, indicatoron=False,
                           command=self._select_tool, padx=10, pady=5, anchor="w", cursor="hand2",
                           bd=0, relief="flat", offrelief="flat", highlightthickness=1,
                           highlightbackground=theme.SURFACE, highlightcolor=theme.FOCUS,
                           font=self.fonts.body_bold, fg=theme.INK, bg=theme.SURFACE,
                           activebackground=theme.FOCUS_SOFT, selectcolor=theme.FOCUS_SOFT).pack(fill="x")
        label("A assinatura é visual, sem certificado digital.")
        ttk.Separator(sidebar).pack(fill="x", pady=9)
        ttk.Button(sidebar, text="Girar página 90°", style="Quiet.TButton",
                   command=lambda: self._apply(Edit(self.page, "rotate"))).pack(fill="x")
        ttk.Separator(sidebar).pack(fill="x", pady=9)
        label("REDUZIR TAMANHO", True)
        label("A cópia é otimizada sem perda de qualidade por padrão.")
        if HAS_REWRITE:
            tk.Checkbutton(sidebar, text="Compactar imagens", variable=self.compress,
                           bg=theme.SURFACE, activebackground=theme.SURFACE, anchor="w",
                           fg=theme.INK, font=self.fonts.body_bold).pack(fill="x", pady=(6, 0))
            label("Alvo de 144 dpi. Pode diminuir a nitidez.")
        view.bind("<Configure>", fit)
        sidebar.bind("<Configure>", fit)
        for widget in [view, sidebar, *sidebar.winfo_children()]:
            widget.bind("<MouseWheel>", scroll)
            widget.bind("<FocusIn>", reveal)

    def _build_preview(self) -> None:
        bar = tk.Frame(self, bg=theme.SURFACE_SUNK, padx=12, pady=8)
        bar.pack(fill="x")
        def button(title, callback):
            control = theme.RoundedButton(bar, title, callback, fonts=self.fonts,
                                          background=theme.SURFACE_SUNK, padx=9, pady=5)
            control.pack(side="left", padx=3)
            return control

        self.previous = button("‹", lambda: self._navigate(-1))
        self.counter = tk.Label(bar, font=self.fonts.body, bg=theme.SURFACE_SUNK, fg=theme.INK)
        self.counter.pack(side="left", padx=5)
        self.next = button("›", lambda: self._navigate(1))
        button("−", lambda: self._zoom(0.8))
        button("Ajustar", lambda: self._zoom(0))
        button("+", lambda: self._zoom(1.25))
        self.zoom_label = tk.Label(bar, font=self.fonts.small, bg=theme.SURFACE_SUNK, fg=theme.SLATE)
        self.zoom_label.pack(side="left", padx=5)
        self.context = tk.Frame(self, bg=theme.SURFACE, padx=12, pady=7)
        self.content = ttk.Entry(self.context, font=self.fonts.body)
        self.content.pack(side="left", fill="x", expand=True)
        self.size = ttk.Spinbox(self.context, from_=6, to=96, width=4)
        self.size.set(14)
        self.size.pack(side="left", padx=6)
        tk.Label(self.context, text="pt", bg=theme.SURFACE, fg=theme.INK).pack(side="left")
        self.preview = tk.Frame(self, bg=theme.PAPER)
        self.preview.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.preview, bg=theme.PAPER, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._resize)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<MouseWheel>", self._scroll)
        self.overlay = theme.WaitOverlay(self, self.fonts)

    def _scroll(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _select_tool(self) -> None:
        if self._saving:
            return
        key = self.tool.get()
        self.context.pack_forget()
        if key == "text":
            self.context.pack(fill="x", before=self.preview)
            self.content.focus_set()
        if key == "image":
            path = filedialog.askopenfilename(parent=self, title="Escolha sua assinatura",
                                              filetypes=[("Imagem PNG ou JPEG", "*.png *.jpg *.jpeg")])
            if not path:
                self._cancel_tool()
                return
            try:
                self.signature = Path(path).read_bytes()
                pdf.Pixmap(self.signature)
            except Exception as exc:
                messagebox.showerror("Imagem inválida", str(exc), parent=self)
                self._cancel_tool()
                return
        self.canvas.configure(cursor="hand2" if key == "pan" else "crosshair")
        self.notice.configure(text=TOOLS[key][1], fg=theme.INK)

    def _cancel_tool(self) -> None:
        self.points.clear()
        self.canvas.delete("draft")
        self.tool.set("pan")
        self._select_tool()

    def _resize(self, _event) -> None:
        if self._saving:
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(80, self._render)

    def _navigate(self, delta: int) -> None:
        if not self._saving and 0 <= self.page + delta < len(self.session.doc):
            self.page += delta
            self._render(reset=True)

    def _zoom(self, factor: float) -> None:
        if self._saving:
            return
        self.zoom = min(5, max(0.5, self.zoom * factor)) if factor else 1
        self._render(reset=True)

    def _render(self, reset=False) -> None:
        if self._saving:
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
            self._resize_job = None
        canvas = self.canvas
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= 28 or height <= 28:
            return
        page = self.session.doc[self.page]
        w, h = page.rect.width, page.rect.height
        fit = min((width - 28) / w, (height - 28) / h)
        self.scale = min(fit * self.zoom, 5000 / max(w, h))
        pixmap = page.get_pixmap(matrix=pdf.Matrix(self.scale, self.scale))
        self.photo = tk.PhotoImage(master=self, data=pixmap.tobytes("ppm"), format="PPM")
        self.offset = (max(14, (width - pixmap.width) // 2), max(14, (height - pixmap.height) // 2))
        canvas.delete("all")
        canvas.create_image(*self.offset, image=self.photo, anchor="nw")
        canvas.configure(scrollregion=(0, 0, pixmap.width + 2*self.offset[0], pixmap.height + 2*self.offset[1]))
        if reset:
            canvas.xview_moveto(0)
            canvas.yview_moveto(0)
        self.points.clear()
        count = len(self.session.doc)
        self.counter.configure(text=f"Página {self.page + 1} de {count}")
        self.zoom_label.configure(text=f"{self.scale / fit:.0%}")
        self.previous.configure(state="normal" if self.page else "disabled")
        self.next.configure(state="normal" if self.page + 1 < count else "disabled")
        self.undo.configure(state="normal" if self.session.history else "disabled")
        self.redo.configure(state="normal" if self.session.future else "disabled")

    def _point(self, event) -> Point:
        return ((self.canvas.canvasx(event.x) - self.offset[0]) / self.scale,
                (self.canvas.canvasy(event.y) - self.offset[1]) / self.scale)

    def _press(self, event) -> None:
        if self._saving or not hasattr(self, "scale"):
            return
        if self.tool.get() == "pan":
            self.canvas.scan_mark(event.x, event.y)
        else:
            self.points = [self._point(event)]

    def _motion(self, event) -> None:
        if self.tool.get() == "pan":
            self.canvas.scan_dragto(event.x, event.y, gain=1)
            return
        if not self.points:
            return
        pen = self.tool.get() == "pen"
        x, y = self.points[-1]
        coords = (self.offset[0] + x*self.scale, self.offset[1] + y*self.scale,
                  self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))
        if pen:
            self.canvas.create_line(*coords, fill=theme.INK, width=2, tags="draft")
            self.points.append(self._point(event))
        elif self.tool.get() in ("image", "highlight"):
            self.canvas.delete("draft")
            self.canvas.create_rectangle(*coords, outline=theme.FOCUS, width=2, tags="draft")

    def _release(self, event) -> None:
        self.canvas.delete("draft")
        if not self.points:
            return
        tool = self.tool.get()
        if tool != "text":
            last = self._point(event)
            if last != self.points[-1]:
                self.points.append(last)
        points = tuple(self.points)
        self.points.clear()
        if tool == "text":
            try:
                size = int(self.size.get())
            except ValueError:
                self.notice.configure(text="Digite um tamanho de fonte em pontos.", fg=theme.DANGER_DARK)
                return
            action = Edit(self.page, "text", points, text=self.content.get(), size=size)
        else:
            action = Edit(self.page, tool, points, image=self.signature if tool == "image" else b"")
        self._apply(action)

    def _apply(self, action: Edit) -> None:
        if self._saving:
            return
        try:
            self.session.add(action)
        except Exception as exc:
            self.notice.configure(text=str(exc), fg=theme.DANGER_DARK)
            return
        self._render()
        self.notice.configure(text=TOOLS[self.tool.get()][1], fg=theme.INK)

    def _history(self, redo: bool) -> None:
        if self._saving:
            return
        available = self.session.future if redo else self.session.history
        if available:
            self.page = self.session.redo() if redo else self.session.undo()
            self._render()
            self.notice.configure(text="Alteração refeita." if redo else "Alteração desfeita.", fg=theme.INK)

    def _save(self) -> None:
        if self._saving:
            return
        path = filedialog.asksaveasfilename(parent=self, title="Salvar uma nova cópia",
                initialdir=self.outdir, initialfile=f"{self.session.source.stem} - editado.pdf",
                filetypes=[("PDF", "*.pdf")], defaultextension=".pdf", confirmoverwrite=False)
        if not path:
            return
        # PyMuPDF não pode renderizar na thread Tk enquanto compacta na outra.
        self._saving = True
        if self._resize_job:
            self.after_cancel(self._resize_job)
            self._resize_job = None
        self.overlay.show("Otimizando e verificando a cópia…")
        executor = ThreadPoolExecutor(max_workers=1)
        result = executor.submit(self.session.save_copy, Path(path), compress_images=self.compress.get())
        executor.shutdown(wait=False)

        def check() -> None:
            if not result.done():
                self.after(60, check)
                return
            self.overlay.hide()
            self._saving = False
            self._render()
            try:
                size = result.result()
            except Exception as exc:
                messagebox.showerror("Não foi possível salvar", str(exc), parent=self)
                return
            original = len(self.session.original)
            ratio = f"  ·  {1 - size/original:.1%} menor" if size < original else ""
            self.notice.configure(text=f"Cópia salva  ·  {_size(size)}{ratio}", fg=theme.KEEP)
            self.outdir = Path(path).parent

        self.after(60, check)

    def _close(self) -> None:
        if self._saving:
            return
        if tuple(self.session.history) != self.session.saved and not messagebox.askyesno(
                "Alterações pendentes", "Fechar sem salvar as últimas alterações?", parent=self):
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self.session.doc.close()
        self.destroy()


def open_editor(parent: tk.Misc, source: Path, outdir: Path | None = None) -> PdfEditor | None:
    """Abre o editor sobre a janela principal, sem substituir o arquivo original."""
    try:
        session = PdfSession(Path(source))
        if session.doc.get_sigflags() > 0 and not messagebox.askokcancel(
                "Documento assinado", "Editar ou otimizar o PDF pode invalidar assinaturas existentes "
                "na cópia. O original será preservado. Continuar?", parent=parent):
            session.doc.close()
            return None
        return PdfEditor(parent, session, outdir)
    except Exception as exc:
        messagebox.showerror("Não foi possível abrir o PDF", str(exc), parent=parent)
        return None
