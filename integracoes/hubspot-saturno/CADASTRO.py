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
import time
import json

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

# --- Configurações ---
LOG_FILE               = os.path.join(os.getcwd(), "integracao_colaborador.log")
MAX_LOG_LINES          = 12000
CHECKPOINT_FILE        = os.path.join(os.getcwd(), "ultima_atualizacao.txt")
EXECUTION_COUNTER_FILE = os.path.join(os.getcwd(), "contador_execucoes.txt")
EXECUTIONS_BEFORE_FULL = 10
TOKEN_CACHE_FILE       = os.path.join(os.getcwd(), "token_cache.json")

def sanitize_text(text):
    if not text:
        return ""
    if isinstance(text, bytes):
        try:
            text = text.decode('utf-8', errors='replace')
        except:
            text = text.decode('latin-1', errors='replace')
    return text

def safe_read_log_lines():
    if not os.path.exists(LOG_FILE):
        return []
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            return f.readlines()
    except:
        return []

def log(msg, script="COLABORADOR"):
    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{script}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except:
        pass

def carregar_config():
    cfg = configparser.ConfigParser()
    if not os.path.exists("config.ini"):
        raise Exception("Arquivo config.ini falta!")
    cfg.read("config.ini", encoding="utf-8")
    return {
        "api_username": cfg.get("API", "username"),
        "api_password": cfg.get("API", "password"),
        "db_server":    cfg.get("DATABASE", "server"),
        "db_database":  cfg.get("DATABASE", "database"),
        "db_username":  cfg.get("DATABASE", "username"),
        "db_password":  cfg.get("DATABASE", "password")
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

TOKEN_ATUAL = None
TOKEN_ENVIOS = 0   # apenas para log, não usado para renovação

def testar_token(token):
    """Faz uma requisição simples para verificar se o token é válido."""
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
    """Carrega token do cache e retorna se ainda válido, senão None."""
    if not os.path.exists(TOKEN_CACHE_FILE):
        return None
    try:
        with open(TOKEN_CACHE_FILE, "r", encoding="utf-8") as f:
            dados = json.load(f)
        token = dados.get("token")
        if token and testar_token(token):
            log("Token carregado do cache e validado com sucesso.", "AUTH")
            return token
        else:
            log("Token em cache é inválido ou expirou.", "AUTH")
            return None
    except Exception as e:
        log(f"Erro ao ler cache de token: {e}", "AUTH")
        return None

def salvar_token_no_cache(token):
    """Persiste o token no arquivo de cache."""
    try:
        dados = {
            "token": token,
            "timestamp": datetime.now().isoformat()
        }
        with open(TOKEN_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(dados, f, indent=2)
        log("Token salvo no cache.", "AUTH")
    except Exception as e:
        log(f"Erro ao salvar token no cache: {e}", "AUTH")

def get_token_atual():
    global TOKEN_ATUAL
    if TOKEN_ATUAL is None:
        token_cache = carregar_token_do_cache()
        if token_cache:
            TOKEN_ATUAL = token_cache
            log("Token reutilizado do cache.", "AUTH")
        else:
            log("Token não encontrado no cache ou inválido, obtendo novo...", "AUTH")
            TOKEN_ATUAL = obter_token()
    return TOKEN_ATUAL

def registrar_envio():
    global TOKEN_ENVIOS
    TOKEN_ENVIOS += 1
    log(f"Requisições com token atual: {TOKEN_ENVIOS}", "AUTH")

def obter_token():
    url   = 'https://faceum-api.dtfaceum.com/api/user/login'
    creds = {'username': CONFIG['api_username'], 'password': CONFIG['api_password']}
    log(f"Tentando obter token com usuário: {CONFIG['api_username']}", "AUTH")
    try:
        r = SESSION.post(url, json=creds, timeout=30)
        log(f"Resposta do login - Status: {r.status_code}", "AUTH")
        r.raise_for_status()
        t = r.headers.get('Authorization')
        if not t:
            log("Token não encontrado no header Authorization", "AUTH")
            log(f"Conteúdo da resposta: {r.text}", "AUTH")
            raise Exception("Token não retornado")
        t = t.replace('Bearer ', '')
        log(f"Token obtido com sucesso! Tamanho: {len(t)}", "AUTH")
        salvar_token_no_cache(t)
        return t
    except Exception as e:
        log(f"Falha ao obter token: {e}", "AUTH")
        return None

def email_valido(email):
    if not email:
        return False
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

def fazer_requisicao(method, url, headers=None, json_payload=None, params=None, max_retries=1):
    token = get_token_atual()
    if not token:
        log("ERRO: Token não disponível!", "REQUEST")
        return None

    if headers is None:
        headers = {}
    headers["Authorization"] = f"Bearer {token}"
    headers["Content-Type"]  = "application/json"

    log(f"DEBUG - Header Authorization: Bearer {token[:20]}...", "REQUEST")

    if json_payload:
        log(f"➡️ {method} {url}", "REQUEST")
        log(f"📦 Payload: {json.dumps(json_payload, indent=2, default=str)[:1000]}", "REQUEST")

    for attempt in range(0, max_retries + 1):
        try:
            if method.upper() == "GET":
                resp = SESSION.get(url, headers=headers, params=params, timeout=30)
            else:
                resp = SESSION.post(url, headers=headers, json=json_payload, timeout=30)

            registrar_envio()
            status = resp.status_code
            log(f"Resposta - Status: {status}", "REQUEST")

            try:
                resposta_json = resp.json()
                log(f"📥 RESPOSTA COMPLETA: {json.dumps(resposta_json, indent=2, default=str)}", "REQUEST")
            except:
                log(f"📥 RESPOSTA TEXTO: {resp.text}", "REQUEST")

            if status in (200, 201):
                log(f"✅ {method} {url} - {status}", "REQUEST")
            else:
                log(f"❌ {method} {url} - {status}", "REQUEST")

            if status == 401 and attempt < max_retries:
                log(f"Token 401 - renovando token...", "AUTH")
                new_token = obter_token()
                if not new_token:
                    return resp
                token = new_token
                headers["Authorization"] = f"Bearer {token}"
                continue

            return resp
        except Exception as e:
            log(f"Erro na requisição: {e}", "REQUEST")
            return None
    return resp

# ========================== HELPERS ==========================
def normalizar(valor):
    """Strip e retorna None se vazio."""
    if valor is None:
        return None
    if isinstance(valor, str):
        v = valor.strip()
        return v if v else None
    return valor

def somente_digitos(valor):
    """Remove qualquer caractere não-numérico. Retorna None se vazio."""
    v = normalizar(valor)
    if not v:
        return None
    limpo = re.sub(r'\D', '', v)
    return limpo if limpo else None

def montar_chave_empresa(cnpj, cpf_empresa, cei_empresa):
    """
    Constrói a chave de lookup do cache de empresas usando somente dígitos,
    garantindo consistência independente de pontuação, espaços ou tamanho.
    """
    cnpj_d    = somente_digitos(cnpj)
    cpf_emp_d = somente_digitos(cpf_empresa)
    cei_d     = somente_digitos(cei_empresa)

    if cnpj_d:
        if cei_d:
            return f"CNPJ:{cnpj_d}:CEI:{cei_d}"
        return f"CNPJ:{cnpj_d}"
    elif cpf_emp_d and cei_d:
        return f"CPF:{cpf_emp_d}:CEI:{cei_d}"
    elif cpf_emp_d:
        return f"CPF:{cpf_emp_d}"
    return None

# ========================== EMPRESAS ==========================
def listar_empresas_api():
    url  = "https://faceum-api.dtfaceum.com/api/company/list"
    log(f"Listando empresas da API", "EMPRESAS")
    resp = fazer_requisicao("GET", url)
    if resp and resp.status_code == 200:
        data     = resp.json()
        empresas = data.get("companies", []) if "companies" in data else data
        log(f"✅ {len(empresas)} empresas encontradas na API", "EMPRESAS")
        return empresas
    log(f"❌ Erro ao listar empresas", "EMPRESAS")
    return []

def buscar_empresas_no_banco(dias=None):
    """Busca empresas do banco, filtrando por DATA_ULTIMA_ALTERACAO se dias > 0."""
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT DISTINCT
                NULLIF(LTRIM(RTRIM(CAST(CNPJ             AS VARCHAR(20)))), '') AS CNPJ,
                NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA      AS VARCHAR(20)))), '') AS CPF_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(CEI_EMPRESA      AS VARCHAR(20)))), '') AS CEI_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(DESC_EMPRESA     AS VARCHAR(100)))), '') AS DESC_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(RAZAO_SOCIAL     AS VARCHAR(100)))), '') AS RAZAO_SOCIAL,
                ID_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(ENDERECO_EMPRESA AS VARCHAR(200)))), '') AS ENDERECO_EMPRESA
            FROM DT_NEW_INT_SATURNO_FACEUM
            WHERE (NULLIF(LTRIM(RTRIM(CAST(CNPJ        AS VARCHAR(20)))), '') IS NOT NULL
                OR NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA AS VARCHAR(20)))), '') IS NOT NULL)
        """
        params = []
        if dias and dias > 0:
            query += " AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)

        try:
            cursor.execute(query, params)
        except Exception as e:
            # Se a coluna não existir, tenta sem o filtro
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada. Buscando todas as empresas sem filtro.", "EMPRESAS")
                cursor.execute(query.replace(" AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", ""))
            else:
                raise

        empresas = []
        for r in cursor.fetchall():
            cnpj        = somente_digitos(r.CNPJ)
            cpf_empresa = somente_digitos(r.CPF_EMPRESA)
            cei         = somente_digitos(r.CEI_EMPRESA)
            if not cnpj and not cpf_empresa:
                continue
            empresas.append({
                "cnpj":        cnpj,
                "cpf_empresa": cpf_empresa,
                "cei":         cei,
                "tradeName":   normalizar(r.DESC_EMPRESA)      or "Nome Fantasia",
                "companyName": normalizar(r.RAZAO_SOCIAL)      or "Razão Social",
                "address":     normalizar(r.ENDERECO_EMPRESA)  or "Endereço",
                "id_empresa":  r.ID_EMPRESA
            })
        log(f"✅ {len(empresas)} empresas encontradas no banco (filtro: {dias} dias)", "EMPRESAS")
        return empresas
    except Exception as e:
        log(f"Erro ao buscar empresas: {e}", "EMPRESAS")
        return []
    finally:
        conn.close()

def criar_empresa_api(dados_empresa):
    url         = "https://faceum-api.dtfaceum.com/api/company/create"
    cnpj        = somente_digitos(dados_empresa.get("cnpj"))
    cpf_empresa = somente_digitos(dados_empresa.get("cpf_empresa"))
    cei         = somente_digitos(dados_empresa.get("cei"))

    if not cnpj and not cpf_empresa:
        log(f"❌ Empresa sem CNPJ/CPF: {dados_empresa.get('companyName')}", "EMPRESAS")
        return None
    if cpf_empresa and not cei:
        log(f"❌ Empresa com CPF sem CEI: {dados_empresa.get('companyName')}", "EMPRESAS")
        return None

    payload = {
        "companyName":       dados_empresa.get("companyName", "Razão Social"),
        "tradeName":         dados_empresa.get("tradeName", "Nome Fantasia"),
        "address":           dados_empresa.get("address", "Endereço"),
        "force":             True,
        "managementGroupId": None
    }

    if cnpj:
        payload["cnpj"] = cnpj
        # CNPJ com 11 dígitos é CPF de pessoa física (empresa individual), inclui CEI
        if len(cnpj) == 11 and cei:
            payload["cei"] = cei
    elif cpf_empresa:
        payload["cpf"] = cpf_empresa
        if cei:
            payload["cei"] = cei

    log(f"➡️ Criando empresa: {payload['companyName']}", "EMPRESAS")
    resp = fazer_requisicao("POST", url, json_payload=payload)
    if resp and resp.status_code in (200, 201):
        try:
            response_data = resp.json()
            empresa_id    = response_data.get("id")
            if empresa_id:
                log(f"✅ Empresa criada: {payload['companyName']} - ID: {empresa_id}", "EMPRESAS")
                return response_data
        except:
            pass
    log(f"❌ Falha ao criar empresa: {payload['companyName']}", "EMPRESAS")
    return None

def processar_empresas(dias=None):
    log("="*50, "EMPRESAS")
    log("PROCESSANDO EMPRESAS", "EMPRESAS")
    log("="*50, "EMPRESAS")

    empresas_banco = buscar_empresas_no_banco(dias)
    if not empresas_banco:
        log("Nenhuma empresa encontrada no banco", "EMPRESAS")
        return {}

    empresas_api   = listar_empresas_api()
    cache_empresas = {}

    for emp_api in empresas_api:
        cnpj       = somente_digitos(emp_api.get("cnpj"))
        cpf        = somente_digitos(emp_api.get("cpf"))
        cei        = somente_digitos(emp_api.get("cei")) or ""
        empresa_id = emp_api.get("id")
        if not empresa_id:
            continue
        if cnpj:
            cache_empresas[f"CNPJ:{cnpj}"] = empresa_id
            if cei:
                cache_empresas[f"CNPJ:{cnpj}:CEI:{cei}"] = empresa_id
        elif cpf:
            if cei:
                cache_empresas[f"CPF:{cpf}:CEI:{cei}"] = empresa_id
            else:
                cache_empresas[f"CPF:{cpf}"] = empresa_id

    log(f"Cache inicial: {len(cache_empresas)} empresas da API", "EMPRESAS")

    criadas   = 0
    ignoradas = 0
    erros     = 0

    empresas_com_cpf_sem_cei = [e for e in empresas_banco if e.get("cpf_empresa") and not e.get("cei")]
    empresas_validas         = [e for e in empresas_banco if not (e.get("cpf_empresa") and not e.get("cei"))]

    if empresas_com_cpf_sem_cei:
        log(f"⚠️ {len(empresas_com_cpf_sem_cei)} empresas com CPF sem CEI serão IGNORADAS:", "EMPRESAS")
        for emp in empresas_com_cpf_sem_cei:
            log(f"  - {emp.get('companyName')} | CPF: {emp.get('cpf_empresa')} (sem CEI)", "EMPRESAS")
        ignoradas += len(empresas_com_cpf_sem_cei)

    for emp in empresas_validas:
        cnpj = emp.get("cnpj")
        cpf  = emp.get("cpf_empresa")
        cei  = emp.get("cei") or ""

        encontrada        = False
        empresa_id_existente = None

        if cnpj:
            if cei:
                chave = f"CNPJ:{cnpj}:CEI:{cei}"
                if chave in cache_empresas:
                    empresa_id_existente = cache_empresas[chave]
                    log(f"✓ Empresa já existe: {emp.get('companyName')} - ID: {empresa_id_existente}", "EMPRESAS")
                    encontrada = True
            if not encontrada:
                chave = f"CNPJ:{cnpj}"
                if chave in cache_empresas:
                    empresa_id_existente = cache_empresas[chave]
                    log(f"✓ Empresa já existe (CNPJ): {emp.get('companyName')} - ID: {empresa_id_existente}", "EMPRESAS")
                    encontrada = True
        elif cpf and cei:
            chave = f"CPF:{cpf}:CEI:{cei}"
            if chave in cache_empresas:
                empresa_id_existente = cache_empresas[chave]
                log(f"✓ Empresa já existe: {emp.get('companyName')} - ID: {empresa_id_existente}", "EMPRESAS")
                encontrada = True

        if encontrada:
            if emp.get("id_empresa"):
                cache_empresas[str(emp["id_empresa"])] = empresa_id_existente
            continue

        res = criar_empresa_api(emp)
        if res and res.get("id"):
            empresa_id = res["id"]
            if cnpj:
                cache_empresas[f"CNPJ:{cnpj}"] = empresa_id
                if cei:
                    cache_empresas[f"CNPJ:{cnpj}:CEI:{cei}"] = empresa_id
            elif cpf:
                if cei:
                    cache_empresas[f"CPF:{cpf}:CEI:{cei}"] = empresa_id
                else:
                    cache_empresas[f"CPF:{cpf}"] = empresa_id
            if emp.get("id_empresa"):
                cache_empresas[str(emp["id_empresa"])] = empresa_id
            criadas += 1
        else:
            erros += 1

    log(f"✅ Empresas criadas: {criadas}", "EMPRESAS")
    log(f"⚠️ Empresas ignoradas (CPF sem CEI): {ignoradas}", "EMPRESAS")
    log(f"❌ Erros: {erros}", "EMPRESAS")
    log(f"📊 Total no cache: {len(cache_empresas)}", "EMPRESAS")
    return cache_empresas

# ========================== ESTRUTURAS ==========================
def listar_estruturas_api():
    url  = "https://faceum-api.dtfaceum.com/api/organizationalStructure/list"
    log(f"Listando estruturas da API", "ESTRUTURAS")
    resp = fazer_requisicao("GET", url)
    if resp and resp.status_code == 200:
        data      = resp.json()
        estruturas = data.get("organizationalStructures", []) if "organizationalStructures" in data else data
        log(f"✅ {len(estruturas)} estruturas encontradas na API", "ESTRUTURAS")
        return estruturas
    log(f"❌ Erro ao listar estruturas", "ESTRUTURAS")
    return []

def buscar_estruturas_no_banco(dias=None):
    """Busca estruturas do banco, filtrando por DATA_ULTIMA_ALTERACAO se dias > 0."""
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT DISTINCT
                ID_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(COD_ESTRUTURA_ORG  AS VARCHAR(50)))),  '') AS COD_ESTRUTURA_ORG,
                NULLIF(LTRIM(RTRIM(CAST(DESC_ESTRUTURA_ORG AS VARCHAR(100)))), '') AS DESC_ESTRUTURA_ORG
            FROM DT_NEW_INT_SATURNO_FACEUM
            WHERE NULLIF(LTRIM(RTRIM(CAST(COD_ESTRUTURA_ORG AS VARCHAR(50)))), '') IS NOT NULL
        """
        params = []
        if dias and dias > 0:
            query += " AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)

        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada. Buscando todas as estruturas sem filtro.", "ESTRUTURAS")
                cursor.execute(query.replace(" AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", ""))
            else:
                raise

        estruturas = []
        for r in cursor.fetchall():
            cod  = normalizar(r.COD_ESTRUTURA_ORG)
            desc = normalizar(r.DESC_ESTRUTURA_ORG)
            if not cod:
                continue
            estruturas.append({"companyId": r.ID_EMPRESA, "code": cod, "name": desc or cod})
        log(f"✅ {len(estruturas)} estruturas encontradas no banco (filtro: {dias} dias)", "ESTRUTURAS")
        return estruturas
    except Exception as e:
        log(f"Erro ao buscar estruturas: {e}", "ESTRUTURAS")
        return []
    finally:
        conn.close()

def criar_estrutura_api(dados, cache_empresas):
    company_id = None
    for chave, id_emp in cache_empresas.items():
        if str(dados["companyId"]) in chave:
            company_id = id_emp
            break

    if not company_id:
        log(f"❌ Empresa não encontrada para estrutura {dados['name']}", "ESTRUTURAS")
        return None

    url     = "https://faceum-api.dtfaceum.com/api/organizationalStructure/create"
    payload = {"name": dados["name"], "code": dados["code"], "parentId": None, "companyId": company_id}

    log(f"➡️ Criando estrutura: {dados['name']} (Code: {dados['code']})", "ESTRUTURAS")
    resp = fazer_requisicao("POST", url, json_payload=payload)

    if resp and resp.status_code in (200, 201):
        try:
            estrutura_id = resp.json().get("id")
            if estrutura_id:
                log(f"✅ Estrutura criada: {dados['name']} - ID: {estrutura_id}", "ESTRUTURAS")
                return estrutura_id
        except:
            pass

    if resp and resp.status_code == 409:
        log(f"⚠️ Estrutura já existe: {dados['name']}", "ESTRUTURAS")
        for est in listar_estruturas_api():
            if est.get("code") == dados["code"] and est.get("companyId") == company_id:
                return est.get("id")

    log(f"❌ Falha ao criar estrutura: {dados['name']}", "ESTRUTURAS")
    return None

def processar_estruturas(cache_empresas, dias=None):
    log("="*50, "ESTRUTURAS")
    log("PROCESSANDO ESTRUTURAS", "ESTRUTURAS")
    log("="*50, "ESTRUTURAS")

    estruturas_banco = buscar_estruturas_no_banco(dias)
    if not estruturas_banco:
        log("Nenhuma estrutura encontrada no banco", "ESTRUTURAS")
        return {}

    estruturas_api   = listar_estruturas_api()
    cache_estruturas = {}

    def extrair(est_list, company_id=None):
        for est in est_list:
            codigo = normalizar(est.get("code"))
            if codigo and est.get("id"):
                cache_estruturas[f"{codigo}_{company_id}" if company_id else codigo] = est["id"]
                if est.get("companyId"):
                    cache_estruturas[f"{codigo}_{est['companyId']}"] = est["id"]
            if "children" in est:
                extrair(est["children"], company_id)

    extrair(estruturas_api)
    log(f"Cache inicial: {len(cache_estruturas)} estruturas da API", "ESTRUTURAS")

    criadas = 0
    erros   = 0

    for est in estruturas_banco:
        company_id = None
        for chave, id_emp in cache_empresas.items():
            if str(est["companyId"]) in chave:
                company_id = id_emp
                break

        if not company_id:
            log(f"❌ Empresa ID {est['companyId']} não encontrada para estrutura {est['name']}", "ESTRUTURAS")
            erros += 1
            continue

        chave = f"{est['code']}_{company_id}"
        if chave in cache_estruturas:
            log(f"✓ Estrutura já existe: {est['name']} - ID: {cache_estruturas[chave]}", "ESTRUTURAS")
        else:
            estrutura_id = criar_estrutura_api(est, cache_empresas)
            if estrutura_id:
                cache_estruturas[chave] = estrutura_id
                criadas += 1
            else:
                erros += 1

    log(f"✅ Estruturas criadas: {criadas}", "ESTRUTURAS")
    log(f"❌ Erros: {erros}", "ESTRUTURAS")
    log(f"📊 Total no cache: {len(cache_estruturas)}", "ESTRUTURAS")
    return cache_estruturas

def buscar_estrutura_por_codigo(codigo, company_id, cache_estruturas):
    codigo = normalizar(codigo)
    if not codigo or not company_id:
        return None
    return cache_estruturas.get(f"{codigo}_{company_id}")

def buscar_empresa_por_chave(chave, cache_empresas):
    if not chave:
        return None
    if chave in cache_empresas:
        return cache_empresas[chave]
    # Fallback sem CEI
    if ":CEI:" in chave:
        chave_sem_cei = chave.split(":CEI:")[0]
        if chave_sem_cei in cache_empresas:
            return cache_empresas[chave_sem_cei]
    return None

# ========================== COLABORADORES ==========================
def checar_limite_licenca(acao="criar"):
    if acao in ["inativar", "desligar", "editar", "atualizar"]:
        return True
    url  = "https://faceum-api.dtfaceum.com/api/colaborador/checkCount"
    log(f"Verificando limite de licença para {acao}", "LICENCA")
    resp = fazer_requisicao("GET", url)
    if resp and resp.status_code == 200:
        try:
            data   = resp.json()
            status = data.get("status")
            if status == "limit_not_reached":
                log(f"✅ Licença disponível", "LICENCA")
                return True
            else:
                log(f"❌ Limite de licença atingido", "LICENCA")
                return False
        except:
            pass
    return True

def buscar_colaboradores_no_banco(dias=None):
    """Busca colaboradores da tabela principal, filtrando por DATA_ULTIMA_ALTERACAO se dias > 0."""
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT NULLIF(LTRIM(RTRIM(CAST(NOME              AS VARCHAR(100)))), '') AS NOME,
                   MATRICULA,
                   NULLIF(LTRIM(RTRIM(CAST(CPF               AS VARCHAR(20)))),  '') AS CPF,
                   NULLIF(LTRIM(RTRIM(CAST(PIS               AS VARCHAR(20)))),  '') AS PIS,
                   NULLIF(LTRIM(RTRIM(CAST(EMAIL             AS VARCHAR(200)))), '') AS EMAIL,
                   STATUS,
                   DATA_ADMISSAO,
                   NULLIF(LTRIM(RTRIM(CAST(CNPJ              AS VARCHAR(20)))),  '') AS CNPJ,
                   NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA       AS VARCHAR(20)))),  '') AS CPF_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(CEI_EMPRESA       AS VARCHAR(20)))),  '') AS CEI_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(COD_ESTRUTURA_ORG AS VARCHAR(50)))),  '') AS COD_ESTRUTURA_ORG
            FROM DT_NEW_INT_SATURNO_FACEUM
            WHERE NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') IS NOT NULL
        """
        params = []
        if dias and dias > 0:
            query += " AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)

        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada. Buscando todos os colaboradores sem filtro.", "COLABORADORES")
                cursor.execute(query.replace(" AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", ""))
            else:
                raise

        cols = []
        for row in cursor.fetchall():
            data_admissao = row.DATA_ADMISSAO
            if data_admissao:
                if hasattr(data_admissao, 'strftime'):
                    data_admissao = data_admissao.strftime('%Y-%m-%d')
                elif isinstance(data_admissao, str):
                    if '/' in data_admissao:
                        partes = data_admissao.split('/')
                        if len(partes) == 3:
                            data_admissao = f"{partes[2]}-{partes[1]}-{partes[0]}"
                    if len(data_admissao) > 10:
                        data_admissao = data_admissao[:10]

            cpf = somente_digitos(row.CPF)
            if not cpf:
                continue

            cols.append({
                "name":             normalizar(row.NOME) or f"Colaborador {cpf}",
                "matricula":        str(row.MATRICULA) if row.MATRICULA else "0000",
                "cpf":              cpf,
                "pis":              somente_digitos(row.PIS),
                "email":            normalizar(row.EMAIL),
                "status":           row.STATUS if row.STATUS is not None else 0,
                "admissionDate":    data_admissao,
                "cnpj":             somente_digitos(row.CNPJ),
                "cpf_empresa":      somente_digitos(row.CPF_EMPRESA),
                "cei_empresa":      somente_digitos(row.CEI_EMPRESA),
                "cod_estrutura_org": normalizar(row.COD_ESTRUTURA_ORG)
            })
        log(f"✅ {len(cols)} colaboradores encontrados na tabela principal (filtro: {dias} dias)", "COLABORADORES")
        return cols
    except Exception as e:
        log(f"Erro ao buscar colaboradores: {e}", "COLABORADORES")
        return []
    finally:
        conn.close()

def get_todos_colaboradores_api():
    log("Buscando colaboradores na API...", "COLABORADORES")
    todos  = []
    pagina = 0
    while True:
        params = {
            "paginated":        True,
            "page":             pagina,
            "size":             1000,
            "timezone":         "America/Sao_Paulo",
            "filterIncomplete": False
        }
        log(f"  Buscando página {pagina}...", "COLABORADORES")
        resp = fazer_requisicao("GET", "https://faceum-api.dtfaceum.com/api/colaborador/list", params=params)
        if resp and resp.status_code == 200:
            data  = resp.json()
            lista = data if isinstance(data, list) else data.get('colaboradores', [])
            if not lista:
                break
            todos.extend(lista)
            log(f"  Página {pagina}: +{len(lista)} colaboradores", "COLABORADORES")
            if len(lista) < 1000:
                break
            pagina += 1
        else:
            break
    log(f"✅ Total: {len(todos)} colaboradores na API", "COLABORADORES")
    resultado = {}
    for c in todos:
        cpf_norm = somente_digitos(c.get('cpf'))
        if cpf_norm:
            resultado[cpf_norm] = c
    return resultado

def get_colaborador_por_cpf(cpf):
    """Busca um colaborador específico na API pelo CPF."""
    cpf  = somente_digitos(cpf)
    if not cpf:
        return None
    url  = f'https://faceum-api.dtfaceum.com/api/colaborador/getByCpf?cpf={cpf}'
    resp = fazer_requisicao("GET", url)
    if resp and resp.status_code == 200:
        dados = resp.json()
        if dados and 'colaborador' in dados and dados['colaborador']:
            return dados['colaborador']
        return None
    elif resp and resp.status_code == 404:
        return None
    return None

def criar_colaborador_sem_vinculos(registro, cpf, company_id, estrutura_id):
    if not checar_limite_licenca("criar"):
        log(f"❌ Limite de licença atingido para CPF {cpf}", "COLABORADORES")
        return False

    nome = registro.get('name', f"COL {cpf}")
    if not nome or nome.upper() == "NOME":
        nome = f"Colaborador {cpf}"

    matricula = registro.get('matricula', '0000')
    if not matricula or matricula == "0000":
        matricula = cpf[-6:] if len(cpf) >= 6 else cpf

    admission_date = registro.get('admissionDate')
    if admission_date and isinstance(admission_date, str) and len(admission_date) > 10:
        admission_date = admission_date[:10]

    payload = {
        "name": nome, "matricula": matricula, "cpf": cpf,
        "status": 1, "lider": False, "funcionario": True,
        "app": False, "web": False, "clockMethod": 1
    }
    if company_id is not None:
        payload["companyId"] = company_id
    if admission_date:
        payload["admissionDate"] = admission_date

    log(f"➡️ CRIANDO colaborador NORMAL - CPF: {cpf}", "COLABORADORES")
    log(f"   Payload criação: {json.dumps(payload, indent=2)}", "COLABORADORES")

    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/createApi", json_payload=payload)

    if resp and resp.status_code in (200, 201):
        log(f"✅ Colaborador NORMAL criado: {cpf}", "COLABORADORES")
        edit_payload = {
            "name": nome, "matricula": matricula, "cpf": cpf,
            "status": 1, "lider": False, "funcionario": True,
            "app": False, "web": False, "clockMethod": 1
        }
        if company_id is not None:
            edit_payload["companyId"] = company_id
        if estrutura_id is not None:
            edit_payload["organizationalStructureId"] = estrutura_id
        if admission_date:
            edit_payload["admissionDate"] = admission_date
        if registro.get('email') and email_valido(registro['email']):
            edit_payload["email"] = registro['email']
        if registro.get('pis'):
            edit_payload["pis"] = registro['pis']

        log(f"   Payload edição: {json.dumps(edit_payload, indent=2)}", "COLABORADORES")
        edit_resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", json_payload=edit_payload)
        if edit_resp and edit_resp.status_code in (200, 201):
            log(f"✅ Colaborador NORMAL editado com dados completos: {cpf}", "COLABORADORES")
            return True
        else:
            log(f"❌ Falha ao editar dados completos: {cpf}", "COLABORADORES")
            return False

    elif resp and resp.status_code == 409:
        log(f"⚠️ Colaborador já existe na API: {cpf}", "COLABORADORES")
        return True
    else:
        log(f"❌ Falha ao criar colaborador NORMAL: {cpf}", "COLABORADORES")
        return False

def atualizar_colaborador_sem_vinculos(registro, cpf, company_id, estrutura_id, status=1):
    # Obtém dados atuais do colaborador da API (incluindo web e app)
    colab_api = get_colaborador_por_cpf(cpf)
    if colab_api:
        web_atual = colab_api.get('web', False)
        app_atual = colab_api.get('app', False)
        clock_method = colab_api.get('clockMethod', 1)
    else:
        # Fallback: se tiver email válido, habilita web/app; senão, desabilita
        if email_valido(registro.get('email')):
            web_atual = True
            app_atual = True
            log(f"  Consulta API falhou para {cpf}, mas tem email → web=app=True", "COLABORADORES")
        else:
            web_atual = False
            app_atual = False
            log(f"  Consulta API falhou para {cpf} e sem email → web=app=False", "COLABORADORES")
        clock_method = 1

    # Se for inativação, payload mínimo
    if status == 2:
        payload = {
            "cpf": cpf,
            "status": 2
        }
        acao = "INATIVANDO"
        log(f"➡️ {acao} colaborador (payload mínimo) - CPF: {cpf}", "COLABORADORES")
    else:  # status == 1 (ativação/atualização)
        admission_date = registro.get('admissionDate')
        if admission_date and isinstance(admission_date, str) and len(admission_date) > 10:
            admission_date = admission_date[:10]

        payload = {
            "name": registro.get('name', f"COL {cpf}"),
            "matricula": registro.get('matricula', '0000'),
            "cpf": cpf,
            "status": status,
            "lider": False,
            "funcionario": True,
            "app": app_atual,       # mantém o valor existente
            "web": web_atual,       # mantém o valor existente
            "clockMethod": clock_method
        }
        if company_id is not None:
            payload["companyId"] = company_id
        if estrutura_id is not None:
            payload["organizationalStructureId"] = estrutura_id
        if admission_date:
            payload["admissionDate"] = admission_date
        if registro.get('email') and email_valido(registro['email']):
            payload["email"] = registro['email']
        if registro.get('pis'):
            payload["pis"] = registro['pis']

        acao = "ATUALIZANDO" if status == 1 else "INATIVANDO"
        log(f"➡️ {acao} colaborador - CPF: {cpf}", "COLABORADORES")

    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", json_payload=payload)

    if resp and resp.status_code in (200, 201):
        log(f"✅ Colaborador {'atualizado' if status == 1 else 'inativado'}: {cpf}", "COLABORADORES")
        return True
    else:
        log(f"❌ Falha ao {'atualizar' if status == 1 else 'inativar'} colaborador: {cpf}", "COLABORADORES")
        return False

def precisa_atualizar_empresa_estrutura(colaborador_api, nova_company_id, nova_estrutura_id):
    if nova_company_id is not None and colaborador_api.get('companyId') != nova_company_id:
        log(f"  Empresa mudou: {colaborador_api.get('companyId')} -> {nova_company_id}", "COLABORADORES")
        return True
    if nova_estrutura_id is not None and colaborador_api.get('organizationalStructureId') != nova_estrutura_id:
        log(f"  Estrutura mudou: {colaborador_api.get('organizationalStructureId')} -> {nova_estrutura_id}", "COLABORADORES")
        return True
    return False

# ========================== DUPLO VÍNCULO ==========================
def verificar_views_existem():
    conn = conectar_banco()
    if not conn:
        return False, False
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT OBJECT_ID('dbo.DT_INT_CARGOS_PIS_DUPLOV')")
        row = cursor.fetchone()
        v1  = row[0] is not None if row else False
        cursor.execute("SELECT OBJECT_ID('dbo.DT_INTEGRA_SATURNO_FACEUM_DUPLOVINCULO')")
        row = cursor.fetchone()
        v2  = row[0] is not None if row else False
        return v1, v2
    except Exception as e:
        log(f"Erro ao verificar views: {e}", "COLABORADORES")
        return False, False
    finally:
        conn.close()

def buscar_todos_colaboradores_com_vinculos(view_cadastro_existe=False, dias=None):
    """
    Busca todos os colaboradores com duplo vínculo a partir da view principal.
    Tenta filtrar por DATA_ULTIMA_ALTERACAO se a view tiver a coluna.
    """
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT NULLIF(LTRIM(RTRIM(CAST(CPF              AS VARCHAR(20)))),  '') AS CPF,
                   MATRICULA,
                   NULLIF(LTRIM(RTRIM(CAST(COD_CARGO        AS VARCHAR(20)))),  '') AS COD_CARGO,
                   NULLIF(LTRIM(RTRIM(CAST(DESC_CARGO       AS VARCHAR(100)))), '') AS DESC_CARGO,
                   NULLIF(LTRIM(RTRIM(CAST(PIS              AS VARCHAR(20)))),  '') AS PIS,
                   NULLIF(LTRIM(RTRIM(CAST(CNPJ_EMPRESA     AS VARCHAR(20)))),  '') AS CNPJ_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA      AS VARCHAR(20)))),  '') AS CPF_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(CEI_EMPRESA      AS VARCHAR(20)))),  '') AS CEI_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(COD_EMPRESA      AS VARCHAR(20)))),  '') AS COD_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(DESC_EMPRESA     AS VARCHAR(100)))), '') AS DESC_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(RAZAO_SOCIAL     AS VARCHAR(100)))), '') AS RAZAO_SOCIAL,
                   NULLIF(LTRIM(RTRIM(CAST(ENDERECO_EMPRESA AS VARCHAR(200)))), '') AS ENDERECO_EMPRESA,
                   VINCULO
            FROM DT_INT_CARGOS_PIS_DUPLOV
            WHERE NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') IS NOT NULL
        """
        params = []
        if dias and dias > 0:
            query += " AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)

        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada na view. Buscando todos os vínculos sem filtro.", "COLABORADORES")
                cursor.execute(query.replace(" AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", ""))
            else:
                raise

        cols_por_cpf   = {}
        total_vinculos = 0

        for row in cursor.fetchall():
            cpf = somente_digitos(row.CPF)
            if not cpf:
                continue

            if cpf not in cols_por_cpf:
                # Tenta obter nome da tabela principal (fallback)
                nome_colaborador = f"COLABORADOR {cpf}"
                try:
                    cursor_nome = conn.cursor()
                    cursor_nome.execute("""
                        SELECT TOP 1 NULLIF(LTRIM(RTRIM(CAST(NOME AS VARCHAR(100)))), '') AS NOME
                        FROM DT_NEW_INT_SATURNO_FACEUM
                        WHERE NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') = ?
                          AND NULLIF(LTRIM(RTRIM(CAST(NOME AS VARCHAR(100)))), '') IS NOT NULL
                    """, cpf)
                    row_nome = cursor_nome.fetchone()
                    if row_nome and row_nome[0]:
                        nome_colaborador = normalizar(row_nome[0])
                    cursor_nome.close()
                except Exception as e:
                    log(f"Erro ao buscar nome na tabela principal para CPF {cpf}: {e}", "COLABORADORES")

                col = {
                    "cpf":             cpf,
                    "name":            nome_colaborador,
                    "matricula":       str(row.MATRICULA) if row.MATRICULA else "0000",
                    "pis":             somente_digitos(row.PIS),
                    "email":           None,
                    "admissionDate":   None,
                    "cnpj":            somente_digitos(row.CNPJ_EMPRESA),
                    "cpf_empresa":     somente_digitos(row.CPF_EMPRESA),
                    "cei_empresa":     somente_digitos(row.CEI_EMPRESA),
                    "cod_estrutura_org": None,
                    "status":          1,
                    "jobBindings":     []
                }

                if view_cadastro_existe:
                    try:
                        cursor2 = conn.cursor()
                        cursor2.execute("""
                            SELECT NULLIF(LTRIM(RTRIM(CAST(NOME AS VARCHAR(100)))), '') AS NOME,
                                   MATRICULA,
                                   NULLIF(LTRIM(RTRIM(CAST(PIS  AS VARCHAR(20)))),  '') AS PIS
                            FROM DT_INTEGRA_SATURNO_FACEUM_DUPLOVINCULO
                            WHERE NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') = ?
                        """, cpf)
                        cad = cursor2.fetchone()
                        if cad:
                            nome_cad = normalizar(cad.NOME)
                            if nome_cad:
                                col["name"] = nome_cad
                            if cad.MATRICULA:
                                col["matricula"] = str(cad.MATRICULA)
                            pis_cad = somente_digitos(cad.PIS)
                            if pis_cad:
                                col["pis"] = pis_cad
                        cursor2.close()
                    except Exception as e:
                        log(f"Erro ao buscar cadastro para CPF {cpf}: {e}", "COLABORADORES")

                cols_por_cpf[cpf] = col

            # --- DEFINIÇÃO DA FUNÇÃO (CARGO) PARA O VÍNCULO ---
            funcao = normalizar(row.DESC_CARGO)
            if not funcao:
                cod_cargo = row.COD_CARGO
                if cod_cargo:
                    try:
                        cursor3 = conn.cursor()
                        cursor3.execute("""
                            SELECT DS_DESC_01160 
                            FROM HS_TB_01160 
                            WHERE PK_ID_01160 = ?
                        """, cod_cargo)
                        cargo_row = cursor3.fetchone()
                        if cargo_row and cargo_row[0]:
                            funcao = normalizar(cargo_row[0])
                        cursor3.close()
                    except Exception as e:
                        log(f"Erro ao buscar cargo na HS_TB_01160 para CPF {cpf}: {e}", "COLABORADORES")

            if not funcao:
                funcao = normalizar(row.COD_CARGO)  # fallback para o código
            if not funcao:
                funcao = "FUNÇÃO"
                log(f"⚠️ CPF {cpf} vínculo {row.VINCULO} sem cargo definido, usando 'FUNÇÃO'", "COLABORADORES")

            cols_por_cpf[cpf]["jobBindings"].append({
                "colaboradorCpf": cpf,
                "companyId":      None,  # será preenchido depois com base no cache
                "bindingNumber":  0,     # será redefinido na criação/atualização
                "visible":        True,
                "function":       funcao,
                "isDeletable":    False,
                "vinculo":        row.VINCULO
            })
            total_vinculos += 1

        log(f"📊 {len(cols_por_cpf)} colaboradores com {total_vinculos} vínculos encontrados na view DV (filtro: {dias} dias)", "COLABORADORES")
        return list(cols_por_cpf.values())
    except Exception as e:
        log(f"Erro ao buscar vínculos: {e}", "COLABORADORES")
        return []
    finally:
        conn.close()

def get_vinculos_atuais_colaborador(cpf_principal):
    colaborador = get_colaborador_por_cpf(cpf_principal)
    if colaborador:
        return colaborador.get('jobBindings', [])
    return []

def comparar_vinculos(vinculos_api, vinculos_novos):
    vinculos_api_dict = {f"{v.get('bindingNumber')}_{v.get('colaboradorCpf')}": v for v in vinculos_api}

    vinculos_novos_dict = {}
    for i, v in enumerate(vinculos_novos, 1):
        chave = f"{i}_{v.get('colaboradorCpf')}"
        vinculos_novos_dict[chave] = {
            "colaboradorCpf": v.get('colaboradorCpf'),
            "bindingNumber":  i,
            "visible":        True,
            "function":       v.get('function', 'FUNÇÃO'),
            "isDeletable":    False
        }

    cpfs_api   = {v.get('colaboradorCpf') for v in vinculos_api_dict.values()}
    cpfs_novos = {v.get('colaboradorCpf') for v in vinculos_novos_dict.values()}

    vinculos_para_remover  = [v for v in vinculos_api_dict.values()  if v.get('colaboradorCpf') not in cpfs_novos]
    vinculos_para_adicionar = [v for v in vinculos_novos_dict.values() if v.get('colaboradorCpf') not in cpfs_api]
    vinculos_para_manter   = [v for v in vinculos_api_dict.values()  if v.get('colaboradorCpf') in cpfs_novos]

    return vinculos_para_adicionar, vinculos_para_remover, vinculos_para_manter

def atualizar_colaborador_com_vinculos(registro, cpf_principal, company_id, estrutura_id, vinculos_novos):
    log(f"Iniciando atualização de vínculos para CPF: {cpf_principal}", "COLABORADORES")

    # Obtém dados atuais do colaborador da API (incluindo web e app)
    colab_api = get_colaborador_por_cpf(cpf_principal)
    if colab_api:
        web_atual = colab_api.get('web', False)
        app_atual = colab_api.get('app', False)
        clock_method = colab_api.get('clockMethod', 1)
    else:
        if email_valido(registro.get('email')):
            web_atual = True
            app_atual = True
            log(f"  Consulta API falhou para {cpf_principal}, mas tem email → web=app=True", "COLABORADORES")
        else:
            web_atual = False
            app_atual = False
            log(f"  Consulta API falhou para {cpf_principal} e sem email → web=app=False", "COLABORADORES")
        clock_method = 1

    vinculos_atuais = get_vinculos_atuais_colaborador(cpf_principal) or []
    vinculos_adicionar, vinculos_remover, vinculos_manter = comparar_vinculos(vinculos_atuais, vinculos_novos)

    if not vinculos_adicionar and not vinculos_remover:
        log(f"  Nenhuma alteração nos vínculos", "COLABORADORES")
        return True

    log(f"  Atuais: {len(vinculos_atuais)} | Novos: {len(vinculos_novos)} | +{len(vinculos_adicionar)} -{len(vinculos_remover)}", "COLABORADORES")

    todos_vinculos = list(vinculos_manter)
    next_binding = len(todos_vinculos) + 1
    for v in vinculos_adicionar:
        v['bindingNumber'] = next_binding
        todos_vinculos.append(v)
        next_binding += 1

    matricula = vinculos_novos[0].get('matricula', '0000') if vinculos_novos else registro.get('matricula', '0000')

    payload = {
        "name": registro.get('name', 'NOME NÃO INFORMADO'),
        "matricula": matricula,
        "cpf": cpf_principal,
        "status": 1,
        "lider": False,
        "funcionario": True,
        "app": app_atual,               # mantém o valor existente
        "web": web_atual,               # mantém o valor existente
        "clockMethod": clock_method,
        "jobBindingEnabled": True,
        "jobBindings": todos_vinculos
    }
    if company_id is not None:
        payload["companyId"] = company_id
    if estrutura_id is not None:
        payload["organizationalStructureId"] = estrutura_id
    if registro.get('admissionDate'):
        payload["admissionDate"] = registro['admissionDate']
    if registro.get('pis'):
        payload["pis"] = registro['pis']

    resp = fazer_requisicao("POST", 'https://faceum-api.dtfaceum.com/api/colaborador/edit', json_payload=payload)
    if resp and resp.status_code in (200, 201):
        log(f"  ✅ Vínculos atualizados", "COLABORADORES")
        return True
    else:
        log(f"  ❌ Falha ao atualizar vínculos", "COLABORADORES")
        return False

def criar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
    if not checar_limite_licenca("criar"):
        return False

    nome           = registro.get('name', f"COL {cpf}")
    matricula      = registro.get('matricula', '0000')
    admission_date = registro.get('admissionDate')

    payload = {
        "name": nome, "matricula": matricula, "cpf": cpf,
        "status": 1, "lider": False, "funcionario": True,
        "app": False, "web": False, "clockMethod": 1
    }
    if company_id is not None:
        payload["companyId"] = company_id
    if admission_date:
        payload["admissionDate"] = admission_date

    log(f"➡️ CRIANDO colaborador DV (mínimo) - CPF: {cpf}", "COLABORADORES")
    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/createApi", json_payload=payload)

    if resp and resp.status_code in (200, 201):
        log(f"✅ Colaborador DV criado: {cpf}", "COLABORADORES")

        job_bindings = []
        for i, v in enumerate(vinculos, 1):
            binding = {
                "colaboradorCpf": cpf, "bindingNumber": i,
                "visible": True,
                "function": v.get('function', v.get('funcao', 'FUNÇÃO')),
                "isDeletable": False
            }
            if company_id is not None:
                binding["companyId"] = company_id
            job_bindings.append(binding)

        edit_payload = {
            "name": nome, "matricula": matricula, "cpf": cpf,
            "status": 1, "lider": False, "funcionario": True,
            "app": False, "web": False, "clockMethod": 1,
            "jobBindingEnabled": True, "jobBindings": job_bindings
        }
        if company_id is not None:
            edit_payload["companyId"] = company_id
        if estrutura_id is not None:
            edit_payload["organizationalStructureId"] = estrutura_id
        if admission_date:
            edit_payload["admissionDate"] = admission_date
        if registro.get('pis'):
            edit_payload["pis"] = registro['pis']

        edit_resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", json_payload=edit_payload)
        if edit_resp and edit_resp.status_code in (200, 201):
            log(f"✅ Colaborador DV editado com vínculos: {cpf}", "COLABORADORES")
            return True
        else:
            log(f"❌ Falha ao editar vínculos do DV: {cpf}", "COLABORADORES")
            return False

    elif resp and resp.status_code == 409:
        log(f"⚠️ Colaborador DV já existe: {cpf}", "COLABORADORES")
        return True
    else:
        log(f"❌ Falha ao criar colaborador DV: {cpf}", "COLABORADORES")
        return False

def atualizar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
    # Obtém dados atuais do colaborador da API (incluindo web e app)
    colab_api = get_colaborador_por_cpf(cpf)
    if colab_api:
        web_atual = colab_api.get('web', False)
        app_atual = colab_api.get('app', False)
        clock_method = colab_api.get('clockMethod', 1)
    else:
        if email_valido(registro.get('email')):
            web_atual = True
            app_atual = True
            log(f"  Consulta API falhou para {cpf}, mas tem email → web=app=True", "COLABORADORES")
        else:
            web_atual = False
            app_atual = False
            log(f"  Consulta API falhou para {cpf} e sem email → web=app=False", "COLABORADORES")
        clock_method = 1

    job_bindings = []
    for i, v in enumerate(vinculos, 1):
        binding = {
            "colaboradorCpf": cpf,
            "bindingNumber": i,
            "visible": True,
            "function": v.get('function', v.get('funcao', 'FUNÇÃO')),
            "isDeletable": False
        }
        if company_id is not None:
            binding["companyId"] = company_id
        job_bindings.append(binding)

    payload = {
        "name": registro.get('name', f"COL {cpf}"),
        "matricula": registro.get('matricula', '0000'),
        "cpf": cpf,
        "status": 1,
        "lider": False,
        "funcionario": True,
        "app": app_atual,               # mantém o valor existente
        "web": web_atual,               # mantém o valor existente
        "clockMethod": clock_method,
        "jobBindingEnabled": True,
        "jobBindings": job_bindings
    }
    if company_id is not None:
        payload["companyId"] = company_id
    if estrutura_id is not None:
        payload["organizationalStructureId"] = estrutura_id
    if registro.get('admissionDate'):
        payload["admissionDate"] = registro['admissionDate']
    if registro.get('pis'):
        payload["pis"] = registro['pis']

    log(f"➡️ ATUALIZANDO colaborador DV - CPF: {cpf} - {len(job_bindings)} vínculos", "COLABORADORES")
    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        log(f"✅ Colaborador DV atualizado: {cpf}", "COLABORADORES")
        return True
    else:
        log(f"❌ Falha ao atualizar colaborador DV: {cpf}", "COLABORADORES")
        return False

# ========================== INATIVAR DESLIGADOS ==========================
def buscar_cpfs_desligados(dias=None):
    """
    Busca CPFs que não possuem nenhum registro ativo (STATUS=1).
    Tenta filtrar por DATA_ULTIMA_ALTERACAO se a coluna existir.
    """
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        # Subconsulta com filtro opcional
        subquery = """
            SELECT
                NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') AS CPF,
                MAX(NULLIF(LTRIM(RTRIM(CAST(NOME AS VARCHAR(100)))), '')) AS NOME,
                MAX(MATRICULA) AS MATRICULA,
                MAX(NULLIF(LTRIM(RTRIM(CAST(PIS AS VARCHAR(20)))), '')) AS PIS,
                MAX(NULLIF(LTRIM(RTRIM(CAST(EMAIL AS VARCHAR(200)))), '')) AS EMAIL,
                MAX(DATA_ADMISSAO) AS DATA_ADMISSAO,
                MAX(NULLIF(LTRIM(RTRIM(CAST(CNPJ AS VARCHAR(20)))), '')) AS CNPJ,
                MAX(NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA AS VARCHAR(20)))), '')) AS CPF_EMPRESA,
                MAX(NULLIF(LTRIM(RTRIM(CAST(CEI_EMPRESA AS VARCHAR(20)))), '')) AS CEI_EMPRESA,
                MAX(NULLIF(LTRIM(RTRIM(CAST(COD_ESTRUTURA_ORG AS VARCHAR(50)))), '')) AS COD_ESTRUTURA_ORG,
                MAX(CASE WHEN STATUS = 1 THEN 1 ELSE 0 END) AS TEM_ATIVO
            FROM DT_NEW_INT_SATURNO_FACEUM
            WHERE NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') IS NOT NULL
        """
        params = []
        if dias and dias > 0:
            subquery += " AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)

        subquery += " GROUP BY NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '')"

        query = f"""
            SELECT CPF, NOME, MATRICULA, PIS, EMAIL, DATA_ADMISSAO,
                   CNPJ, CPF_EMPRESA, CEI_EMPRESA, COD_ESTRUTURA_ORG
            FROM ({subquery}) AS CPF_STATUS
            WHERE TEM_ATIVO = 0
        """

        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada. Buscando todos os desligados sem filtro.", "INATIVAÇÃO")
                # Executa sem o filtro
                query_sem_filtro = query.replace(" AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", "")
                cursor.execute(query_sem_filtro)
            else:
                raise

        desligados = []
        for row in cursor.fetchall():
            cpf = somente_digitos(row.CPF)
            if not cpf:
                continue
            desligados.append({
                "cpf":             cpf,
                "name":            normalizar(row.NOME) or "NOME NÃO INFORMADO",
                "matricula":       str(row.MATRICULA) if row.MATRICULA else "0000",
                "pis":             somente_digitos(row.PIS),
                "email":           normalizar(row.EMAIL),
                "admissionDate":   row.DATA_ADMISSAO,
                "cnpj":            somente_digitos(row.CNPJ),
                "cpf_empresa":     somente_digitos(row.CPF_EMPRESA),
                "cei_empresa":     somente_digitos(row.CEI_EMPRESA),
                "cod_estrutura_org": normalizar(row.COD_ESTRUTURA_ORG)
            })
        log(f"📊 {len(desligados)} CPFs desligados encontrados (filtro: {dias} dias)", "INATIVAÇÃO")
        return desligados
    except Exception as e:
        log(f"Erro ao buscar desligados: {e}", "INATIVAÇÃO")
        return []
    finally:
        conn.close()

def inativar_desligados(cache_empresas, cache_estruturas, dias=None):
    log("="*50, "INATIVAÇÃO")
    log("INATIVANDO DESLIGADOS", "INATIVAÇÃO")
    log("="*50, "INATIVAÇÃO")

    desligados      = buscar_cpfs_desligados(dias)
    inativados      = 0
    erros           = 0
    nao_encontrados = 0
    ja_inativos     = 0

    for d in desligados:
        cpf = d['cpf']

        colaborador_api = get_colaborador_por_cpf(cpf)
        if not colaborador_api:
            log(f"  Colaborador {cpf} não encontrado na API", "INATIVAÇÃO")
            nao_encontrados += 1
            continue

        if colaborador_api.get('status') == 2:
            log(f"  Colaborador {cpf} já está inativo na API", "INATIVAÇÃO")
            ja_inativos += 1
            continue

        chave_empresa = montar_chave_empresa(d.get("cnpj"), d.get("cpf_empresa"), d.get("cei_empresa"))
        company_id    = buscar_empresa_por_chave(chave_empresa, cache_empresas)
        estrutura_id  = None
        if company_id and d.get("cod_estrutura_org"):
            estrutura_id = buscar_estrutura_por_codigo(d["cod_estrutura_org"], company_id, cache_estruturas)

        if atualizar_colaborador_sem_vinculos(d, cpf, company_id, estrutura_id, status=2):
            inativados += 1
        else:
            erros += 1

    log(f"✅ Inativados agora: {inativados}", "INATIVAÇÃO")
    log(f"✅ Já estavam inativos: {ja_inativos}", "INATIVAÇÃO")
    log(f"❌ Erros: {erros}", "INATIVAÇÃO")
    log(f"⚠️ Não encontrados na API: {nao_encontrados}", "INATIVAÇÃO")

# ========================== AFASTAMENTO ==========================
def buscar_afastamento(dias=None):
    """
    Busca afastamentos e férias ATIVOS no banco.
    Regras:
    - CK_EXCL_01171 <> 1 (não excluído)
    - Data fim >= data atual (ainda vigente)
    Tenta filtrar por DATA_ULTIMA_ALTERACAO se a coluna existir.
    """
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT REPLACE(REPLACE(REPLACE(f2.DS_CPF_NUMERO, '.', ''), '-', ''), ',', '') AS CPF,
                   af.DS_SITAC_TB_01171, 
                   af.CD_HDE_TB_01171,      -- Data início
                   af.CD_HATE_TB_01171      -- Data fim
            FROM HS_TB_01171 AF
            INNER JOIN HS_TB_01175 F2 ON F2.FK_ID_TB_01170 = FK_FUNC_TB_01171
            WHERE DS_SITAC_TB_01171 IN ('Afastado','Férias')
              AND af.CD_HATE_TB_01171 >= GETDATE()  -- Ainda vigente
              AND af.CK_EXCL_01171 <> 1              -- NÃO excluído (0 ou NULL)
        """
        params = []
        if dias and dias > 0:
            query += " AND af.DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)

        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada na tabela de afastamentos. Buscando todos sem filtro.", "AFASTAMENTO")
                cursor.execute(query.replace(" AND af.DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", ""))
            else:
                raise

        rows = cursor.fetchall()
        log(f"📊 {len(rows)} registros de afastamento ATIVOS encontrados no banco (filtro: {dias} dias)", "AFASTAMENTO")
        return rows
    except Exception as e:
        log(f"Erro ao buscar afastamentos: {e}", "AFASTAMENTO")
        return []
    finally:
        conn.close()

def buscar_colaboradores_com_bloqueio_api():
    """Busca todos os colaboradores que têm bloqueio ativo na API"""
    log("Buscando colaboradores com bloqueio na API...", "AFASTAMENTO")
    
    todos_com_bloqueio = {}
    pagina = 0
    
    while True:
        params = {
            "paginated": True,
            "page": pagina,
            "size": 1000,
            "timezone": "America/Sao_Paulo",
            "filterIncomplete": False
        }
        
        resp = fazer_requisicao("GET", "https://faceum-api.dtfaceum.com/api/colaborador/list", params=params)
        
        if resp and resp.status_code == 200:
            data = resp.json()
            lista = data if isinstance(data, list) else data.get('colaboradores', [])
            
            if not lista:
                break
                
            # Filtra apenas quem tem bloqueio ativo (tipo diferente de 0 e null)
            for colab in lista:
                tipo_bloqueio = colab.get('blockedRegisterType')
                if tipo_bloqueio not in (None, 0):
                    cpf = somente_digitos(colab.get('cpf'))
                    if cpf:
                        todos_com_bloqueio[cpf] = {
                            'tipo': tipo_bloqueio,
                            'inicio': colab.get('initialBlockedRegister'),
                            'fim': colab.get('endBlockedRegister')
                        }
                        log(f"  API: CPF {cpf} tem bloqueio tipo {tipo_bloqueio}", "AFASTAMENTO")
            
            if len(lista) < 1000:
                break
            pagina += 1
        else:
            break
    
    log(f"✅ Total: {len(todos_com_bloqueio)} colaboradores com bloqueio na API", "AFASTAMENTO")
    return todos_com_bloqueio

def executar_afastamento(dias=None):
    """
    Sincroniza bloqueios de afastamento/férias entre banco e API.
    Regras:
    - Se tem bloqueio no banco ATIVO (não excluído E vigente) → Cria/Atualiza na API
    - Se NÃO tem bloqueio no banco mas tem na API → REMOVE da API
    - O banco mantém todo histórico, apenas a API é sincronizada
    """
    log("="*50, "AFASTAMENTO")
    log("PROCESSANDO AFASTAMENTOS", "AFASTAMENTO")
    log("="*50, "AFASTAMENTO")

    try:
        hoje = datetime.now().date()
        
        # 1. Busca bloqueios ATIVOS do banco (não excluídos E ainda vigentes)
        rows = buscar_afastamento(dias)
        
        # Mapeia CPFs com bloqueios ATIVOS no banco
        bloqueios_ativos_banco = {}
        for r in rows:
            cpf = normalizar(r[0])
            if cpf:
                dt_fim = r[3].date() if hasattr(r[3], 'date') else r[3]
                if dt_fim > hoje:  # Reforça o filtro de data fim (redundante, mas seguro)
                    bloqueios_ativos_banco[cpf] = {
                        "situacao": r[1], 
                        "dt_inicio": r[2], 
                        "dt_fim": r[3],
                        "tipo": 1 if r[1] == "Férias" else 2
                    }
        
        log(f"📊 {len(bloqueios_ativos_banco)} CPFs com bloqueios ATIVOS no banco", "AFASTAMENTO")
        
        # 2. Busca TODOS os colaboradores com bloqueio na API
        colaboradores_com_bloqueio = buscar_colaboradores_com_bloqueio_api()
        
        # 3. REMOVE da API os bloqueios que NÃO estão mais ativos no banco
        #    (ou porque foram excluídos, ou porque já terminaram)
        removidos = 0
        for cpf, bloqueio_api in colaboradores_com_bloqueio.items():
            if cpf not in bloqueios_ativos_banco:
                # Bloqueio existe na API mas NÃO está ativo no banco → REMOVER DA API
                log(f"➡️ Removendo bloqueio da API para CPF {cpf} (não está mais ativo no banco)", "AFASTAMENTO")
                
                payload_remocao = {
                    "cpf": cpf,
                    "blockedRegisterType": 0,  # 0 = sem bloqueio
                    "initialBlockedRegister": None,
                    "endBlockedRegister": None
                }
                
                resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", 
                                       json_payload=payload_remocao)
                
                if resp and resp.status_code == 200:
                    removidos += 1
                    log(f"✅ Bloqueio REMOVIDO da API: {cpf}", "AFASTAMENTO")
                else:
                    log(f"❌ Falha ao remover bloqueio da API: {cpf}", "AFASTAMENTO")
        
        # 4. ATUALIZA/CRIA na API os bloqueios que estão ativos no banco
        atualizados = 0
        erros = 0
        
        for cpf, dados in bloqueios_ativos_banco.items():
            # Formata datas
            dt_inicio = str(dados['dt_inicio']).split()[0] if dados['dt_inicio'] else None
            dt_fim = str(dados['dt_fim']).split()[0] if dados['dt_fim'] else None
            
            payload = {
                "cpf": cpf,
                "blockedRegisterType": dados['tipo'],
                "initialBlockedRegister": dt_inicio,
                "endBlockedRegister": dt_fim
            }
            
            log(f"➡️ Atualizando/criando bloqueio na API - CPF: {cpf} - Tipo: {dados['situacao']}", "AFASTAMENTO")
            resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", 
                                   json_payload=payload)
            
            if resp and resp.status_code == 200:
                atualizados += 1
                log(f"✅ Bloqueio atualizado na API: {cpf}", "AFASTAMENTO")
            else:
                erros += 1
                log(f"❌ Falha ao atualizar bloqueio na API: {cpf}", "AFASTAMENTO")
        
        # 5. RESUMO
        log("="*40, "AFASTAMENTO")
        log("📊 RESUMO DE AFASTAMENTOS", "AFASTAMENTO")
        log(f"✅ Bloqueios REMOVIDOS da API (expirados/excluídos): {removidos}", "AFASTAMENTO")
        log(f"✅ Bloqueios ATUALIZADOS/CRIADOS na API: {atualizados}", "AFASTAMENTO")
        log(f"❌ Erros: {erros}", "AFASTAMENTO")
        log("="*40, "AFASTAMENTO")
        
        return True
        
    except Exception as e:
        log(f"❌ Erro no afastamento: {e}", "AFASTAMENTO")
        import traceback
        traceback.print_exc()
        return False

# ========================== PROCESSAMENTO PRINCIPAL ==========================
def processar_colaboradores(cache_empresas, cache_estruturas, dias=None):
    log("="*60, "COLABORADORES")
    log("PROCESSANDO COLABORADORES", "COLABORADORES")
    log("="*60, "COLABORADORES")

    colaboradores_api = get_todos_colaboradores_api()
    log(f"Total de colaboradores na API: {len(colaboradores_api)}", "COLABORADORES")

    cpfs_processados = set()
    stats = {
        'criados_sem_vinculos':     0,
        'atualizados_sem_vinculos': 0,
        'criados_dv':               0,
        'atualizados_dv':           0,
        'ativados':                 0,
        'erros':                    0,
        'total_dv_processados':     0
    }

    # ===== FUNCIONÁRIOS NORMAIS =====
    log("🔵 PROCESSANDO FUNCIONÁRIOS NORMAIS", "COLABORADORES")
    colaboradores_banco = buscar_colaboradores_no_banco(dias)
    log(f"Total de colaboradores no banco (NORMAL): {len(colaboradores_banco)}", "COLABORADORES")

    for registro in colaboradores_banco:
        try:
            cpf = registro.get("cpf")
            if not cpf or cpf in cpfs_processados:
                continue
            cpfs_processados.add(cpf)

            chave_empresa = montar_chave_empresa(
                registro.get("cnpj"),
                registro.get("cpf_empresa"),
                registro.get("cei_empresa")
            )
            company_id   = buscar_empresa_por_chave(chave_empresa, cache_empresas)
            estrutura_id = None
            if company_id and registro.get("cod_estrutura_org"):
                estrutura_id = buscar_estrutura_por_codigo(registro["cod_estrutura_org"], company_id, cache_estruturas)

            existente    = colaboradores_api.get(cpf)
            status_banco = registro.get("status", 0)

            if not existente:
                if status_banco == 1:
                    log(f"  CPF {cpf} não existe na API. Criando...", "COLABORADORES")
                    if criar_colaborador_sem_vinculos(registro, cpf, company_id, estrutura_id):
                        stats['criados_sem_vinculos'] += 1
                    else:
                        stats['erros'] += 1
                else:
                    log(f"  CPF {cpf} inativo no banco, ignorando criação.", "COLABORADORES")
            else:
                status_api = existente.get('status', 0)
                if status_banco == 1 and status_api != 1:
                    log(f"  Ativando colaborador {cpf}...", "COLABORADORES")
                    if atualizar_colaborador_sem_vinculos(registro, cpf, company_id, estrutura_id, status=1):
                        stats['ativados'] += 1
                    else:
                        stats['erros'] += 1
                elif status_banco == 1 and status_api == 1:
                    if precisa_atualizar_empresa_estrutura(existente, company_id, estrutura_id):
                        log(f"  Atualizando empresa/estrutura do colaborador {cpf}...", "COLABORADORES")
                        if atualizar_colaborador_sem_vinculos(registro, cpf, company_id, estrutura_id):
                            stats['atualizados_sem_vinculos'] += 1
                        else:
                            stats['erros'] += 1
                    else:
                        log(f"  ✓ Colaborador {cpf} já está atualizado", "COLABORADORES")
                # status_banco != 1: desligado, tratado em inativar_desligados()

        except Exception as e:
            log(f"❌ Erro NORMAL CPF {registro.get('cpf')}: {e}", "COLABORADORES")
            stats['erros'] += 1

    # ===== DUPLO VÍNCULO =====
    log("🟣 PROCESSANDO DUPLO VÍNCULO", "COLABORADORES")
    view_cadastro, view_vinculo = verificar_views_existem()

    if view_vinculo:
        colaboradores_dv = buscar_todos_colaboradores_com_vinculos(view_cadastro, dias)
        stats['total_dv_processados'] = len(colaboradores_dv)
        log(f"Total de colaboradores DV no banco: {len(colaboradores_dv)}", "COLABORADORES")

        for registro in colaboradores_dv:
            try:
                cpf = registro.get("cpf")
                if not cpf or cpf in cpfs_processados:
                    continue
                cpfs_processados.add(cpf)
                vinculos = registro.get("jobBindings", [])

                chave_empresa = montar_chave_empresa(
                    registro.get("cnpj"),
                    registro.get("cpf_empresa"),
                    registro.get("cei_empresa")
                )
                company_id   = buscar_empresa_por_chave(chave_empresa, cache_empresas)
                estrutura_id = None
                if company_id and registro.get("cod_estrutura_org"):
                    estrutura_id = buscar_estrutura_por_codigo(registro["cod_estrutura_org"], company_id, cache_estruturas)

                existente = colaboradores_api.get(cpf)

                if not existente:
                    log(f"  CPF DV {cpf} não existe na API. Criando...", "COLABORADORES")
                    if criar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
                        stats['criados_dv'] += 1
                    else:
                        stats['erros'] += 1
                else:
                    if existente.get('status') != 1:
                        log(f"  Ativando colaborador DV {cpf}...", "COLABORADORES")
                        if atualizar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
                            stats['ativados'] += 1
                        else:
                            stats['erros'] += 1
                    else:
                        log(f"  Atualizando vínculos do colaborador DV {cpf}...", "COLABORADORES")
                        if atualizar_colaborador_com_vinculos(registro, cpf, company_id, estrutura_id, vinculos):
                            stats['atualizados_dv'] += 1
                        else:
                            stats['erros'] += 1

            except Exception as e:
                log(f"❌ Erro DV CPF {registro.get('cpf')}: {e}", "COLABORADORES")
                stats['erros'] += 1
    else:
        log("⚠ View de duplo vínculo não encontrada", "COLABORADORES")

    # Inativação de desligados (também com filtro de dias)
    inativar_desligados(cache_empresas, cache_estruturas, dias)

    log("="*60, "COLABORADORES")
    log("📊 RESUMO DE PROCESSAMENTO", "COLABORADORES")
    log(f"{'='*60}", "COLABORADORES")
    log(f"✅ COLABORADORES NORMAIS:", "COLABORADORES")
    log(f"   ├─ Criados: {stats['criados_sem_vinculos']}", "COLABORADORES")
    log(f"   └─ Atualizados: {stats['atualizados_sem_vinculos']}", "COLABORADORES")
    log(f"", "COLABORADORES")
    log(f"✅ COLABORADORES DV:", "COLABORADORES")
    log(f"   ├─ Total processados: {stats['total_dv_processados']}", "COLABORADORES")
    log(f"   ├─ Criados: {stats['criados_dv']}", "COLABORADORES")
    log(f"   └─ Atualizados: {stats['atualizados_dv']}", "COLABORADORES")
    log(f"", "COLABORADORES")
    log(f"✅ Ativados: {stats['ativados']}", "COLABORADORES")
    log(f"❌ Erros: {stats['erros']}", "COLABORADORES")
    log("="*60, "COLABORADORES")
    return stats

# ========================== MAIN ==========================
def executar_cadastro(dias=None):
    log(f"\n{'='*60}", "CADASTRO")
    log(f"INICIANDO MÓDULO DE CADASTRO", "CADASTRO")
    log(f"PROCESSANDO REGISTROS ALTERADOS NOS ÚLTIMOS {dias if dias else 'TODOS'} DIAS", "CADASTRO")
    log(f"{'='*60}\n", "CADASTRO")
    try:
        cache_emp = processar_empresas(dias)
        cache_est = processar_estruturas(cache_emp, dias)
        stats     = processar_colaboradores(cache_emp, cache_est, dias)
        log(f"✅ Módulo de cadastro finalizado com sucesso", "CADASTRO")
        return True, stats
    except Exception as e:
        log(f"❌ Erro no cadastro: {e}", "CADASTRO")
        import traceback
        traceback.print_exc()
        return False, {}

def main():
    global CONFIG

    parser = argparse.ArgumentParser()
    parser.add_argument('--dias', type=int, default=30,
                        help='Número de dias para buscar registros alterados (padrão: 30). Use 0 para processar todos.')
    args = parser.parse_args()

    try:
        CONFIG = carregar_config()
        log("✅ Configuração carregada", "PRINCIPAL")
    except Exception as e:
        log(f"❌ Erro config: {e}", "PRINCIPAL")
        return

    dias = args.dias if args.dias > 0 else None  # None = sem filtro

    log(f"\n{'='*60}", "PRINCIPAL")
    log("INTEGRAÇÃO SATURNO x FACEUM", "PRINCIPAL")
    log(f"{'='*60}", "PRINCIPAL")
    log(f"PROCESSANDO REGISTROS ALTERADOS NOS ÚLTIMOS {dias if dias else 'TODOS'} DIAS", "PRINCIPAL")
    log(f"{'='*60}\n", "PRINCIPAL")

    cad_sucesso, stats = executar_cadastro(dias)
    afast_sucesso      = executar_afastamento(dias)

    log(f"\n{'='*60}", "PRINCIPAL")
    log("PROCESSO DE INTEGRAÇÃO CONCLUÍDO", "PRINCIPAL")
    log(f"{'='*60}", "PRINCIPAL")
    log(f"CADASTRO: {'✅ SUCESSO' if cad_sucesso else '❌ FALHA'}", "PRINCIPAL")
    if cad_sucesso and stats:
        log(f"  ├─ Normais criados:      {stats.get('criados_sem_vinculos', 0)}", "PRINCIPAL")
        log(f"  ├─ Normais atualizados:  {stats.get('atualizados_sem_vinculos', 0)}", "PRINCIPAL")
        log(f"  ├─ DV processados:       {stats.get('total_dv_processados', 0)}", "PRINCIPAL")
        log(f"  ├─ DV criados:           {stats.get('criados_dv', 0)}", "PRINCIPAL")
        log(f"  ├─ DV atualizados:       {stats.get('atualizados_dv', 0)}", "PRINCIPAL")
        log(f"  ├─ Ativados:             {stats.get('ativados', 0)}", "PRINCIPAL")
        log(f"  └─ Erros:                {stats.get('erros', 0)}", "PRINCIPAL")
    log(f"AFASTAMENTO: {'✅ SUCESSO' if afast_sucesso else '❌ FALHA'}", "PRINCIPAL")
    log(f"{'='*60}", "PRINCIPAL")

if __name__ == "__main__":
    main()
