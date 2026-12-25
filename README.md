# slidecut

## Licença e autoria

O slidecut é distribuído sob a [GNU Affero General Public License, versão 3](LICENSE)
(`AGPL-3.0-only`). Copyright (c) 2026 Alex Moreira. A atribuição do projeto é
**Alex Moreira Productions**.

A licença permite usar, estudar, modificar e redistribuir o programa, observadas
suas condições de disponibilização do código-fonte e preservação dos avisos.
O programa é fornecido sem garantia. As dependências e ferramentas externas
mantêm suas próprias licenças; a licença do slidecut não transfere a autoria
desses componentes. O PyMuPDF, usado pelo programa, possui opção de licença
AGPL e opção comercial da Artifex.

Repositório mantido por [AlexMoreiraCorp](https://github.com/AlexMoreiraCorp).

O Slidecut organiza páginas e slides, sugere divisões por cor e exporta arquivos separados ou uma única cópia. Abra o aplicativo e escolha a tarefa.

| Opção | Entrada e resultado |
|---|---|
| **Converter em PDF, cortar e editar** | Abra um PDF, uma apresentação ou um documento. Organize as páginas e exporte os cortes em PDF. Selecione **1 página por folha** para manter o layout original. |
| **Cortar slides** | Abra PPT ou PPTX no Windows com Microsoft PowerPoint instalado. O programa usa PNGs temporários para a prévia e exporta slides nativos editáveis no formato da apresentação inicial, sem passar por PDF. |
| **Só converter e organizar** | Converta em PDF ou Word, agrupe páginas ou selecione **Editar, comprimir e assinar PDF**. Um arquivo de outro formato ganha uma cópia temporária em PDF para edição. |

### Editor de PDF

Selecione **Inserir texto**, digite uma linha e clique na posição desejada. Para realçar, arraste o mouse sobre o trecho. Também é possível girar a página, desenhar uma assinatura ou inserir uma imagem PNG/JPEG. A assinatura é visual, sem certificado digital. A edição insere conteúdo sobre a página e preserva seu texto original. Alterar um documento já assinado pode invalidar assinaturas existentes na cópia.

Use **Salvar cópia** para otimizar o PDF. A opção **Compactar imagens** reduz a resolução de imagens grandes para 144 dpi e pode diminuir a nitidez. A economia depende do conteúdo. Agrupar páginas para impressão tem outra finalidade, economizar papel.

## Instalação (usuário final)

Baixe o instalador e o arquivo de verificação SHA-256 na [versão mais recente](https://github.com/AlexMoreiraCorp/slidecut/releases/latest). Para atualizar, mantenha a pasta de instalação atual. Salve o projeto e feche as janelas antigas antes de concluir a instalação.

O Slidecut 0.11.1 verifica atualizações ao iniciar, a cada seis horas e pelo botão **Verificar atualização**. Nas versões com verificação apenas na inicialização, feche e reabra o aplicativo com acesso à internet. Clique no aviso de nova versão para baixar e conferir o instalador. Se a versão antiga não exibir o aviso ou não conseguir abrir o instalador, use o link acima.

Rode `slidecut-setup-X.Y.Z.exe`. Ele instala o programa, cria o atalho na área de trabalho
(opcional) e no menu iniciar, e registra o desinstalador no Painel de Controle.

### Conversão de slides e documentos

Cortar um PDF não exige nenhum conversor adicional.

A conversão em PDF tenta o **LibreOffice** primeiro. O **Microsoft Office** é a alternativa quando o LibreOffice falta ou não consegue converter o arquivo. O corte nativo de slides exige o **Microsoft PowerPoint**.

Quando o LibreOffice está ausente, o instalador oferece baixá-lo. Essa etapa é opcional.

Se o PowerPoint estiver aberto, o programa se conecta à sessão para exportar as cópias e mantém a sessão aberta.

## Instalação (desenvolvimento)

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"
```

No Linux/macOS troque `.venv/Scripts/python.exe` por `.venv/bin/python`.

## Uso

```bash
slidecut "aula.pptx"
```

Gera a pasta `aula - cortes/` ao lado do arquivo, com um PDF por capítulo:

```
01 - Conceito.pdf
02 - As Quatro Fases do Direito Processual Civil.pdf
03 - Neoconstitucionalismo.pdf
...
```

Conferir antes de gravar:

```bash
slidecut "aula.pptx" --list
```

### Opções

| Opção | Para que serve |
|---|---|
| `-o`, `--out PASTA` | Pasta de saída (padrão: `<nome> - cortes`) |
| `--list` | Só mostra os cortes detectados, não grava nada |
| `--color #B06E03` | Força a cor do divisor em vez de detectar |
| `--tolerance N` | Quanto a cor pode variar entre páginas (padrão: 45) |
| `--min-coverage F` | Fração mínima da página coberta pela cor (padrão: 0.45) |
| `--ascii` | Nomes de arquivo sem acento |

Variável de ambiente `SLIDECUT_SOFFICE` aponta para o executável do LibreOffice quando ele não está no PATH.

## Interface gráfica

```bash
.venv/Scripts/python.exe -m slidecut.gui
```

### Organizar e retomar o trabalho

Arraste o arquivo para a tela inicial ou use **Escolher arquivo**. Nos modos de corte, revise as marcas sugeridas pela cor dos divisores. Use **Gerar cortes** para separar capítulos ou **Exportar arquivo único** para reunir as páginas incluídas na ordem da grade. Os arquivos existentes são preservados. Se um nome já estiver em uso, a nova cópia recebe um número adicional.

| Ação | Como usar |
|---|---|
| Mover | Arraste a miniatura até a posição desejada ou selecione **Mover para…**. |
| Duplicar ou excluir | Selecione a miniatura e use **Ctrl+D** ou **Delete**. Isso altera somente o projeto. |
| Mesclar | **+ Mesclar** acrescenta arquivos ao final. Ao misturar PPT e PPTX, a saída usa o formato da apresentação com que o projeto começou. |
| Desfazer ou refazer | Use **Ctrl+Z** ou **Ctrl+Y**. O histórico da grade mantém até 50 etapas por sessão. |
| Ampliar | Dê dois cliques ou use **F11**. Navegue com as setas e volte com **Esc**. |
| Retomar | **Ctrl+S** salva um projeto local `.slidecut`. Use **Abrir projeto** na tela inicial. |

O projeto da grade guarda caminhos locais, ordem, cortes, exclusões, nomes e opções de impressão. Mantenha os originais intactos no mesmo local. Para preservar anotações ou assinaturas do editor de PDF, salve uma cópia em PDF.

Cada página marcada abre um capítulo novo e ganha um campo de nome editável, já preenchido com
o texto da própria página. Útil quando o corte cai numa página de conteúdo, cujo texto corrido
daria um nome ruim. Abaixo do campo aparece uma prévia do nome do arquivo.

### Marcar, ver e nomear

| O que | Como |
|---|---|
| **Marcar ou tirar um corte** | Clicar na faixa `marcar corte aqui` / `CORTA AQUI` do cartão |
| **Ver uma página de perto** | Clicar na miniatura; ela abre no painel lateral, sem sair da janela |
| **Ver ainda maior** | Dois cliques na miniatura |
| **Tirar uma página do corte** | Desmarcar `entra no corte`. A página continua no arquivo de origem — só não entra no capítulo gerado |
| **Refazer tudo** | `Marcar pela cor` (volta à sugestão automática) ou `✕ Limpar marcações` (apaga tudo) |

**Prefixo e sufixo.** Os campos `Antes` e `Depois` entram no nome de **todos** os arquivos
gerados, inclusive nos que você renomeou à mão. Serve para carimbar a turma, a aula ou a
revisão de uma vez só, em vez de repetir em cada capítulo.

**Slide matriz.** Quando o deck tem mais de um tom forte, a detecção automática escolhe o que
mais se repete — que nem sempre é o que separa os capítulos. Abra o slide que você reconhece
como divisor e use `Usar como slide matriz`: a cor dele passa a definir o corte do documento
inteiro. O painel mostra a cor lida de cada página, então dá para comparar antes de decidir.

## Gerar o executável e o instalador

```powershell
.\tools\build.ps1
```

Gera o ícone, roda os testes, empacota `dist/slidecut.exe` (standalone — não precisa Python na
máquina de destino) e compila `dist/slidecut-setup-X.Y.Z.exe`.

Requer [Inno Setup 6](https://jrsoftware.org/isdl.php) para a etapa do instalador; sem ele o
script avisa e entrega só o executável.

O ícone é desenhado por código em [`tools/make_icon.py`](tools/make_icon.py) e gravado em
`src/slidecut/assets/` — dentro do pacote, para que o mesmo caminho funcione rodando do fonte e
dentro do executável congelado.

## Formatos aceitos

| Categoria | Extensões |
|---|---|
| Slides | `.pptx` `.ppt` `.odp` `.key` `.pps` `.ppsx` `.fodp` `.otp` |
| Texto | `.docx` `.doc` `.odt` `.rtf` `.txt` `.fodt` `.ott` `.pages` |
| Planilha | `.xlsx` `.xls` `.ods` `.csv` `.numbers` |
| PDF | `.pdf` (usado direto, sem conversão) |

## Como a detecção funciona

1. Cada página é renderizada em baixa resolução e reduzida à sua **cor dominante**.
2. Uma página é candidata a divisora se essa cor cobre boa parte dela e não é um fundo claro neutro —
   ou seja, é saturada (colorida) ou bem escura.
3. As candidatas são agrupadas por proximidade de cor. O grupo que **mais se repete** (mínimo 2 páginas)
   é a cor divisora.
4. Cada divisor abre um capítulo, que vai até o divisor seguinte. O título vem do texto do próprio
   slide, descartando a linha de crédito do professor.

Páginas antes do primeiro divisor viram um capítulo `Abertura`.

## Desenvolvimento

```bash
.venv/Scripts/python.exe -m pytest --cov=slidecut
```

Testes de integração usam o LibreOffice e o PowerPoint instalados. Cada teste exige seu conversor correspondente.

| Módulo | Responsabilidade |
|---|---|
| `convert.py` | Entrada → PDF: escolhe o conversor e cai para o seguinte se falhar |
| `office.py` | Conversão pelo Microsoft Office instalado (automação COM) |
| `analyze.py` | Cor dominante por página e detecção dos divisores |
| `titles.py` | Título do slide → nome de arquivo válido |
| `split.py` | Intervalos de páginas → PDFs de saída |
| `preview.py` | Miniatura e legenda de cada página |
| `core.py` | Fluxo compartilhado: automático (`process`) e manual (`prepare` + `cut_at`) |
| `cli.py` | Argumentos, relatório e código de saída |
| `gui.py`, `home.py`, `editing.py` | Menu, grade de edição e histórico |
| `project.py` | Ordem das páginas, projetos locais e exportação |
| `powerpoint.py` | Prévia e cortes editáveis via PowerPoint |
| `pdf_editor.py` | Edição, assinatura visual e compactação de PDF |
| `resources.py` | Localiza o ícone, no fonte e no executável congelado |
| `theme.py` | Cores, fontes e estilos ttk da janela |

A CLI continua 100% automática (útil em lote); o modo manual existe só na interface gráfica.

## Vários arquivos de uma vez (lote)

Use **Processar em lote** para aplicar uma operação a vários arquivos separadamente. Use **+ Mesclar** na grade quando quiser reuni-los no mesmo projeto.

**Arrastar vários arquivos direto na tela também funciona.** Ao soltar mais de um arquivo na zona
de arrastar, o programa pergunta se você quer processá-los em lote; se responder que não, usa
só o primeiro. Se os arquivos tiverem formatos diferentes, uma segunda pergunta oferece continuar
com todos ou manter só os do formato mais comum entre eles.

Na lista do lote dá para adicionar mais arquivos, remover os que não interessam (selecionar e
apertar Delete, ou o botão "Remover selecionado(s)") e limpar tudo. Há três opções de processamento.

- **Cortar slides em PPT ou PPTX** preserva o formato original de cada apresentação e usa os divisores por cor.
- **Cortar em PDF** — cada entrada vai para sua própria subpasta dentro da
  pasta de saída escolhida, nomeada com o nome do arquivo original.
- **Só converter para PDF** — todos os arquivos convertidos direto na pasta de saída, sem
  subpasta. Duas entradas que gerariam o mesmo nome de saída são detectadas e a segunda é
  recusada, em vez de sobrescrever a primeira em silêncio.

Um arquivo com problema (corrompido, sem divisor, formato que nenhum conversor abre) não
interrompe o lote — fica registrado como falha e os demais continuam. Ao final, um resumo lista
quantos deram certo e, para cada um que falhou, o motivo.

## Sobre converter PDF em slides

Testado e não é oferecido. O PowerPoint não abre PDF diretamente (falha na automação). O único
caminho que funciona é renderizar cada página como imagem e colar um slide por imagem — mas o
texto deixa de ser editável, vira uma foto do PDF dentro do slide. Preferimos não oferecer uma
conversão que decepciona quem espera texto editável.

---

Uma faixa discreta no rodapé da janela também credita: Desenvolvido por **Alex Moreira Productions**.
