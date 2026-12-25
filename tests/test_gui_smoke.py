"""Sobe a janela de verdade e exercita a tela de selecao ponta a ponta.

Os demais testes de janela olham so as funcoes puras, por escolha: nao se testa
o toolkit. Este arquivo cobre o que aquela escolha deixa de fora — a fiacao
entre widgets. Erros como "o botao chama um metodo que nao existe", "a marca
nao repinta o cartao" ou "o painel abre mas nao carrega a pagina" nao aparecem
em nenhum teste de funcao pura, e sao justamente os que quebram o programa na
mao do usuario.

Precisa de uma sessao grafica. Onde nao houver, os testes sao pulados.
"""

from __future__ import annotations

import pytest

from slidecut import gui
from tests.conftest import BLUE, ORANGE, WHITE, build_pdf


@pytest.fixture
def app(root, monkeypatch):
    """Janela limpa a cada teste, sobre o mesmo interpretador."""
    for child in root.winfo_children():
        child.destroy()

    monkeypatch.setattr(gui.SlidecutApp, "_check_for_update", lambda self: None)
    application = gui.SlidecutApp(root)
    root.update()
    yield application
    if application._reflow_job is not None:
        root.after_cancel(application._reflow_job)
    root.after_cancel(application._event_job)
    for child in root.winfo_children():
        child.destroy()


@pytest.fixture
def deck_ready(app, tmp_path):
    """Baralho de dois tons ja carregado na tela de selecao.

    Azul em tres paginas, laranja em duas: a deteccao automatica escolhe o azul,
    entao da para provar que o slide matriz troca o criterio.
    """
    spec = [
        (BLUE, "Bloco A"),
        (WHITE, "conteudo 1"),
        (ORANGE, "Bloco B"),
        (WHITE, "conteudo 2"),
        (BLUE, "Bloco C"),
        (ORANGE, "Bloco D"),
        (BLUE, "Bloco E"),
    ]
    source = build_pdf(tmp_path / "dois-tons.pdf", spec)

    app._set_input(source)
    app._on_analyse()
    _pump_until(app, lambda: len(app.cards) == len(spec))
    return app


def _is_shown(widget) -> bool:
    """Se o widget esta encaixado na tela.

    winfo_ismapped() nao serve aqui: a janela do teste fica oculta, e nela nada
    conta como "pintado". O que importa e se o widget foi empacotado.
    """
    return bool(widget.winfo_manager())


def _pump_until(app, condition, limit: int = 600) -> None:
    """Roda o laco de eventos ate a condicao valer (o preparo e em thread)."""
    for _ in range(limit):
        app.root.update()
        if condition():
            return
        app.root.after(20)
        app.root.update()
    raise AssertionError("a tela nao chegou ao estado esperado a tempo")


def _marked(app) -> list[int]:
    return sorted(i for i, var in app.checkbox_vars.items() if var.get())


def _excluded(app) -> list[int]:
    return sorted(i for i, var in app.keep_vars.items() if not var.get())


# ------------------------------------------------------------ montagem
def test_the_window_opens_on_the_first_screen(app):
    assert _is_shown(app.open_screen)
    assert not _is_shown(app.sheet_screen)


def test_opening_a_deck_builds_one_card_per_page(deck_ready):
    assert len(deck_ready.cards) == 7
    assert _is_shown(deck_ready.sheet_screen)


def test_every_page_starts_inside_the_cut(deck_ready):
    """A marca de "entra no corte" vem ligada: quem nao mexer corta tudo."""
    assert _excluded(deck_ready) == []


# ---------------------------------------------- marca de corte (itens 4 e 6)
def test_clicking_the_cut_tag_marks_and_unmarks_the_page(deck_ready):
    deck_ready._toggle(3)
    assert 3 in _marked(deck_ready)
    deck_ready._toggle(3)
    assert 3 not in _marked(deck_ready)


def test_the_cut_tag_says_what_it_does_in_each_state(deck_ready):
    tag = deck_ready.cards[3]["cut_tag"]
    assert tag.cget("text") == gui.CUT_OFF_LABEL
    deck_ready._toggle(3)
    assert tag.cget("text") == gui.CUT_ON_LABEL


def test_taking_a_page_out_of_the_cut_leaves_it_in_the_document(deck_ready):
    deck_ready.keep_vars[1].set(False)
    deck_ready.root.update()
    assert _excluded(deck_ready) == [1]
    assert len(deck_ready.cards) == 7, "a pagina continua na folha, so nao entra no corte"
    assert "fora" in deck_ready.summary_label.cget("text").lower()


def test_clearing_marks_undoes_both_the_cuts_and_the_exclusions(deck_ready):
    deck_ready._toggle(3)
    deck_ready.keep_vars[1].set(False)
    deck_ready._clear_selection()
    deck_ready.root.update()
    assert _marked(deck_ready) == []
    assert _excluded(deck_ready) == []


def test_clear_starts_a_new_shift_selection(deck_ready):
    deck_ready._keep_box_clicked(1)
    deck_ready.keep_vars[1].set(False)
    deck_ready._clear_selection()
    deck_ready._keep_box_shift_clicked(5)
    assert _excluded(deck_ready) == [5]


def test_automatic_colour_replaces_matrix_and_preserves_exclusions(deck_ready):
    original = _marked(deck_ready)
    deck_ready.numbered_var.set(True)
    _apply_matrix(deck_ready, 2)
    assert deck_ready.cards[2]["name_preview"].cget("text").startswith("02 - ")
    deck_ready.keep_vars[1].set(False)
    deck_ready._apply_suggestion()
    assert _marked(deck_ready) == original
    assert deck_ready.cards[0]["name_preview"].cget("text").startswith("01 - ")
    assert _excluded(deck_ready) == [1]
    assert deck_ready.inspect_badge.cget("text") == ""
    assert "matriz" not in deck_ready.sheet_status.cget("text").lower()


def test_bulk_clear_refreshes_summary_once(deck_ready, monkeypatch):
    calls = []
    monkeypatch.setattr(deck_ready, "_refresh_summary", lambda: calls.append(1))
    deck_ready._clear_selection()
    assert len(calls) == 1


def test_edits_keep_cuts_and_names_with_their_pages(deck_ready):
    a = deck_ready
    a.title_vars[0].set("Introdução")
    a._focus_page(0)
    a._edit("move", 2)
    assert a._pages[2].index == 0
    assert a.title_vars[2].get() == "Introdução"
    assert _marked(a) == [2, 4, 6]
    a._edit("duplicate")
    assert _marked(a) == [2, 5, 7]
    assert a._pages[3].index == 0
    a._edit("delete")
    assert len(a.cards) == 7
    a._undo()
    assert len(a.cards) == 8
    a._undo()
    a._undo()
    assert _marked(a) == [0, 4, 6]
    assert a.title_vars[0].get() == "Introdução"
    a._redo()
    assert _marked(a) == [2, 4, 6]


def test_large_sheet_and_drag_between_cards(app, tmp_path, monkeypatch):
    from types import SimpleNamespace
    source = build_pdf(tmp_path / "grande.pdf", [(WHITE, f"Teste {i}") for i in range(35)])
    app._set_input(source)
    app._on_analyse()
    _pump_until(app, lambda: not app.busy)
    assert len(app.cards) == 35 and app._current == app._saved
    monkeypatch.setattr(app.root, "winfo_containing", lambda x, y: app.cards[3]["thumb"])
    app._drag_start(SimpleNamespace(x_root=10, y_root=20), 0)
    event = SimpleNamespace(x_root=340, y_root=40)
    app._drag_motion(event)
    app._drag_end(event)
    assert app._pages[3].index == 0
    app._undo()
    assert app._pages[3].index == 3


def test_pending_change_can_cancel_an_installer(deck_ready, monkeypatch, tmp_path):
    from slidecut import updates
    a = deck_ready
    a._toggle(1)
    a._show_update_notice(updates.UpdateAvailable(version="9.9.9"))
    monkeypatch.setattr(gui.messagebox, "askyesnocancel", lambda *args: None)
    monkeypatch.setattr(gui.subprocess, "Popen", lambda *args, **kw: pytest.fail("instalou"))
    a._launch_installer(tmp_path / "arquivo.exe")
    assert a.sheet_screen.winfo_manager()


def test_summary_and_numbering_skip_empty_chapters(deck_ready):
    a = deck_ready
    a.numbered_var.set(True)
    a._update_marks(cuts={2, 4}, keep={2: False, 3: False})
    assert "2 arquivo" in a.summary_label.cget("text")
    assert "Sem páginas" in a.cards[2]["name_preview"].cget("text")
    assert a.cards[4]["name_preview"].cget("text").startswith("02 - ")
    a._update_marks(keep={0: False, 1: False})
    assert a.cards[4]["name_preview"].cget("text").startswith("01 - ")


def test_merge_save_reopen_and_export(deck_ready, tmp_path, monkeypatch):
    a = deck_ready
    extra = build_pdf(tmp_path / "mais.pdf", [(WHITE, "Final")])
    monkeypatch.setattr(gui.filedialog, "askopenfilenames", lambda **k: [str(extra)])
    a._merge()
    _pump_until(a, lambda: len(a.cards) == 8)
    a._undo()
    assert len(a.cards) == 7
    a._redo()
    a._edit("move", 0, 7)
    a.keep_vars[1].set(False)
    a.per_sheet_var.set(1)
    a.prefix_var.set("Teste")
    a.title_vars[1].set("Introdução")
    saved = tmp_path / "novo.slidecut"
    monkeypatch.setattr(gui.filedialog, "asksaveasfilename", lambda **kw: str(saved))
    assert a._save_project()
    state = a._state()
    a._show_open()
    monkeypatch.setattr(gui.filedialog, "askopenfilename", lambda **kw: str(saved))
    monkeypatch.setattr(gui.messagebox, "askokcancel", lambda *args: True)
    a._load_project()
    _pump_until(a, lambda: len(a.cards) == 8)
    assert a._state() == state
    assert a.per_sheet_var.get() == 1
    monkeypatch.setattr(gui, "open_in_file_manager", lambda p: None)
    monkeypatch.setattr(gui.messagebox, "showinfo", lambda *a: None)
    a._on_cut(single=True)
    _pump_until(a, lambda: a.last_result is not None)
    import pymupdf
    with pymupdf.open(a.last_result.written[0]) as result:
        assert result.page_count == 7
        assert "Final" in result[0].get_text()
        assert "conteudo 1" in result[1].get_text()


@pytest.mark.slow
@pytest.mark.real_office
def test_native_menu_exports_without_calling_pdf(app, tmp_path, monkeypatch):
    from slidecut import office
    if not office.is_available(".pptx"):
        pytest.skip("Sem PowerPoint")
    from pptx import Presentation

    from tests.test_integration import _build_pptx
    source = _build_pptx(tmp_path / "original.pptx")
    errors = []
    monkeypatch.setattr(gui.convert, "to_pdf", lambda *a, **kw: pytest.fail("usou PDF"))
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *a: errors.append(a))
    monkeypatch.setattr(gui.messagebox, "showinfo", lambda *a: None)
    monkeypatch.setattr(gui, "open_in_file_manager", lambda p: None)
    app.mode_buttons["slides"].invoke()
    app._set_input(source)
    app._on_analyse()
    _pump_until(app, lambda: not app.busy, 3000)
    assert not errors and _marked(app) == [0, 3]
    assert app.cards[0]["name_preview"].cget("text").endswith(".pptx")
    app._edit("move", 1, 2)
    app._on_cut()
    _pump_until(app, lambda: not app.busy, 3000)
    assert not errors and len(app.last_result.written) == 2
    deck = Presentation(app.last_result.written[0])
    assert deck.slides[1].shapes[0].text == "conteudo dois"
    assert not list(tmp_path.rglob("*.pdf"))


# ------------------------------------------------ painel de inspecao (item 5)
def test_clicking_a_page_opens_it_in_the_side_panel(deck_ready):
    deck_ready._focus_page(2)
    deck_ready.root.update()
    assert _is_shown(deck_ready.inspector)
    assert deck_ready.inspect_title.cget("text") == "Página 3 de 7"


def test_the_panel_reads_the_colour_of_the_page_it_is_showing(deck_ready):
    deck_ready._focus_page(2)
    deck_ready.root.update()
    assert deck_ready.inspect_colour.cget("text").startswith("#")
    assert deck_ready.inspect_swatch.cget("background") == deck_ready.inspect_colour.cget("text")


def test_looking_at_a_page_does_not_mark_it_for_cutting(deck_ready):
    """Separar "ver" de "cortar" e o motivo de o clique ter mudado de funcao."""
    antes = _marked(deck_ready)
    deck_ready._focus_page(1)
    deck_ready.root.update()
    assert _marked(deck_ready) == antes


def test_closing_the_panel_hides_it(deck_ready):
    deck_ready._focus_page(2)
    deck_ready._close_inspector()
    deck_ready.root.update()
    assert not _is_shown(deck_ready.inspector)


def test_the_panel_can_mark_the_cut_of_the_page_it_shows(deck_ready):
    deck_ready._focus_page(3)
    deck_ready._toggle_focused_cut()
    deck_ready.root.update()
    assert 3 in _marked(deck_ready)
    assert "Tirar" in deck_ready.inspect_cut_button._text


def test_the_panel_can_take_its_page_out_of_the_cut(deck_ready):
    deck_ready._focus_page(3)
    deck_ready._toggle_focused_keep()
    deck_ready.root.update()
    assert _excluded(deck_ready) == [3]


# ------------------------------------------------------ slide matriz (item 3)
def test_auto_detection_picks_the_most_repeated_tone(deck_ready):
    assert _marked(deck_ready) == [0, 4, 6], "sem matriz, ganha o azul"


def _apply_matrix(app, page: int) -> None:
    """Escolhe o slide matriz e espera o resultado.

    A operacao roda numa thread desde que passou a mostrar animacao de espera:
    o teste tem de aguardar o resultado voltar pela fila de eventos.
    """
    app._focus_page(page)
    app._use_focused_as_matrix()
    _pump_until(app, lambda: app._matrix_page == page)


def test_choosing_a_matrix_slide_recuts_by_that_slide_tone(deck_ready):
    _apply_matrix(deck_ready, 2)
    assert _marked(deck_ready) == [2, 5], "o laranja da matriz manda no corte"


def test_the_matrix_slide_is_announced_in_the_panel_and_the_status(deck_ready):
    _apply_matrix(deck_ready, 2)
    assert "MATRIZ" in deck_ready.inspect_badge.cget("text")
    assert "matriz" in deck_ready.sheet_status.cget("text").lower()


def test_the_wait_animation_shows_while_the_matrix_is_applied(deck_ready):
    """Operacao demorada precisa avisar que esta acontecendo."""
    deck_ready._focus_page(2)
    deck_ready._use_focused_as_matrix()
    assert _is_shown(deck_ready.wait_overlay.frame), "a animacao aparece durante a espera"

    _pump_until(deck_ready, lambda: deck_ready._matrix_page == 2)
    assert not _is_shown(deck_ready.wait_overlay.frame), "e some quando termina"


def test_asking_for_a_matrix_without_choosing_a_page_does_not_crash(deck_ready, monkeypatch):
    avisos = []
    monkeypatch.setattr(gui.messagebox, "showinfo", lambda *a: avisos.append(a))
    deck_ready._close_inspector()
    deck_ready._use_focused_as_matrix()
    assert avisos, "o programa explica que falta escolher a pagina"


def test_clearing_marks_also_forgets_the_matrix_slide(deck_ready):
    _apply_matrix(deck_ready, 2)
    deck_ready._clear_selection()
    deck_ready.root.update()
    assert deck_ready._matrix_page is None


# ------------------------------------------- prefixo, sufixo e nome (1 e 2)
def test_the_card_previews_the_name_the_file_will_get(deck_ready):
    deck_ready._toggle(0) if 0 not in _marked(deck_ready) else None
    deck_ready.root.update()
    previa = deck_ready.cards[0]["name_preview"].cget("text")
    assert previa.endswith(".pdf")
    assert "Bloco A" in previa


def test_numbering_starts_unchecked(app):
    """Pedido explicito: numerar e opcional e comeca desligado."""
    assert app.numbered_var.get() is False


def test_typing_a_prefix_no_longer_flips_the_numbering_choice(deck_ready):
    """O check parou de se mexer sozinho: quem manda e o usuario."""
    deck_ready.numbered_var.set(True)
    deck_ready.prefix_var.set("Aula 02")
    deck_ready.root.update()
    assert deck_ready.numbered_var.get() is True


def test_only_the_focused_card_holds_a_real_text_field(deck_ready):
    """Centenas de campos nativos dentro da grade rolavel deixavam rastro na
    rolagem; so o cartao em foco tem um."""
    for index in range(len(deck_ready.cards)):
        deck_ready._toggle(index) if index not in _marked(deck_ready) else None
    deck_ready._focus_page(0)
    deck_ready.root.update()

    com_campo = [i for i, p in deck_ready.cards.items() if p["entry"] is not None]
    assert com_campo == [0]


def test_typing_a_prefix_updates_every_preview_at_once(deck_ready):
    deck_ready.prefix_var.set("Aula 02")
    deck_ready.suffix_var.set("rev1")
    deck_ready.root.update()
    previa = deck_ready.cards[0]["name_preview"].cget("text")
    assert previa.startswith("Aula 02"), "prefixo digitado desliga a numeracao por padrao"
    assert "rev1.pdf" in previa


def test_editing_the_title_keeps_the_prefix_and_suffix(deck_ready):
    deck_ready.prefix_var.set("Aula 02")
    deck_ready.title_vars[0].set("Meu nome")
    deck_ready.root.update()
    assert deck_ready.cards[0]["name_preview"].cget("text") == "Aula 02 Meu nome.pdf"


def test_the_numbering_checkbox_can_be_forced_back_on_despite_a_prefix(deck_ready):
    """"Somente se o usuario quiser": o padrao muda, mas o controle continua ali."""
    deck_ready.prefix_var.set("Aula 02")
    deck_ready.root.update()
    assert deck_ready.numbered_var.get() is False

    deck_ready.numbered_var.set(True)
    deck_ready._on_numbered_touched()
    deck_ready.root.update()
    assert deck_ready.cards[0]["name_preview"].cget("text").startswith("01 - Aula 02")

    # Depois de tocado a mao, novas teclas no prefixo nao derrubam a escolha.
    deck_ready.suffix_var.set("rev2")
    deck_ready.root.update()
    assert deck_ready.numbered_var.get() is True


def test_emptying_the_title_falls_back_to_the_page_text(deck_ready):
    deck_ready.title_vars[0].set("")
    deck_ready.root.update()
    assert "Bloco A" in deck_ready.cards[0]["name_preview"].cget("text")


# --------------------------------------------------------- navegacao (item 8)
def test_the_back_button_returns_to_the_first_screen(deck_ready):
    deck_ready.back_button.invoke()
    deck_ready.root.update()
    assert _is_shown(deck_ready.open_screen)
    assert not _is_shown(deck_ready.sheet_screen)


def test_the_back_button_points_backwards(deck_ready):
    assert "←" in deck_ready.back_button._text


# ------------------------------------------------- botoes redondos (item 7)
def test_the_clear_button_is_the_red_one(deck_ready):
    fill, _border, _ink = deck_ready.clear_button._looks[0]
    assert fill == gui.theme.DANGER_SOFT
    hover_fill, _b, _i = deck_ready.clear_button._looks[1]
    assert hover_fill == gui.theme.DANGER


def test_the_main_action_is_the_only_orange_button(deck_ready):
    laranjas = [
        botao for botao in (
            deck_ready.cut_button, deck_ready.clear_button, deck_ready.back_button,
            deck_ready.suggest_button, deck_ready.matrix_button, deck_ready.open_button,
        )
        if botao._looks[0][0] == gui.theme.CUT
    ]
    assert laranjas == [deck_ready.cut_button]


def test_a_disabled_button_stops_calling_its_command(deck_ready):
    chamadas = []
    deck_ready.clear_button._command = lambda: chamadas.append(1)
    deck_ready.clear_button.configure(state="disabled")
    deck_ready.clear_button.invoke()
    assert chamadas == []
    deck_ready.clear_button.configure(state="normal")
    deck_ready.clear_button.invoke()
    assert chamadas == [1]


# ------------------------------------------------------------------ lote
# --------------------------------------------- pasta abre ao terminar o corte
def test_finishing_a_cut_opens_the_output_folder(app, monkeypatch, tmp_path):
    """Terminar o corte e sempre seguido de ir ver os arquivos gerados."""
    from slidecut import core

    abertas = []
    monkeypatch.setattr(gui, "open_in_file_manager", lambda p: abertas.append(p))
    monkeypatch.setattr(gui.messagebox, "showinfo", lambda *a: None)

    resultado = core.ProcessResult(
        divider_color_hex="#AF6D02", chapters=[], outdir=tmp_path / "saida",
        written=[tmp_path / "saida" / "01 - Capa.pdf"],
    )
    app._events.put(("cut", resultado))
    _pump_until(app, lambda: abertas)

    assert abertas == [tmp_path / "saida"]


# ------------------------------------------------------- aviso de versao
def test_update_notice_stays_hidden_by_default(app):
    assert not _is_shown(app.update_notice)
    assert _is_shown(app.check_button)


def test_manual_check_distinguishes_errors_and_updated_version(app, monkeypatch):
    messages = []
    monkeypatch.setattr(gui.messagebox, "showwarning", lambda _, msg: messages.append(("error", msg)))
    monkeypatch.setattr(gui.messagebox, "showinfo", lambda _, msg: messages.append(("ok", msg)))

    def offline(_version):
        raise gui.updates.UpdateCheckError("offline")

    monkeypatch.setattr(gui.updates, "query_update", offline)
    app.check_button.invoke()
    _pump_until(app, lambda: not app._checking)
    assert messages == [("error", "offline")]
    monkeypatch.setattr(gui.updates, "query_update", lambda version: None)
    app.check_button.invoke()
    _pump_until(app, lambda: not app._checking)
    assert messages[-1][0] == "ok" and gui.VERSION_LABEL in messages[-1][1]


def test_background_update_notice_never_installs_without_click(app, monkeypatch):
    monkeypatch.setattr(gui.updates, "query_update", lambda v: gui.updates.UpdateAvailable("9.9.9"))
    app._begin_update_check()
    _pump_until(app, lambda: not app._checking)
    assert not _is_shown(app.check_button)
    assert "9.9.9" in app.update_notice.cget("text")
    assert _is_shown(app.update_notice) and not app._updating


def test_installer_requests_uac_only_when_required_and_respects_cancel(app, monkeypatch, tmp_path):
    def needs_elevation(*a, **kw):
        error = OSError("elevation required")
        error.winerror = 740
        raise error

    calls = []

    def cancel(path, action):
        calls.append((path, action))
        raise OSError("cancelled")

    app._show_update_notice(gui.updates.UpdateAvailable("9.9.9"))
    monkeypatch.setattr(gui.sys, "platform", "win32")
    monkeypatch.setattr(gui.subprocess, "Popen", needs_elevation)
    monkeypatch.setattr(gui.os, "startfile", cancel, raising=False)
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *_: None)
    monkeypatch.setattr(app, "_on_close", lambda: pytest.fail("fechou a janela"))
    path = tmp_path / "setup.exe"
    app._launch_installer(path)
    assert calls == [(str(path), "runas")]
    assert not app._updating


def test_update_notice_appears_when_a_newer_version_is_found(app):
    from slidecut import updates

    app._show_update_notice(updates.UpdateAvailable(version="9.9.9"))
    app.root.update()
    assert _is_shown(app.update_notice)
    assert "9.9.9" in app.update_notice.cget("text")


def test_clicking_the_update_notice_opens_the_releases_page(app, monkeypatch):
    from slidecut import updates

    abertos = []
    monkeypatch.setattr(gui.webbrowser, "open", lambda url: abertos.append(url))

    app._show_update_notice(updates.UpdateAvailable(version="9.9.9"))
    app._open_update_page()
    assert abertos == [updates.RELEASES_URL]


def test_clicking_the_notice_asks_before_doing_anything(app, monkeypatch):
    """Nada roda sem essa pergunta — nem download, nem navegador."""
    from slidecut import updates

    perguntas = []
    monkeypatch.setattr(gui.messagebox, "askyesno", lambda *a: perguntas.append(a) or False)
    abertos = []
    monkeypatch.setattr(gui.webbrowser, "open", lambda url: abertos.append(url))

    app._show_update_notice(updates.UpdateAvailable(version="9.9.9"))
    app._on_update_notice_click()

    assert perguntas, "deveria ter perguntado antes de agir"
    assert abertos == [updates.RELEASES_URL], "escolher 'nao' abre o navegador, nao baixa nada"


def test_confirming_the_download_launches_the_installer_and_closes_the_app(
    app, monkeypatch, tmp_path
):
    from slidecut import updates

    monkeypatch.setattr(gui.messagebox, "askyesno", lambda *a: True)
    instalador = tmp_path / "slidecut-setup-9.9.9.exe"
    instalador.write_bytes(b"MZ instalador falso")
    monkeypatch.setattr(updates, "download_installer", lambda *a, **kw: instalador)

    lancado = []
    monkeypatch.setattr(gui.subprocess, "Popen", lambda args, **kw: lancado.append(args))
    fechado = []
    monkeypatch.setattr(gui.SlidecutApp, "_on_close", lambda self: fechado.append(True))

    app._show_update_notice(updates.UpdateAvailable(version="9.9.9"))
    app._on_update_notice_click()
    _pump_until(app, lambda: fechado, limit=200)

    assert lancado == [[str(instalador)]]
    assert fechado == [True]


def test_a_failed_download_explains_why_and_lets_the_user_try_again(app, monkeypatch):
    from slidecut import updates

    monkeypatch.setattr(gui.messagebox, "askyesno", lambda *a: True)

    def falha(*_a, **_kw):
        raise updates.UpdateDownloadError("checksum não bateu")

    monkeypatch.setattr(updates, "download_installer", falha)
    erros = []
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *a: erros.append(a))

    app._show_update_notice(updates.UpdateAvailable(version="9.9.9"))
    app._on_update_notice_click()
    _pump_until(app, lambda: erros, limit=200)

    assert erros
    assert "checksum" in erros[0][1]
    assert app._updating is False
    assert _is_shown(app.update_notice), "continua ali para o usuario tentar de novo"


def test_download_retries_get_separate_private_folders(app, tmp_path, monkeypatch):
    folders = []
    monkeypatch.setattr(gui.tempfile, "tempdir", str(tmp_path))

    def fail(version, dest):
        assert dest.is_dir() and dest.parent == tmp_path
        folders.append(dest)
        raise gui.updates.UpdateDownloadError("offline")

    monkeypatch.setattr(gui.updates, "download_installer", fail)
    for _ in range(2):
        app._run_download_update("9.9.9")
        assert app._events.get_nowait()[0] == "update_failed"
    assert folders[0] != folders[1]
    assert all(not path.exists() for path in folders)


def test_the_batch_screen_shares_the_prefix_with_the_single_file_screen(app):
    """Um prefixo escolhido vale para todo arquivo gerado, nao so para uma tela."""
    app._show_batch()
    app.prefix_var.set("Turma A")
    app.root.update()
    app._show_open()
    assert app.prefix_var.get() == "Turma A"


# ------------------------------------------------------------- tela inicial
def test_windows_icon_includes_header_and_drag_target_sizes():
    from PIL import Image

    with Image.open(gui.resources.icon_path()) as icon:
        assert {(16, 16), (32, 32), (40, 40), (256, 256)} <= icon.ico.sizes()


@pytest.mark.parametrize("mode,layout,target,editor", [
    ("cortar", True, False, False),
    ("slides", False, False, False),
    ("converter", True, True, True),
])
def test_home_only_shows_relevant_actions(app, mode, layout, target, editor):
    app.mode_buttons[mode].invoke()
    app.root.update()
    assert _is_shown(app.layout_row) == layout
    assert _is_shown(app.target_row) == target
    assert _is_shown(app.pdf_editor_button) == editor
    assert _is_shown(app.analyse_button)
    assert app.mode_buttons[mode].master.cget("background") == gui.theme.FOCUS_SOFT


def test_home_action_matches_export_target(app):
    app.mode_buttons["converter"].invoke()
    app.target_combo.current(1)
    app._on_target_changed()
    assert app.target_var.get() == "docx"
    assert "Word" in app.analyse_button._text
    app.target_combo.current(0)
    app._on_target_changed()
    assert "PDF" in app.analyse_button._text


def test_home_keeps_the_selected_file_and_explains_wrong_source(app, tmp_path):
    app._set_input(tmp_path / "uma aula.pdf")
    app.mode_buttons["slides"].invoke()
    assert "PPTX" in app.open_status.cget("text")
    assert app.chosen_label.cget("text") == "uma aula.pdf"
    app.mode_buttons["cortar"].invoke()
    assert "PPTX" not in app.open_status.cget("text")


def test_home_does_not_change_mode_during_export(app):
    app.mode_buttons["slides"].invoke()
    app._set_busy(True)
    try:
        app.mode_buttons["converter"].invoke()
        assert app.mode_var.get() == "slides"
        assert not app.project_button._enabled
        assert not app.pdf_editor_button._enabled
    finally:
        app._set_busy(False)
