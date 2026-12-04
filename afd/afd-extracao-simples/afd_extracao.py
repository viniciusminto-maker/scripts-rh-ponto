#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gerador de AFD (Arquivo Fonte de Dados) - Portaria MTP nº 671/2021 - Anexo V
Modalidade: REP-P (registrador eletrônico de ponto por programa/aplicativo)

Fonte oficial do leiaute:
https://www.gov.br/trabalho-e-emprego/pt-br/assuntos/inspecao-do-trabalho/
fiscalizacao-do-trabalho/leiaute-do-arquivo-fonte-de-dados-afd.pdf

O script gera SOMENTE os registros exigidos:
  - Registro tipo "1"  -> Cabeçalho (único, um por arquivo)
  - Registro tipo "7"  -> Marcação de ponto do REP-P (um por linha do SELECT)
  - Registro tipo "9"  -> Trailer (único, com as contagens por tipo)
"""

import csv
import hashlib
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

# ============================== CONFIG ==================================

# --- Arquivos (na mesma pasta do script) --------------------------------
DIR_SCRIPT = os.path.dirname(os.path.abspath(__file__))
ARQUIVO_ENTRADA = os.path.join(DIR_SCRIPT, "data-1788877735724.csv")
ARQUIVO_SAIDA = os.path.join(DIR_SCRIPT, "AFD_671_REP_P.txt")

# --- Identificação do empregador (empresa) -----------------------------
# ⚠️ SUBSTITUA PELOS DADOS REAIS DA empresa ⚠️
EMPREGADOR_TIPO_ID = "2"                    # "1"=CNPJ, "2"=CPF
EMPREGADOR_CNPJ_CPF = "00000000000"         # ← AJUSTE: coloque o CNPJ/CPF da empresa
EMPREGADOR_CNO_CAEPF = ""                   # opcional
EMPREGADOR_RAZAO_SOCIAL = "empresa INDUSTRIA E COMERCIO LTDA"  # ← AJUSTE

# --- Dados do REP-P (campos 7 e 12-14 do cabeçalho) --------------------
# ⚠️ AJUSTE COM O NÚMERO REAL DO INPI E CNPJ DO DESENVOLVEDOR ⚠️
NUMERO_REGISTRO_INPI = "00005120220004038"  # 17 dígitos – 00005120220004038
FABRICANTE_TIPO_ID = "1"                    # "1"=CNPJ, "2"=CPF
FABRICANTE_CNPJ_CPF = "03103471492000191"      # CNPJ do desenvolvedor
VERSAO_LEIAUTE = "004"

# --- Parâmetros de marcação (REP-P) -------------------------------------
COLETOR_ID = "01"               # "01" a "05" – único coletor
CPF_LEADING_DIGIT = "0"         # completa para 12 dígitos
FUSO_GERACAO_ARQUIVO = "America/Sao_Paulo"

# ==========================================================================


def crc16_kermit(data: bytes) -> int:
    """CRC-16/KERMIT (CRC-16 CCITT-TRUE), exigido pelo Anexo V."""
    crc = 0x0000
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
    return crc & 0xFFFF


def num(valor, tamanho: int) -> str:
    """Campo numérico (N): zero à esquerda, alinhado à direita."""
    s = str(valor)
    if len(s) > tamanho:
        raise ValueError(f"Valor numérico '{s}' excede {tamanho} posições")
    return s.rjust(tamanho, "0")


def alfa(valor, tamanho: int) -> str:
    """Campo alfanumérico (A): alinhado à esquerda, espaços à direita."""
    s = "" if valor is None else str(valor)
    s = s[:tamanho]
    return s.ljust(tamanho, " ")


def parse_utc(dt_str: str) -> datetime:
    """Converte string 'YYYY-MM-DD HH:MM:SS[.ffffff]' (assumida UTC) para datetime timezone-aware."""
    dt_str = dt_str.strip()
    fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in dt_str else "%Y-%m-%d %H:%M:%S"
    dt = datetime.strptime(dt_str, fmt)
    return dt.replace(tzinfo=timezone.utc)


def formata_dh(dt_utc: datetime, tz_nome: str) -> str:
    """Formata campo tipo DH: 'AAAA-MM-ddThh:mm:00ZZZZZ' no fuso local."""
    tz = ZoneInfo(tz_nome)
    dt_local = dt_utc.astimezone(tz)
    offset = dt_local.utcoffset()
    total_min = int(offset.total_seconds() // 60)
    sinal = "-" if total_min < 0 else "+"
    total_min = abs(total_min)
    hh_off = total_min // 60
    mm_off = total_min % 60
    zzzzz = f"{sinal}{hh_off:02d}{mm_off:02d}"
    return dt_local.strftime("%Y-%m-%dT%H:%M:00") + zzzzz


def identificador_coletor(row: dict) -> str:
    """Retorna sempre o coletor fixo configurado (único coletor)."""
    return COLETOR_ID


def campo_online_offline(row: dict) -> str:
    """Não há coluna equivalente no SELECT -> tudo on-line."""
    return "0"


def monta_registro_tipo7(nsr: int, row: dict, hash_anterior: str) -> tuple[str, str]:
    """Monta a linha do registro tipo '7' e retorna (linha, hash_do_registro)."""
    tz_nome = row["timezone"]

    dt_marcacao_utc = parse_utc(row["date_time"])
    dh_marcacao = formata_dh(dt_marcacao_utc, tz_nome)

    dt_gravacao_utc = parse_utc(row["send_date"])
    dh_gravacao = formata_dh(dt_gravacao_utc, tz_nome)

    cpf = row["colaborador_cpf"].strip()
    if len(cpf) != 11 or not cpf.isdigit():
        raise ValueError(f"CPF inválido na linha id={row.get('id')}: '{cpf}'")
    campo_cpf = num(CPF_LEADING_DIGIT + cpf, 12)

    coletor = num(identificador_coletor(row), 2)
    online_offline = num(campo_online_offline(row), 1)

    campo1_nsr = num(nsr, 9)
    campo2_tipo = "7"
    campo3_dh_marcacao = dh_marcacao
    campo4_cpf = campo_cpf
    campo5_dh_gravacao = dh_gravacao
    campo6_coletor = coletor
    campo7_online = online_offline

    base_hash = (
        campo1_nsr
        + campo2_tipo
        + campo3_dh_marcacao
        + campo4_cpf
        + campo5_dh_gravacao
        + campo6_coletor
        + campo7_online
        + hash_anterior
    )
    hash_atual = hashlib.sha256(base_hash.encode("ascii", errors="ignore")).hexdigest().upper()
    campo8_hash = alfa(hash_atual, 64)

    linha = (
        campo1_nsr
        + campo2_tipo
        + campo3_dh_marcacao
        + campo4_cpf
        + campo5_dh_gravacao
        + campo6_coletor
        + campo7_online
        + campo8_hash
    )
    assert len(linha) == 137, f"Tamanho inesperado do registro tipo 7: {len(linha)}"
    return linha, hash_atual


def monta_cabecalho(data_inicial: str, data_final: str, dh_geracao: str) -> str:
    campos = (
        num("0", 9)                                            # 1
        + "1"                                                  # 2
        + EMPREGADOR_TIPO_ID                                   # 3
        + alfa(EMPREGADOR_CNPJ_CPF, 14)                       # 4
        + alfa(EMPREGADOR_CNO_CAEPF, 14)                      # 5
        + alfa(EMPREGADOR_RAZAO_SOCIAL, 150)                  # 6
        + alfa(NUMERO_REGISTRO_INPI, 17)                      # 7
        + data_inicial                                         # 8
        + data_final                                           # 9
        + dh_geracao                                           # 10
        + VERSAO_LEIAUTE                                       # 11
        + FABRICANTE_TIPO_ID                                   # 12
        + alfa(FABRICANTE_CNPJ_CPF, 14)                       # 13
        + alfa("", 30)                                         # 14 (modelo – vazio para REP-P)
    )
    crc = crc16_kermit(campos.encode("ascii", errors="ignore"))
    linha = campos + f"{crc:04X}"
    assert len(linha) == 302, f"Tamanho inesperado do cabeçalho: {len(linha)}"
    return linha


def monta_trailer(qtd_tipo7: int) -> str:
    linha = (
        "9" * 9                     # campo 1
        + num(0, 9)                 # campo 2: qtd tipo 2
        + num(0, 9)                 # campo 3: qtd tipo 3
        + num(0, 9)                 # campo 4: qtd tipo 4
        + num(0, 9)                 # campo 5: qtd tipo 5
        + num(0, 9)                 # campo 6: qtd tipo 6
        + num(qtd_tipo7, 9)         # campo 7: qtd tipo 7
        + "9"                       # campo 8: tipo do registro
    )
    assert len(linha) == 64, f"Tamanho inesperado do trailer: {len(linha)}"
    return linha


def carregar_registros(caminho_csv: str) -> list[dict]:
    with open(caminho_csv, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = [r for r in reader if r.get("date_time") and r.get("colaborador_cpf")]

    # Ordena pela data/hora efetiva da marcação (UTC), critério de desempate: id
    rows.sort(key=lambda r: (parse_utc(r["date_time"]), int(r["id"])))
    return rows


def main():
    if not os.path.exists(ARQUIVO_ENTRADA):
        print(f"Erro: arquivo de entrada não encontrado: {ARQUIVO_ENTRADA}")
        return

    rows = carregar_registros(ARQUIVO_ENTRADA)
    if not rows:
        raise SystemExit("Nenhuma linha válida encontrada no arquivo de entrada.")

    linhas_saida = []
    hash_anterior = ""
    datas_marcacao_utc = []

    for i, row in enumerate(rows, start=1):
        linha, hash_atual = monta_registro_tipo7(i, row, hash_anterior)
        linhas_saida.append(linha)
        hash_anterior = hash_atual
        datas_marcacao_utc.append(parse_utc(row["date_time"]))

    tz_geracao = ZoneInfo(FUSO_GERACAO_ARQUIVO)
    data_inicial = min(
        parse_utc(r["date_time"]).astimezone(ZoneInfo(r["timezone"])) for r in rows
    ).strftime("%Y-%m-%d")
    data_final = max(
        parse_utc(r["date_time"]).astimezone(ZoneInfo(r["timezone"])) for r in rows
    ).strftime("%Y-%m-%d")
    dh_geracao = formata_dh(datetime.now(timezone.utc), FUSO_GERACAO_ARQUIVO)

    cabecalho = monta_cabecalho(data_inicial, data_final, dh_geracao)
    trailer = monta_trailer(len(linhas_saida))

    todas_linhas = [cabecalho] + linhas_saida + [trailer]

    with open(ARQUIVO_SAIDA, "wb") as f:
        for linha in todas_linhas:
            f.write(linha.encode("latin-1", errors="replace"))
            f.write(b"\r\n")

    print(f"AFD gerado com sucesso: {ARQUIVO_SAIDA}")
    print(f"Total de registros tipo 7: {len(linhas_saida)}")
    print(f"Período: {data_inicial} a {data_final}")
    print(f"NSR: 1 a {len(linhas_saida)}")


if __name__ == "__main__":
    main()