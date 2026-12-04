#!/usr/bin/env python3
"""
Baixa os AFDs, substitui o INPI pelo número completo e unifica TUDO
em um único arquivo (AFD_UNIFICADO.txt).

O caminho de saída é lido do arquivo 'caminho.txt' (mesma pasta do script
ou do executável). Se não existir, é criado com o valor padrão C:\\PONTO.

Compatível com execução direta (python) e com PyInstaller (--onefile).

Uso:
    python AFD_COMPLETO_API.py
    python AFD_COMPLETO_API.py --days 20
    python AFD_COMPLETO_API.py --start 2026-01-01 --end 2026-01-31
"""

import os
import sys
import json
import zipfile
import requests
import configparser
import argparse
import re
from datetime import datetime, timedelta
from pathlib import Path

# ========== CONFIGURAÇÕES ==========
URL_AFD             = "https://faceum-api.dtfaceum.com/api/afd/getAuditAfd"
NOME_UNIFICADO      = "AFD_UNIFICADO.txt"
REMOVER_INDIVIDUAIS = True
DEBUG               = True

# Detecta se está rodando como .exe (PyInstaller) ou como .py
if getattr(sys, 'frozen', False):
    SCRIPT_DIR = os.path.dirname(sys.executable)
else:
    SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

ARQ_CAMINHO  = os.path.join(SCRIPT_DIR, "caminho.txt")
PASTA_PADRAO = r"C:\PONTO"
# ====================================

def log(msg, tipo="INFO"):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [{tipo}] {msg}", flush=True)

# --- Lê o caminho do arquivo caminho.txt ---
def ler_caminho_saida():
    """
    Lê o caminho de saída do arquivo 'caminho.txt'.
    Se não existir, cria com o valor padrão.
    """
    if not os.path.exists(ARQ_CAMINHO):
        try:
            with open(ARQ_CAMINHO, "w", encoding="utf-8") as f:
                f.write(PASTA_PADRAO + "\n")
            log(f"'caminho.txt' não existia — criado com: {PASTA_PADRAO}", "CFG")
        except Exception as e:
            log(f"Erro ao criar caminho.txt: {e}", "ERRO")
        return PASTA_PADRAO

    try:
        with open(ARQ_CAMINHO, "r", encoding="utf-8") as f:
            for linha in f:
                linha = linha.strip()
                if not linha or linha.startswith("#"):
                    continue
                linha = linha.strip('"').strip("'").strip()
                if linha:
                    log(f"Caminho lido de caminho.txt: {linha}", "CFG")
                    return linha
        log("caminho.txt vazio — usando padrão", "AVISO")
        return PASTA_PADRAO
    except Exception as e:
        log(f"Erro ao ler caminho.txt: {e} — usando padrão", "ERRO")
        return PASTA_PADRAO

# --- Token ---
TOKEN_CACHE_FILE = os.path.join(SCRIPT_DIR, "token_cache.json")
SESSION = requests.Session()
SESSION.headers.update({"Content-Type": "application/json"})

def testar_token(token):
    if not token:
        return False
    try:
        r = SESSION.get("https://faceum-api.dtfaceum.com/api/company/list?limit=1",
                        headers={"Authorization": f"Bearer {token}"}, timeout=10)
        return r.status_code == 200
    except Exception:
        return False

def carregar_token_do_cache():
    if not os.path.exists(TOKEN_CACHE_FILE):
        return None
    try:
        with open(TOKEN_CACHE_FILE, "r", encoding="utf-8") as f:
            token = json.load(f).get("token")
        if token and testar_token(token):
            log("Token do cache válido", "AUTH")
            return token
        log("Token do cache expirou", "AUTH")
        return None
    except Exception as e:
        log(f"Erro ao ler cache: {e}", "AUTH")
        return None

def salvar_token_no_cache(token):
    try:
        with open(TOKEN_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({"token": token, "timestamp": datetime.now().isoformat()}, f, indent=2)
        log("Token salvo no cache", "AUTH")
    except Exception as e:
        log(f"Erro ao salvar token: {e}", "AUTH")

def obter_token(force_new=False, config=None):
    if not force_new:
        t = carregar_token_do_cache()
        if t:
            return t
    if not config:
        raise Exception("Configuração não fornecida")
    try:
        r = SESSION.post('https://faceum-api.dtfaceum.com/api/user/login',
                         json={'username': config['api_username'],
                               'password': config['api_password']}, timeout=30)
        r.raise_for_status()
        token = r.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            raise Exception("Token não retornado")
        log("Token obtido", "AUTH")
        salvar_token_no_cache(token)
        return token
    except Exception as e:
        log(f"Falha ao obter token: {e}", "AUTH")
        return None

def carregar_config():
    cfg = configparser.ConfigParser()
    path = os.path.join(SCRIPT_DIR, "config.ini")
    if not os.path.exists(path):
        raise FileNotFoundError(f"config.ini não encontrado em {path}")
    cfg.read(path, encoding="utf-8")
    return {"api_username": cfg.get("API", "username"),
            "api_password": cfg.get("API", "password")}

# ========== INPI ==========
def extrair_dados_do_nome(nome_arquivo):
    nome = re.sub(r'\.txt$', '', nome_arquivo, flags=re.IGNORECASE)
    nome = re.sub(r'_\d+$', '', nome)
    m = re.search(r'(\d{15,20})$', nome)
    if not m:
        return None, None
    num = m.group(1)
    return (num[:-4], num) if len(num) >= 5 else (None, None)

def processar_afd(caminho, inpi, numero_completo):
    if not inpi or not numero_completo or inpi == numero_completo:
        return False
    try:
        with open(caminho, "r", encoding="utf-8", errors="replace") as f:
            conteudo = f.read()
        sufixo = numero_completo[-4:]
        padrao = re.escape(inpi) + r'[ \t]+(?!' + re.escape(sufixo) + r')'
        novo, n = re.subn(padrao, numero_completo, conteudo)
        if n > 0:
            with open(caminho, "w", encoding="utf-8", newline="") as f:
                f.write(novo)
            log(f"  → {os.path.basename(caminho)}: '{inpi}' → '{numero_completo}' ({n}x)", "MOD")
            return True
        return False
    except Exception as e:
        log(f"Erro ao processar {caminho}: {e}", "ERRO")
        return False

def processar_pasta_afd(pasta):
    mod = 0
    for nome in sorted(os.listdir(pasta)):
        if not nome.lower().endswith(".txt") or nome == NOME_UNIFICADO:
            continue
        inpi, num = extrair_dados_do_nome(nome)
        if inpi and num and processar_afd(os.path.join(pasta, nome), inpi, num):
            mod += 1
    return mod

def remover_p7s(pasta):
    rem = 0
    for nome in os.listdir(pasta):
        if nome.lower().endswith(".p7s"):
            try:
                os.remove(os.path.join(pasta, nome))
                rem += 1
            except Exception:
                pass
    return rem

# ========== UNIFICAÇÃO ==========
def _ler_linhas(caminho):
    with open(caminho, "r", encoding="utf-8", errors="replace") as f:
        bruto = f.read()
    return bruto.splitlines()

def _tipo(l):
    if len(l) < 10:
        return ''
    c = l[9]
    return c if c.isdigit() else ''

def _chave_marcacao(l):
    if len(l) >= 24 and _tipo(l) == '3':
        d = l[10:18]; h = l[18:24]
        if d.isdigit() and h.isdigit() and len(d) == 8 and len(h) == 6:
            return f"{d[4:8]}{d[2:4]}{d[0:2]}{h}"
    return "99999999999999"

def _cpf(l):
    return l[10:21] if len(l) >= 21 else l

def unificar_afds(pasta, apagar_individuais=True):
    arquivos = sorted([f for f in os.listdir(pasta)
                       if f.lower().endswith('.txt') and f != NOME_UNIFICADO])

    if not arquivos:
        log("Nenhum .txt para unificar", "UNIF")
        return None

    cabecalho = None
    trailer_template = None
    qtd_t3_origem = 0
    registros = []
    total_linhas_lidas = 0

    log(f"Unificando {len(arquivos)} arquivo(s):", "UNIF")

    for nome in arquivos:
        try:
            linhas = _ler_linhas(os.path.join(pasta, nome))
        except Exception as e:
            log(f"Erro ao ler {nome}: {e}", "ERRO")
            continue
        total_linhas_lidas += len(linhas)

        cab_local = None
        trailer_local = None
        contagem = {}

        for l in linhas:
            if not l:
                continue
            t = _tipo(l)
            if not t or t == '0':
                continue
            contagem[t] = contagem.get(t, 0) + 1

            if t == '1':
                if cab_local is None:
                    cab_local = l
            elif t == '9':
                trailer_local = l
            elif t in '2345678':
                registros.append(l)

        if DEBUG:
            resumo = " ".join(f"t{k}={v}" for k, v in sorted(contagem.items()))
            log(f"  {nome}: {len(linhas)} linhas  [{resumo}]", "DEBUG")

        if cabecalho is None and cab_local:
            cabecalho = cab_local
        if trailer_template is None and trailer_local:
            trailer_template = trailer_local
            qtd_t3_origem = contagem.get('3', 0)

    if cabecalho is None:
        log("Nenhum cabeçalho (tipo 1) encontrado — abortando", "ERRO")
        return None

    if not registros:
        log("⚠ Nenhum registro (tipo 2-8) encontrado. Arquivo terá só cabeçalho e trailer.", "AVISO")
        log("  Os arquivos individuais NÃO serão apagados.", "AVISO")
        apagar_individuais = False

    emp = {}
    for r in registros:
        if _tipo(r) == '4':
            emp.setdefault(_cpf(r), r)
    tipo4 = sorted(emp.values(), key=_cpf)

    t23 = [r for r in registros if _tipo(r) in ('2', '3')]
    t23.sort(key=_chave_marcacao)

    outros = [r for r in registros if _tipo(r) not in ('2', '3', '4')]

    final = tipo4 + t23 + outros
    qtd_t3 = sum(1 for r in final if _tipo(r) == '3')

    linhas_final = []
    nsr = 1
    linhas_final.append(f'{nsr:09d}' + cabecalho[9:])
    nsr += 1
    ultimo_t3_nsr = 0
    for reg in final:
        if _tipo(reg) == '3':
            ultimo_t3_nsr = nsr
        linhas_final.append(f'{nsr:09d}' + reg[9:])
        nsr += 1

    nsr_trailer = nsr
    if trailer_template and len(trailer_template) > 9:
        novo_trailer = f'{nsr_trailer:09d}' + trailer_template[9:]
        substituido = False
        if qtd_t3_origem > 0:
            antigo_pad = f'{qtd_t3_origem:09d}'
            if antigo_pad in novo_trailer[10:]:
                novo_trailer = novo_trailer.replace(antigo_pad, f'{qtd_t3:09d}', 1)
                substituido = True
            else:
                idx = novo_trailer.find(str(qtd_t3_origem), 10)
                if idx > 0:
                    novo_trailer = (novo_trailer[:idx] + str(qtd_t3)
                                    + novo_trailer[idx + len(str(qtd_t3_origem)):])
                    substituido = True
        if not substituido and len(novo_trailer) >= 26:
            novo_trailer = novo_trailer[:17] + f'{qtd_t3:09d}' + novo_trailer[26:]
    else:
        novo_trailer = (f'{nsr_trailer:09d}9' + '0000000'
                        + f'{qtd_t3:09d}' + '000000000' * 3)
    linhas_final.append(novo_trailer)

    caminho_final = os.path.join(pasta, NOME_UNIFICADO)
    with open(caminho_final, 'w', encoding='utf-8', newline='') as f:
        for l in linhas_final:
            f.write(l + '\r\n')

    log(f"✔ {caminho_final} gerado", "UNIF")
    log(f"  Linhas lidas (total): {total_linhas_lidas}", "UNIF")
    log(f"  Cabeçalho: 1  |  Tipo 4 (empregados únicos): {len(tipo4)}  |  "
        f"Tipo 3 (marcações): {qtd_t3}  |  Outros: {len(outros)}", "UNIF")
    log(f"  NSR final (trailer): {nsr_trailer}  |  Último NSR tipo 3: {ultimo_t3_nsr}", "UNIF")

    if apagar_individuais:
        removidos = 0
        for nome in list(os.listdir(pasta)):
            if nome.lower().endswith('.txt') and nome != NOME_UNIFICADO:
                try:
                    os.remove(os.path.join(pasta, nome))
                    removidos += 1
                except Exception as e:
                    log(f"Erro ao remover {nome}: {e}", "AVISO")
        if removidos:
            log(f"  {removidos} arquivo(s) individual(is) removido(s).", "LIMPEZA")

    return caminho_final

# ========== DOWNLOAD ==========
def baixar_periodo(inicio, fim, token, pasta):
    log(f"Baixando: {inicio:%Y-%m-%d %H:%M} → {fim:%Y-%m-%d %H:%M}", "REQ")
    payload = {
        "beginningMilliseconds": int(inicio.timestamp() * 1000),
        "endingMilliseconds":    int(fim.timestamp() * 1000),
        "timezone": "America/Sao_Paulo",
        "lineBreakType": "Win",
        "showEvents": True,
        "showNotOutsourcedColaboradores": True,
        "showOutsourcedColaboradores": True,
        "onlyClocks": True,
        "allColaboradores": True,
        "companyIds": [], "teamIds": [], "structureIds": []
    }
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    try:
        r = SESSION.post(URL_AFD, headers=headers, json=payload, timeout=180)
        if r.status_code == 401:
            return 0, "TOKEN_EXPIRADO"
        if r.status_code == 204:
            log("Sem dados no período (HTTP 204)", "INFO")
            return 0, True
        r.raise_for_status()

        if ('application/zip' in r.headers.get('Content-Type', '')
                or r.content[:4] == b'PK\x03\x04'):
            zip_path = os.path.join(pasta, "_temp.zip")
            with open(zip_path, 'wb') as f:
                f.write(r.content)
            with zipfile.ZipFile(zip_path, 'r') as z:
                for info in z.infolist():
                    z.extract(info, pasta)
            os.remove(zip_path)

            remover_p7s(pasta)
            processar_pasta_afd(pasta)
            unificar_afds(pasta, apagar_individuais=REMOVER_INDIVIDUAIS)
            return 1, True
        else:
            try:
                log(f"Erro da API: {r.json()}", "ERRO")
            except Exception:
                log(f"HTTP {r.status_code} inesperado", "ERRO")
            return 0, False

    except requests.exceptions.RequestException as e:
        log(f"Erro na requisição: {e}", "ERRO")
        return 0, False
    except zipfile.BadZipFile:
        log("ZIP inválido", "ERRO")
        return 0, False
    except Exception as e:
        log(f"Erro inesperado: {e}", "ERRO")
        return 0, False

def baixar_afd(start_date, end_date):
    pasta = ler_caminho_saida()

    log(f"Iniciando: {start_date:%Y-%m-%d %H:%M} a {end_date:%Y-%m-%d %H:%M}", "INICIO")

    try:
        config = carregar_config()
    except FileNotFoundError as e:
        log(str(e), "ERRO"); return False

    token = obter_token(config=config)
    if not token:
        log("Sem token", "ERRO"); return False

    try:
        Path(pasta).mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log(f"Não foi possível criar a pasta {pasta}: {e}", "ERRO")
        return False

    log(f"Pasta de saída: {pasta}", "PASTA")

    _, status = baixar_periodo(start_date, end_date, token, pasta)
    if status == "TOKEN_EXPIRADO":
        log("Renovando token...", "AUTH")
        token = obter_token(force_new=True, config=config)
        if not token:
            log("Falha ao renovar", "ERRO"); return False
        _, status = baixar_periodo(start_date, end_date, token, pasta)

    if status is True:
        log(f"Pronto. Arquivo único: {os.path.join(pasta, NOME_UNIFICADO)}", "FIM")
        return True
    log("Falha no download.", "ERRO")
    return False

# --- CLI ---
if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description="Baixa AFDs, substitui INPI e unifica tudo em um arquivo único. "
                    "O caminho de saída é lido de 'caminho.txt'."
    )
    p.add_argument('--days', type=int, default=30,
                   help='Quantidade de dias para trás (padrão: 30)')
    p.add_argument('--start', type=str, default=None,
                   help='Data inicial AAAA-MM-DD (sobrepõe --days)')
    p.add_argument('--end', type=str, default=None,
                   help='Data final AAAA-MM-DD (padrão: hoje)')
    args = p.parse_args()

    if args.end:
        try:
            end = datetime.strptime(args.end, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59)
        except ValueError:
            print("Data inválida (use AAAA-MM-DD)"); sys.exit(1)
    else:
        end = datetime.now()

    if args.start:
        try:
            start = datetime.strptime(args.start, "%Y-%m-%d").replace(
                hour=0, minute=0, second=0)
        except ValueError:
            print("Data inválida (use AAAA-MM-DD)"); sys.exit(1)
    else:
        start = (end - timedelta(days=args.days)).replace(
            hour=0, minute=0, second=0)

    try:
        ok = baixar_afd(start, end)
    except Exception as e:
        log(f"Erro fatal: {e}", "ERRO")
        ok = False

    sys.exit(0 if ok else 1)