"""Ações da folha de edição, histórico de alterações e persistência em .slidecut."""

from __future__ import annotations

import threading
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

from . import preview, project, theme
from .errors import SlidecutError

PPT_TYPES = [("PowerPoint editável", "*.ppt *.pptx")]
PROJECT_TYPES = [("Projeto Slidecut", "*.slidecut")]


class SheetEditor:
    def _setup_editor(self, toolbar):
        self._assets: dict[Path, project.Asset] = {}
        self._pages: tuple[project.Page, ...] = ()
        self._past: list[project.State] = []
        self._future: list[project.State] = []
        self._current = self._saved = None
        self._slides = False
        self._typing = None
        self._drag = self._drag_over = None
        self._project_file = None
        row = tk.Frame(toolbar, background=theme.SURFACE)
        row.pack(fill="x", padx=24, pady=(0, 9))
        self._tools = {}
        if self._compact:
            project_row = row
            row = tk.Frame(toolbar, background=theme.SURFACE)
            row.pack(fill="x", padx=24, pady=(0, 6))

        def button(name, text, command, danger=False):
            parent = project_row if self._compact and name in {"undo", "redo", "merge", "save"} else row
            widget = tk.Button(parent, text=text, font=self.fonts.small, command=command,
                               foreground=theme.DANGER_DARK if danger else theme.INK,
                               background=theme.PAPER, activebackground=theme.FOCUS_SOFT,
                               cursor="hand2", bd=0, padx=9, pady=5, relief="flat")
            widget.pack(side="left", padx=(0, 5))
            self._tools[name] = widget

        button("undo", "Desfazer", self._undo)
        button("redo", "Refazer", self._redo)
        button("merge", "+ Mesclar", self._merge)
        button("save", "Salvar projeto", self._save_project)
        if not self._compact:
            tk.Frame(row, background=theme.EDGE, width=1).pack(side="left", fill="y", padx=8)
        button("zoom", "Tela cheia", self._zoom)
        button("move", "Mover para…", lambda: self._edit("move"))
        button("duplicate", "Duplicar", lambda: self._edit("duplicate"))
        button("delete", "Excluir", lambda: self._edit("delete"), True)
        self._selection = tk.Label(row, background=theme.SURFACE, foreground=theme.SLATE,
                                   font=self.fonts.small, anchor="w")
        self._selection.pack(side="left", padx=6)
        for key, command in (("<Control-z>", self._undo), ("<Control-y>", self._redo),
                             ("<Control-s>", self._save_project), ("<F11>", self._zoom),
                             ("<Control-d>", lambda: self._edit("duplicate")),
                             ("<Delete>", lambda: self._edit("delete"))):
            self.root.bind(key, lambda event, fn=command: self._shortcut(event, fn))

    def _shortcut(self, event, fn):
        if self.busy or not self.sheet_screen.winfo_ismapped():
            return
        if event.keysym == "Delete" and isinstance(event.widget, (tk.Entry, tk.Text, tk.Spinbox)):
            return
        fn()
        return "break"

    def _refresh_tools(self):
        for name, widget in self._tools.items():
            enabled = not self.busy and bool(self._pages)
            if name == "undo":
                enabled &= bool(self._past)
            elif name == "redo":
                enabled &= bool(self._future)
            elif name in ("zoom", "move", "duplicate", "delete"):
                enabled &= self._focused is not None
            widget.configure(state="normal" if enabled else "disabled")
        self._selection.configure(text="Selecione uma miniatura" if self._focused is None
                                  else f"Página {self._focused + 1} selecionada")

    def _state(self):
        return project.State(
            tuple(replace(p, cut=self.checkbox_vars[i].get(), keep=self.keep_vars[i].get(),
                          title=self.title_vars[i].get(), matrix=i == self._matrix_page)
                  for i, p in enumerate(self._pages)),
            self.prefix_var.get(), self.suffix_var.get(), self.numbered_var.get())

    def _plan(self):
        return project.Project(self.document.source, self._slides, self._state(),
                               1 if self._slides else self.per_sheet_var.get(), self.ascii_var.get())

    def _record(self, typing=None):
        if (self._updating_marks or self._current is None or self.busy or
                not self.sheet_screen.winfo_manager()):
            return
        state = self._state()
        if state == self._current:
            return
        if typing is None or typing != self._typing:
            self._past.append(self._current)
            del self._past[:-50]
        self._typing = typing
        self._current = state
        self._pages = state.pages
        self._future.clear()
        self._refresh_tools()

    def _undo(self):
        if self._past and not self.busy:
            self._future.append(self._current)
            self._restore(self._past.pop(), self._focused, "Alteração desfeita")

    def _redo(self):
        if self._future and not self.busy:
            self._past.append(self._current)
            self._restore(self._future.pop(), self._focused, "Alteração refeita")

    def _edit(self, action, target=None, index=None):
        i = self._focused if index is None else index
        if i is None or self.busy:
            return
        if action == "move" and target is None:
            number = simpledialog.askinteger("Mover página", f"Nova posição de 1 a {len(self._pages)}",
                                             minvalue=1, maxvalue=len(self._pages), parent=self.root)
            if number is None:
                return
            target = number - 1
        try:
            state = self._state().edit(action, i, target)
        except ValueError as exc:
            messagebox.showinfo("Slidecut", str(exc))
            return
        focus = target if action == "move" else i + int(action == "duplicate")
        self._apply_edit(state, focus, {"move": "Página movida", "delete": "Página excluída do projeto",
                                        "duplicate": "Página duplicada"}[action])

    def _apply_edit(self, state, focus, message):
        if self._current != state:
            self._past.append(self._current)
            del self._past[:-50]
            self._future.clear()
            self._restore(state, focus, message)

    def _restore(self, state, focus, message):
        """Reutiliza os cartões já criados. A imagem só muda onde a página mudou."""
        self._updating_marks = True
        old = self._pages
        self._pages = state.pages
        self._typing = self._keep_anchor = None
        self._current = state
        previous, self._focused = self._focused, None
        self._matrix_page = next((i for i, p in enumerate(state.pages) if p.matrix), None)
        try:
            self.prefix_var.set(state.prefix)
            self.suffix_var.set(state.suffix)
            self.numbered_var.set(state.numbered)
            while len(self.cards) > len(state.pages):
                i = len(self.cards) - 1
                self.cards.pop(i)["shell"].destroy()
                self.thumbnail_images.pop()
                self._placement.pop(i, None)
                for values in (self.checkbox_vars, self.keep_vars, self.title_vars):
                    del values[i]
            for i, p in enumerate(state.pages):
                thumb = self._assets[p.source].thumbs[p.index]
                if i not in self.cards:
                    self._add_card(replace(thumb, index=i))
                elif old and (i >= len(old) or (p.source, p.index) != (old[i].source, old[i].index)):
                    image = tk.PhotoImage(data=thumb.png, master=self.root)
                    self.thumbnail_images[i] = image
                    card = self.cards[i]
                    card["thumb"].configure(image=image)
                    card["shell"].configure(height=image.height() + self._extra_height)
                    card["caption"].configure(text=thumb.caption)
                    card["fallback"] = thumb.title
                if self.checkbox_vars[i].get() != p.cut:
                    self.checkbox_vars[i].set(p.cut)
                if self.keep_vars[i].get() != p.keep:
                    self.keep_vars[i].set(p.keep)
                if self.title_vars[i].get() != p.title:
                    self.title_vars[i].set(p.title)
                if i == previous or i >= len(old) or p != old[i] or i == self._matrix_page:
                    self._paint_card(i, preview_name=False)
        finally:
            self._updating_marks = False
        self._refresh_name_previews()
        self._refresh_summary()
        self._refresh_tools()
        self._schedule_reflow()
        if focus is not None:
            self._focus_page(min(focus, len(self._pages) - 1))
        self.sheet_status.configure(text=message)

    def _drag_start(self, event, i):
        if not self.busy:
            self._drag = (i, event.x_root, event.y_root)

    def _drag_target(self, event):
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        while widget is not None:
            if hasattr(widget, "page_position"):
                return widget.page_position
            widget = widget.master
        return None

    def _drag_motion(self, event):
        if self._drag is None:
            return
        i, x, y = self._drag
        if abs(x - event.x_root) + abs(y - event.y_root) < 6:
            return
        target = self._drag_target(event)
        if target != self._drag_over:
            if self._drag_over in self.cards:
                self._paint_card(self._drag_over)
            self._drag_over = target
            if target is not None:
                self.cards[target]["shell"].configure(background=theme.FOCUS)
                self.sheet_status.configure(text=f"Solte para mover a página {i+1} para a posição {target+1}")

    def _drag_end(self, event):
        if self._drag is None:
            return
        i, x, y = self._drag
        target = self._drag_target(event)
        if self._drag_over in self.cards:
            self._paint_card(self._drag_over)
        self._drag = self._drag_over = None
        self.sheet_status.configure(text="")
        if target is not None and target != i:
            self._edit("move", target=target, index=i)
        elif abs(x - event.x_root) + abs(y - event.y_root) < 6:
            self._focus_page(i)

    def _render(self, i, width):
        p = self._pages[i]
        doc = self._assets[p.source].document
        if self._slides:
            from . import powerpoint
            return powerpoint.render_page(doc, p.index, width)
        return preview.render_page(doc.pdf_path, p.index, width=width)

    def _zoom(self, index=None):
        index = self._focused if index is None else index
        if index is None or self.busy:
            return
        self._drag = None
        popup = tk.Toplevel(self.root, background=theme.INK)
        popup.title("Slidecut • Visualização")
        popup.attributes("-fullscreen", True)
        popup.transient(self.root)
        bar = tk.Frame(popup, background=theme.INK)
        bar.pack(fill="x", padx=18, pady=10)
        status = tk.Label(bar, background=theme.INK, foreground="white", font=self.fonts.body)
        status.pack(side="left", padx=10)
        area = tk.Canvas(popup, background=theme.INK, highlightthickness=0)
        y = tk.Scrollbar(popup, command=area.yview)
        y.pack(side="right", fill="y")
        x = tk.Scrollbar(popup, orient="horizontal", command=area.xview)
        x.pack(side="bottom", fill="x")
        area.configure(xscrollcommand=x.set, yscrollcommand=y.set)
        area.pack(fill="both", expand=True)
        zoom = 1.0

        def draw(step=0, factor=1):
            nonlocal index, zoom
            index = max(0, min(index + step, len(self._pages) - 1))
            zoom = max(.5, min(3.0, zoom * factor))
            p = self._pages[index]
            thumb = self._assets[p.source].thumbs[p.index]
            w, h = area.winfo_width(), area.winfo_height()
            fit = min(w, h * thumb.width / max(1, thumb.height))
            width = max(1, min(int(fit * zoom), 4800, int(4800 * thumb.width / thumb.height)))
            try:
                area.image = tk.PhotoImage(master=popup, data=self._render(index, width).png)
            except Exception as exc:
                messagebox.showerror("Visualização", str(exc), parent=popup)
                return
            area.delete("all")
            area.create_image(max(w, area.image.width()) // 2, max(h, area.image.height()) // 2,
                              image=area.image)
            area.configure(scrollregion=(0, 0, max(w, area.image.width()), max(h, area.image.height())))
            area.xview_moveto(0)
            area.yview_moveto(0)
            status.configure(text=f"Página {index+1} de {len(self._pages)}   •   {zoom:.0%} do ajuste")

        for label, cmd in [("Fechar (Esc)", popup.destroy), ("Ampliar +", lambda: draw(factor=1.25)),
                           ("Reduzir −", lambda: draw(factor=.8)), ("Próxima", lambda: draw(1)),
                           ("Anterior", lambda: draw(-1))]:
            tk.Button(bar, text=label, font=self.fonts.body, command=cmd, relief="flat",
                      background=theme.INK_LINE, foreground="white", padx=14).pack(side="right", padx=3)
        popup.bind("<Escape>", lambda e: popup.destroy())
        popup.bind("<Left>", lambda e: draw(-1))
        popup.bind("<Right>", lambda e: draw(1))
        popup.bind("<MouseWheel>", lambda e: area.yview_scroll(-int(e.delta/120), "units"))
        popup.update_idletasks()
        popup.grab_set()
        popup.focus_set()
        draw()

    def _save_project(self):
        if self.busy or not self._pages:
            return False
        plan = self._plan()
        choice = filedialog.asksaveasfilename(title="Salvar projeto • mantenha os originais no local",
            defaultextension=".slidecut", filetypes=PROJECT_TYPES, initialfile=(
                self._project_file.name if self._project_file else plan.source.stem + ".slidecut"),
            initialdir=str((self._project_file or plan.source).parent))
        if not choice:
            return False
        try:
            if any(project.stamp(p) != self._assets[p].original for p in plan.sources):
                raise ValueError("Há originais alterados. Confira os arquivos antes de salvar.")
            plan.save(Path(choice))
        except (OSError, ValueError) as exc:
            messagebox.showerror("Salvar projeto", str(exc))
            return False
        self._project_file = Path(choice)
        self._saved = plan.state
        self._typing = None
        self.sheet_status.configure(text="Projeto salvo. Mantenha os originais no local.")
        return True

    def _can_leave(self):
        if self._current is None or self._current == self._saved:
            return True
        save = messagebox.askyesnocancel("Slidecut", "Salvar as alterações do projeto antes de sair?")
        return save is False or (save is True and self._save_project())

    def _load_project(self):
        if self.busy:
            return
        chosen = filedialog.askopenfilename(title="Abrir projeto", filetypes=PROJECT_TYPES)
        if not chosen:
            return
        try:
            plan = project.Project.load(Path(chosen))
        except (OSError, ValueError, SlidecutError) as exc:
            messagebox.showerror("Abrir projeto", str(exc))
            return
        if not messagebox.askokcancel("Abrir originais",
                "Confira os arquivos que o projeto vai abrir.\n\n" + "\n".join(map(str, plan.sources))):
            return
        self._start_prepare(plan.sources, plan.slides, plan, Path(chosen))

    def _merge(self):
        if self.busy:
            return
        from .gui import PRIMARY_TYPES
        paths = filedialog.askopenfilenames(title="Adicionar ao fim do projeto",
                                             filetypes=PPT_TYPES if self._slides else PRIMARY_TYPES)
        if paths:
            self._start_prepare([Path(p).resolve() for p in paths], self._slides, merge=True)

    def _start_prepare(self, paths, slides, plan=None, filename=None, merge=False):
        if slides and any(p.suffix.lower() not in project.SLIDES for p in paths):
            messagebox.showwarning("Cortar slides", "Escolha uma apresentação .ppt ou .pptx.")
            return
        self._set_busy(True)
        if merge:
            self.wait_overlay.show("Adicionando páginas…")
        else:
            self.open_progress.pack(side="bottom", fill="x")
            self.open_progress.start(12)
        assets = self._assets.copy() if merge else {}

        def run():
            try:
                def progress(text):
                    if self._events.qsize() < 8:
                        self._events.put(("status", text))
                for path in paths:
                    if path not in assets:
                        assets[path] = project.prepare(path, self.workdir, slides, self._thumb_width, progress)
                if plan and any(p.index >= len(assets[p.source].thumbs) for p in plan.state.pages):
                    raise ValueError("Há páginas ausentes no projeto.")
                self._events.put(("ready", (paths, slides, assets, plan, filename, merge)))
            except Exception as exc:
                self._events.put(("error", str(exc)))
        threading.Thread(target=run, daemon=True).start()

    def _ready(self, paths, slides, assets, plan, filename, merge):
        self._assets = assets
        self._set_busy(False)
        self._stop_progress()
        if merge:
            extra = tuple(p for path in paths for p in assets[path].pages())
            state = self._state()
            self._apply_edit(replace(state, pages=state.pages + extra), self._focused,
                             f"Adicionadas {len(extra)} páginas ao final")
            return
        self._slides = slides
        self._current = None
        self._pages = ()
        self._past.clear()
        self._future.clear()
        self._project_file = filename
        self.last_result = None
        self.open_button.configure(state="disabled")
        self.document = assets[paths[0]].document
        self._reset_sheet()
        self.mode_var.set("slides" if slides else "cortar")
        if plan:
            self._set_input(plan.source)
            self.ascii_var.set(plan.ascii_only)
            self.per_sheet_var.set(plan.per_sheet)
            self.layout_combo.current(plan.per_sheet - 1)
            state = plan.state
        else:
            state = project.State(assets[paths[0]].pages(), self.prefix_var.get(),
                                  self.suffix_var.get(), self.numbered_var.get())
        self._saved = state
        self._show_sheet()
        extension = self._output_extension()
        self.cut_button.configure(text=f"GERAR CORTES • {extension.upper()}")
        self.header_file.configure(text=f"{paths[0].name}   /   {extension.upper()}")
        self._pages = state.pages
        if len(state.pages) > 16:
            self._set_busy(True)
            self.wait_overlay.show("Montando as miniaturas…")
        self._mount_pages(state)

    def _mount_pages(self, state):
        """Entrega o controle ao Tk a cada grupo durante a primeira montagem."""
        end = min(len(self.cards) + 16, len(state.pages))
        for i in range(len(self.cards), end):
            p = state.pages[i]
            self._add_card(replace(self._assets[p.source].thumbs[p.index], index=i))
        if end < len(state.pages):
            self.root.after(1, self._mount_pages, state)
            return
        self._pages = ()
        if self.busy:
            self.wait_overlay.hide()
            self._set_busy(False)
        self._restore(state, None, "")
        self._reflow()
        self.canvas.yview_moveto(0)

    def _output_extension(self):
        return self.document.source.suffix[1:].lower() if self._slides else "pdf"
