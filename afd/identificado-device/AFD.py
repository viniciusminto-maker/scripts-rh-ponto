#!/usr/bin/env python3
"""
Baixa os AFDs dos últimos 30 dias (padrão) e substitui o código INPI
(seguido de espaços) pelo número completo (INPI + 4 dígitos do dispositivo)
extraído do próprio nome do arquivo.

- Salva tudo em ./afd/
- Sobrescreve arquivos com o mesmo nome
- Remove os arquivos .p7s após extração

Uso:
    python baixar_afd_cru.py                      # últimos 30 dias
    python baixar_afd_cru.py --days 60            # últimos 60 dias
    python baixar_afd_cru.py --start 2026-01-01 --end 2026-03-31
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
PASTA_SAIDA = "C:\PONTO"           # Pasta única onde todos os AFDs serão salvos
URL_AFD = "https://faceum-api.dtfaceum.com/api/afd/getAuditAfd"
# ====================================

# --- Log ---
def log(msg, tipo="INFO"):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [{tipo}] {msg}")

# --- Gerenciamento de token ---
TOKEN_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token_cache.json")
SESSION = requests.Session()
SESSION.headers.update({"Content-Type": "application/json"})

def testar_token(token):
    if not token:
        return False
    url_teste = "https://faceum-api.dtfaceum.com/api/company/list?limit=1"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        resp = SESSION.get(url_teste, headers=headers, timeout=10)
        return resp.status_code == 200
    except:
        return False

def carregar_token_do_cache():
    if not os.path.exists(TOKEN_CACHE_FILE):
        return None
    try:
        with open(TOKEN_CACHE_FILE, "r", encoding="utf-8") as f:
            dados = json.load(f)
        token = dados.get("token")
        if token and testar_token(token):
            log("Token do cache está válido", "AUTH")
            return token
        log("Token do cache expirou ou é inválido", "AUTH")
        return None
    except Exception as e:
        log(f"Erro ao ler cache: {e}", "AUTH")
        return None

def salvar_token_no_cache(token):
    try:
        dados = {"token": token, "timestamp": datetime.now().isoformat()}
        with open(TOKEN_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(dados, f, indent=2)
        log("Token salvo no cache", "AUTH")
    except Exception as e:
        log(f"Erro ao salvar token: {e}", "AUTH")

def obter_token(force_new=False, config=None):
    if not force_new:
        token_cache = carregar_token_do_cache()
        if token_cache:
            return token_cache

    if not config:
        raise Exception("Configuração não fornecida para obter token")

    url = 'https://faceum-api.dtfaceum.com/api/user/login'
    creds = {'username': config['api_username'], 'password': config['api_password']}
    try:
        r = SESSION.post(url, json=creds, timeout=30)
        r.raise_for_status()
        token = r.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            raise Exception("Token não retornado")
        log("Token obtido com sucesso", "AUTH")
        salvar_token_no_cache(token)
        return token
    except Exception as e:
        log(f"Falha ao obter token: {e}", "AUTH")
        return None

# --- Carregar configuração do config.ini ---
def carregar_config():
    cfg = configparser.ConfigParser()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(script_dir, "config.ini")
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"Arquivo config.ini não encontrado em {config_path}")
    cfg.read(config_path, encoding="utf-8")
    return {
        "api_username": cfg.get("API", "username"),
        "api_password": cfg.get("API", "password")
    }

# ========== PÓS-PROCESSAMENTO ==========
def extrair_dados_do_nome(nome_arquivo):
    """
    Extrai o INPI (13 dígitos) e o número completo (17 dígitos) do nome do arquivo.
    Ex.: AFD_..._REP_P_34714920001910001_1.txt → ('3471492000191', '34714920001910001')
    """
    nome = re.sub(r'\.txt$', '', nome_arquivo, flags=re.IGNORECASE)
    nome = re.sub(r'_\d+$', '', nome)  # remove sufixo _N no final

    match = re.search(r'(\d{15,20})$', nome)
    if not match:
        return None, None

    numero_completo = match.group(1)
    if len(numero_completo) < 5:
        return None, None

    inpi = numero_completo[:-4]
    return inpi, numero_completo


def processar_afd(caminho_txt, inpi, numero_completo):
    """
    Substitui o INPI + espaços pelo número completo.
    Ex.: '3471492000191    ' → '34714920001910001'
    Idempotente.
    """
    if not inpi or not numero_completo or inpi == numero_completo:
        return False

    try:
        with open(caminho_txt, "r", encoding="utf-8", errors="replace") as f:
            conteudo = f.read()

        sufixo = numero_completo[-4:]
        padrao = re.escape(inpi) + r'\s+(?!' + re.escape(sufixo) + r')'
        novo_conteudo, n = re.subn(padrao, numero_completo, conteudo)

        if n > 0:
            with open(caminho_txt, "w", encoding="utf-8") as f:
                f.write(novo_conteudo)
            log(f"  → {os.path.basename(caminho_txt)}: "
                f"'{inpi}' → '{numero_completo}' ({n} ocorrência(s))", "MOD")
            return True
        return False

    except Exception as e:
        log(f"Erro ao processar {caminho_txt}: {e}", "ERRO")
        return False


def processar_pasta_afd(pasta):
    """Aplica processar_afd() em todos os .txt da pasta."""
    modificados = 0
    for nome in sorted(os.listdir(pasta)):
        if not nome.lower().endswith(".txt"):
            continue
        inpi, numero_completo = extrair_dados_do_nome(nome)
        if inpi and numero_completo:
            if processar_afd(os.path.join(pasta, nome), inpi, numero_completo):
                modificados += 1
        else:
            log(f"  Não foi possível extrair INPI/número do arquivo: {nome}", "AVISO")
    return modificados


def remover_p7s(pasta):
    """Remove todos os arquivos .p7s da pasta."""
    removidos = 0
    for nome in os.listdir(pasta):
        if nome.lower().endswith(".p7s"):
            try:
                os.remove(os.path.join(pasta, nome))
                removidos += 1
            except Exception as e:
                log(f"  Erro ao remover {nome}: {e}", "AVISO")
    if removidos:
        log(f"  {removidos} arquivo(s) .p7s removido(s)", "INFO")
    return removidos

# ========== BAIXAR UM PERÍODO ==========
def baixar_periodo(inicio, fim, token, pasta_destino):
    """
    Baixa os AFDs entre 'inicio' e 'fim' (datetime) em uma única requisição.
    Extrai o ZIP na pasta, sobrescrevendo arquivos existentes, remove os .p7s
    e aplica a substituição do INPI.
    Retorna (qtd_txt, sucesso).
    """
    log(f"Baixando período: {inicio.strftime('%Y-%m-%d %H:%M')} "
        f"→ {fim.strftime('%Y-%m-%d %H:%M')}", "REQ")

    inicio_ms = int(inicio.timestamp() * 1000)
    fim_ms = int(fim.timestamp() * 1000)

    payload = {
        "beginningMilliseconds": inicio_ms,
        "endingMilliseconds": fim_ms,
        "timezone": "America/Sao_Paulo",
        "lineBreakType": "Win",
        "showEvents": True,
        "showNotOutsourcedColaboradores": True,
        "showOutsourcedColaboradores": True,
        "onlyClocks": True,
        "allColaboradores": True,
        "companyIds": [],
        "teamIds": [],
        "structureIds": []
    }

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    try:
        response = SESSION.post(URL_AFD, headers=headers, json=payload, timeout=180)

        if response.status_code == 401:
            log("Token expirado no meio da operação", "AUTH")
            return 0, "TOKEN_EXPIRADO"

        # 204 = No Content → período sem dados (não é erro)
        if response.status_code == 204:
            log(f"Período {inicio.strftime('%Y-%m-%d')} a {fim.strftime('%Y-%m-%d')}: "
                f"sem dados (HTTP 204)", "INFO")
            return 0, True

        response.raise_for_status()

        if ('application/zip' in response.headers.get('Content-Type', '')
                or response.content[:4] == b'PK\x03\x04'):

            zip_path = os.path.join(pasta_destino, "_temp_periodo.zip")
            with open(zip_path, 'wb') as f:
                f.write(response.content)

            # Extrai sobrescrevendo arquivos existentes
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                for info in zip_ref.infolist():
                    # Extrai cada arquivo (permite sobrescrever por padrão)
                    zip_ref.extract(info, pasta_destino)
            os.remove(zip_path)

            # Remove os .p7s (assinaturas não são mais válidas após a modificação)
            remover_p7s(pasta_destino)

            # Pós-processamento nos .txt
            qtd_mod = processar_pasta_afd(pasta_destino)
            if qtd_mod:
                log(f"  {qtd_mod} arquivo(s) .txt tiveram o INPI substituído.", "MOD")

            # Contagem final
            arquivos_txt = [f for f in os.listdir(pasta_destino)
                            if f.lower().endswith('.txt')]
            qtd = len(arquivos_txt)
            log(f"Período concluído. Total de .txt na pasta: {qtd}", "SUCESSO")
            return qtd, True
        else:
            try:
                erro = response.json()
                log(f"Erro da API: {erro}", "ERRO")
            except:
                log(f"Resposta inesperada (HTTP {response.status_code})", "ERRO")
            return 0, False

    except requests.exceptions.RequestException as e:
        log(f"Erro na requisição: {e}", "ERRO")
        return 0, False
    except zipfile.BadZipFile:
        log("Arquivo baixado não é um ZIP válido", "ERRO")
        return 0, False
    except Exception as e:
        log(f"Erro inesperado: {e}", "ERRO")
        return 0, False

# ========== FUNÇÃO PRINCIPAL ==========
def baixar_afd(start_date, end_date):
    log(f"Iniciando download de {start_date.strftime('%Y-%m-%d %H:%M')} "
        f"a {end_date.strftime('%Y-%m-%d %H:%M')}", "INICIO")

    try:
        config = carregar_config()
    except FileNotFoundError as e:
        log(str(e), "ERRO")
        return False

    token = obter_token(config=config)
    if not token:
        log("Não foi possível obter token", "ERRO")
        return False

    # Pasta única de saída: ./afd/
    Path(PASTA_SAIDA).mkdir(exist_ok=True)
    log(f"Pasta de saída: {os.path.abspath(PASTA_SAIDA)}", "PASTA")

    qtd, status = baixar_periodo(start_date, end_date, token, PASTA_SAIDA)

    if status == "TOKEN_EXPIRADO":
        log("Renovando token...", "AUTH")
        token = obter_token(force_new=True, config=config)
        if not token:
            log("Falha ao renovar token, abortando", "ERRO")
            return False
        qtd, status = baixar_periodo(start_date, end_date, token, PASTA_SAIDA)

    if status is True:
        log(f"Processamento concluído. {qtd} arquivo(s) .txt em ./{PASTA_SAIDA}/", "FIM")
        return True
    else:
        log("Falha no download do período.", "ERRO")
        return False

# --- Ponto de entrada ---
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Baixa os AFDs dos últimos N dias (padrão: 30) e substitui o INPI"
    )
    parser.add_argument('--days', type=int, default=30,
                        help='Quantidade de dias para trás (padrão: 30)')
    parser.add_argument('--start', type=str, default=None,
                        help='Data inicial AAAA-MM-DD (sobrepõe --days)')
    parser.add_argument('--end', type=str, default=None,
                        help='Data final AAAA-MM-DD (padrão: hoje)')
    args = parser.parse_args()

    # Data final
    if args.end:
        try:
            end = datetime.strptime(args.end, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59)
        except ValueError:
            print("Formato de data inválido. Use AAAA-MM-DD")
            sys.exit(1)
    else:
        end = datetime.now()

    # Data inicial
    if args.start:
        try:
            start = datetime.strptime(args.start, "%Y-%m-%d").replace(
                hour=0, minute=0, second=0)
        except ValueError:
            print("Formato de data inválido. Use AAAA-MM-DD")
            sys.exit(1)
    else:
        # Últimos N dias (default 30)
        start = (end - timedelta(days=args.days)).replace(
            hour=0, minute=0, second=0)

    sucesso = baixar_afd(start, end)
    sys.exit(0 if sucesso else 1)