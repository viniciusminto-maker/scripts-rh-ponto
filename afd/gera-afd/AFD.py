#!/usr/bin/env python3
"""
Baixa todos os AFDs desde uma data inicial (padrão: 2015-01-01) até hoje,
sem modificar o conteúdo – mantém certificado e número curto original.

Uso: python baixar_afd_cru.py [--start YYYY-MM-DD] [--end YYYY-MM-DD]
"""

import os
import sys
import json
import zipfile
import requests
import configparser
import argparse
from datetime import datetime, timedelta
from pathlib import Path
from calendar import monthrange

# ========== CONFIGURAÇÕES ==========
PASTA_RAIZ = "AFD_CRU"        # Pasta principal onde serão salvos os arquivos crus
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
        else:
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

# ========== FUNÇÃO PARA BAIXAR UM MÊS (SEM MODIFICAÇÃO) ==========
def baixar_mes(ano, mes, token, pasta_destino):
    """
    Baixa os AFDs de um mês específico, extrai o ZIP e salva todos os arquivos
    (incluindo .p7s) sem qualquer alteração.
    Retorna (qtd_arquivos, sucesso).
    """
    inicio = datetime(ano, mes, 1, 0, 0, 0)
    ultimo_dia = monthrange(ano, mes)[1]
    fim = datetime(ano, mes, ultimo_dia, 23, 59, 59)
    
    log(f"Baixando mês: {inicio.strftime('%Y-%m')} ...", "REQ")
    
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
        response = SESSION.post(URL_AFD, headers=headers, json=payload, timeout=120)
        
        if response.status_code == 401:
            log("Token expirado no meio da operação", "AUTH")
            return 0, "TOKEN_EXPIRADO"
        
        response.raise_for_status()
        
        if 'application/zip' in response.headers.get('Content-Type', '') or response.content[:4] == b'PK\x03\x04':
            # Salvar zip temporário
            zip_filename = f"afd_{ano:04d}{mes:02d}.zip"
            zip_path = os.path.join(pasta_destino, zip_filename)
            
            with open(zip_path, 'wb') as f:
                f.write(response.content)
            
            # Extrair na mesma pasta (mantém todos os arquivos, inclusive .p7s)
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(pasta_destino)
            os.remove(zip_path)  # remove zip após extração
            
            # Listar arquivos extraídos
            arquivos = os.listdir(pasta_destino)
            # Contar apenas .txt e .p7s (ou todos)
            qtd = len([f for f in arquivos if f.endswith(('.txt', '.p7s'))])
            log(f"Mês {inicio.strftime('%Y-%m')}: {qtd} arquivos baixados (sem modificação)", "SUCESSO")
            return qtd, True
        else:
            try:
                erro = response.json()
                log(f"Erro da API para {inicio.strftime('%Y-%m')}: {erro}", "ERRO")
            except:
                log(f"Resposta inesperada (HTTP {response.status_code}) para {inicio.strftime('%Y-%m')}", "ERRO")
            return 0, False
            
    except requests.exceptions.RequestException as e:
        log(f"Erro na requisição para {inicio.strftime('%Y-%m')}: {e}", "ERRO")
        return 0, False
    except zipfile.BadZipFile:
        log(f"Arquivo baixado para {inicio.strftime('%Y-%m')} não é um ZIP válido", "ERRO")
        return 0, False
    except Exception as e:
        log(f"Erro inesperado para {inicio.strftime('%Y-%m')}: {e}", "ERRO")
        return 0, False

# ========== FUNÇÃO PRINCIPAL ==========
def baixar_afd_cru(start_date, end_date):
    """
    Baixa todos os meses entre start_date e end_date (inclusive), sem alterar nada.
    """
    log(f"Iniciando download CRU de {start_date.strftime('%Y-%m-%d')} a {end_date.strftime('%Y-%m-%d')}", "INICIO")
    
    try:
        config = carregar_config()
    except FileNotFoundError as e:
        log(str(e), "ERRO")
        return False

    token = obter_token(config=config)
    if not token:
        log("Não foi possível obter token", "ERRO")
        return False

    # Criar pasta principal com timestamp
    Path(PASTA_RAIZ).mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    pasta_principal = os.path.join(PASTA_RAIZ, f"todos_afd_cru_{timestamp}")
    os.makedirs(pasta_principal, exist_ok=True)
    log(f"Pasta principal criada: {pasta_principal}", "PASTA")

    ano_atual = start_date.year
    mes_atual = start_date.month
    ano_fim = end_date.year
    mes_fim = end_date.month

    total_arquivos = 0
    meses_com_erro = []

    while (ano_atual < ano_fim) or (ano_atual == ano_fim and mes_atual <= mes_fim):
        qtd, status = baixar_mes(ano_atual, mes_atual, token, pasta_principal)
        if status == "TOKEN_EXPIRADO":
            log("Renovando token...", "AUTH")
            token = obter_token(force_new=True, config=config)
            if not token:
                log("Falha ao renovar token, abortando", "ERRO")
                return False
            qtd, status = baixar_mes(ano_atual, mes_atual, token, pasta_principal)
        
        if status is True:
            total_arquivos += qtd
        else:
            meses_com_erro.append(f"{ano_atual:04d}-{mes_atual:02d}")
        
        # Avançar para o próximo mês
        if mes_atual == 12:
            mes_atual = 1
            ano_atual += 1
        else:
            mes_atual += 1

    log(f"Processamento concluído. Total de arquivos baixados: {total_arquivos}", "FIM")
    if meses_com_erro:
        log(f"Meses com erro: {', '.join(meses_com_erro)}", "ATENÇÃO")
    
    return True

# --- Ponto de entrada ---
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Baixa todos os AFDs desde 2015 (ou data inicial) sem modificar o conteúdo")
    parser.add_argument('--start', type=str, default="2015-01-01",
                        help='Data inicial no formato AAAA-MM-DD (padrão: 2015-01-01)')
    parser.add_argument('--end', type=str, default=None,
                        help='Data final no formato AAAA-MM-DD (padrão: hoje)')
    args = parser.parse_args()

    try:
        start = datetime.strptime(args.start, "%Y-%m-%d")
    except ValueError:
        print("Formato de data inválido. Use AAAA-MM-DD")
        sys.exit(1)

    if args.end:
        try:
            end = datetime.strptime(args.end, "%Y-%m-%d")
        except ValueError:
            print("Formato de data inválido. Use AAAA-MM-DD")
            sys.exit(1)
    else:
        end = datetime.now()

    # Ajusta para o primeiro dia do mês inicial e mês final
    start = start.replace(day=1, hour=0, minute=0, second=0)
    end = end.replace(day=1, hour=0, minute=0, second=0)

    sucesso = baixar_afd_cru(start, end)
    sys.exit(0 if sucesso else 1)