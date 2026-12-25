"""Janela do slidecut.

Duas telas:

1. Abrir: escolher o arquivo, arrastando para a janela ou pelo seletor.
2. Folha de contato: todas as paginas em miniatura. A deteccao por cor entra
   como sugestao inicial; quem decide onde cortar e o usuario. A folha se
   reorganiza em capitulos conforme as marcas mudam, entao da para ver os
   arquivos se formando antes de gerar.

O visual vem de theme.py. A conversao e o corte vivem em core.py; aqui so tem
tela.
"""

from __future__ import annotations

import atexit
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import (
    __version__,
    analyze,
    convert,
    core,
    home,
    layout,
    preview,
    project,
    resources,
    split,
    theme,
    titles,
    updates,
)
from .editing import PPT_TYPES, SheetEditor
from .errors import SlidecutError

try:  # arrastar arquivo para a janela; a aplicacao funciona sem isso
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:  # pragma: no cover - depende do ambiente
    DND_FILES = None
    TkinterDnD = None

WINDOW_TITLE = "slidecut"
VERSION_LABEL = f"v{__version__}"
UPDATE_INTERVAL_MS = 6 * 60 * 60 * 1000
CREDIT = "Desenvolvido por Alex Moreira Productions"
WINDOW_WIDTH, WINDOW_HEIGHT = 1320, 860
"""Tamanho alvo numa tela grande. fit_window_geometry() encolhe isto para caber
em telas menores, ate o piso de MIN_SIZE."""
MIN_SIZE = (1080, 700)
"""A janela cresceu quando a tela de selecao ganhou o painel lateral: no tamanho
antigo, abrir uma pagina de perto espremia a grade a uma coluna."""

THUMBNAIL_WIDTH = 168
CARD_PAD = 10
SCROLL_STEP = 90
"""Pixels por notch do mouse na folha de paginas. Sem um valor fixo, o Windows
rola em fracoes de pixel — a causa do rastro visivel ao usar a roda do mouse."""
EVENTS_PER_TICK = 6
REFLOW_DELAY_MS = 120
"""Reagrupar 145 cartoes a cada clique engasgaria. O cartao clicado responde na
hora; o reagrupamento por capitulo espera o usuario parar de clicar."""

CARD_WIDTH = THUMBNAIL_WIDTH + 34
CARD_EXTRA_HEIGHT = 230
NAME_ROW_HEIGHT = 98
"""Espaco abaixo da miniatura: a marca de corte, o "entra no corte", a legenda e
o campo de nome com a previa — reservados tambem nas paginas sem corte, para a
grade nunca mudar de forma quando uma marca liga ou desliga."""

INSPECTOR_WIDTH = 460
INSPECT_DOCKED_WIDTH = 340
"""Largura do painel lateral, e da pagina dentro dele. A pagina fica menor que o
painel para os botoes de acao caberem sem rolagem na janela minima; dois cliques
pedem o render grande, que aproveita a largura toda."""

CUT_ON_LABEL = "CORTA AQUI"
CUT_OFF_LABEL = "marcar corte aqui"
"""A marca de corte virou um alvo com nome escrito: antes, clicar em qualquer
canto do cartao ligava o corte, e quem ligava sem querer nao achava como
desligar. Sem icone de tesoura — o glifo nao existe na fonte da interface no
Windows e sai desenhado torto; a faixa laranja ja diz o que e."""

DEFAULT_PER_SHEET = 2
"""Padrao pedido: dois slides por folha. Corta as folhas pela metade e o texto
continua legivel impresso."""

LAYOUT_CHOICES = [
    ("1 — uma página por folha (original)", 1),
    ("2 — duas páginas por folha", 2),
    ("3 — três páginas por folha", 3),
    ("4 — quatro páginas por folha", 4),
]

MODE_CHOICES = [
    ("Converter em PDF, cortar e editar", "cortar"),
    ("Cortar slides", "slides"),
    ("Só converter e organizar", "converter"),
]

TARGET_CHOICES = [
    ("PDF", "pdf"),
    ("Documento do Word (.docx)", "docx"),
]

PRIMARY_TYPES = [
    ("Apresentações, documentos e PDF", "*.pptx *.ppt *.odp *.pps *.ppsx *.docx *.doc *.odt *.pdf"),
    ("Apresentações", "*.pptx *.ppt *.odp *.pps *.ppsx"),
    ("Documentos", "*.docx *.doc *.odt *.rtf"),
    ("PDF", "*.pdf"),
    ("Todos os formatos aceitos", " ".join(f"*{e}" for e in sorted(convert.SUPPORTED_INPUTS))),
    ("Todos os arquivos", "*.*"),
]


# ------------------------------------------------------------------ textos
def conversion_prompt(source: Path, converter_name: str) -> str:
    """Pergunta mostrada antes de converter um arquivo que nao e PDF."""
    return (
        f"Preparar {source.name} em PDF para este modo?\n\n"
        f"A conversão é feita pelo {converter_name} e não altera o arquivo original.\n\n"
        "Converter agora?"
    )


def no_converter_message(source: Path) -> str:
    return (
        f"Este modo precisa de uma cópia de {source.name} em PDF. Este computador "
        "não tem Microsoft Office nem LibreOffice.\n\n"
        "Instale um dos dois, ou abra um arquivo que já seja PDF."
    )


def format_result_summary(result: core.ProcessResult) -> str:
    return f"{len(result.written)} arquivo(s) gravado(s) em:\n{result.outdir}"


def conversion_summary(produced: Path, per_sheet: int) -> str:
    """Mensagem final do modo converter."""
    linha = f"Arquivo gerado:\n{produced.name}"
    if per_sheet != 1:
        linha += f"\n\nAgrupado em {layout.describe(per_sheet)}."
    return linha + f"\n\nPasta: {produced.parent}"


def batch_item_label(index: int, total: int, source: Path) -> str:
    """Rotulo do item corrente do lote, para a barra de progresso e o status."""
    return f"Arquivo {index} de {total}: {source.name}"


def batch_summary(results: list) -> str:
    """Mensagem final do lote: quantos deram certo, quais falharam e por que."""
    ok = [r for r in results if r.ok]
    ruins = [r for r in results if not r.ok]
    linha = f"{len(ok)} de {len(results)} arquivo(s) processados com sucesso."
    if ruins:
        detalhes = "\n".join(f"  • {r.source.name}: {r.error}" for r in ruins)
        linha += f"\n\nFalharam ({len(ruins)}):\n{detalhes}"
    return linha


def selection_summary(selected: int, total: int, excluded: int = 0) -> str:
    base = (
        f"{total} páginas · nenhum corte marcado"
        if selected == 0
        else f"{total} páginas · {selected} arquivo(s) serão gerados"
    )
    if excluded:
        base += f" · {excluded} página(s) fora do corte"
    return base


def filename_preview(
    number: int, title: str, prefix: str = "", suffix: str = "",
    fallback: str = "", numbered: bool = True, extension: str = "pdf", ascii_only: bool = False,
) -> str:
    """Nome exato que o arquivo vai receber, para mostrar embaixo do campo.

    Existe porque o nome final nao e o que o usuario digita: leva o numero do
    capitulo na frente (quando numbered) e o prefixo/sufixo em volta. Sem ver o
    resultado montado, escolher um prefixo vira tentativa e erro.
    """
    escolhido = title.strip() or fallback.strip()
    nome = titles.decorate(escolhido, prefix, suffix, ascii_only)
    return (f"{number:02d} - " if numbered else "") + f"{nome}.{extension}"


def inspector_label(index: int, total: int) -> str:
    return f"Página {index + 1} de {total}"


def colour_hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def fit_window_geometry(
    screen_w: int, screen_h: int, target_w: int, target_h: int, min_w: int, min_h: int
) -> str:
    """Geometria "WxH+X+Y" que cabe na tela e fica centralizada.

    O tamanho fixo de antes (1320x860) estourava telas pequenas — um notebook
    de 1366x768 nao sobra espaco para a barra de tarefas. Aqui o tamanho alvo
    encolhe para caber, sem nunca passar do minimo que a tela ainda suporta.
    """
    width = max(min_w, min(target_w, screen_w))
    height = max(min_h, min(target_h, screen_h))
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 2)
    return f"{width}x{height}+{x}+{y}"


def chapter_ranges(dividers: list[int], page_count: int) -> list[tuple[int, int, int]]:
    """(numero, primeira pagina, ultima pagina) de cada capitulo, base 0.

    Espelha core.build_chapters: paginas antes do primeiro corte formam a
    abertura. Aqui e so para desenhar as faixas na folha.
    """
    if page_count <= 0:
        return []
    starts = sorted(set(dividers))
    if not starts or starts[0] > 0:
        starts.insert(0, 0)
    bounds = starts[1:] + [page_count]
    return [
        (n, s, e - 1) for n, (s, e) in enumerate(zip(starts, bounds), start=1) if e > s
    ]


def open_in_file_manager(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa: S606 - caminho gerado pela propria aplicacao
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def parse_dropped_path(payload: str) -> Path | None:
    """Extrai o caminho do texto que o Windows entrega ao soltar um arquivo.

    Caminhos com espaco vem entre chaves; soltar varios arquivos entrega todos,
    e o primeiro basta.
    """
    payload = payload.strip()
    if not payload:
        return None
    if payload.startswith("{"):
        payload = payload[1:].split("}", 1)[0]
    else:
        payload = payload.split(" ")[0]
    candidate = Path(payload)
    return candidate if candidate.exists() else None


def parse_dropped_paths(payload: str) -> list[Path]:
    """Extrai todos os caminhos do texto que o Windows entrega ao soltar arquivos.

    O TkDND devolve uma lista no formato do Tcl: caminhos com espaco vem entre
    chaves, os demais soltos, tudo separado por espaco. Entradas que nao
    existem mais no disco sao descartadas.
    """
    paths: list[Path] = []
    rest = payload.strip()
    while rest:
        if rest.startswith("{"):
            token, _, rest = rest[1:].partition("}")
            rest = rest.strip()
        else:
            token, _, rest = rest.partition(" ")
            rest = rest.strip()
        if not token:
            continue
        candidate = Path(token)
        if candidate.exists():
            paths.append(candidate)
    return paths


def most_common_extension(paths: list[Path]) -> str:
    """Extensao (minuscula) que mais aparece na lista. Empate: a primeira vista."""
    counts: dict[str, int] = {}
    order: list[str] = []
    for path in paths:
        ext = path.suffix.lower()
        if ext not in counts:
            counts[ext] = 0
            order.append(ext)
        counts[ext] += 1
    return max(order, key=lambda ext: counts[ext])


def has_mixed_formats(paths: list[Path]) -> bool:
    """Diz se a lista tem mais de uma extensao (comparacao sem diferenciar caixa)."""
    return len({p.suffix.lower() for p in paths}) > 1


def filter_by_extension(paths: list[Path], extension: str) -> list[Path]:
    """So os arquivos cuja extensao bate com a informada, preservando a ordem."""
    return [p for p in paths if p.suffix.lower() == extension.lower()]


def batch_confirm_prompt(count: int) -> str:
    return (
        f"Você soltou {count} arquivos.\n\n"
        "Deseja processá-los em lote, todos de uma vez?\n\n"
        "Se preferir, clique em Não para usar apenas o primeiro arquivo."
    )


def mixed_formats_prompt(extensions: set[str]) -> str:
    lista = ", ".join(sorted(extensions))
    return (
        f"Os arquivos soltos têm formatos diferentes ({lista}).\n\n"
        "Deseja processar todos mesmo assim?\n\n"
        "Se preferir, clique em Não para manter apenas os arquivos do formato "
        "mais comum entre eles."
    )


class Tooltip:
    """Dica que aparece ao pairar o mouse sobre um widget, com um pequeno atraso.

    Existe para as acoes que so se descobrem clicando (marcar/desfazer um
    corte, renomear um arquivo, o atalho de Shift+clique para um intervalo):
    a dica avisa o que o clique faz antes do usuario precisar adivinhar ou
    clicar errado.
    """

    DELAY_MS = 450

    def __init__(self, widget: tk.Widget, text_fn, font: object) -> None:
        """text_fn e chamada sem argumentos soh na hora de mostrar a dica, para
        exibir o texto certo mesmo se o estado do cartao mudou depois do bind."""
        self._widget = widget
        self._text_fn = text_fn
        self._font = font
        self._after_id: str | None = None
        self._popup: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<Button-1>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel_pending()
        self._after_id = self._widget.after(self.DELAY_MS, self._show)

    def _cancel_pending(self) -> None:
        if self._after_id is not None:
            self._widget.after_cancel(self._after_id)
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        if self._popup is not None or not self._widget.winfo_exists():
            return
        text = self._text_fn()
        if not text:
            return
        x = self._widget.winfo_rootx() + 10
        y = self._widget.winfo_rooty() + self._widget.winfo_height() + 4
        popup = tk.Toplevel(self._widget)
        popup.wm_overrideredirect(True)
        try:
            popup.wm_attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(
            popup, text=text, background=theme.INK, foreground=theme.SURFACE,
            font=self._font, padx=8, pady=4, justify="left", wraplength=260,
        ).pack()
        popup.wm_geometry(f"+{x}+{y}")
        self._popup = popup

    def _hide(self, _event=None) -> None:
        self._cancel_pending()
        if self._popup is not None:
            self._popup.destroy()
            self._popup = None


# ------------------------------------------------------------------ janela
class SlidecutApp(SheetEditor):
    _extra_height = CARD_EXTRA_HEIGHT
    _thumb_width = THUMBNAIL_WIDTH

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{WINDOW_TITLE} {VERSION_LABEL}")
        self.root.update_idletasks()
        self.root.geometry(fit_window_geometry(
            root.winfo_screenwidth(), root.winfo_screenheight(),
            WINDOW_WIDTH, WINDOW_HEIGHT, *MIN_SIZE,
        ))
        self.root.minsize(*MIN_SIZE)
        self.root.configure(background=theme.PAPER)
        apply_window_icon(root)

        self.fonts = theme.Fonts(root)
        self._compact = self.fonts.body.metrics("linespace") > 22
        self._extra_height = max(CARD_EXTRA_HEIGHT, self.fonts.small.metrics("linespace") * 12 + 60)
        theme.apply(root, self.fonts)

        self.workdir = Path(tempfile.mkdtemp(prefix="slidecut-gui-"))
        atexit.register(shutil.rmtree, self.workdir, ignore_errors=True)

        self.busy = False
        self.input_path: Path | None = None
        self.document: core.PreparedDocument | None = None
        self.last_result: core.ProcessResult | None = None
        self.last_output_dir: Path | None = None
        self.checkbox_vars: dict[int, tk.BooleanVar] = {}
        """Por pagina: esta pagina abre um capitulo? (a marca de corte)"""
        self.keep_vars: dict[int, tk.BooleanVar] = {}
        """Por pagina: esta pagina entra no arquivo gerado? Vem marcada; quem
        desmarca tira a pagina do corte sem tirar do documento de origem."""
        self.title_vars: dict[int, tk.StringVar] = {}
        self.cards: dict[int, dict] = {}
        self.thumbnail_images: list[tk.PhotoImage] = []
        self.chapter_bands: list[ttk.Frame] = []
        self._placement: dict[int, tuple[int, int]] = {}
        self._reflow_job: str | None = None
        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._focused: int | None = None
        """Pagina aberta no painel de inspecao — "estou olhando esta"."""
        self._matrix_page: int | None = None
        self._keep_anchor: int | None = None
        self._updating_marks = False
        """Ultima pagina clicada (sem Shift) na marca fora-do-corte — Shift+clique
        noutra pagina aplica o mesmo estado a todo o intervalo entre as duas."""
        self._inspect_image: tk.PhotoImage | None = None
        self.prefix_var = tk.StringVar()
        self.suffix_var = tk.StringVar()
        self.numbered_var = tk.BooleanVar(value=False)
        """Comeca desmarcado por pedido explicito: numerar e opcional, o
        usuario liga quando quiser."""

        self._build_header()
        self._build_credit_strip()
        self._build_open_screen()
        self._build_sheet_screen()
        self._build_batch_screen()
        self._show_open()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._event_job = self.root.after(30, self._drain_events)
        self._check_for_update()

    # ------------------------------------------------------------- chrome
    def _build_header(self) -> None:
        bar = tk.Frame(self.root, background=theme.INK, height=52)
        bar.pack(fill="x")
        bar.pack_propagate(False)

        home.brand_icon(bar, size=32, background=theme.INK).pack(side="left", padx=(18, 10))
        ttk.Label(bar, text="SLIDECUT", style="Brand.TLabel").pack(side="left")
        tk.Label(bar, text=VERSION_LABEL, font=self.fonts.tiny, background=theme.INK,
                foreground=theme.CUT, padx=0).pack(side="left", padx=(6, 0), pady=(6, 0))
        self._checking = self._manual_check = self._updating = False
        self.check_button = tk.Button(
            bar, text="Verificar atualização", command=lambda: self._begin_update_check(manual=True),
            font=self.fonts.small, bg=theme.INK_LINE, fg=theme.SURFACE,
            activebackground=theme.FOCUS_DARK, activeforeground=theme.SURFACE,
            relief="flat", bd=0, padx=12, pady=5, cursor="hand2",
        )
        self.check_button.pack(side="right", padx=18)
        self.update_notice = tk.Button(
            bar, command=self._on_update_notice_click, font=self.fonts.body_bold,
            bg=theme.CUT_SOFT, fg=theme.INK, activebackground=theme.CUT,
            activeforeground=theme.INK, relief="flat", bd=0, padx=12, pady=5, cursor="hand2",
        )
        self.header_file = ttk.Label(bar, text="", style="BrandSub.TLabel")
        self.header_file.pack(side="left", padx=16)


    def _build_credit_strip(self) -> None:
        """Faixa fina e discreta no rodape, visivel em qualquer tela."""
        strip = tk.Frame(self.root, background=theme.PAPER, height=22)
        strip.pack(side="bottom", fill="x")
        strip.pack_propagate(False)
        tk.Label(strip, text=CREDIT, background=theme.PAPER, foreground=theme.SLATE_LIGHT,
                font=self.fonts.tiny).pack(side="right", padx=12)

    def _build_mode_tabs(self, parent: tk.Widget, active: str) -> None:
        """Abas 'Um arquivo' / 'Vários arquivos de uma vez', no topo do cartão.

        Existia so um link discreto no rodape da tela e um botao pequeno no
        cabecalho escuro — ambos passavam despercebidos (feedback real de uso).
        Aba e o padrao que ninguem deixa de notar: e a primeira coisa vista ao
        abrir a tela, nao um extra que precisa ser descoberto.
        """
        tabs = tk.Frame(parent, background=theme.SURFACE)
        tabs.pack(fill="x")
        self._make_tab(tabs, "Um arquivo", active == "single", self._show_open)
        self._make_tab(tabs, "Vários arquivos de uma vez", active == "batch", self._show_batch)

    def _make_tab(self, parent: tk.Widget, text: str, is_active: bool, command) -> None:
        fill = theme.SURFACE if is_active else theme.SURFACE_SUNK
        fg = theme.INK if is_active else theme.SLATE
        font = self.fonts.body_bold if is_active else self.fonts.body

        outer = tk.Frame(parent, background=fill, cursor="hand2")
        outer.pack(side="left", fill="both", expand=True)
        label = tk.Label(outer, text=text, background=fill, foreground=fg, font=font, pady=13)
        label.pack(fill="both", expand=True)
        # Sublinha na cor do topo (INK), nao dourado: dourado e reservado para
        # "cortar aqui" em algum lugar do fluxo, e escolher a aba nao e um corte.
        tk.Frame(outer, background=theme.INK if is_active else fill, height=3).pack(
            fill="x", side="bottom")

        for widget in (outer, label):
            widget.bind("<Button-1>", lambda _e: command())

    # -------------------------------------------------------- tela: abrir
    def _build_open_screen(self) -> None:
        home.build_open_screen(self)

    def _enable_drop_target(self) -> None:
        if DND_FILES is None or not hasattr(self.root, "drop_target_register"):
            self.drop_label.configure(text="Escolha um arquivo")
            return
        for widget in (self.drop_zone, *self.drop_zone.winfo_children()):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self._on_drop)
            widget.dnd_bind("<<DragEnter>>", lambda _e: self._highlight_drop(True))
            widget.dnd_bind("<<DragLeave>>", lambda _e: self._highlight_drop(False))

    def _highlight_drop(self, active: bool) -> None:
        self.drop_zone.configure(
            background=theme.CUT_SOFT if active else theme.SURFACE_SUNK,
            highlightbackground=theme.CUT if active else "#C4CED9",
        )

    def _on_drop(self, event) -> None:
        self._highlight_drop(False)
        if self.busy:
            return

        paths = parse_dropped_paths(event.data)
        if not paths:
            messagebox.showwarning(WINDOW_TITLE, "Não consegui ler o(s) arquivo(s) solto(s) na janela.")
            return

        if len(paths) == 1:
            self._set_input(paths[0])
            return

        if not messagebox.askyesno(WINDOW_TITLE, batch_confirm_prompt(len(paths))):
            self._set_input(paths[0])
            return

        if has_mixed_formats(paths):
            if not messagebox.askyesno(WINDOW_TITLE, mixed_formats_prompt(
                {p.suffix.lower() for p in paths}
            )):
                paths = filter_by_extension(paths, most_common_extension(paths))

        self._show_batch()
        self._batch_set_files(paths)

    def _batch_set_files(self, paths: list[Path]) -> None:
        """Substitui a lista do lote pelos arquivos informados."""
        self._batch_files = []
        self.batch_listbox.delete(0, "end")
        for path in paths:
            if path not in self._batch_files:
                self._batch_files.append(path)
                self.batch_listbox.insert("end", path.name)
        self.batch_status.configure(text=f"{len(self._batch_files)} arquivo(s) na lista")

    # ------------------------------------------------------- tela: folha
    def _build_sheet_screen(self) -> None:
        self.sheet_screen = ttk.Frame(self.root, style="Paper.TFrame")

        self._build_sheet_toolbar()
        tk.Frame(self.sheet_screen, background=theme.EDGE, height=1).pack(fill="x")
        self._build_sheet_footer()

        body = ttk.Frame(self.sheet_screen, style="Paper.TFrame")
        body.pack(fill="both", expand=True)

        self._build_inspector(body)

        grid_area = ttk.Frame(body, style="Paper.TFrame")
        grid_area.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(
            grid_area, background=theme.PAPER, highlightthickness=0, bd=0,
            yscrollincrement=SCROLL_STEP,
        )
        # Sem yscrollincrement, o Windows rola em passos minusculos e mal
        # alinhados: cada notch do mouse dispara varios blits parciais em
        # pixels fracionados (pior ainda com a janela DPI-aware, onde a escala
        # nao e um numero inteiro), e o resultado e o rastro visivel ao rolar.
        # Um passo fixo em pixels inteiros faz o Windows mover um bloco so.
        scrollbar = ttk.Scrollbar(grid_area, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.grid_frame = ttk.Frame(self.canvas, style="Paper.TFrame", padding=(20, 16))
        self.sheet_window = self.canvas.create_window(
            (0, 0), window=self.grid_frame, anchor="nw")
        self.grid_frame.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self._schedule_reflow())
        self.root.bind("<MouseWheel>", self._on_mousewheel, add="+")

        self.wait_overlay = theme.WaitOverlay(self.sheet_screen, self.fonts)

    def _build_sheet_toolbar(self) -> None:
        """Duas faixas: o que fazer com as marcas, e como nomear o que sai."""
        toolbar = tk.Frame(self.sheet_screen, background=theme.SURFACE)
        toolbar.pack(fill="x")

        row = tk.Frame(toolbar, background=theme.SURFACE)
        row.pack(fill="x", padx=24, pady=(14, 8))

        left = tk.Frame(row, background=theme.SURFACE)
        ttk.Label(left, text="Marque onde cada corte começa",
                  style="Surface.TLabel").pack(anchor="w")
        ttk.Label(left, text="Arraste para mover. Dois cliques abrem em tela cheia.",
                  style="SurfaceFaint.TLabel").pack(anchor="w")

        # As acoes vao a direita e o resumo desce para a faixa de baixo: quando
        # os dois dividiam esta linha, o botao de limpar ficava cortado nas
        # janelas mais estreitas.
        actions = tk.Frame(row, background=theme.SURFACE)
        actions.pack(side="right")
        left.pack(side="left", fill="x", expand=True)
        self.suggest_button = theme.RoundedButton(
            actions, "Marcar pela cor", command=self._apply_suggestion,
            kind="quiet", fonts=self.fonts, background=theme.SURFACE)
        self.suggest_button.pack(side="left")
        self.matrix_button = theme.RoundedButton(
            actions, "Slide matriz", command=self._use_focused_as_matrix,
            kind="matrix", fonts=self.fonts, background=theme.SURFACE)
        self.matrix_button.pack(side="left", padx=8)
        self.clear_button = theme.RoundedButton(
            actions, "✕  Limpar marcações", command=self._clear_selection,
            kind="danger", fonts=self.fonts, background=theme.SURFACE)
        self.clear_button.pack(side="left")

        self._setup_editor(toolbar)
        hints = {
            "undo": "Desfazer a última alteração (Ctrl+Z)",
            "redo": "Refazer uma alteração desfeita (Ctrl+Y)",
            "merge": "Adicionar todas as páginas de outros arquivos ao fim deste projeto",
            "save": "Retomar a edição depois (Ctrl+S). Mantenha os originais no mesmo local.",
            "zoom": "Abrir em tela cheia (F11). Use as setas para navegar e Esc para voltar.",
            "move": "Escolher a posição da página selecionada ou arrastar a miniatura",
            "duplicate": "Inserir uma cópia logo após a página selecionada (Ctrl+D)",
            "delete": "Remover do projeto sem alterar o arquivo original (Delete)",
        }
        for key, widget in self._tools.items():
            Tooltip(widget, lambda k=key: hints[k], self.fonts.tiny)
        Tooltip(self.matrix_button, lambda: "Use a cor da página selecionada para localizar cortes.", self.fonts.tiny)
        Tooltip(self.suggest_button, lambda: "Recalcular os cortes pela cor mais frequente.", self.fonts.tiny)
        naming = tk.Frame(toolbar, background=theme.SURFACE_SUNK)
        naming.pack(fill="x")
        tk.Frame(naming, background=theme.EDGE_SOFT, height=1).pack(fill="x")
        inner = tk.Frame(naming, background=theme.SURFACE_SUNK)
        inner.pack(fill="x", padx=24, pady=10)

        if not self._compact:
            ttk.Label(inner, text="NOME DOS ARQUIVOS",
                      style="SunkSection.TLabel").pack(side="left", padx=(0, 14))
        ttk.Label(inner, text="Antes:", style="SunkMuted.TLabel").pack(side="left")
        self._prefix_box = ttk.Entry(inner, textvariable=self.prefix_var, width=9 if self._compact else 16)
        self._prefix_box.pack(side="left", padx=(6, 14))
        ttk.Label(inner, text="Depois:", style="SunkMuted.TLabel").pack(side="left")
        self._suffix_box = ttk.Entry(inner, textvariable=self.suffix_var, width=9 if self._compact else 16)
        self._suffix_box.pack(side="left", padx=(6, 0))

        # selectcolor era igual ao fundo: a caixinha marcada ficava invisivel,
        # e o texto cinza-claro sumia perto dos rotulos em negrito ao lado —
        # motivo do usuario nao perceber que a opcao existia.
        self.numbered_check = tk.Checkbutton(
            inner, text="numerar (01, 02...)", variable=self.numbered_var,
            font=self.fonts.body_bold, background=theme.SURFACE_SUNK,
            activebackground=theme.SURFACE_SUNK, foreground=theme.INK,
            activeforeground=theme.INK, selectcolor=theme.SURFACE,
            bd=0, highlightthickness=0, cursor="hand2",
            command=self._on_numbered_touched,
        )
        self.numbered_check.pack(side="left", padx=(18, 0))

        self.summary_label = ttk.Label(inner, text="", style="SunkMuted.TLabel")
        self.summary_label.pack(side="right")

        for var in (self.prefix_var, self.suffix_var, self.numbered_var):
            var.trace_add("write", lambda *_a, v=var: self._on_naming_changed(v))

    def _build_inspector(self, parent: tk.Widget) -> None:
        """Painel lateral com a pagina aberta em tamanho grande.

        E um painel encaixado, nao uma janela: o pedido foi ver de perto sem
        sair da tela, e uma caixa flutuante taparia justamente a grade que o
        usuario esta comparando. Aqui a pagina grande fica lado a lado com as
        miniaturas, que e o que a tarefa pede — comparar tons.
        """
        self.inspector = tk.Frame(parent, background=theme.SURFACE, width=INSPECTOR_WIDTH)
        self.inspector.pack_propagate(False)

        tk.Frame(self.inspector, background=theme.EDGE, width=1).pack(side="left", fill="y")
        panel = self._inspect_view = tk.Canvas(self.inspector, bg=theme.SURFACE,
                                                bd=0, highlightthickness=0)
        scroll = ttk.Scrollbar(self.inspector, orient="vertical", command=panel.yview)
        scroll.pack(side="right", fill="y")
        panel.configure(yscrollcommand=scroll.set)
        panel.pack(fill="both", expand=True)
        inner = tk.Frame(panel, background=theme.SURFACE, padx=14, pady=12)
        window = panel.create_window((0, 0), window=inner, anchor="nw")
        panel.bind("<Configure>", lambda ev: panel.itemconfigure(window, width=ev.width))
        inner.bind("<Configure>", lambda ev: panel.configure(scrollregion=panel.bbox("all")))

        head = tk.Frame(inner, background=theme.SURFACE)
        head.pack(fill="x")
        self.inspect_title = tk.Label(
            head, text="", font=self.fonts.display, background=theme.SURFACE,
            foreground=theme.INK, anchor="w")
        self.inspect_title.pack(side="left")
        tk.Label(head, text="✕", font=self.fonts.body_bold, background=theme.SURFACE,
                 foreground=theme.SLATE_LIGHT, cursor="hand2", padx=6
                 ).pack(side="right")
        head.winfo_children()[-1].bind("<Button-1>", lambda _e: self._close_inspector())

        self.inspect_caption = tk.Label(
            inner, text="", font=self.fonts.small, background=theme.SURFACE,
            foreground=theme.SLATE, wraplength=INSPECTOR_WIDTH - 60, justify="left", anchor="w")
        self.inspect_caption.pack(fill="x", pady=(2, 12))

        frame = tk.Frame(inner, background=theme.EDGE)
        frame.pack()
        self.inspect_image_label = tk.Label(frame, background=theme.SURFACE_SUNK, bd=0)
        self.inspect_image_label.pack(padx=1, pady=1)

        # A cor lida da pagina e o que decide o corte automatico. Mostrar o
        # quadradinho ao lado do hexadecimal deixa a conta do programa visivel:
        # da para comparar dois slides sem adivinhar por que um virou divisor.
        swatch_row = tk.Frame(inner, background=theme.SURFACE)
        swatch_row.pack(fill="x", pady=(14, 0))
        self.inspect_swatch = tk.Frame(swatch_row, width=26, height=26,
                                       background=theme.EDGE_SOFT,
                                       highlightthickness=1, highlightbackground=theme.EDGE)
        self.inspect_swatch.pack(side="left")
        self.inspect_swatch.pack_propagate(False)
        column = tk.Frame(swatch_row, background=theme.SURFACE)
        column.pack(side="left", padx=(10, 0))
        self.inspect_colour = tk.Label(column, text="", font=self.fonts.code,
                                       background=theme.SURFACE, foreground=theme.INK, anchor="w")
        self.inspect_colour.pack(anchor="w")
        tk.Label(column, text="cor dominante desta página", font=self.fonts.tiny,
                 background=theme.SURFACE, foreground=theme.SLATE_LIGHT, anchor="w").pack(anchor="w")

        self.inspect_badge = tk.Label(inner, text="", font=self.fonts.section,
                                      background=theme.SURFACE, foreground=theme.MATRIX_DARK,
                                      anchor="w")
        self.inspect_badge.pack(fill="x", pady=(10, 0))

        actions = tk.Frame(inner, background=theme.SURFACE)
        actions.pack(fill="x", pady=(14, 0))
        self.inspect_cut_button = theme.RoundedButton(
            actions, "Marcar corte aqui", command=self._toggle_focused_cut,
            kind="quiet", fonts=self.fonts, background=theme.SURFACE,
            min_width=INSPECTOR_WIDTH - 60)
        self.inspect_cut_button.pack(fill="x")
        self.inspect_keep_button = theme.RoundedButton(
            actions, "Tirar do corte", command=self._toggle_focused_keep,
            kind="quiet", fonts=self.fonts, background=theme.SURFACE,
            min_width=INSPECTOR_WIDTH - 60)
        self.inspect_keep_button.pack(fill="x", pady=(8, 0))
        self.inspect_matrix_button = theme.RoundedButton(
            actions, "Usar como slide matriz", command=self._use_focused_as_matrix,
            kind="matrix", fonts=self.fonts, background=theme.SURFACE,
            min_width=INSPECTOR_WIDTH - 60)
        self.inspect_matrix_button.pack(fill="x", pady=(8, 0))

    def _build_sheet_footer(self) -> None:
        footer = tk.Frame(self.sheet_screen, background=theme.SURFACE, height=68)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        tk.Frame(footer, background=theme.EDGE, height=1).pack(fill="x")

        self.back_button = theme.RoundedButton(
            footer, "←  Voltar ao início", command=self._show_open,
            kind="ghost", fonts=self.fonts, background=theme.SURFACE)
        self.back_button.pack(side="left", padx=24, pady=13)

        self.sheet_status = ttk.Label(footer, text="", style="SurfaceMuted.TLabel")


        self.cut_button = theme.RoundedButton(
            footer, "GERAR OS CORTES", command=self._on_cut,
            kind="primary", fonts=self.fonts, background=theme.SURFACE, min_width=190)
        self.cut_button.pack(side="right", padx=24, pady=13)
        self.open_button = theme.RoundedButton(
            footer, "Abrir pasta", command=self._on_open_outdir,
            kind="quiet", fonts=self.fonts, background=theme.SURFACE)
        self.open_button.configure(state="disabled")
        self.open_button.pack(side="right", pady=13)

        self.single_button = theme.RoundedButton(
            footer, "Exportar arquivo único", command=lambda: self._on_cut(single=True),
            kind="quiet", fonts=self.fonts, background=theme.SURFACE)
        self.single_button.pack(side="right", padx=8, pady=13)
        Tooltip(self.single_button, lambda: "Juntar todas as páginas incluídas, ignorando as divisões.", self.fonts.tiny)
        self.sheet_status.configure(width=1, wraplength=290)
        self.sheet_status.pack(side="left", fill="x", expand=True)
        self.sheet_progress = ttk.Progressbar(
            footer, mode="indeterminate", style="Cut.Horizontal.TProgressbar", length=160)

    # -------------------------------------------------------- tela: lote
    def _build_batch_screen(self) -> None:
        self.batch_screen = ttk.Frame(self.root, style="Paper.TFrame")

        self._build_mode_tabs(self.batch_screen, active="batch")

        header = ttk.Frame(self.batch_screen, style="Paper.TFrame", padding=(24, 18, 24, 8))
        header.pack(fill="x")
        ttk.Label(header, text="Vários arquivos de uma vez", style="PaperTitle.TLabel"
                 ).pack(anchor="w")
        ttk.Label(
            header,
            text="Cada arquivo é processado sozinho: um problema num deles não para o resto.",
            style="PaperFaint.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        top = tk.Frame(self.batch_screen, background=theme.PAPER)
        top.pack(fill="x", padx=24, pady=8)
        theme.RoundedButton(top, "+  Adicionar arquivos", command=self._batch_add_files,
                            kind="quiet", fonts=self.fonts, background=theme.PAPER
                            ).pack(side="left")
        theme.RoundedButton(top, "Remover selecionado(s)", command=self._batch_remove_selected,
                            kind="danger", fonts=self.fonts, background=theme.PAPER
                            ).pack(side="left", padx=8)
        theme.RoundedButton(top, "Limpar lista", command=self._batch_clear,
                            kind="ghost", fonts=self.fonts, background=theme.PAPER
                            ).pack(side="left")

        naming = tk.Frame(self.batch_screen, background=theme.PAPER)
        naming.pack(fill="x", padx=24, pady=(2, 6))
        ttk.Label(naming, text="Antes do nome:", style="PaperMuted.TLabel").pack(side="left")
        ttk.Entry(naming, textvariable=self.prefix_var, width=16).pack(side="left", padx=(6, 14))
        ttk.Label(naming, text="Depois:", style="PaperMuted.TLabel").pack(side="left")
        ttk.Entry(naming, textvariable=self.suffix_var, width=16).pack(side="left", padx=(6, 0))
        tk.Checkbutton(
            naming, text="numerar (01, 02...)", variable=self.numbered_var,
            font=self.fonts.body_bold, background=theme.PAPER, activebackground=theme.PAPER,
            foreground=theme.INK, activeforeground=theme.INK, selectcolor=theme.SURFACE,
            bd=0, highlightthickness=0, cursor="hand2", command=self._on_numbered_touched,
        ).pack(side="left", padx=(18, 0))

        self.batch_mode_var = tk.StringVar(value="cortar")
        modes = ttk.Frame(self.batch_screen, style="Paper.TFrame", padding=(24, 4))
        modes.pack(fill="x")
        ttk.Radiobutton(modes, text="Cortar em PDF",
                        value="cortar", variable=self.batch_mode_var,
                        command=self._on_batch_mode_changed).pack(side="left")
        ttk.Radiobutton(modes, text="Cortar slides em PPT ou PPTX",
                        value="slides", variable=self.batch_mode_var,
                        command=self._on_batch_mode_changed).pack(side="left", padx=16)
        ttk.Radiobutton(modes, text="Só converter para PDF",
                        value="converter", variable=self.batch_mode_var,
                        command=self._on_batch_mode_changed).pack(side="left", padx=16)

        self.batch_layout_row = ttk.Frame(self.batch_screen, style="Paper.TFrame",
                                          padding=(24, 4))
        ttk.Label(self.batch_layout_row, text="Páginas por folha:",
                 style="PaperMuted.TLabel").pack(side="left", padx=(0, 8))
        self.batch_layout_combo = ttk.Combobox(
            self.batch_layout_row, state="readonly", width=30,
            values=[rotulo for rotulo, _ in LAYOUT_CHOICES],
        )
        self.batch_layout_combo.current(
            [valor for _, valor in LAYOUT_CHOICES].index(DEFAULT_PER_SHEET))
        self.batch_layout_combo.pack(side="left")

        listwrap = tk.Frame(self.batch_screen, background=theme.SURFACE,
                            highlightthickness=1, highlightbackground=theme.EDGE)
        listwrap.pack(fill="both", expand=True, padx=24, pady=12)
        self.batch_listbox = tk.Listbox(
            listwrap, background=theme.SURFACE, foreground=theme.INK,
            selectbackground=theme.INK_LINE, selectforeground=theme.SURFACE,
            borderwidth=0, highlightthickness=0, font=self.fonts.body, activestyle="none",
            selectmode="extended",
        )
        self.batch_listbox.pack(fill="both", expand=True, padx=1, pady=1)
        self.batch_listbox.bind("<Delete>", lambda _e: self._batch_remove_selected())
        self.batch_listbox.bind("<<ListboxSelect>>", lambda _e: self._batch_update_status())

        footer = tk.Frame(self.batch_screen, background=theme.SURFACE, height=68)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        tk.Frame(footer, background=theme.EDGE, height=1).pack(fill="x")
        theme.RoundedButton(footer, "←  Voltar ao início", command=self._show_open,
                            kind="ghost", fonts=self.fonts, background=theme.SURFACE
                            ).pack(side="left", padx=24, pady=13)
        self.batch_status = ttk.Label(footer, text="", style="SurfaceMuted.TLabel")
        self.batch_status.pack(side="left", padx=(0, 24))
        self.batch_run_button = theme.RoundedButton(
            footer, "PROCESSAR TODOS", command=self._on_batch_run,
            kind="primary", fonts=self.fonts, background=theme.SURFACE, min_width=190)
        self.batch_run_button.pack(side="right", padx=24, pady=13)
        self.batch_progress = ttk.Progressbar(
            footer, mode="determinate", style="Cut.Horizontal.TProgressbar", length=200)

        self._batch_files: list[Path] = []
        self._on_batch_mode_changed()

    def _on_batch_mode_changed(self) -> None:
        if self.batch_mode_var.get() != "slides":
            self.batch_layout_row.pack(fill="x", before=self.batch_listbox.master)
        else:
            self.batch_layout_row.pack_forget()

    def _batch_add_files(self) -> None:
        if self.busy:
            return
        chosen = filedialog.askopenfilenames(title="Selecione os arquivos",
                                             filetypes=PRIMARY_TYPES)
        for path in chosen:
            candidate = Path(path)
            if candidate not in self._batch_files:
                self._batch_files.append(candidate)
                self.batch_listbox.insert("end", candidate.name)
        self.batch_status.configure(text=f"{len(self._batch_files)} arquivo(s) na lista")

    def _batch_clear(self) -> None:
        self._batch_files.clear()
        self.batch_listbox.delete(0, "end")
        self.batch_status.configure(text="")

    def _batch_remove_selected(self) -> None:
        """Tira da lista os arquivos marcados, sem mexer nos demais."""
        selected = self.batch_listbox.curselection()
        if not selected:
            return
        for index in sorted(selected, reverse=True):
            self.batch_listbox.delete(index)
            del self._batch_files[index]
        self._batch_update_status()

    def _batch_update_status(self) -> None:
        """Mostra quantos arquivos estao selecionados, alem do total na lista."""
        total = len(self._batch_files)
        selected = len(self.batch_listbox.curselection())
        if selected:
            self.batch_status.configure(
                text=f"{selected} de {total} arquivo(s) selecionado(s)")
        else:
            self.batch_status.configure(text=f"{total} arquivo(s) na lista")

    def _on_batch_run(self) -> None:
        if self.busy or not self._batch_files:
            if not self._batch_files:
                messagebox.showwarning(WINDOW_TITLE, "Adicione ao menos um arquivo.")
            return

        outdir = filedialog.askdirectory(title="Pasta de saída para o lote")
        if not outdir:
            return

        mode = self.batch_mode_var.get()
        per_sheet = LAYOUT_CHOICES[self.batch_layout_combo.current()][1]
        files = list(self._batch_files)

        self._set_busy(True)
        self.batch_progress.configure(maximum=len(files), value=0)
        self.batch_progress.pack(side="right", padx=16)
        threading.Thread(
            target=self._run_batch,
            args=(files, outdir, mode, per_sheet,
                  self.prefix_var.get(), self.suffix_var.get(), self.numbered_var.get()),
            daemon=True,
        ).start()

    def _run_batch(self, files: list[Path], outdir: str, mode: str, per_sheet: int,
                   prefix: str = "", suffix: str = "", numbered: bool = True) -> None:
        def progress(msg: str) -> None:
            self._events.put(("batch_status", msg))

        def item(index: int, total: int, source: Path) -> None:
            # Canal estruturado, separado do texto de `progress`: a barra nao
            # depende de recortar numero nenhum de dentro de uma mensagem.
            self._events.put(("batch_item", (index, total, source)))

        try:
            if mode == "slides":
                results = project.batch_slides(files, Path(outdir), prefix, suffix, numbered, progress, item)
            elif mode == "converter":
                results = core.convert_batch(files, outdir, to="pdf", per_sheet=per_sheet,
                                             on_progress=progress, on_item=item)
            else:
                results = core.process_batch(files, outdir, per_sheet=per_sheet,
                                             on_progress=progress, on_item=item,
                                             prefix=prefix, suffix=suffix, numbered=numbered)
            self._events.put(("batch_done", results))
        except Exception as exc:
            self._events.put(("error", str(exc)))

    def _hide_all_screens(self) -> None:
        for screen in (self.open_screen, self.sheet_screen, self.batch_screen):
            screen.pack_forget()

    def _show_open(self) -> None:
        if self.busy:
            return
        if self.sheet_screen.winfo_manager():
            if not self._can_leave():
                return
            self._current = None
            self._pages = ()
            self._assets.clear()
            self._reset_sheet()
            self.document = None
            self.header_file.configure(text=self.input_path.name if self.input_path else "")
            self._on_mode_changed()
        self._hide_all_screens()
        self.open_screen.pack(fill="both", expand=True)

    def _show_sheet(self) -> None:
        self._hide_all_screens()
        self.sheet_screen.pack(fill="both", expand=True)

    def _show_batch(self) -> None:
        if self.busy:
            return
        self._hide_all_screens()
        self.batch_mode_var.set(self.mode_var.get())
        self._on_batch_mode_changed()
        self.batch_screen.pack(fill="both", expand=True)

    def _on_mousewheel(self, event: tk.Event) -> None:
        if self.sheet_screen.winfo_ismapped():
            view = self._inspect_view if str(event.widget).startswith(str(self.inspector)) else self.canvas
            view.yview_scroll(int(-event.delta / 120), "units")

    # ------------------------------------------------------------- acoes
    def _set_input(self, path: Path) -> None:
        self.input_path = path.resolve()
        self.chosen_label.configure(text=path.name)
        self.header_file.configure(text=path.name)
        self.outdir_var.set(str(core.default_outdir(path)))
        self._on_mode_changed()

    def _pick_input(self) -> None:
        if self.busy:
            return
        chosen = filedialog.askopenfilename(title="Selecione o arquivo",
                                              filetypes=PPT_TYPES if self.mode_var.get() == "slides" else PRIMARY_TYPES)
        if chosen:
            self._set_input(Path(chosen))

    def _on_mode_changed(self) -> None:
        home.on_mode_changed(self)

    def _on_target_changed(self, _event=None) -> None:
        rotulo = self.target_combo.get()
        for texto, valor in TARGET_CHOICES:
            if texto == rotulo:
                self.target_var.set(valor)
                self._on_mode_changed()
                break

    def _on_layout_changed(self, _event=None) -> None:
        self.per_sheet_var.set(LAYOUT_CHOICES[self.layout_combo.current()][1])

    def _pick_outdir(self) -> None:
        if self.busy:
            return
        chosen = filedialog.askdirectory(title="Pasta de saída")
        if chosen:
            self.outdir_var.set(chosen)

    def _on_analyse(self) -> None:
        if self.busy:
            return
        if self.input_path is None:
            self._pick_input()
        source = self.input_path
        if source is None:
            return

        if self.mode_var.get() == "slides":
            self._start_prepare([source], True)
            return
        if convert.needs_conversion(source):
            converter_name = convert.available_converter(source.suffix)
            if converter_name is None:
                messagebox.showerror(WINDOW_TITLE, no_converter_message(source))
                return
            if not messagebox.askyesno(
                WINDOW_TITLE, conversion_prompt(source, converter_name)
            ):
                self.open_status.configure(text="Conversão cancelada.")
                return

        if self.mode_var.get() == "cortar":
            self._start_prepare([source], False)
            return
        self.open_status.configure(text="Preparando o arquivo...")
        self._set_busy(True)
        self.open_progress.pack(side="bottom", fill="x")
        self.open_progress.start(12)

        if self.mode_var.get() == "converter":
            threading.Thread(
                target=self._run_convert,
                args=(source, self.outdir_var.get() or str(core.default_outdir(source)),
                      self.target_var.get(), self.per_sheet_var.get()),
                daemon=True,
            ).start()
            return

    def _on_pdf_editor(self) -> None:
        if self.busy:
            return
        if self.input_path is None:
            self._pick_input()
        if self.input_path is None:
            return
        source = self.input_path
        if source.suffix.lower() == ".pdf":
            self._open_editor(source)
            return
        self._set_busy(True)
        self.open_progress.pack(side="bottom", fill="x")
        self.open_progress.start(12)
        self.open_status.configure(text="Criando uma cópia em PDF para editar…")

        def prepare_editor():
            try:
                folder = Path(tempfile.mkdtemp(dir=self.workdir))
                self._events.put(("editor", convert.to_pdf(source, folder)))
            except Exception as exc:
                self._events.put(("error", str(exc)))
        threading.Thread(target=prepare_editor, daemon=True).start()

    def _open_editor(self, source: Path) -> None:
        from .pdf_editor import open_editor
        open_editor(self.root, source, Path(self.outdir_var.get()) if self.outdir_var.get() else self.input_path.parent)

    def _run_convert(self, source: Path, outdir: str, to: str, per_sheet: int) -> None:
        try:
            produced = core.convert_document(
                source, outdir, to=to, per_sheet=per_sheet,
                on_progress=lambda msg: self._events.put(("status", msg)),
            )
            self._events.put(("converted", (produced, per_sheet)))
        except Exception as exc:
            self._events.put(("error", str(exc)))

    def _on_cut(self, single=False) -> None:
        if self.busy or self.document is None:
            return
        plan = self._plan()
        if not single and not any(p.cut for p in plan.state.pages):
            messagebox.showinfo(WINDOW_TITLE, "Marque o início de um corte ou use Exportar arquivo único.")
            return
        if not any(p.keep for p in plan.state.pages):
            messagebox.showwarning(WINDOW_TITLE, "Inclua ao menos uma página para exportar.")
            return
        outdir = Path(self.outdir_var.get()).expanduser() if self.outdir_var.get() else core.default_outdir(plan.source)
        self.open_button.configure(state="disabled")
        self._set_busy(True)
        self.sheet_progress.pack(side="right", padx=16)
        self.sheet_progress.start(12)
        self.wait_overlay.show("Exportando arquivo único…" if single else "Gerando os cortes…")

        def export():
            try:
                result = project.export(plan, self._assets, outdir,
                                        lambda msg: self._events.put(("status", msg)), single)
                self._events.put(("cut", result))
            except Exception as exc:
                self._events.put(("error", str(exc)))
        threading.Thread(target=export, daemon=True).start()

    def _on_open_outdir(self) -> None:
        if self.last_result is not None:
            open_in_file_manager(self.last_result.outdir)

    # ------------------------------------------------------ folha: cartoes
    def _reset_sheet(self) -> None:
        for child in self.grid_frame.winfo_children():
            child.destroy()
        self.checkbox_vars.clear()
        self.keep_vars.clear()
        self.title_vars.clear()
        self.cards.clear()
        self.chapter_bands.clear()
        self._placement.clear()
        self.thumbnail_images.clear()
        self._matrix_page = None
        self._drag = self._drag_over = None
        self._focused = None
        self._keep_anchor = None
        self._inspect_image = None
        self.inspector.pack_forget()

    def _add_card(self, thumb: preview.Thumbnail) -> None:
        index = thumb.index
        image = tk.PhotoImage(data=thumb.png, master=self.root)
        self.thumbnail_images.append(image)

        # Tamanho travado de proposito. Os cartoes ja tem altura igual nos dois
        # estados; dizer isso ao Tk faz o rearranjo parar de recalcular o
        # tamanho de cada filho — numa folha de 145 paginas essa e a diferenca
        # entre meio segundo de travamento e nenhum.
        shell = tk.Frame(self.grid_frame, background=theme.EDGE,
                         width=CARD_WIDTH, height=image.height() + self._extra_height)
        shell.page_position = index
        shell.pack_propagate(False)
        shell.grid_propagate(False)
        body = tk.Frame(shell, background=theme.SURFACE)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        rail = tk.Frame(body, background=theme.SURFACE, width=4)
        rail.pack(side="left", fill="y")

        content = tk.Frame(body, background=theme.SURFACE, padx=12, pady=12)
        content.pack(side="left", fill="both", expand=True)

        holder = tk.Frame(content, background=theme.SURFACE)
        holder.pack()
        thumb_label = tk.Label(holder, image=image, background=theme.SURFACE, bd=0)
        thumb_label.pack()
        number = tk.Label(holder, text=f"{index + 1:03d}", font=self.fonts.number,
                          background=theme.INK, foreground=theme.SURFACE, padx=5, pady=1)
        number.place(x=0, y=0)

        # Marca de corte com nome escrito, no lugar do clique-em-qualquer-lugar
        # que existia antes: quem ligou por engano nao adivinhava como desligar.
        cut_tag = tk.Label(content, text=CUT_OFF_LABEL, font=self.fonts.section,
                           background=theme.SURFACE_SUNK, foreground=theme.SLATE,
                           cursor="hand2", pady=5)
        cut_tag.pack(fill="x", pady=(10, 0))

        keep = tk.BooleanVar(value=True)
        keep_box = tk.Checkbutton(
            content, text="entra no corte", variable=keep, font=self.fonts.tiny,
            background=theme.SURFACE, activebackground=theme.SURFACE,
            foreground=theme.KEEP, activeforeground=theme.KEEP, selectcolor=theme.SURFACE,
            bd=0, highlightthickness=0, padx=0, cursor="hand2", anchor="w",
        )
        keep_box.pack(anchor="w", pady=(6, 0))

        caption = tk.Label(content, text=thumb.caption, font=self.fonts.small,
                           background=theme.SURFACE, foreground=theme.SLATE_LIGHT,
                           wraplength=THUMBNAIL_WIDTH, justify="left", anchor="w")
        caption.pack(fill="x", pady=(6, 0))

        name_row = tk.Frame(content, background=theme.SURFACE, height=max(NAME_ROW_HEIGHT, self.fonts.small.metrics("linespace") * 5))
        name_row.pack(fill="x", pady=(6, 0))
        name_row.pack_propagate(False)
        name_label = tk.Label(name_row, text="NOME DO ARQUIVO", font=self.fonts.section,
                              background=theme.SURFACE, foreground=theme.CUT, anchor="w")
        title_var = tk.StringVar(value=thumb.title)
        # O nome aparece como rotulo; o campo editavel so e criado no cartao em
        # foco (ver _mount_entry). Um ttk.Entry e um controle nativo do Windows,
        # e centenas deles dentro do canvas rolavel arrastam fantasmas na tela
        # e deixam a rolagem pesada — num documento com 360 cortes marcados eram
        # 360 controles nativos sendo movidos a cada notch do mouse.
        name_value = tk.Label(name_row, text=thumb.title, font=self.fonts.small,
                              background=theme.SURFACE_SUNK, foreground=theme.INK,
                              anchor="w", padx=4, cursor="hand2")
        name_preview = tk.Label(name_row, text="", font=self.fonts.tiny,
                                background=theme.SURFACE, foreground=theme.SLATE_LIGHT,
                                anchor="w", wraplength=THUMBNAIL_WIDTH, justify="left")

        checked = tk.BooleanVar(value=self._pages[index].cut)
        self.checkbox_vars[index] = checked
        self.keep_vars[index] = keep
        self.title_vars[index] = title_var
        self.cards[index] = {
            "shell": shell, "body": body, "rail": rail, "number": number,
            "caption": caption, "name_label": name_label, "entry": None,
            "name_row": name_row, "name_value": name_value,
            "cut_tag": cut_tag, "keep_box": keep_box, "thumb": thumb_label,
            "name_preview": name_preview, "fallback": thumb.title,
        }
        name_value.bind("<Button-1>", lambda _e, i=index: self._focus_page(i))
        Tooltip(
            name_value,
            lambda: "Clique para renomear este corte",
            self.fonts.tiny,
        )
        title_var.trace_add("write", lambda *_a, i=index, v=name_value: v.configure(
            text=self.title_vars[i].get()))

        # Um clique abre a pagina no painel; dois cliques renderizam maior. A
        # marca de corte tem controle proprio, entao clicar para olhar nunca
        # mexe no que vai ser gerado.
        for widget in (body, content, holder, caption, thumb_label, number):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda e, i=index: self._drag_start(e, i))
            widget.bind("<B1-Motion>", self._drag_motion)
            widget.bind("<ButtonRelease-1>", self._drag_end)
            widget.bind("<Double-Button-1>", lambda _e, i=index: self._zoom(i))
        cut_tag.bind("<Button-1>", lambda _e, i=index: self._toggle(i))
        Tooltip(
            cut_tag,
            lambda i=index: (
                "Clique para desfazer este corte — a página volta para o corte "
                "anterior"
                if self.checkbox_vars[i].get()
                else "Clique para começar um corte novo aqui"
            ),
            self.fonts.tiny,
        )
        # Clique simples continua marcando so esta pagina, igual sempre.
        # Shift+clique aplica o mesmo estado (dentro/fora do corte) a todo o
        # intervalo entre a ultima pagina clicada e esta.
        keep_box.bind("<Button-1>", lambda _e, i=index: self._keep_box_clicked(i), add="+")
        keep_box.bind("<Shift-Button-1>", lambda _e, i=index: self._keep_box_shift_clicked(i))
        Tooltip(
            keep_box,
            lambda: (
                "Shift+clique em outra página aplica isto a todo o intervalo "
                "entre as duas"
            ),
            self.fonts.tiny,
        )

        checked.trace_add("write", lambda *_a, i=index: self._on_check_changed(i))
        keep.trace_add("write", lambda *_a, i=index: self._on_keep_changed(i))
        title_var.trace_add("write", lambda *_a, i=index: self._title_changed(i))

    def _paint_card(self, index: int, *, preview_name: bool = True) -> None:
        """Marcado muda so a cor, nunca o tamanho: a grade nao pode saltar."""
        parts = self.cards[index]
        marked = self.checkbox_vars[index].get()
        kept = self.keep_vars[index].get()
        focused = self._focused == index
        is_matrix = self._matrix_page == index

        if focused:
            border = theme.FOCUS
        elif is_matrix:
            border = theme.MATRIX
        elif marked:
            border = theme.CUT
        else:
            border = theme.EDGE
        parts["shell"].configure(background=border)

        parts["rail"].configure(background=theme.CUT if marked else theme.SURFACE)
        parts["number"].configure(
            background=theme.CUT if marked else (theme.DROP if not kept else theme.INK))
        parts["caption"].configure(
            foreground=theme.INK if marked else (theme.DROP if not kept else theme.SLATE_LIGHT))

        parts["cut_tag"].configure(
            text=CUT_ON_LABEL if marked else CUT_OFF_LABEL,
            background=theme.CUT if marked else theme.SURFACE_SUNK,
            foreground=theme.SURFACE if marked else theme.SLATE,
        )
        parts["keep_box"].configure(
            text="entra no corte" if kept else "fora do corte",
            foreground=theme.KEEP if kept else theme.DANGER_DARK,
            activeforeground=theme.KEEP if kept else theme.DANGER_DARK,
        )

        if marked:
            parts["name_label"].pack(fill="x")
            if focused:
                self._mount_entry(index)
            else:
                self._unmount_entry(index)
                parts["name_value"].pack(fill="x", pady=(2, 0))
            parts["name_preview"].pack(fill="x")
            if preview_name:
                self._refresh_name_preview(index)
        else:
            self._unmount_entry(index)
            parts["name_label"].pack_forget()
            parts["name_value"].pack_forget()
            parts["name_preview"].pack_forget()

    def _mount_entry(self, index: int) -> None:
        """Cria o campo editavel neste cartao — so o cartao em foco tem um.

        Um ttk.Entry e um controle nativo do Windows. Centenas deles vivendo
        dentro do canvas rolavel e o que deixava a rolagem cheia de fantasmas.
        """
        parts = self.cards[index]
        parts["name_value"].pack_forget()
        if parts["entry"] is None:
            parts["entry"] = ttk.Entry(
                parts["name_row"], textvariable=self.title_vars[index],
                style="Name.TEntry", font=self.fonts.small)
        parts["entry"].pack(fill="x", pady=(2, 0))

    def _unmount_entry(self, index: int) -> None:
        parts = self.cards[index]
        if parts["entry"] is not None:
            parts["entry"].destroy()
            parts["entry"] = None

    def _refresh_name_preview(self, index: int, number: int | None = None) -> None:
        parts = self.cards.get(index)
        if parts is None or not self.checkbox_vars[index].get():
            return
        if number is None:
            number = self._chapter_numbers().get(index, 0)
        if not number:
            parts["name_preview"].configure(text="Sem páginas para exportar")
            return
        parts["name_preview"].configure(text=filename_preview(
            number, self.title_vars[index].get(),
            self.prefix_var.get(), self.suffix_var.get(), parts["fallback"],
            numbered=self.numbered_var.get(), extension=self._output_extension(),
            ascii_only=self.ascii_var.get(),
        ))

    def _chapter_numbers(self):
        cuts = sorted(i for i, v in self.checkbox_vars.items() if v.get())
        if not cuts:
            return {}
        skip = {i for i, v in self.keep_vars.items() if not v.get()}
        chapters = split.build_chapters(cuts, len(self.cards), [""] * len(cuts), skip)
        return {ch.start: n for n, ch in enumerate(chapters, 1)}

    def _refresh_name_previews(self) -> None:
        numbers = self._chapter_numbers()
        for index, var in self.checkbox_vars.items():
            if var.get():
                self._refresh_name_preview(index, numbers.get(index, 0))

    def _on_numbered_touched(self) -> None:
        self._refresh_name_previews()

    def _on_naming_changed(self, var=None) -> None:
        if not self._updating_marks:
            self._refresh_name_previews()
            self._record(None if var is self.numbered_var else str(var))

    def _title_changed(self, index):
        if not self._updating_marks:
            self._refresh_name_preview(index)
            self._schedule_reflow()
            self._record(index)

    def _toggle(self, index: int) -> None:
        var = self.checkbox_vars.get(index)
        if var is not None:
            var.set(not var.get())

    def _on_check_changed(self, index: int) -> None:
        if self._updating_marks:
            return
        self._paint_card(index, preview_name=False)
        self._refresh_summary()
        self._refresh_name_previews()
        self._schedule_reflow()
        if self._focused == index:
            self._refresh_inspector_actions()
        self._record()

    def _on_keep_changed(self, index: int) -> None:
        self._on_check_changed(index)

    def _keep_box_clicked(self, index: int) -> None:
        """Guarda a pagina do ultimo clique simples em "fora do corte" — e a
        partir dela que um Shift+clique seguinte conta o intervalo."""
        self._keep_anchor = index

    def _keep_box_shift_clicked(self, index: int) -> str:
        """Shift+clique em "fora do corte": aplica a esta pagina o mesmo que um
        clique simples aplicaria (inverte o estado atual dela) e estende o
        mesmo resultado para todas as paginas entre a ultima clicada e esta,
        as duas incluidas. Sem pagina anterior, vale so para esta.

        Retorna "break" para a caixa nativa nao alternar de novo por conta
        propria em cima do que este metodo ja decidiu.
        """
        anchor = self._keep_anchor if self._keep_anchor is not None else index
        lo, hi = sorted((anchor, index))
        current = self.keep_vars[index]
        new_state = not current.get()
        self._update_marks(keep={page: new_state for page in range(lo, hi + 1)})
        self._keep_anchor = index
        return "break"

    # -------------------------------------------------- painel de inspecao
    def _focus_page(self, index: int, big: bool = False) -> None:
        """Abre a pagina no painel lateral. Dois cliques pedem o render maior."""
        if self.document is None or index not in self.cards:
            return

        previous, self._focused = self._focused, index
        self._refresh_tools()
        if previous is not None and previous in self.cards:
            self._paint_card(previous)
        self._paint_card(index)

        # winfo_manager() e nao winfo_ismapped(): a pergunta e "ja esta
        # encaixado?", nao "ja esta pintado?" — a segunda responde nao enquanto
        # a janela nao terminou de aparecer, e o painel abriria duas vezes.
        if not self.inspector.winfo_manager():
            self.inspector.pack(side="right", fill="y")
            # A grade perdeu largura: sem recontar as colunas, os cartoes ficam
            # escondidos atras do painel em vez de reencaixarem.
            self._schedule_reflow()

        width = preview.INSPECT_WIDTH if big else INSPECT_DOCKED_WIDTH
        try:
            p = self._pages[index]
            asset = self._assets[p.source]
            thumb = asset.thumbs[p.index]
            width = min(width, max(32, int(390 * thumb.width / thumb.height)))
            page = self._render(index, width)
            self._inspect_view.yview_moveto(0)
            rgb = asset.document.colors[p.index].rgb
        except (OSError, IndexError, SlidecutError):
            # Pagina que nao renderiza nao pode derrubar a tela inteira: a
            # grade continua utilizavel e o usuario segue marcando cortes.
            self.inspect_caption.configure(text="Não consegui abrir esta página de perto.")
            return

        self._inspect_image = tk.PhotoImage(data=page.png, master=self.root)
        self.inspect_image_label.configure(image=self._inspect_image)
        self.inspect_title.configure(text=inspector_label(index, len(self.cards)))
        self.inspect_caption.configure(text=page.caption)
        self.inspect_swatch.configure(background=colour_hex(rgb))
        self.inspect_colour.configure(text=colour_hex(rgb))
        self._refresh_inspector_actions()

    def _refresh_inspector_actions(self) -> None:
        index = self._focused
        if index is None:
            return
        marked = self.checkbox_vars[index].get()
        kept = self.keep_vars[index].get()

        self.inspect_cut_button.configure(
            text="Tirar a marca de corte" if marked else "Marcar corte aqui")
        self.inspect_keep_button.configure(
            text="Trazer de volta para o corte" if not kept else "Tirar esta página do corte")
        self.inspect_badge.configure(
            text="SLIDE MATRIZ — a cor desta página define o corte"
            if self._matrix_page == index else ""
        )

    def _close_inspector(self) -> None:
        previous, self._focused = self._focused, None
        self.inspector.pack_forget()
        self._refresh_tools()
        if previous is not None and previous in self.cards:
            self._paint_card(previous)
        self._schedule_reflow()

    def _toggle_focused_cut(self) -> None:
        if self._focused is not None:
            self._toggle(self._focused)

    def _toggle_focused_keep(self) -> None:
        if self._focused is None:
            return
        var = self.keep_vars[self._focused]
        var.set(not var.get())

    def _use_focused_as_matrix(self) -> None:
        """Reaplica a deteccao usando a cor da pagina aberta no painel.

        As marcas anteriores sao substituidas: escolher uma matriz e dizer "o
        padrao e este", e manter marcas do palpite antigo misturaria dois
        criterios sem o usuario perceber.
        """
        if self.document is None:
            return
        if self._focused is None:
            messagebox.showinfo(
                WINDOW_TITLE,
                "Clique primeiro na página que serve de modelo — a que tem a cor "
                "que separa os cortes. Depois use este botão.",
            )
            return

        index = self._focused
        self.wait_overlay.show("Aplicando o slide matriz...")
        self._set_busy(True)
        colors = project.colors_for(self._pages, self._assets)
        rgb = colors[index].rgb
        matches = analyze.find_dividers(self.document.source, color=rgb, colors=colors)
        self._events.put(("matrix_done", (index, rgb, matches)))

    def _apply_matrix_result(self, index: int, rgb, encontrados) -> None:
        self._set_busy(False)
        self.wait_overlay.hide()
        alvo = set(encontrados) or {index}
        self._update_marks(cuts=alvo, matrix=index)
        self.sheet_status.configure(
            text=f"Slide matriz: página {index + 1} ({colour_hex(rgb)}) · "
                 f"{len(alvo)} corte(s) marcado(s)"
        )

    def _schedule_reflow(self) -> None:
        if self._reflow_job is not None:
            self.root.after_cancel(self._reflow_job)
        self._reflow_job = self.root.after(REFLOW_DELAY_MS, self._reflow)

    def _columns(self) -> int:
        width = self.canvas.winfo_width()
        if width <= 1:
            width = MIN_SIZE[0]
        card_width = CARD_WIDTH + CARD_PAD * 2
        return max(1, (width - 40) // card_width)

    def _reflow(self) -> None:
        """Reagrupa a folha em capitulos: cada corte abre uma faixa nova.

        Numa folha de 145 paginas, reposicionar tudo de uma vez segura a janela
        por mais de meio segundo. Entao o trabalho e planejado de uma vez (custo
        desprezivel) e aplicado em blocos, um pedaco por ciclo do Tk: a folha se
        reorganiza a vista e a janela nunca trava.
        """
        if self._reflow_job is not None:
            self.root.after_cancel(self._reflow_job)
        self._reflow_job = None
        if not self.cards or (self.busy and self._current is None):
            return

        dividers = {i for i, var in self.checkbox_vars.items() if var.get()}
        ranges = chapter_ranges(sorted(dividers), len(self.cards))
        columns = self._columns()

        moves: list[tuple[int, int, int]] = []
        row = 0
        numbers = self._chapter_numbers()
        for slot, (_, first, last) in enumerate(ranges):
            title = (self.title_vars[first].get() or self.cards[first]["fallback"]
                     if first in dividers else "Abertura" if dividers else "Documento completo")
            if len(title) > 48:
                title = title[:47] + "…"
            count = sum(self.keep_vars[i].get() for i in range(first, last + 1))
            band = self._band(slot)
            self._fill_band(band, numbers.get(first, 0), title, count)
            if band.grid_info().get("row") != row or band.grid_info().get("columnspan") != columns:
                band.grid(row=row, column=0, columnspan=columns, sticky="ew", pady=(14, 8))
            row += 1

            for offset, index in enumerate(range(first, last + 1)):
                position = (row + offset // columns, offset % columns)
                if self._placement.get(index) != position:
                    moves.append((index, *position))
            row += (last - first) // columns + 1

        for extra in self.chapter_bands[len(ranges):]:
            extra.grid_remove()

        self._apply_moves(moves)

    def _apply_moves(self, moves: list[tuple[int, int, int]]) -> None:
        for index, row, column in moves:
            self.cards[index]["shell"].grid(
                row=row, column=column, padx=CARD_PAD, pady=CARD_PAD, sticky="n")
            self._placement[index] = (row, column)

    def _band(self, slot: int) -> ttk.Frame:
        """Faixa de capitulo do pool, criando so quando o pool acaba."""
        while slot >= len(self.chapter_bands):
            band = ttk.Frame(self.grid_frame, style="Paper.TFrame")
            tk.Frame(band, background="#CED6DE", height=1).pack(fill="x")
            tk.Frame(band, background=theme.CUT, height=2, width=46).place(x=0, y=0)

            row = ttk.Frame(band, style="Paper.TFrame")
            row.pack(fill="x", pady=(8, 0))
            band.number = ttk.Label(row, text="", style="PaperSection.TLabel")  # type: ignore[attr-defined]
            band.number.pack(side="left")  # type: ignore[attr-defined]
            band.title = ttk.Label(row, text="", font=self.fonts.body_bold,  # type: ignore[attr-defined]
                                   background=theme.PAPER, foreground=theme.INK)
            band.title.pack(side="left", padx=14)  # type: ignore[attr-defined]
            band.count = ttk.Label(row, text="", style="PaperMuted.TLabel")  # type: ignore[attr-defined]
            band.count.pack(side="right")  # type: ignore[attr-defined]
            self.chapter_bands.append(band)
        return self.chapter_bands[slot]

    @staticmethod
    def _fill_band(band: ttk.Frame, number: int, title: str, pages: int) -> None:
        band.number.configure(text=f"CORTE  {number:02d}" if number else ("SEM CORTE" if pages else "FORA"))  # type: ignore[attr-defined]
        band.title.configure(text=title)  # type: ignore[attr-defined]
        band.count.configure(text=f"{pages} página(s)")  # type: ignore[attr-defined]
        if not band.winfo_ismapped():
            band.grid()

    def _update_marks(self, *, cuts: set[int] | None = None,
                      matrix: int | None = None, keep: dict[int, bool] | None = None) -> None:
        """Substitui os cortes ou altera um intervalo sem recalcular a folha por página."""
        changed: set[int] = set()
        self._updating_marks = True
        try:
            if cuts is not None:
                for page in (self._matrix_page, matrix):
                    if page is not None:
                        changed.add(page)
                self._matrix_page = matrix
                for page, var in self.checkbox_vars.items():
                    if var.get() != (page in cuts):
                        var.set(page in cuts)
                        changed.add(page)
            if keep is not None:
                for page, value in keep.items():
                    var = self.keep_vars.get(page)
                    if var is not None and var.get() != value:
                        var.set(value)
                        changed.add(page)
        finally:
            self._updating_marks = False
        for page in changed:
            self._paint_card(page, preview_name=False)
        self._refresh_name_previews()
        self._schedule_reflow()
        self._refresh_summary()
        self._refresh_inspector_actions()
        self._record()

    def _apply_suggestion(self) -> None:
        if self.document is None:
            return
        suggested = set(project.suggested(self._pages, self._assets))
        self._update_marks(cuts=suggested)
        self.sheet_status.configure(text=f"Cor automática · {len(suggested)} corte(s) marcado(s)")

    def _clear_selection(self) -> None:
        """Tira tudo: marcas de corte, paginas fora do corte e o slide matriz.

        Um botao chamado "limpar marcacoes" que deixasse metade das marcas de pe
        seria pior do que nao existir — a saida tem de voltar ao estado inicial.
        """
        self._keep_anchor = None
        self._update_marks(cuts=set(), keep=dict.fromkeys(self.keep_vars, True))
        self.sheet_status.configure(text="Marcações apagadas.")

    def _refresh_summary(self) -> None:
        selected = len(self._chapter_numbers())
        excluded = sum(1 for var in self.keep_vars.values() if not var.get())
        self.summary_label.configure(
            text=f"{len(self.checkbox_vars)} páginas · {selected} arquivo(s)" +
                 (f" · {excluded} fora do corte" if excluded else ""))

    # ---------------------------------------------------------- plumbing
    def _set_busy(self, busy: bool) -> None:
        """Trava a janela inteira: dois trabalhos gravariam no mesmo temporario."""
        self.busy = busy
        if busy:
            self.root.focus_set()
        state = "disabled" if busy else "normal"
        for widget in (
            self._prefix_box, self._suffix_box, self.numbered_check,
            *self.mode_buttons.values(), self.home_batch_button, self.project_button,
            self.pdf_editor_button, self.single_button,
            self.analyse_button, self.cut_button, self.back_button,
            self.pick_input_button, self.pick_outdir_button,
            self.suggest_button, self.clear_button, self.batch_run_button,
            self.matrix_button, self.inspect_cut_button, self.inspect_keep_button,
            self.inspect_matrix_button,
        ):
            widget.configure(state=state)
        for card in self.cards.values():
            card["keep_box"].configure(state=state)
            if card["entry"] is not None:
                card["entry"].configure(state=state)
        self._refresh_tools()

    def _stop_progress(self) -> None:
        for bar in (self.open_progress, self.sheet_progress):
            bar.stop()
            bar.pack_forget()
        self.wait_overlay.hide()

    def _drain_events(self) -> None:
        try:
            for _ in range(EVENTS_PER_TICK):
                kind, payload = self._events.get_nowait()
                if kind == "status":
                    self.open_status.configure(text=str(payload))
                    self.sheet_status.configure(text=str(payload))
                elif kind == "ready":
                    self._ready(*payload)
                elif kind == "editor":
                    self._set_busy(False)
                    self._stop_progress()
                    self.open_status.configure(text="PDF pronto para edição.")
                    self._open_editor(payload)
                elif kind == "batch_item":
                    # Unico responsavel por mover a barra: indice estruturado,
                    # nunca derivado de texto.
                    index, total, source = payload
                    self.batch_progress.configure(maximum=total, value=index - 1)
                    self.batch_status.configure(text=batch_item_label(index, total, source))
                elif kind == "batch_status":
                    self.batch_status.configure(text=str(payload))
                elif kind == "batch_done":
                    self._set_busy(False)
                    self.batch_progress.pack_forget()
                    self.batch_progress.configure(value=len(payload))
                    self.batch_status.configure(text=batch_summary(payload))
                    messagebox.showinfo(WINDOW_TITLE, batch_summary(payload))
                elif kind == "converted":
                    produced, per_sheet = payload
                    self._set_busy(False)
                    self._stop_progress()
                    self.open_status.configure(text=f"Gravado: {produced.name}")
                    self.last_output_dir = produced.parent
                    messagebox.showinfo(
                        WINDOW_TITLE, conversion_summary(produced, per_sheet))
                    open_in_file_manager(produced.parent)
                elif kind == "cut":
                    self.last_result = payload
                    self._set_busy(False)
                    self._stop_progress()
                    self.sheet_status.configure(text=f"{len(payload.written)} arquivo(s) exportado(s)")
                    self.open_button.configure(state="normal")
                    messagebox.showinfo(WINDOW_TITLE, format_result_summary(payload))
                    # Abre a pasta sozinho, como o modo converter ja fazia:
                    # terminar o corte e sempre seguido de ir ver os arquivos.
                    open_in_file_manager(payload.outdir)
                elif kind == "matrix_done":
                    self._apply_matrix_result(*payload)
                elif kind == "matrix_failed":
                    self.wait_overlay.hide()
                    messagebox.showerror(
                        WINDOW_TITLE, f"Não consegui ler a cor desta página.\n\n{payload}")
                elif kind == "update_checked":
                    self._finish_update_check(payload)
                elif kind == "update_ready":
                    self._launch_installer(payload)
                elif kind == "update_failed":
                    self._updating = False
                    self.update_notice.configure(
                        text=f"Nova versão disponível: v{self._update_version} →",
                        cursor="hand2")
                    messagebox.showerror(
                        WINDOW_TITLE,
                        f"Não consegui atualizar automaticamente.\n\n{payload}\n\n"
                        "Você pode baixar manualmente pelo navegador.",
                    )
                elif kind == "error":
                    self._set_busy(False)
                    self._stop_progress()
                    self.open_status.configure(text="")
                    messagebox.showerror(WINDOW_TITLE, str(payload))
        except queue.Empty:
            pass
        finally:
            self._event_job = self.root.after(30, self._drain_events)

    # ------------------------------------------------------- atualizacao
    def _check_for_update(self) -> None:
        """Verifica ao iniciar e a cada seis horas enquanto a janela estiver aberta."""
        self.root.after(UPDATE_INTERVAL_MS, self._check_for_update)
        self._begin_update_check()

    def _begin_update_check(self, manual: bool = False) -> None:
        if self._updating or self.update_notice.winfo_manager():
            return
        if manual:
            self._manual_check = True
            self.check_button.configure(text="Verificando…", cursor="watch")
        if self._checking:
            return
        self._checking = True
        threading.Thread(target=self._run_check_for_update, daemon=True).start()

    def _run_check_for_update(self) -> None:
        try:
            result = updates.query_update(__version__)
        except updates.UpdateCheckError as exc:
            result = exc
        self._events.put(("update_checked", result))

    def _finish_update_check(self, result) -> None:
        manual = self._manual_check
        self._checking = self._manual_check = False
        self.check_button.configure(text="Verificar atualização", cursor="hand2")
        if isinstance(result, updates.UpdateAvailable):
            self._show_update_notice(result)
        elif manual:
            if isinstance(result, updates.UpdateCheckError):
                messagebox.showwarning("Verificar atualização", str(result))
            else:
                messagebox.showinfo("Verificar atualização", f"Você já usa a versão mais recente ({VERSION_LABEL}).")

    def _show_update_notice(self, result: "updates.UpdateAvailable") -> None:
        self._update_version = result.version
        self._update_url = result.url
        self._updating = False
        self.update_notice.configure(text=f"Nova versão disponível: v{result.version} →")
        self.check_button.pack_forget()
        self.update_notice.pack(side="right", padx=18, before=self.header_file)

    def _open_update_page(self) -> None:
        webbrowser.open(getattr(self, "_update_url", updates.RELEASES_URL))

    def _on_update_notice_click(self) -> None:
        """Pergunta como o usuario quer atualizar — nada roda sem essa confirmacao."""
        version = getattr(self, "_update_version", None)
        if version is None or getattr(self, "_updating", False):
            return

        if messagebox.askyesno(
            WINDOW_TITLE,
            f"Baixar e instalar a versão v{version} agora?\n\n"
            "O aplicativo vai fechar para concluir a instalação. Escolha "
            "\"Não\" para abrir a página de download no navegador em vez disso.",
        ):
            self._start_update_download(version)
        else:
            self._open_update_page()

    def _start_update_download(self, version: str) -> None:
        self._updating = True
        self.update_notice.configure(text=f"Baixando v{version}...", cursor="watch")
        threading.Thread(target=self._run_download_update, args=(version,), daemon=True).start()

    def _run_download_update(self, version: str) -> None:
        dest = None
        try:
            # Pasta propria, fora do workdir de trabalho: o workdir e apagado
            # ao fechar a janela, e o instalador continua lendo o proprio
            # .exe enquanto roda — nunca guardar ali algo que precisa
            # sobreviver ao fechamento do app.
            dest = Path(tempfile.mkdtemp(prefix="slidecut-update-"))
            installer = updates.download_installer(version, dest)
            self._events.put(("update_ready", installer))
        except (updates.UpdateDownloadError, OSError) as exc:
            if dest is not None:
                shutil.rmtree(dest, ignore_errors=True)
            self._events.put(("update_failed", str(exc)))

    def _launch_installer(self, installer_path: Path) -> None:
        if (self.busy or self.root.grab_current() is not None or
                (self.sheet_screen.winfo_manager() and not self._can_leave())):
            self._updating = False
            self.update_notice.configure(text="Atualização disponível • tentar de novo", cursor="hand2")
            return
        try:
            try:
                subprocess.Popen([str(installer_path)], close_fds=True)
            except OSError as exc:
                if getattr(exc, "winerror", None) != 740 or sys.platform != "win32":
                    raise
                # O instalador do Inno pede elevação. O Windows apresenta o UAC
                # ao usuário e a janela permanece aberta se ele cancelar.
                os.startfile(str(installer_path), "runas")
        except OSError as exc:
            self._updating = False
            self.update_notice.configure(
                text=f"Nova versão disponível: v{self._update_version} →", cursor="hand2")
            messagebox.showerror(
                WINDOW_TITLE,
                f"Baixei o instalador mas não consegui abrir automaticamente.\n\n{exc}\n\n"
                f"Abra manualmente: {installer_path}",
            )
            return
        self._saved = self._current
        self._on_close()

    def _on_close(self) -> None:
        if self.busy:
            messagebox.showinfo("Slidecut", "Aguarde a conclusão do trabalho em andamento.")
            return
        if self.sheet_screen.winfo_manager() and not self._can_leave():
            return
        shutil.rmtree(self.workdir, ignore_errors=True)
        self.root.destroy()


def apply_window_icon(root: tk.Tk) -> None:
    """Icone na barra de titulo e na barra de tarefas; falhar aqui nao derruba nada."""
    try:
        root.iconbitmap(default=str(resources.icon_path()))
    except (tk.TclError, OSError):
        pass


def _enable_dpi_awareness() -> None:
    """Declara ao Windows que o app desenha na resolucao real do monitor.

    Sem isso, o Windows trata o programa como se ele so soubesse desenhar a
    96 DPI e esbagaca (bitmap-stretch) a janela inteira para bater com a
    escala configurada — 125%, 150% etc. E exatamente o "parece de baixa
    resolucao": o problema nao e o desenho, e o Windows escalando o resultado
    depois de pronto. Precisa rodar antes de qualquer janela existir.
    """
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _apply_dpi_scaling(root: tk.Tk) -> None:
    """Ajusta a escala do Tk para bater com a DPI real, depois da janela criada.

    Com o processo ja marcado como DPI-aware, o Windows entrega a DPI real do
    monitor; sem repassar isso ao Tk, ele so assume 96 e o texto sai borrado
    de novo em qualquer tela acima de 100%.
    """
    try:
        dpi = root.winfo_fpixels("1i")
        if dpi > 0:
            root.tk.call("tk", "scaling", dpi / 72.0)
    except tk.TclError:  # pragma: no cover - depende do ambiente
        pass


def make_root() -> tk.Tk:
    """Raiz com suporte a arrastar arquivo quando a biblioteca estiver presente."""
    _enable_dpi_awareness()
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AlexMoreiraProductions.Slidecut")
        except (AttributeError, OSError):
            pass
    if TkinterDnD is not None:
        try:
            root = TkinterDnD.Tk()
        except Exception:  # pragma: no cover - depende do ambiente
            root = tk.Tk()
    else:
        root = tk.Tk()
    _apply_dpi_scaling(root)
    return root


def main() -> int:
    root = make_root()
    SlidecutApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
