"""Folhas de cálculo fictícias, pequenas, nos formatos reais (testes e repositório de teste).

Os títulos são inventados: plausíveis, mas sem relação com as tabelas reais.
"""
from __future__ import annotations

from pathlib import Path

import openpyxl

from secclass.importar_v2 import MARCADOR


_INTRO = (
    "O sistema de classificação SECClasS (fictício) é uma adaptação para Português "
    "de um sistema de classificação da construção. Este ficheiro é apenas um exemplo."
)
_HIST_V2 = (
    "Versão 2.0 - Julho 2025\n- Harmonização com a versão de referência.\n"
    "- Acrescentados termos nacionais."
)
_HIST_V1 = "Versão 1.0 - 2023\n- Primeira versão publicada (exemplo)."

# (prefixo, nome em Todas_Tabelas, folha, descrição)
_TABELAS = [
    ("Co", "Complexos", "Co-Complexos",
     "Complexos - conjuntos de edifícios, como campus ou parque (fictício)"),
    ("SL", "Espaços/ locais", "SL-Espaços&Locais",
     "Espaços e locais - tipo de espaço ou local (fictício)"),
    ("Pr", "Produtos", "Pr-Produtos",
     "Produtos - bens fabricados ou naturais (fictício)"),
]

# (codigo, titulo SECClasS, titulo Uniclass)
_TERMOS = {
    "Co": [
        ("Co_20", "Complexos de serviços públicos", "Public service complexes"),
        ("Co_20_10", "Complexos de ensino", "Education complexes"),
        ("Co_20_60", "Complexos desportivos", "Sports complexes"),
        ("Co_20_60_99", "Complexos de pavilhões municipais",
         MARCADOR + "Julho 2025"),
    ],
    "SL": [
        ("SL_20", "Espaços de serviços públicos", "Public service spaces"),
        ("SL_20_10", "Espaços de atendimento", "Reception spaces"),
        ("SL_20_10_30", "Balcões de atendimento", "Service counters"),
    ],
    "Pr": [
        ("Pr_15", "Produtos de cerâmica", "Ceramic products"),
        ("Pr_15_31", "Produtos de tijolo", "Brick products"),
        ("Pr_15_31_04", "Tijolos cerâmicos", "Clay bricks"),
        ("Pr_15_31_04_02", "Tijolos cerâmicos furados", "Perforated clay bricks"),
        ("Pr_15_31_04_03", "Tijolos cerâmicos maciços ", "Solid clay bricks"),
        ("Pr_20", "Produtos de madeira", "Timber products"),
        ("Pr_20_85", "Produtos de painéis de madeira", "Timber panel products"),
        ("Pr_20_85_12", "Painéis, aglomerados e contraplacados",
         "Particle boards and plywood"),
    ],
}


def _nivel(codigo: str) -> int:
    return len(codigo.split("_"))


def criar_v2(destino: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Introdução"
    for linha in (["INTRODUÇÃO"], [_INTRO], ["HISTÓRICO"], [_HIST_V2], [_HIST_V1]):
        ws.append(linha)
    todas = wb.create_sheet("Todas_Tabelas")
    todas.append(["Tabela", "Codigo", "Titulo SECClasS", "Nível", "Titulo Uniclass"])
    for prefixo, nome, _, _ in _TABELAS:
        for codigo, pt, uni in _TERMOS[prefixo]:
            todas.append([nome, codigo, pt, _nivel(codigo), uni])
    for prefixo, _, folha, descricao in _TABELAS:
        t = wb.create_sheet(folha)
        t.append([prefixo, descricao, None])
        t.append(["Código", "Título", "Nível"])
        for codigo, pt, _ in _TERMOS[prefixo]:
            t.append([codigo, pt, _nivel(codigo)])
    destino.parent.mkdir(parents=True, exist_ok=True)
    wb.save(destino)


def _cabecalho_v1(ws, prefixo: str, descricao: str, com_nivel: bool) -> None:
    ws.append(["TITLE", f"Secclass Tabela {prefixo}"])
    ws.append(["DESCRIPTION", descricao])
    ws.append(["NUMBER PARAMETER", f"ClassificacaoSecclass{prefixo}Numero"])
    ws.append(["DESCRIPTION PARAMETER", f"ClassificacaoSecclass{prefixo}Descricao"])
    ws.append(["NUMBER", "DESCRIPTION"] + (["LEVEL"] if com_nivel else []))


def criar_v1(destino: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Instruções"
    ws.append(["INTRODUÇÃO"])
    ws.append([_INTRO])

    co = wb.create_sheet("Co-Complexos")
    _cabecalho_v1(co, "Co", "Complexos - tipo de conjuntos de edifícios (fictício)", False)
    for codigo, titulo in [
        ("Co_20", "Complexos de serviços públicos"),
        ("Co_20_10", "Complexos de ensino"),
        ("Co_20_10_60", "Complexos escolares"),
        ("Co_20_60", "Complexos desportivos"),
    ]:
        co.append([codigo, titulo])

    sl = wb.create_sheet("SL-Espaços&Locais")
    _cabecalho_v1(sl, "SL", "Espaços e Locais - tipo de espaço ou local (fictício)", True)
    # (código, B "PT - EN", nível, D "PT ")
    linhas = [
        ("SL_20", "Espaços de serviços públicos - Public service spaces", 2, "Espaços de serviços públicos "),
        ("SL_20_10", "Espaços de atendimento - Reception spaces", 3, "Espaços de atendimento "),
        ("SL_20_10_30", "Balcões de atendimento  - Service counters", 4, "Balcões de atendimento "),
        ("SL_20_10_40", "Salas de espera - Waiting rooms", 4, "#VALUE!"),
        (None, "Espaços sem código atribuído - Unassigned spaces", None, None),
        (None, "Nota de rodapé da tabela", None, None),
    ]
    for codigo, b, nivel, d in linhas:
        sl.append([codigo, b, nivel, d])
    destino.parent.mkdir(parents=True, exist_ok=True)
    wb.save(destino)


# Problemas propostos na revisão fictícia, por código:
# (tipo, prioridade, proposta, racional, título Uniclass 2026-10, estado)
_IGUAL = "Igual"
_ALTERADO = "Título inglês alterado"
_NACIONAL = "Código inexistente no Uniclass 2026-10 (termo acrescentado pelo SECClasS)"
_REVISAO = {
    "Co_20_10": ("Tradução incorreta ou imprecisa", "Alta", "Complexos educativos",
                 "Education designa o setor, não apenas o ensino.", "Education complexes", _IGUAL),
    "Co_20_60_99": ("Termo não corrente em Portugal", "Média", "Complexos de pavilhões desportivos",
                    "Termo corrente: pavilhão desportivo.", "", _NACIONAL),
    "SL_20_10_30": ("Brasileirismo", "Baixa", "Balcões de atendimento ao público",
                    "Uniformização com o restante vocabulário.", "Service counters", _IGUAL),
    "Pr_15_31_04_03": ("Formatação (espaços/caracteres)", "Baixa", "Tijolos cerâmicos maciços",
                       "Espaço no fim do título.", "Solid clay bricks", _IGUAL),
    "Pr_20_85": ("Desatualizado face ao Uniclass 2026-10", "Média", "Produtos de painéis de derivados de madeira",
                 "O título inglês foi alterado no Uniclass 2026-10.", "Wood-based panel products", _ALTERADO),
    "Pr_20_85_12": ("Gralha / concordância", "Alta", "Painéis de aglomerado e contraplacado",
                    "Concordância e uso da vírgula.", "Particle boards and plywood", _IGUAL),
}
_COLUNAS_REVISAO = [
    "Tabela", "Codigo", "Titulo SECClasS", "Nível", "Titulo Uniclass", "Comentário?",
    "Tipo de problema", "Prioridade", "Proposta de revisão", "Racional",
    "Título Uniclass 2026-10", "Estado face ao Uniclass 2026-10",
]
_COLUNAS_NOVOS = ["Tabela", "Código", "Nível", "Título Uniclass 2026-10",
                  "Proposta de título SECClasS", "Notas"]


def criar_revisao(destino: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Visão geral"
    ws.append(["Revisão linguística fictícia do SECClasS v2.0"])
    ws.append(["Sugestão de sequência de trabalho: primeiro prioridade Alta, depois Média e Baixa."])

    todas = wb.create_sheet("Todas_Tabelas")
    todas.append(_COLUNAS_REVISAO)
    for prefixo, nome, _, _ in _TABELAS:
        for codigo, pt, uni in _TERMOS[prefixo]:
            r = _REVISAO.get(codigo)
            if r:
                tipo, prio, prop, rac, uni26, estado = r
                todas.append([nome, codigo, pt, _nivel(codigo), uni, "Sim",
                              tipo, prio, prop, rac, uni26, estado])
            else:
                todas.append([nome, codigo, pt, _nivel(codigo), uni, "Não",
                              None, None, None, None, uni, _IGUAL])

    novos = wb.create_sheet("Novos_Uniclass_2026-10")
    novos.append(_COLUNAS_NOVOS)
    for nome, codigo, uni, prop in [
        ("Complexos", "Co_20_60_10", "Sports halls complexes", "Complexos de pavilhões desportivos"),
        ("Espaços/locais", "SL_20_20", "Information spaces", "Espaços de informação"),
        ("Produtos", "Pr_15_31_04_04", "Hollow clay blocks", "Blocos cerâmicos furados"),
    ]:
        novos.append([nome, codigo, _nivel(codigo), uni, prop, None])

    pc = wb.create_sheet("PC-Propriedades (novo)")
    pc.append(_COLUNAS_NOVOS)
    for codigo, uni, prop in [
        ("PC_10", "Dimensions", "Dimensões"),
        ("PC_10_10", "Linear dimensions", "Dimensões lineares"),
        ("PC_10_10_10", "Height", "Altura"),
        ("PC_10_10_20", "Width", "Largura"),
        ("PC_10_20", "Areas", "Áreas"),
        ("PC_10_20_10", "Gross area", "Área bruta"),
    ]:
        pc.append(["Propriedades", codigo, _nivel(codigo), uni, prop, None])

    rk = wb.create_sheet("RK-Risco (novo)")
    rk.append(_COLUNAS_NOVOS)
    for codigo, uni, prop in [
        ("RK_10", "Hazards", "Perigos"),
        ("RK_10_10", "Fall hazards", "Perigos de queda"),
        ("RK_10_10_10", "Fall from height", "Queda em altura"),
    ]:
        rk.append(["Risco", codigo, _nivel(codigo), uni, prop, None])
    destino.parent.mkdir(parents=True, exist_ok=True)
    wb.save(destino)
