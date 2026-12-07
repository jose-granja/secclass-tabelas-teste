"""Formulários de sugestão: converte o corpo de uma issue num `Item`."""
from __future__ import annotations

import re

from secclass.dados import Dados, pai, segmentos
from secclass.registo import Item
from secclass.validar import _MSG_TITULO, problemas_titulo

_SEM_RESPOSTA = "_No response_"
_CAMPO = re.compile(r"^### (.+?)\s*$")
_FORMATO = re.compile(r"[A-Za-z]+(_[0-9]{2}){1,5}")
_SEPARADORES = re.compile(r"[\s\-._]+")
_ORIGENS = {"Código oficial Uniclass": "uniclass", "Termo nacional SECClasS": "secclass"}

_TIPO_POR_ROTULO = {"sugestão:título": "titulo", "sugestão:novo-código": "novo"}


def ler_formulario(corpo: str) -> dict[str, str]:
    """Mapeia cada `### <Etiqueta>` para o valor; `_No response_` passa a vazio."""
    campos: dict[str, str] = {}
    etiqueta: str | None = None
    linhas: list[str] = []

    def fechar() -> None:
        if etiqueta is not None and etiqueta not in campos:
            valor = "\n".join(linhas).strip()
            campos[etiqueta] = "" if valor == _SEM_RESPOSTA else valor

    for linha in corpo.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        m = _CAMPO.match(linha)
        if m:
            fechar()
            etiqueta, linhas = m.group(1), []
        elif etiqueta is not None:
            linhas.append(linha)
    fechar()
    return campos


def normalizar_codigo(texto: str, prefixos: list[str]) -> str:
    """`pr 15_31 ` → `Pr_15_31`; prefixo desconhecido mantém-se como escrito."""
    partes = [p for p in _SEPARADORES.split(texto.strip()) if p]
    if not partes:
        return ""
    conhecidos = {p.casefold(): p for p in prefixos}
    partes[0] = conhecidos.get(partes[0].casefold(), partes[0])
    return "_".join(partes)


def _limpar(texto: str) -> str:
    return " ".join(texto.split())


def _problemas_de_titulo(valor: str, campo: str) -> list[str]:
    return [f"No campo «{campo}», {_MSG_TITULO[r]}." for r in problemas_titulo(valor)]


def item_de_issue(rotulos: list[str], corpo: str, autor: str, autor_id: int, numero: int,
                  main: Dados) -> tuple[Item | None, list[str]]:
    problemas: list[str] = []
    tipos = {_TIPO_POR_ROTULO[r] for r in rotulos if r in _TIPO_POR_ROTULO}
    if len(tipos) != 1:
        return None, ["A issue deve ter exatamente uma das etiquetas «sugestão:título» ou «sugestão:novo-código»."]
    tipo = tipos.pop()
    campos = ler_formulario(corpo)

    def obrigatorio(nome: str) -> str:
        valor = campos.get(nome, "").strip()
        if not valor:
            problemas.append(f"O campo «{nome}» é obrigatório e está vazio.")
        return valor

    prefixos = list(main.tabelas)
    codigo = normalizar_codigo(obrigatorio("Código"), prefixos)
    rotulo_pt = "Novo título em português" if tipo == "titulo" else "Título em português"
    pt = _limpar(obrigatorio(rotulo_pt))
    if pt:
        problemas += _problemas_de_titulo(pt, rotulo_pt)
    racional = campos.get("Justificação", "").strip()

    de = titulo_en = origem = None
    if tipo == "novo":
        en = _limpar(obrigatorio("Título em inglês"))
        if en:
            problemas += _problemas_de_titulo(en, "Título em inglês")
            titulo_en = en
        escolha = obrigatorio("Origem")
        if escolha:
            origem = _ORIGENS.get(escolha)
            if origem is None:
                problemas.append(f"No campo «Origem», o valor «{escolha}» não é uma das opções do formulário.")

    if codigo:
        formato_ok = bool(_FORMATO.fullmatch(codigo))
        if not formato_ok:
            problemas.append(f"O código «{codigo}» tem formato inválido; deve ser o prefixo da tabela seguido de 1 a 5 grupos de dois dígitos (por exemplo Pr_20_85_12).")
        atual = main.termo(codigo) if formato_ok else None
        if tipo == "titulo":
            if formato_ok:
                if atual is None:
                    problemas.append(f"O código {codigo} não existe nas tabelas atuais.")
                else:
                    de = atual.titulo_pt
                    if pt and pt == atual.titulo_pt:
                        problemas.append(f"O novo título é igual ao título atual de {codigo}.")
        else:
            prefixo = codigo.split("_", 1)[0]
            if prefixo not in main.tabelas:
                problemas.append(f"A tabela «{prefixo}» não existe; use o prefixo de uma tabela existente.")
            elif formato_ok:
                if atual is not None:
                    problemas.append(f"O código {codigo} já existe nas tabelas atuais.")
                elif segmentos(codigo) > 2 and main.termo(pai(codigo)) is None:
                    problemas.append(f"O código pai {pai(codigo)} não existe; proponha primeiro o código pai.")

    if problemas:
        return None, problemas
    return Item(tipo=tipo, codigo=codigo, para=pt, de=de, titulo_en=titulo_en, origem=origem,
                autor=autor, autor_id=autor_id, fonte=f"#{numero}", racional=racional), []
