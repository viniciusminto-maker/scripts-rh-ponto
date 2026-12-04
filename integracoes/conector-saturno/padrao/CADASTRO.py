#!/usr/bin/env python3
import sys
import subprocess
import ensurepip
import os
import re
import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import configparser
import importlib.util
import requests
import pyodbc

# --- Dependências & Sessão HTTP ---
def garantir_pip():
    try:
        import pip
    except ImportError:
        ensurepip.bootstrap(upgrade=True)

def checar_e_instalar(pkg, spec=None):
    try:
        if pkg == "configparser":
            import configparser
        else:
            __import__(pkg)
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", spec or pkg])

garantir_pip()
checar_e_instalar("requests", "requests>=2.25.0")
checar_e_instalar("pyodbc", "pyodbc>=4.0.0")
checar_e_instalar("configparser", "configparser>=5.0.0")

SESSION = requests.Session()
SESSION.headers.update({"Content-Type": "application/json"})

# --- Checkpoint e Configurações ---
LOG_FILE = os.path.join(os.getcwd(), "integracao_colaborador.log")
MAX_LOG_LINES = 12000
CHECKPOINT_FILE = os.path.join(os.getcwd(), "ultima_atualizacao.txt")
EXECUTION_COUNTER_FILE = os.path.join(os.getcwd(), "contador_execucoes.txt")
EXECUTIONS_BEFORE_FULL = 24  # Número de execuções antes de forçar completo (ex: 24 = 1x por dia se rodar a cada hora)

def sanitize_text(text):
    """Substitui caracteres Unicode problemáticos"""
    replacements = {
        '✓': '[SUCESSO]',
        '✗': '[ERRO]',
        '❌': '[ERRO]',
        '✅': '[SUCESSO]',
        '⚠️': '[AVISO]'
    }
    for char, replacement in replacements.items():
        text = text.replace(char, replacement)
    return text

def log(msg, script="COLABORADOR"):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sanitized_msg = sanitize_text(msg)
    line = f"[{ts}] [{script}] {sanitized_msg}"
    
    try:
        print(line)
    except UnicodeEncodeError:
        safe_line = line.encode('ascii', errors='replace').decode('ascii')
        print(safe_line)
    
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) > MAX_LOG_LINES:
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines[-MAX_LOG_LINES:])

def carregar_config():
    cfg = configparser.ConfigParser()
    if not os.path.exists("config.ini"):
        raise Exception("Arquivo config.ini falta!")
    cfg.read("config.ini")
    if not cfg.has_section("API") or not cfg.has_section("DATABASE"):
        raise Exception("Seções API e Database necessárias em config.ini")
    return {
        "api_username": cfg.get("API", "username"),
        "api_password": cfg.get("API", "password"),
        "db_server": cfg.get("DATABASE", "server"),
        "db_database": cfg.get("DATABASE", "database"),
        "db_username": cfg.get("DATABASE", "username"),
        "db_password": cfg.get("DATABASE", "password")
    }

CONFIG = None

def conectar_banco():
    try:
        return pyodbc.connect(
            f"DRIVER={{ODBC Driver 17 for SQL Server}};"
            f"SERVER={CONFIG['db_server']};"
            f"DATABASE={CONFIG['db_database']};"
            f"UID={CONFIG['db_username']};PWD={CONFIG['db_password']};"
        )
    except Exception as e:
        log(f"ERRO SQL: {e}", "DATABASE")
        return None

# --- Controle de Renovação do Token ---
TOKEN_ATUAL = None
TOKEN_REFRESH_INTERVAL = 200  # renova a cada 200 envios
TOKEN_ENVIOS = 0

def get_token_atual():
    global TOKEN_ATUAL, TOKEN_ENVIOS
    if TOKEN_ATUAL is None or TOKEN_ENVIOS >= TOKEN_REFRESH_INTERVAL:
        TOKEN_ATUAL = obter_token()
        TOKEN_ENVIOS = 0
    return TOKEN_ATUAL

def registrar_envio():
    global TOKEN_ENVIOS, TOKEN_ATUAL
    TOKEN_ENVIOS += 1
    if TOKEN_ENVIOS >= TOKEN_REFRESH_INTERVAL:
        log(f"[RENOVACAO] Renovando token automaticamente após {TOKEN_ENVIOS} envios", "AUTH")
        TOKEN_ATUAL = obter_token()
        TOKEN_ENVIOS = 0

def obter_token():
    url = 'https://faceum-api.dtfaceum.com/api/user/login'
    creds = {'username': CONFIG['api_username'], 'password': CONFIG['api_password']}
    log("Obtendo token...", "AUTH")
    try:
        r = SESSION.post(url, json=creds, timeout=30)
        r.raise_for_status()
        t = r.headers.get('Authorization')
        if not t:
            raise Exception("Token não retornado")
        t = t.replace('Bearer ', '')
        log("Token obtido com sucesso", "AUTH")
        return t
    except Exception as e:
        log(f"Falha token: {e}", "AUTH")
        return None

def email_valido(email):
    if not email:
        return False
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

# --- Função genérica de requisição HTTP com retry 401 ---
def fazer_requisicao(method, url, headers=None, json_payload=None, params=None, max_retries=1):
    token = get_token_atual()
    if headers is None:
        headers = {}
    headers["Authorization"] = f"Bearer {token}"
    headers["Content-Type"] = "application/json"
    
    for attempt in range(0, max_retries + 1):
        try:
            if method.upper() == "GET":
                resp = SESSION.get(url, headers=headers, params=params, timeout=30)
            elif method.upper() == "POST":
                resp = SESSION.post(url, headers=headers, json=json_payload, timeout=30)
            else:
                raise ValueError(f"Método HTTP não suportado: {method}")
            
            registrar_envio()
            
            if resp.status_code == 401 and attempt < max_retries:
                log(f"Token inválido ou expirado. Renovando e retentando (attempt {attempt+1}/{max_retries})", "AUTH")
                new_token = obter_token()
                if not new_token:
                    log("Falha ao obter novo token após 401", "AUTH")
                    return resp
                token = new_token
                headers["Authorization"] = f"Bearer {token}"
                continue
            
            return resp
        
        except Exception as e:
            log(f"Erro na requisição {method} {url}: {e}", "REQUEST")
            return None
    return resp

# -------------------------- MÓDULO EMPRESAS --------------------------
def listar_empresas_api():
    url = "https://faceum-api.dtfaceum.com/api/company/list"
    resp = fazer_requisicao("GET", url)
    if resp and resp.status_code == 200:
        data = resp.json()
        if "companies" in data:
            return data.get("companies", [])
        else:
            return data
    else:
        log(f"Erro ao listar empresas: {resp.status_code if resp else 'no response'} - {resp.text if resp else ''}", "EMPRESAS")
        return []

def buscar_empresas_no_banco(ultima_atualizacao=None):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT TOP 1 COLUMN_NAME 
                FROM INFORMATION_SCHEMA.COLUMNS 
                WHERE TABLE_NAME = 'DT_NEW_INT_SATURNO_FACEUM' 
                AND COLUMN_NAME = 'DT_ULTIMA_ATUALIZACAO'
            """)
            tem_coluna_atualizacao = cursor.fetchone() is not None
        except:
            tem_coluna_atualizacao = False
        
        if ultima_atualizacao and tem_coluna_atualizacao:
            query = """
                SELECT DISTINCT 
                    CNPJ, 
                    CPF_EMPRESA, 
                    CEI_EMPRESA, 
                    DESC_EMPRESA, 
                    RAZAO_SOCIAL, 
                    ID_EMPRESA, 
                    ENDERECO_EMPRESA
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE ((CNPJ IS NOT NULL AND CNPJ != '') 
                       OR (CPF_EMPRESA IS NOT NULL AND CPF_EMPRESA != ''))
                   AND DT_ULTIMA_ATUALIZACAO > ?
            """
            cursor.execute(query, ultima_atualizacao)
            log(f"Buscando empresas atualizadas desde {ultima_atualizacao}", "EMPRESAS")
        else:
            query = """
                SELECT DISTINCT 
                    CNPJ, 
                    CPF_EMPRESA, 
                    CEI_EMPRESA, 
                    DESC_EMPRESA, 
                    RAZAO_SOCIAL, 
                    ID_EMPRESA, 
                    ENDERECO_EMPRESA
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE (CNPJ IS NOT NULL AND CNPJ != '') 
                   OR (CPF_EMPRESA IS NOT NULL AND CPF_EMPRESA != '')
            """
            if ultima_atualizacao and not tem_coluna_atualizacao:
                log("Coluna DT_ULTIMA_ATUALIZACAO não encontrada. Buscando todas as empresas.", "EMPRESAS")
            cursor.execute(query)
        
        empresas = []
        for r in cursor.fetchall():
            empresa = {
                "cnpj": r.CNPJ.strip() if r.CNPJ else None,
                "cpf_empresa": r.CPF_EMPRESA.strip() if r.CPF_EMPRESA else None,
                "cei": r.CEI_EMPRESA.strip() if r.CEI_EMPRESA else None,
                "tradeName": r.DESC_EMPRESA.strip() if r.DESC_EMPRESA else "Nome Fantasia Não Informado",
                "companyName": r.RAZAO_SOCIAL.strip() if r.RAZAO_SOCIAL else "Razão Social Não Informada",
                "address": r.ENDERECO_EMPRESA.strip() if r.ENDERECO_EMPRESA else "Endereço Não Informado",
                "id_empresa": r.ID_EMPRESA
            }
            
            if empresa["cnpj"] or empresa["cpf_empresa"]:
                empresas.append(empresa)
            else:
                log(f"Empresa sem CNPJ/CPF ignorada: {empresa['companyName']}", "EMPRESAS")
        
        log(f"Encontradas {len(empresas)} empresas no banco", "EMPRESAS")
        return empresas
        
    except Exception as e:
        log(f"Erro ao buscar empresas: {e}", "EMPRESAS")
        return []
    finally:
        conn.close()

def criar_empresa_api(dados_empresa, cache_empresas):
    url = "https://faceum-api.dtfaceum.com/api/company/create"
    payload = {
        "companyName": dados_empresa.get("companyName", "Razão Social Não Informada"),
        "tradeName": dados_empresa.get("tradeName", "Nome Fantasia Não Informado"),
        "address": dados_empresa.get("address", "Endereço Não Informado"),
        "force": False,
        "managementGroupId": None
    }
    if dados_empresa.get("cnpj"):
        payload["cnpj"] = dados_empresa["cnpj"]
        if len(dados_empresa["cnpj"]) == 11 and dados_empresa.get("cei"):
            payload["cei"] = dados_empresa["cei"]
    elif dados_empresa.get("cpf_empresa"):
        payload["cpf"] = dados_empresa["cpf_empresa"]
        if dados_empresa.get("cei"):
            payload["cei"] = dados_empresa["cei"]
        else:
            log(f"AVISO: Empresa com CPF {dados_empresa['cpf_empresa']} sem CEI", "EMPRESAS")
    else:
        log(f"Empresa sem CNPJ/CPF não criada: {dados_empresa['companyName']}", "EMPRESAS")
        return None
    
    log(f"Criando empresa: {payload['companyName']}", "EMPRESAS")
    resp = fazer_requisicao("POST", url, json_payload=payload)
    if resp and resp.status_code in (200, 201):
        response_data = resp.json()
        empresa_id = response_data.get("id")
        identificador = payload.get("cnpj") or payload.get("cpf")
        log(f"[SUCESSO] Empresa criada: {payload['companyName']} ({identificador}) - ID: {empresa_id}", "EMPRESAS")
        return response_data
    else:
        log(f"[ERRO] Erro ao criar empresa {payload['companyName']}: {resp.status_code if resp else 'no response'} - {resp.text if resp else ''}", "EMPRESAS")
        return None

def processar_empresas(ultima_atualizacao=None):
    log("Iniciando processamento de empresas...", "EMPRESAS")
    
    empresas_banco = buscar_empresas_no_banco(ultima_atualizacao)
    if not empresas_banco and ultima_atualizacao:
        log("Nenhuma empresa encontrada com atualização recente", "EMPRESAS")
        return {}
    
    empresas_api = listar_empresas_api()
    cache_empresas = {}
    for empresa_api in empresas_api:
        if empresa_api.get("cnpj"):
            cache_empresas[empresa_api["cnpj"]] = empresa_api.get("id")
        elif empresa_api.get("cpf"):
            cache_empresas[empresa_api["cpf"]] = empresa_api.get("id")
    log(f"Encontradas {len(empresas_api)} empresas na API", "EMPRESAS")
    
    empresas_criadas = 0
    for emp in empresas_banco:
        chave = emp.get("cnpj") or emp.get("cpf_empresa")
        if not chave:
            log(f"Empresa sem identificador: {emp['companyName']}", "EMPRESAS")
            continue
        if chave not in cache_empresas:
            log(f"Criando nova empresa: {emp['companyName']} ({chave})", "EMPRESAS")
            res = criar_empresa_api(emp, cache_empresas)
            if res and res.get("id"):
                cache_empresas[chave] = res["id"]
                empresas_criadas += 1
        else:
            log(f"Empresa já existe: {emp['companyName']} ({chave})", "EMPRESAS")
    
    log(f"Processamento de empresas concluído. Criadas: {empresas_criadas}", "EMPRESAS")
    return cache_empresas

# -------------------------- MÓDULO ESTRUTURAS ORGANIZACIONAIS --------------------------
def listar_estruturas_api():
    url = "https://faceum-api.dtfaceum.com/api/organizationalStructure/list"
    resp = fazer_requisicao("GET", url)
    if resp and resp.status_code == 200:
        data = resp.json()
        if "organizationalStructures" in data:
            return data.get("organizationalStructures", [])
        else:
            return data
    else:
        log(f"Erro ao listar estruturas: {resp.status_code if resp else 'no response'} - {resp.text if resp else ''}", "ESTRUTURAS")
        return []

def buscar_estruturas_no_banco(ultima_atualizacao=None):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT TOP 1 COLUMN_NAME 
                FROM INFORMATION_SCHEMA.COLUMNS 
                WHERE TABLE_NAME = 'DT_NEW_INT_SATURNO_FACEUM' 
                AND COLUMN_NAME = 'DT_ULTIMA_ATUALIZACAO'
            """)
            tem_coluna_atualizacao = cursor.fetchone() is not None
        except:
            tem_coluna_atualizacao = False
        
        if ultima_atualizacao and tem_coluna_atualizacao:
            query = """
                SELECT DISTINCT 
                    ID_EMPRESA, 
                    COD_ESTRUTURA_ORG, 
                    DESC_ESTRUTURA_ORG
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE COD_ESTRUTURA_ORG IS NOT NULL 
                    AND COD_ESTRUTURA_ORG != ''
                    AND DESC_ESTRUTURA_ORG IS NOT NULL
                    AND DT_ULTIMA_ATUALIZACAO > ?
            """
            cursor.execute(query, ultima_atualizacao)
            log(f"Buscando estruturas atualizadas desde {ultima_atualizacao}", "ESTRUTURAS")
        else:
            query = """
                SELECT DISTINCT 
                    ID_EMPRESA, 
                    COD_ESTRUTURA_ORG, 
                    DESC_ESTRUTURA_ORG
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE COD_ESTRUTURA_ORG IS NOT NULL 
                    AND COD_ESTRUTURA_ORG != ''
                    AND DESC_ESTRUTURA_ORG IS NOT NULL
            """
            if ultima_atualizacao and not tem_coluna_atualizacao:
                log("Coluna DT_ULTIMA_ATUALIZACAO não encontrada. Buscando todas as estruturas.", "ESTRUTURAS")
            cursor.execute(query)
            
        estruturas = []
        for r in cursor.fetchall():
            estruturas.append({
                "companyId": r.ID_EMPRESA,
                "code": r.COD_ESTRUTURA_ORG.strip(),
                "name": r.DESC_ESTRUTURA_ORG.strip()
            })
        log(f"Encontradas {len(estruturas)} estruturas no banco", "ESTRUTURAS")
        return estruturas
    except Exception as e:
        log(f"Erro ao buscar estruturas: {e}", "ESTRUTURAS")
        return []
    finally:
        conn.close()

def criar_estrutura_api(dados_estrutura, cache_empresas, cache_estruturas):
    company_id = cache_empresas.get(str(dados_estrutura["companyId"]))
    url = "https://faceum-api.dtfaceum.com/api/organizationalStructure/create"
    payload = {
        "name": dados_estrutura["name"],
        "code": dados_estrutura["code"],
        "parentId": None
    }
    if company_id:
        payload["companyId"] = company_id
    
    log(f"Criando estrutura: {dados_estrutura['name']} (Code: {dados_estrutura['code']})", "ESTRUTURAS")
    resp = fazer_requisicao("POST", url, json_payload=payload)
    if resp and resp.status_code in (200, 201):
        response_data = resp.json()
        estrutura_id = response_data.get("id")
        log(f"[SUCESSO] Estrutura criada: {dados_estrutura['name']} - ID: {estrutura_id}", "ESTRUTURAS")
        return response_data
    else:
        log(f"[ERRO] Erro ao criar estrutura {dados_estrutura['name']}: {resp.status_code if resp else 'no response'} - {resp.text if resp else ''}", "ESTRUTURAS")
        return None

def processar_estruturas(cache_empresas, ultima_atualizacao=None):
    log("Iniciando processamento de estruturas...", "ESTRUTURAS")
    
    estruturas_banco = buscar_estruturas_no_banco(ultima_atualizacao)
    if not estruturas_banco and ultima_atualizacao:
        log("Nenhuma estrutura encontrada com atualização recente", "ESTRUTURAS")
        return {}
    
    estruturas_api = listar_estruturas_api()
    cache_estruturas = {}
    
    def extrair_estruturas_rec(estrutura_list, company_id=None):
        for est in estrutura_list:
            if est.get("code"):
                chave = f"{est['code']}_{company_id}" if company_id else est['code']
                cache_estruturas[chave] = est.get("id")
            if "children" in est and est["children"]:
                extrair_estruturas_rec(est["children"], company_id)
    extrair_estruturas_rec(estruturas_api)
    
    estruturas_criadas = 0
    for est in estruturas_banco:
        company_id = cache_empresas.get(str(est["companyId"]))
        chave = f"{est['code']}_{company_id}" if company_id else est["code"]
        if chave not in cache_estruturas:
            log(f"Criando nova estrutura: {est['name']} (Code: {est['code']})", "ESTRUTURAS")
            res = criar_estrutura_api(est, cache_empresas, cache_estruturas)
            if res and res.get("id"):
                cache_estruturas[chave] = res["id"]
                estruturas_criadas += 1
        else:
            log(f"Estrutura já existe: {est['name']} (Code: {est['code']})", "ESTRUTURAS")
    
    log(f"Processamento de estruturas concluído. Criadas: {estruturas_criadas}", "ESTRUTURAS")
    return cache_estruturas

def buscar_estrutura_por_codigo(codigo, company_id, cache_estruturas):
    if not codigo:
        return None
    chave = f"{codigo}_{company_id}"
    if chave in cache_estruturas:
        return cache_estruturas[chave]
    if codigo in cache_estruturas:
        return cache_estruturas[codigo]
    return None

def buscar_empresa_por_chave(chave, cache_empresas):
    return cache_empresas.get(chave) if chave else None

# -------------------------- MÓDULO COLABORADORES --------------------------
def buscar_colaboradores_no_banco(ultima_atualizacao=None):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT TOP 1 COLUMN_NAME 
                FROM INFORMATION_SCHEMA.COLUMNS 
                WHERE TABLE_NAME = 'DT_NEW_INT_SATURNO_FACEUM' 
                AND COLUMN_NAME = 'DT_ULTIMA_ATUALIZACAO'
            """)
            tem_coluna_atualizacao = cursor.fetchone() is not None
        except:
            tem_coluna_atualizacao = False
        
        if ultima_atualizacao and tem_coluna_atualizacao:
            query = """
                SELECT NOME, MATRICULA, CPF, PIS, EMAIL, STATUS, DATA_ADMISSAO, 
                       CNPJ, CPF_EMPRESA, COD_ESTRUTURA_ORG
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE CPF IS NOT NULL AND CPF != ''
                    AND DT_ULTIMA_ATUALIZACAO > ?
            """
            cursor.execute(query, ultima_atualizacao)
            log(f"Buscando colaboradores atualizados desde {ultima_atualizacao}", "COLABORADORES")
        else:
            query = """
                SELECT NOME, MATRICULA, CPF, PIS, EMAIL, STATUS, DATA_ADMISSAO, 
                       CNPJ, CPF_EMPRESA, COD_ESTRUTURA_ORG
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE CPF IS NOT NULL AND CPF != ''
            """
            if ultima_atualizacao and not tem_coluna_atualizacao:
                log("Coluna DT_ULTIMA_ATUALIZACAO não encontrada. Buscando todos os colaboradores.", "COLABORADORES")
            cursor.execute(query)
            
        colaboradores = []
        for row in cursor.fetchall():
            colaboradores.append({
                "name": row.NOME.strip() if row.NOME else "NOME NÃO INFORMADO",
                "matricula": str(row.MATRICULA) if row.MATRICULA else "0000",
                "cpf": row.CPF.strip() if row.CPF else None,
                "pis": row.PIS.strip() if row.PIS else None,
                "email": row.EMAIL.strip() if row.EMAIL else None,
                "status": row.STATUS if row.STATUS is not None else 0,
                "admissionDate": row.DATA_ADMISSAO,
                "cnpj": row.CNPJ.strip() if row.CNPJ else None,
                "cpf_empresa": row.CPF_EMPRESA.strip() if row.CPF_EMPRESA else None,
                "cod_estrutura_org": row.COD_ESTRUTURA_ORG.strip() if row.COD_ESTRUTURA_ORG else None
            })
        log(f"Encontrados {len(colaboradores)} colaboradores no banco", "COLABORADORES")
        return colaboradores
    except Exception as e:
        log(f"Erro ao buscar colaboradores: {e}", "COLABORADORES")
        return []
    finally:
        conn.close()

def buscar_cpfs_desligados(ultima_atualizacao=None):
    """Busca CPFs que têm TODOS os registros com STATUS = 0 (desligados)"""
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT TOP 1 COLUMN_NAME 
                FROM INFORMATION_SCHEMA.COLUMNS 
                WHERE TABLE_NAME = 'DT_NEW_INT_SATURNO_FACEUM' 
                AND COLUMN_NAME = 'DT_ULTIMA_ATUALIZACAO'
            """)
            tem_coluna_atualizacao = cursor.fetchone() is not None
        except:
            tem_coluna_atualizacao = False
        
        if ultima_atualizacao and tem_coluna_atualizacao:
            # Buscar desligados que foram atualizados recentemente
            query = """
                SELECT 
                    CPF,
                    MAX(NOME) as NOME,
                    MAX(MATRICULA) as MATRICULA,
                    MAX(PIS) as PIS,
                    MAX(EMAIL) as EMAIL,
                    MAX(DATA_ADMISSAO) as DATA_ADMISSAO,
                    MAX(CNPJ) as CNPJ,
                    MAX(CPF_EMPRESA) as CPF_EMPRESA,
                    MAX(COD_ESTRUTURA_ORG) as COD_ESTRUTURA_ORG
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE CPF IS NOT NULL AND CPF != ''
                    AND DT_ULTIMA_ATUALIZACAO > ?
                GROUP BY CPF
                HAVING MAX(STATUS) = 0
            """
            cursor.execute(query, ultima_atualizacao)
            log(f"Buscando desligados atualizados desde {ultima_atualizacao}", "COLABORADORES")
        else:
            # Buscar todos os desligados
            query = """
                SELECT 
                    CPF,
                    MAX(NOME) as NOME,
                    MAX(MATRICULA) as MATRICULA,
                    MAX(PIS) as PIS,
                    MAX(EMAIL) as EMAIL,
                    MAX(DATA_ADMISSAO) as DATA_ADMISSAO,
                    MAX(CNPJ) as CNPJ,
                    MAX(CPF_EMPRESA) as CPF_EMPRESA,
                    MAX(COD_ESTRUTURA_ORG) as COD_ESTRUTURA_ORG
                FROM DT_NEW_INT_SATURNO_FACEUM
                WHERE CPF IS NOT NULL AND CPF != ''
                GROUP BY CPF
                HAVING MAX(STATUS) = 0
            """
            if ultima_atualizacao and not tem_coluna_atualizacao:
                log("Coluna DT_ULTIMA_ATUALIZACAO não encontrada. Buscando todos os desligados.", "COLABORADORES")
            cursor.execute(query)
        
        desligados = []
        for row in cursor.fetchall():
            desligados.append({
                "cpf": row.CPF.strip() if row.CPF else None,
                "name": row.NOME.strip() if row.NOME else "NOME NÃO INFORMADO",
                "matricula": str(row.MATRICULA) if row.MATRICULA else "0000",
                "pis": row.PIS.strip() if row.PIS else None,
                "email": row.EMAIL.strip() if row.EMAIL else None,
                "admissionDate": row.DATA_ADMISSAO,
                "cnpj": row.CNPJ.strip() if row.CNPJ else None,
                "cpf_empresa": row.CPF_EMPRESA.strip() if row.CPF_EMPRESA else None,
                "cod_estrutura_org": row.COD_ESTRUTURA_ORG.strip() if row.COD_ESTRUTURA_ORG else None
            })
        log(f"Encontrados {len(desligados)} CPFs com todos registros desligados (STATUS=0)", "COLABORADORES")
        return desligados
    except Exception as e:
        log(f"Erro ao buscar desligados: {e}", "COLABORADORES")
        return []
    finally:
        conn.close()

def buscar_todos_cpfs_ativos_banco():
    """Retorna set com todos os CPFs que têm pelo menos 1 registro ativo no banco"""
    conn = conectar_banco()
    if not conn:
        return set()
    try:
        cursor = conn.cursor()
        query = """
            SELECT DISTINCT CPF
            FROM DT_NEW_INT_SATURNO_FACEUM
            WHERE CPF IS NOT NULL 
                AND CPF != ''
                AND STATUS = 1
        """
        cursor.execute(query)
        cpfs = {row.CPF.strip() for row in cursor.fetchall() if row.CPF}
        log(f"Encontrados {len(cpfs)} CPFs com status ativo no banco", "COLABORADORES")
        return cpfs
    except Exception as e:
        log(f"Erro ao buscar CPFs ativos: {e}", "COLABORADORES")
        return set()
    finally:
        conn.close()

def listar_colaboradores_ativos_api():
    """Lista todos colaboradores ativos na API"""
    url = "https://faceum-api.dtfaceum.com/api/colaborador/list"
    params = {"status": 1}  # Status 1 = Ativo
    resp = fazer_requisicao("GET", url, params=params)
    if resp and resp.status_code == 200:
        data = resp.json()
        colaboradores = data.get("colaboradores", []) if "colaboradores" in data else data
        log(f"Encontrados {len(colaboradores)} colaboradores ativos na API", "COLABORADORES")
        return colaboradores
    else:
        log(f"Erro ao listar colaboradores ativos: {resp.status_code if resp else 'no response'}", "COLABORADORES")
        return []

def get_colaborador_por_cpf(cpf):
    url = f'https://faceum-api.dtfaceum.com/api/colaborador/getByCpf?cpf={cpf}'
    resp = fazer_requisicao("GET", url)
    if resp and resp.status_code == 200:
        dados = resp.json()
        if dados and 'colaborador' in dados and dados['colaborador']:
            return dados['colaborador']
        return None
    elif resp and resp.status_code == 404:
        return None
    else:
        log(f"Erro ao buscar colaborador {cpf}: {resp.status_code if resp else 'no response'}", "COLABORADORES")
        return None

def criar_colaborador_api(registro, cpf, company_id, estrutura_id):
    """
    CRIA um novo colaborador usando endpoint /createApi
    """
    email = registro.get("email")
    if not email_valido(email):
        log(f"Email inválido para CPF {cpf}. Criando sem email.", "COLABORADORES")
        email = None
    
    payload = {
        "name": registro['name'],
        "matricula": registro['matricula'],
        "cpf": cpf,
        "pis": registro['pis'],
        "status": 1,
        "email": email,
        "companyId": company_id,
        "organizationalStructureId": estrutura_id,
        "lider": False,
        "funcionario": True,
        "app": False,
        "web": False,
        "appEnabled": False,
        "webEnabled": False,
        "clockMethod": 1,
        "hasCreatePermission": False,
        "jobBindingEnabled": False,
        "thirdPartyCompanyId": None,
        "reminderId": None,
        "observation": "",
        "blockedRegisterType": 0,
        "managementGroupId": None,
        "twin": False,
        "zoneIds": [],
        "zoneGroupIds": [],
        "deviceIuds": [],
        "deviceGroupIds": [],
        "birthday": None,
        "admissionDate": None,
        "inactivationDate": None
    }
    
    url = 'https://faceum-api.dtfaceum.com/api/colaborador/createApi'
    log(f"Criando colaborador via CREATE: CPF={cpf} | Empresa={company_id} | Estrutura={estrutura_id}", "COLABORADORES")
    resp = fazer_requisicao("POST", url, json_payload=payload)
    
    if resp and resp.status_code in (200, 201):
        log(f"[SUCESSO] Colaborador CRIADO via /createApi: CPF={cpf}", "COLABORADORES")
        return resp.json()
    else:
        log(f"[ERRO] Erro ao CRIAR colaborador {cpf}: {resp.status_code if resp else 'no response'} - {resp.text if resp else ''}", "COLABORADORES")
        return None

def atualizar_status_colaborador(cpf, novo_status):
    """Atualiza apenas o status do colaborador (versão simplificada)"""
    payload = {"cpf": cpf, "status": novo_status}
    resp = fazer_requisicao("POST", 'https://faceum-api.dtfaceum.com/api/colaborador/edit', json_payload=payload)
    if resp and resp.status_code in (200, 201):
        acao = "ativado" if novo_status == 1 else "inativado"
        log(f"[SUCESSO] Colaborador {acao}: CPF={cpf}", "COLABORADORES")
        return True
    else:
        log(f"[ERRO] Erro ao atualizar status do colaborador {cpf}: {resp.status_code if resp else 'no response'}", "COLABORADORES")
        return False

def atualizar_colaborador_completo(registro, cpf, novo_status, company_id=None, estrutura_id=None):
    """
    EDITA um colaborador existente usando endpoint /edit
    - Se novo_status = 2 (inativo): envia apenas CPF, status 2 e estrutura
    - Se novo_status = 1 (ativo): envia dados completos
    """
    url = 'https://faceum-api.dtfaceum.com/api/colaborador/edit'
    
    if novo_status == 2:
        # INATIVAÇÃO: Payload simplificado
        payload = {
            "cpf": cpf,
            "status": 2,
            "organizationalStructureId": estrutura_id
        }
        log(f"Editando (INATIVANDO) colaborador via EDIT: CPF={cpf} | Status=2 | Estrutura={estrutura_id}", "COLABORADORES")
    else:
        # ATIVAÇÃO/ATUALIZAÇÃO: Payload completo
        payload = {
            "name": registro['name'],
            "matricula": registro['matricula'],
            "cpf": cpf,
            "pis": registro['pis'],
            "status": novo_status,
            "email": registro.get('email'),
            "companyId": company_id,
            "organizationalStructureId": estrutura_id
        }
        log(f"Editando (ATIVANDO/ATUALIZANDO) colaborador via EDIT: CPF={cpf} | Status={novo_status} | Empresa={company_id} | Estrutura={estrutura_id}", "COLABORADORES")
    
    resp = fazer_requisicao("POST", url, json_payload=payload)
    
    if resp and resp.status_code in (200, 201):
        acao = "INATIVADO via /edit (STATUS=2)" if novo_status == 2 else f"ATIVADO/ATUALIZADO via /edit (STATUS={novo_status})"
        log(f"[SUCESSO] Colaborador {acao}: CPF={cpf}", "COLABORADORES")
        return True
    else:
        log(f"[ERRO] Erro ao EDITAR colaborador {cpf}: {resp.status_code if resp else 'no response'} - {resp.text if resp else ''}", "COLABORADORES")
        return False

def precisa_atualizar_empresa_estrutura(colaborador_api, nova_company_id, nova_estrutura_id):
    company_id_atual = colaborador_api.get('companyId')
    estrutura_id_atual = colaborador_api.get('organizationalStructureId')
    precisa_atualizar = False
    if company_id_atual != nova_company_id:
        log(f"Colaborador mudou de empresa: {company_id_atual} -> {nova_company_id}", "COLABORADORES")
        precisa_atualizar = True
    if estrutura_id_atual != nova_estrutura_id:
        log(f"Colaborador mudou de estrutura: {estrutura_id_atual} -> {nova_estrutura_id}", "COLABORADORES")
        precisa_atualizar = True
    return precisa_atualizar

def processar_colaboradores(cache_empresas, cache_estruturas, ultima_atualizacao=None):
    log("Iniciando processamento de colaboradores...", "COLABORADORES")
    colaboradores_banco = buscar_colaboradores_no_banco(ultima_atualizacao)
    
    # Buscar desligados separadamente
    desligados_banco = buscar_cpfs_desligados(ultima_atualizacao)
    
    if not colaboradores_banco and not desligados_banco and ultima_atualizacao:
        log("Nenhum colaborador ou desligado encontrado com atualização recente", "COLABORADORES")
        return {"criados": 0, "ativados": 0, "inativados": 0, "atualizados": 0}
    
    colaboradores_por_cpf = defaultdict(list)
    for colab in colaboradores_banco:
        if colab['cpf']:
            colaboradores_por_cpf[colab['cpf']].append(colab)
    
    total_criados = total_ativados = total_inativados = total_atualizados = 0
    
    # Processar colaboradores ativos/atualizados
    for cpf, registros in colaboradores_por_cpf.items():
        colaborador_api = get_colaborador_por_cpf(cpf)
        
        # Pegar registros ativos
        registros_ativos = [r for r in registros if r['status'] == 1]
        registro_ativo = max(
            registros_ativos, 
            key=lambda x: x['admissionDate'] or datetime.min
        ) if registros_ativos else None
        
        if not registro_ativo:
            continue  # Pula se não tem registro ativo (será tratado como desligado)
        
        company_id = None
        estrutura_id = None
        empresa_key = registro_ativo.get("cnpj") or registro_ativo.get("cpf_empresa")
        company_id = buscar_empresa_por_chave(empresa_key, cache_empresas)
        cod_estrutura = registro_ativo.get("cod_estrutura_org")
        if cod_estrutura:
            estrutura_id = buscar_estrutura_por_codigo(cod_estrutura, company_id, cache_estruturas)
        
        if not colaborador_api:
            # Colaborador não existe na API - criar
            if criar_colaborador_api(registro_ativo, cpf, company_id, estrutura_id):
                total_criados += 1
        else:
            # Colaborador existe na API
            status_api = int(colaborador_api.get('status', 0))
            
            if status_api != 1:
                # Ativar na API
                if atualizar_colaborador_completo(registro_ativo, cpf, 1, company_id, estrutura_id):
                    total_ativados += 1
            else:
                # Já está ativo, verificar se precisa atualizar empresa/estrutura
                if precisa_atualizar_empresa_estrutura(colaborador_api, company_id, estrutura_id):
                    if atualizar_colaborador_completo(registro_ativo, cpf, 1, company_id, estrutura_id):
                        total_atualizados += 1
                else:
                    log(f"Colaborador ativo sem alterações: CPF={cpf}", "COLABORADORES")
    
    # Processar desligados separadamente
    log(f"Processando {len(desligados_banco)} colaboradores desligados...", "COLABORADORES")
    for desligado in desligados_banco:
        cpf = desligado['cpf']
        if not cpf:
            continue
        
        colaborador_api = get_colaborador_por_cpf(cpf)
        
        if not colaborador_api:
            log(f"Colaborador desligado não existe na API: CPF={cpf}", "COLABORADORES")
            continue
        
        status_api = int(colaborador_api.get('status', 0))
        
        if status_api == 1:
            # Está ativo na API mas deveria estar inativo
            log(f"INATIVANDO colaborador: CPF={cpf} - Todos os registros no banco estão com STATUS=0", "COLABORADORES")
            empresa_key = desligado.get("cnpj") or desligado.get("cpf_empresa")
            company_id_inativo = buscar_empresa_por_chave(empresa_key, cache_empresas)
            cod_estrutura = desligado.get("cod_estrutura_org")
            estrutura_id_inativo = buscar_estrutura_por_codigo(cod_estrutura, company_id_inativo, cache_estruturas)
            
            if atualizar_colaborador_completo(desligado, cpf, 2, company_id_inativo, estrutura_id_inativo):
                total_inativados += 1
            else:
                log(f"Falha ao inativar colaborador: CPF={cpf}", "COLABORADORES")
        elif status_api == 2:
            # Já está inativo, verificar se precisa atualizar empresa/estrutura
            empresa_key = desligado.get("cnpj") or desligado.get("cpf_empresa")
            company_id_inativo = buscar_empresa_por_chave(empresa_key, cache_empresas)
            cod_estrutura = desligado.get("cod_estrutura_org")
            estrutura_id_inativo = buscar_estrutura_por_codigo(cod_estrutura, company_id_inativo, cache_estruturas)
            
            if precisa_atualizar_empresa_estrutura(colaborador_api, company_id_inativo, estrutura_id_inativo):
                if atualizar_colaborador_completo(desligado, cpf, 2, company_id_inativo, estrutura_id_inativo):
                    total_atualizados += 1
            else:
                log(f"Colaborador desligado sem alterações: CPF={cpf}", "COLABORADORES")
    
    log(f"Processamento de colaboradores concluído. Criados: {total_criados}, Ativados: {total_ativados}, Inativados: {total_inativados}, Atualizados: {total_atualizados}", "COLABORADORES")
    return {"criados": total_criados, "ativados": total_ativados, "inativados": total_inativados, "atualizados": total_atualizados}

# -------------------------- MÓDULO AFASTAMENTO --------------------------
def buscar_colaboradores_afastamento():
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT f.DS_NOME_HS_TB_01170,
                   REPLACE(REPLACE(REPLACE(f2.DS_CPF_NUMERO, '.', ''), '-', ''), ',', '') as CPF,
                   af.DS_SITAC_TB_01171,
                   af.CD_HDE_TB_01171,
                   af.CD_HATE_TB_01171,
                   af.CK_INTEGRA_FACEUM,
                   af.DT_CRIC_01171
            FROM HS_TB_01171 AF
            INNER JOIN HS_TB_01175 F2 on F2.FK_ID_TB_01170 = FK_FUNC_TB_01171
            INNER JOIN HS_TB_01170 F on F.PK_ID_HS_TB_01170 = FK_FUNC_TB_01171
            WHERE DS_SITAC_TB_01171 in ('Afastado','Férias')
                AND af.CD_HDE_TB_01171 <> '' 
                AND af.CD_HATE_TB_01171 <> ''
                AND CD_HATE_TB_01171 >= GETDATE()
	            AND CK_EXCL_01170 = '0'
        """
        cursor.execute(query)
        colabs = cursor.fetchall()
        log(f"Encontrados {len(colabs)} registros de afastamento", "AFASTAMENTO")
        return colabs
    except Exception as e:
        log(f"Erro ao buscar colaboradores para afastamento: {e}", "AFASTAMENTO")
        return []
    finally:
        conn.close()

def agrupar_por_cpf_afastamento(colabs):
    hoje = datetime.today().date()
    registros_por_cpf = {}
    for row in colabs:
        cpf = row[1]
        situacao = row[2]
        dt_inicio = row[3]
        dt_fim = row[4]
        dt_cric = row[6]
        registros_por_cpf.setdefault(cpf, []).append({
            "situacao": situacao,
            "dt_inicio": dt_inicio,
            "dt_fim": dt_fim,
            "dt_cric": dt_cric
        })
    cpf_dict = {}
    for cpf, registros in registros_por_cpf.items():
        registros_validos = [r for r in registros if r['dt_fim'].date() > hoje]
        if registros_validos:
            registro = max(registros_validos, key=lambda r: (r['dt_fim'].date(), r['dt_cric']))
            tipo = 1 if registro['situacao'] == "Férias" else 2
            cpf_dict[cpf] = {"tipo": tipo, "dt_inicio": registro['dt_inicio'], "dt_fim": registro['dt_fim']}
        else:
            cpf_dict[cpf] = {"tipo": 0, "dt_inicio": None, "dt_fim": None}
    return cpf_dict

def atualizar_afastamento_colaborador(cpf, tipo, inicio, fim):
    payload = {"cpf": cpf, "blockedRegisterType": tipo}
    if tipo != 0:
        payload["initialBlockedRegister"] = str(inicio).split()[0]
        payload["endBlockedRegister"] = str(fim).split()[0]
    resp = fazer_requisicao("POST", 'https://faceum-api.dtfaceum.com/api/colaborador/edit', json_payload=payload)
    if resp and resp.status_code == 200:
        situacao = {1: "Férias", 2: "Afastado", 0: "Normal"}[tipo]
        log(f"[SUCESSO] Afastamento atualizado: {cpf} ({situacao})", "AFASTAMENTO")
        return True
    else:
        log(f"[ERRO] Erro ao atualizar afastamento {cpf}: {resp.status_code if resp else 'no response'} - {resp.text if resp else ''}", "AFASTAMENTO")
        return False

def executar_afastamento():
    log("Iniciando módulo de AFASTAMENTO", "AFASTAMENTO")
    try:
        colabs = buscar_colaboradores_afastamento()
        cpf_dict = agrupar_por_cpf_afastamento(colabs)
        atualizados = 0
        for cpf, dados in cpf_dict.items():
            if atualizar_afastamento_colaborador(cpf, dados['tipo'], dados['dt_inicio'], dados['dt_fim']):
                atualizados += 1
        log(f"Módulo de AFASTAMENTO concluído. Atualizados: {atualizados}", "AFASTAMENTO")
        return True
    except Exception as e:
        log(f"Erro inesperado no módulo AFASTAMENTO: {e}", "AFASTAMENTO")
        return False

# -------------------------- MÓDULO PRINCIPAL --------------------------
def executar_cadastro(incremental=True):
    log("Iniciando módulo completo de CADASTRO", "CADASTRO")
    ultima_atualizacao = None
    if incremental:
        ultima_atualizacao = datetime.fromisoformat(open(CHECKPOINT_FILE).read().strip()) if os.path.exists(CHECKPOINT_FILE) else datetime(2000,1,1)
        log(f"Modo incremental - processando desde: {ultima_atualizacao}", "CADASTRO")
    else:
        log("Modo completo - processando todos os registros", "CADASTRO")
    
    try:
        cache_empresas = processar_empresas(ultima_atualizacao)
        cache_estruturas = processar_estruturas(cache_empresas, ultima_atualizacao)
        resultado_colaboradores = processar_colaboradores(cache_empresas, cache_estruturas, ultima_atualizacao)
        
        log("=== RESUMO FINAL ===", "CADASTRO")
        log(f"Empresas processadas: {len(cache_empresas)}", "CADASTRO")
        log(f"Estruturas processadas: {len(cache_estruturas)}", "CADASTRO")
        log(f"Colaboradores - Criados: {resultado_colaboradores['criados']}, Ativados: {resultado_colaboradores['ativados']}, Inativados: {resultado_colaboradores['inativados']}, Atualizados: {resultado_colaboradores['atualizados']}", "CADASTRO")
        
        if incremental:
            with open(CHECKPOINT_FILE, 'w') as f:
                f.write(datetime.now().isoformat())
            log(f"Checkpoint salvo: {datetime.now().isoformat()}", "CHECKPOINT")
        
        log("Módulo de CADASTRO finalizado com sucesso", "CADASTRO")
        return True
        
    except Exception as e:
        log(f"Erro inesperado no módulo CADASTRO: {e}", "CADASTRO")
        return False

def main():
    global CONFIG
    parser = argparse.ArgumentParser(description='Integração Saturno x FaceUM')
    parser.add_argument('--completo', action='store_true', help='Executar processamento completo (ignorar checkpoint)')
    parser.add_argument('--rotacao', type=int, help='Número de execuções antes de forçar completo (padrão: 24)')
    args = parser.parse_args()
    
    try:
        CONFIG = carregar_config()
        log("Configuração carregada com sucesso", "PRINCIPAL")
    except Exception as e:
        log(f"Erro ao carregar configuração: {e}", "PRINCIPAL")
        return
    
    global EXECUTIONS_BEFORE_FULL
    if args.rotacao:
        EXECUTIONS_BEFORE_FULL = args.rotacao
        log(f"Rotação configurada para {EXECUTIONS_BEFORE_FULL} execuções", "PRINCIPAL")
    
    # Gerenciar rotação automática de checkpoint
    contador = 0
    if os.path.exists(EXECUTION_COUNTER_FILE):
        with open(EXECUTION_COUNTER_FILE, 'r') as f:
            conteudo = f.read().strip()
            if conteudo.isdigit():
                contador = int(conteudo)
    contador += 1
    log(f"Contador de execuções: {contador}/{EXECUTIONS_BEFORE_FULL}", "ROTACAO")
    if contador >= EXECUTIONS_BEFORE_FULL:
        if os.path.exists(CHECKPOINT_FILE):
            os.remove(CHECKPOINT_FILE)
            log(f"[ROTACAO] Checkpoint removido após {EXECUTIONS_BEFORE_FULL} execuções.", "ROTACAO")
        contador = 0
    with open(EXECUTION_COUNTER_FILE, 'w') as f:
        f.write(str(contador))
    
    modo_forcado_completo = (contador == 0) or args.completo
    log("Iniciando processo de integração...", "PRINCIPAL")
    if modo_forcado_completo:
        log("[MODO COMPLETO FORCADO]", "PRINCIPAL")
    
    resultado_cadastro = executar_cadastro(incremental=not modo_forcado_completo)
    resultado_afastamento = executar_afastamento()
    
    log("=== PROCESSO CONCLUÍDO ===", "PRINCIPAL")
    log(f"Resultado final -> CADASTRO: {'SUCESSO' if resultado_cadastro else 'FALHA'}, AFASTAMENTO: {'SUCESSO' if resultado_afastamento else 'FALHA'}", "PRINCIPAL")
    if resultado_cadastro and resultado_afastamento:
        log("Integração realizada com sucesso!", "PRINCIPAL")
    else:
        log("Integração concluída com erros. Verifique os logs.", "PRINCIPAL")

if __name__ == "__main__":
    main()
