"""Tela inicial do Slidecut. Cada modo só expõe as opções de saída que utiliza."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

from PIL import Image, ImageTk

from . import resources, theme

if TYPE_CHECKING:
    from .gui import SlidecutApp


_DESCRIPTIONS = {
    "cortar": "Organize as páginas e gere um PDF por assunto.",
    "slides": "Divida PPT ou PPTX sem gerar PDF. Os slides continuam editáveis.",
    "converter": "Converta para PDF ou Word. Edite, comprima e assine PDFs no editor.",
}


def brand_icon(parent: tk.Widget, size: int, background: str) -> tk.Label:
    """Carrega a mesma imagem multirresolução usada pelo executável e pela janela."""
    with Image.open(resources.icon_path()) as icon:
        image = icon.ico.getimage((size, size))
        photo = ImageTk.PhotoImage(image, master=parent)
    label = tk.Label(parent, image=photo, bg=background, bd=0, padx=0, pady=0)
    label.image = photo
    return label


def _workspace(parent: tk.Widget) -> tk.Frame:
    """Centraliza em monitores largos e permite rolagem em telas com DPI alto."""
    viewport = tk.Canvas(parent, bg=theme.PAPER, bd=0, highlightthickness=0)
    scroll = ttk.Scrollbar(parent, orient="vertical", command=viewport.yview)
    viewport.configure(yscrollcommand=scroll.set)
    viewport.pack(fill="both", expand=True)
    body = tk.Frame(viewport, bg=theme.PAPER)
    panel = viewport.create_window(0, 0, anchor="nw", window=body)

    def resize(_event=None):
        width, height = viewport.winfo_width(), viewport.winfo_height()
        required = body.winfo_reqheight() + 32
        margin = max(24, (width - 1160) // 2)
        viewport.itemconfigure(panel, width=max(1, width - 2 * margin))
        viewport.coords(panel, margin, max(16, (height - required) // 2 + 16))
        viewport.configure(scrollregion=(0, 0, width, max(required, height)))
        if required > height:
            if not scroll.winfo_manager():
                scroll.pack(before=viewport, side="right", fill="y")
        else:
            scroll.pack_forget()
            viewport.yview_moveto(0)

    viewport.bind("<Configure>", resize)
    body.bind("<Configure>", resize)

    def wheel(event):
        if (viewport.winfo_ismapped() and scroll.winfo_ismapped()
                and not isinstance(event.widget, ttk.Combobox)):
            viewport.yview_scroll(-int(event.delta / 120), "units")
    # Ao navegar com Tab, mantenha visível o controle em foco, mesmo em DPI alto.
    def reveal(event):
        if (not scroll.winfo_ismapped() or not isinstance(event.widget, tk.Widget)
                or not str(event.widget).startswith(f"{body}.")):
            return
        top = event.widget.winfo_rooty() - viewport.winfo_rooty()
        bottom = top + event.widget.winfo_height() - viewport.winfo_height()
        offset = min(0, top - 8) or max(0, bottom + 8)
        if offset:
            viewport.yview_moveto(viewport.yview()[0] + offset / (body.winfo_height() + 32))

    window = parent.winfo_toplevel()
    for sequence, command in (("<MouseWheel>", wheel), ("<FocusIn>", reveal)):
        binding = window.bind(sequence, command, add="+")
        viewport.bind("<Destroy>", lambda ev, s=sequence, b=binding: window.unbind(s, b), add="+")
    return body


def _mode_options(app: SlidecutApp, parent: tk.Widget, choices: list[tuple[str, str]]) -> None:
    app.mode_var = tk.StringVar(parent, value="cortar")
    app.mode_buttons = {}
    app.mode_descriptions = {}
    for title, mode in choices:
        card = tk.Frame(parent, highlightthickness=2, cursor="hand2")
        card.pack(fill="both", expand=True, pady=(0, 8))
        radio = tk.Radiobutton(
            card, text=title, variable=app.mode_var, value=mode, font=app.fonts.body_bold,
            command=app._on_mode_changed, fg=theme.INK, cursor="hand2", anchor="w",
            activeforeground=theme.INK, selectcolor=theme.SURFACE, highlightthickness=1,
            highlightcolor=theme.FOCUS_DARK, bd=0, justify="left",
        )
        radio.pack(fill="x", padx=10, pady=(7, 0))
        radio.bind("<Configure>", lambda ev: ev.widget.configure(wraplength=max(100, ev.width - 20)))
        detail = tk.Label(card, text=_DESCRIPTIONS[mode], font=app.fonts.body,
                          justify="left", anchor="nw", fg=theme.INK_LINE, wraplength=330)
        detail.pack(fill="both", expand=True, padx=(34, 12), pady=(2, 7))
        detail.bind("<Configure>", lambda ev: ev.widget.configure(wraplength=max(100, ev.width - 4)))
        for item in (card, detail):
            item.bind("<Button-1>", lambda ev, r=radio: r.invoke())
        radio.bind("<Return>", lambda ev: ev.widget.invoke())
        app.mode_buttons[mode] = radio
        app.mode_descriptions[mode] = detail


def build_open_screen(app: SlidecutApp) -> None:
    from .gui import DEFAULT_PER_SHEET, LAYOUT_CHOICES, MODE_CHOICES, TARGET_CHOICES

    app.open_screen = ttk.Frame(app.root, style="Paper.TFrame")
    app.open_progress = ttk.Progressbar(
        app.open_screen, mode="indeterminate", style="Cut.Horizontal.TProgressbar")
    body = _workspace(app.open_screen)
    heading = tk.Frame(body, bg=theme.PAPER)
    heading.pack(fill="x", pady=(0, 12))
    tk.Label(heading, text="Novo trabalho", font=app.fonts.display, bg=theme.PAPER,
             fg=theme.INK).pack(side="left")
    app.home_batch_button = theme.RoundedButton(
        heading, "Processar em lote", app._show_batch, fonts=app.fonts, background=theme.PAPER)
    app.home_batch_button.pack(side="right")
    app.project_button = theme.RoundedButton(
        heading, "Abrir projeto", app._load_project, fonts=app.fonts, background=theme.PAPER)
    app.project_button.pack(side="right", padx=10)

    panel = tk.Frame(body, bg=theme.SURFACE, highlightthickness=1, highlightbackground=theme.EDGE)
    panel.pack(fill="x")
    panel.columnconfigure(0, weight=4, uniform="panels")
    panel.columnconfigure(2, weight=6, uniform="panels")
    left = tk.Frame(panel, bg=theme.SURFACE)
    left.grid(row=0, column=0, sticky="nsew", padx=20, pady=(14, 6))
    tk.Frame(panel, bg=theme.EDGE_SOFT, width=1).grid(row=0, column=1, sticky="ns")
    right = tk.Frame(panel, bg=theme.SURFACE)
    right.grid(row=0, column=2, sticky="nsew", padx=24, pady=14)
    for area, title in ((left, "O que você quer fazer?"), (right, "Arquivo de entrada")):
        tk.Label(area, text=title, font=app.fonts.brand, fg=theme.INK,
                 bg=theme.SURFACE).pack(anchor="w", pady=(0, 8))
    _mode_options(app, left, MODE_CHOICES)

    app.drop_zone = tk.Frame(right, bg=theme.SURFACE_SUNK, highlightthickness=1,
                             highlightbackground="#C4CED9")
    app.drop_zone.pack(fill="x")
    app.pick_input_button = theme.RoundedButton(
        app.drop_zone, "Escolher arquivo", app._pick_input,
        fonts=app.fonts, background=theme.SURFACE_SUNK)
    app.pick_input_button.pack(side="right", padx=(8, 14), pady=16)
    brand_icon(app.drop_zone, 40, theme.SURFACE_SUNK).pack(side="left", padx=(14, 10))
    app.drop_label = ttk.Label(app.drop_zone, text="Arraste o arquivo aqui", width=1,
                               style="Sunk.TLabel", font=app.fonts.body_bold)
    app.drop_label.pack(fill="x", pady=(14, 0))
    app.chosen_label = ttk.Label(app.drop_zone, style="SunkMuted.TLabel", width=1)
    app.chosen_label.pack(fill="x", pady=(2, 14))

    ttk.Label(right, text="Pasta de saída", style="Surface.TLabel",
              font=app.fonts.body_bold).pack(anchor="w", pady=(16, 5))
    out = ttk.Frame(right, style="Surface.TFrame")
    out.pack(fill="x")
    app.outdir_var = tk.StringVar(right)
    ttk.Entry(out, textvariable=app.outdir_var, width=10).pack(side="left", fill="x", expand=True)
    app.pick_outdir_button = theme.RoundedButton(
        out, "Escolher pasta", app._pick_outdir, fonts=app.fonts, pady=6)
    app.pick_outdir_button.pack(side="right", padx=(8, 0))

    options = ttk.Frame(right, style="Surface.TFrame")
    options.pack(fill="x", pady=(14, 0))
    options.columnconfigure(1, weight=1)
    app.target_row = ttk.Frame(options, style="Surface.TFrame")
    app.target_row.grid(row=0, column=0, sticky="nw", padx=(0, 12))
    app.target_var = tk.StringVar(right, value="pdf")
    ttk.Label(app.target_row, text="Converter para", style="Surface.TLabel",
              font=app.fonts.body_bold).pack(anchor="w", pady=(0, 5))
    app.target_combo = ttk.Combobox(app.target_row, state="readonly", width=26,
                                    values=[name for name, _ in TARGET_CHOICES])
    app.target_combo.current(0)
    app.target_combo.pack()
    app.target_combo.bind("<<ComboboxSelected>>", app._on_target_changed)
    app.layout_row = ttk.Frame(options, style="Surface.TFrame")
    app.layout_row.grid(row=0, column=1, sticky="ew")
    ttk.Label(app.layout_row, text="Páginas por folha", style="Surface.TLabel",
              font=app.fonts.body_bold).pack(anchor="w", pady=(0, 5))
    app.per_sheet_var = tk.IntVar(right, value=DEFAULT_PER_SHEET)
    app.layout_combo = ttk.Combobox(app.layout_row, state="readonly", width=15,
                                    values=[name for name, _ in LAYOUT_CHOICES])
    app.layout_combo.current([value for _, value in LAYOUT_CHOICES].index(DEFAULT_PER_SHEET))
    app.layout_combo.pack(fill="x")
    app.layout_combo.bind("<<ComboboxSelected>>", app._on_layout_changed)

    app.layout_hint = ttk.Label(right, style="SurfaceMuted.TLabel", wraplength=470)
    app.layout_hint.pack(anchor="w", pady=(6, 8))
    app.ascii_var = tk.BooleanVar(right)
    app.ascii_check = ttk.Checkbutton(right, text="Remover acentos dos nomes dos arquivos",
                                      variable=app.ascii_var)
    app.ascii_check.pack(anchor="w")
    app.pdf_editor_button = theme.RoundedButton(
        right, "Editar, comprimir e assinar PDF", app._on_pdf_editor, kind="focus", fonts=app.fonts)

    tk.Frame(panel, bg=theme.EDGE_SOFT, height=1).grid(row=1, column=0, columnspan=3, sticky="ew")
    footer = ttk.Frame(panel, style="Surface.TFrame")
    footer.grid(row=2, column=0, columnspan=3, sticky="ew", padx=22, pady=10)
    app.analyse_button = theme.RoundedButton(
        footer, "Abrir páginas", app._on_analyse, kind="action", fonts=app.fonts, min_width=185)
    app.analyse_button.pack(side="right", padx=(12, 0))
    app.open_status = ttk.Label(footer, width=1, style="SurfaceMuted.TLabel")
    app.open_status.pack(side="left", fill="x", expand=True)
    app._enable_drop_target()
    app.initial_drop_text = app.drop_label.cget("text")
    app._on_mode_changed()


def on_mode_changed(app: SlidecutApp) -> None:
    mode = app.mode_var.get()
    for value, radio in app.mode_buttons.items():
        selected = value == mode
        fill = theme.FOCUS_SOFT if selected else theme.SURFACE
        radio.master.configure(bg=fill, highlightbackground=theme.FOCUS_DARK if selected else theme.EDGE)
        radio.configure(bg=fill, activebackground=fill, highlightbackground=fill)
        app.mode_descriptions[value].configure(bg=fill)

    if app.input_path is None:
        types = "PPT ou PPTX" if mode == "slides" else "PowerPoint, Word, PDF e outros"
        app.drop_label.configure(text=app.initial_drop_text)
        app.chosen_label.configure(text=types)
    else:
        app.drop_label.configure(text="Arquivo selecionado")
        app.chosen_label.configure(text=app.input_path.name)
    if mode == "converter":
        app.target_row.grid()
        app.ascii_check.pack_forget()
        app.pdf_editor_button.pack(anchor="w")
        action = "Converter para PDF" if app.target_var.get() == "pdf" else "Converter para Word"
    else:
        app.target_row.grid_remove()
        app.pdf_editor_button.pack_forget()
        app.ascii_check.pack(anchor="w")
        action = "Abrir slides" if mode == "slides" else "Abrir páginas"
    if mode == "slides":
        app.layout_row.grid_remove()
        hint = "Requer o Microsoft PowerPoint instalado. Cada parte mantém o formato de origem."
    else:
        app.layout_row.grid()
        hint = ("Para reduzir o tamanho do arquivo, abra o editor de PDF." if mode == "converter"
                else "Escolha uma página por folha para manter o layout original.")
    app.layout_hint.configure(text=hint)
    app.analyse_button.configure(text=action)
    if not app.busy:
        status = ("A pasta de saída será sugerida ao escolher o arquivo." if app.input_path is None
                  else "Confira a pasta de saída antes de continuar.")
        if mode == "slides" and app.input_path and app.input_path.suffix.lower() not in (".ppt", ".pptx"):
            status = "Para manter os slides editáveis, escolha um arquivo PPT ou PPTX."
        app.open_status.configure(text=status)
