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
import requests
import pyodbc
import time
import json
import zipfile
import shutil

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
CHECKPOINT_FILE        = os.path.join(os.getcwd(), "ultimo_checkpoint_colaborador.txt")
EXECUTION_COUNTER_FILE = os.path.join(os.getcwd(), "contador_execucoes.txt")
EXECUTIONS_BEFORE_FULL = 10
TOKEN_CACHE_FILE       = os.path.join(os.getcwd(), "token_cache.json")
MAX_PAGINAS = 100

# --- Rotação de logs (a cada 3 dias) ---
ULTIMA_ROTACAO_FILE = os.path.join(os.getcwd(), "ultima_rotacao_log.txt")
LOG_DIR = os.path.join(os.getcwd(), "logs")

def rotacionar_log():
    os.makedirs(LOG_DIR, exist_ok=True)
    if not os.path.exists(LOG_FILE):
        return
    ultima_rotacao = None
    if os.path.exists(ULTIMA_ROTACAO_FILE):
        with open(ULTIMA_ROTACAO_FILE, "r", encoding="utf-8") as f:
            try:
                dt_str = f.read().strip()
                ultima_rotacao = datetime.strptime(dt_str, "%Y-%m-%d").date()
            except:
                pass
    hoje = datetime.now().date()
    if ultima_rotacao is None or (hoje - ultima_rotacao).days >= 3:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_name = f"cadastro_{timestamp}.zip"
        zip_path = os.path.join(LOG_DIR, zip_name)
        try:
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.write(LOG_FILE, arcname=os.path.basename(LOG_FILE))
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                pass
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [ROTACAO] Log rotacionado para {zip_path}\n")
            with open(ULTIMA_ROTACAO_FILE, "w", encoding="utf-8") as f:
                f.write(hoje.strftime("%Y-%m-%d"))
            print(f"[ROTACAO] Log arquivado em {zip_path} e arquivo original limpo.")
        except Exception as e:
            print(f"[ERRO] Falha ao rotacionar log: {e}")

def ler_checkpoint_colaborador():
    if not os.path.exists(CHECKPOINT_FILE):
        return None
    try:
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
            return f.read().strip()
    except:
        return None

def escrever_checkpoint_colaborador(data_hora=None):
    if data_hora is None:
        data_hora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
            f.write(data_hora)
        log(f"Checkpoint colaborador atualizado: {data_hora}", "CHECKPOINT")
    except Exception as e:
        log(f"Erro ao escrever checkpoint: {e}", "CHECKPOINT")

def log(msg, script="COLABORADOR"):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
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
TOKEN_ENVIOS = 0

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
            log("Token carregado do cache e validado com sucesso.", "AUTH")
            return token
        else:
            log("Token em cache é inválido ou expirou.", "AUTH")
            return None
    except Exception as e:
        log(f"Erro ao ler cache de token: {e}", "AUTH")
        return None

def salvar_token_no_cache(token):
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
    url = 'https://faceum-api.dtfaceum.com/api/user/login'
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
    if valor is None:
        return None
    if isinstance(valor, str):
        v = valor.strip()
        return v if v else None
    return valor

def somente_digitos(valor):
    v = normalizar(valor)
    if not v:
        return None
    limpo = re.sub(r'\D', '', v)
    return limpo if limpo else None

def montar_chave_empresa(cnpj, cpf_empresa, cei_empresa):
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

def buscar_empresas_no_banco():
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
        cursor.execute(query)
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
        log(f"✅ {len(empresas)} empresas encontradas no banco", "EMPRESAS")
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

def processar_empresas():
    log("="*50, "EMPRESAS")
    log("PROCESSANDO EMPRESAS", "EMPRESAS")
    log("="*50, "EMPRESAS")

    empresas_banco = buscar_empresas_no_banco()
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

def buscar_estruturas_no_banco():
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
        cursor.execute(query)
        estruturas = []
        for r in cursor.fetchall():
            cod  = normalizar(r.COD_ESTRUTURA_ORG)
            desc = normalizar(r.DESC_ESTRUTURA_ORG)
            if not cod:
                continue
            estruturas.append({"companyId": r.ID_EMPRESA, "code": cod, "name": desc or cod})
        log(f"✅ {len(estruturas)} estruturas encontradas no banco", "ESTRUTURAS")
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

def processar_estruturas(cache_empresas):
    log("="*50, "ESTRUTURAS")
    log("PROCESSANDO ESTRUTURAS", "ESTRUTURAS")
    log("="*50, "ESTRUTURAS")

    estruturas_banco = buscar_estruturas_no_banco()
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
    if ":CEI:" in chave:
        chave_sem_cei = chave.split(":CEI:")[0]
        if chave_sem_cei in cache_empresas:
            return cache_empresas[chave_sem_cei]
    return None

# ========================== COLABORADORES ==========================
# --- Estatísticas globais ---
estatisticas = {
    'criados': 0,
    'editados': 0,
    'inativados': 0,
    'erros_criacao': [],   # (cpf, mensagem)
    'erros_edicao': [],    # (cpf, mensagem)
    'licenca_disponivel': None
}

def registrar_erro_criacao(cpf, mensagem):
    estatisticas['erros_criacao'].append((cpf, mensagem))
    log(f"ERRO CRIAÇÃO CPF {cpf}: {mensagem}", "ERRO")

def registrar_erro_edicao(cpf, mensagem):
    estatisticas['erros_edicao'].append((cpf, mensagem))
    log(f"ERRO EDIÇÃO CPF {cpf}: {mensagem}", "ERRO")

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

def buscar_todos_colaboradores_banco_para_criar():
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 
                NULLIF(LTRIM(RTRIM(CAST(NOME AS VARCHAR(100)))), '') AS NOME,
                MATRICULA,
                NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') AS CPF,
                NULLIF(LTRIM(RTRIM(CAST(PIS AS VARCHAR(20)))), '') AS PIS,
                NULLIF(LTRIM(RTRIM(CAST(EMAIL AS VARCHAR(200)))), '') AS EMAIL,
                STATUS,
                DATA_ADMISSAO,
                NULLIF(LTRIM(RTRIM(CAST(CNPJ AS VARCHAR(20)))), '') AS CNPJ,
                NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA AS VARCHAR(20)))), '') AS CPF_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(CEI_EMPRESA AS VARCHAR(20)))), '') AS CEI_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(COD_ESTRUTURA_ORG AS VARCHAR(50)))), '') AS COD_ESTRUTURA_ORG
            FROM DT_NEW_INT_SATURNO_FACEUM
            WHERE CPF IS NOT NULL
        """)
        colaboradores = []
        for r in cursor.fetchall():
            cpf = somente_digitos(r.CPF)
            if not cpf:
                continue
            data_adm = r.DATA_ADMISSAO
            if data_adm:
                if hasattr(data_adm, 'strftime'):
                    data_adm = data_adm.strftime('%Y-%m-%d')
                elif isinstance(data_adm, str) and '/' in data_adm:
                    partes = data_adm.split('/')
                    if len(partes) == 3:
                        data_adm = f"{partes[2]}-{partes[1]}-{partes[0]}"
            colaboradores.append({
                "name": normalizar(r.NOME) or f"Colaborador {cpf}",
                "matricula": str(r.MATRICULA) if r.MATRICULA else "0000",
                "cpf": cpf,
                "pis": somente_digitos(r.PIS),
                "email": normalizar(r.EMAIL),
                "status": r.STATUS if r.STATUS is not None else 0,
                "admissionDate": data_adm,
                "cnpj": somente_digitos(r.CNPJ),
                "cpf_empresa": somente_digitos(r.CPF_EMPRESA),
                "webAccessExpirationDate": None,
                "cei_empresa": somente_digitos(r.CEI_EMPRESA),
                "cod_estrutura_org": normalizar(r.COD_ESTRUTURA_ORG)
            })
        log(f"✅ {len(colaboradores)} colaboradores encontrados no banco (total para criar)", "BANCO")
        return colaboradores
    except Exception as e:
        log(f"Erro ao buscar todos colaboradores: {e}", "ERRO")
        return []
    finally:
        conn.close()

def buscar_colaboradores_banco_para_atualizar(checkpoint):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT 
                NULLIF(LTRIM(RTRIM(CAST(NOME AS VARCHAR(100)))), '') AS NOME,
                MATRICULA,
                NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') AS CPF,
                NULLIF(LTRIM(RTRIM(CAST(PIS AS VARCHAR(20)))), '') AS PIS,
                NULLIF(LTRIM(RTRIM(CAST(EMAIL AS VARCHAR(200)))), '') AS EMAIL,
                STATUS,
                DATA_ADMISSAO,
                DT_ULTIMA_ATUALIZACAO,
                NULLIF(LTRIM(RTRIM(CAST(CNPJ AS VARCHAR(20)))), '') AS CNPJ,
                NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA AS VARCHAR(20)))), '') AS CPF_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(CEI_EMPRESA AS VARCHAR(20)))), '') AS CEI_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(COD_ESTRUTURA_ORG AS VARCHAR(50)))), '') AS COD_ESTRUTURA_ORG
            FROM DT_NEW_INT_SATURNO_FACEUM
            WHERE CPF IS NOT NULL
        """
        params = []
        if checkpoint:
            query += " AND DT_ULTIMA_ATUALIZACAO > ?"
            params.append(checkpoint)

        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e) or "Error converting" in str(e):
                log("Coluna DT_ULTIMA_ATUALIZACAO não encontrada. Buscando todos os colaboradores sem filtro.", "BANCO")
                cursor.execute(query.replace(" AND DT_ULTIMA_ATUALIZACAO > ?", ""))
            else:
                raise

        colaboradores = []
        for r in cursor.fetchall():
            cpf = somente_digitos(r.CPF)
            if not cpf:
                continue
            data_adm = r.DATA_ADMISSAO
            if data_adm:
                if hasattr(data_adm, 'strftime'):
                    data_adm = data_adm.strftime('%Y-%m-%d')
                elif isinstance(data_adm, str) and '/' in data_adm:
                    partes = data_adm.split('/')
                    if len(partes) == 3:
                        data_adm = f"{partes[2]}-{partes[1]}-{partes[0]}"
            colaboradores.append({
                "name": normalizar(r.NOME) or f"Colaborador {cpf}",
                "matricula": str(r.MATRICULA) if r.MATRICULA else "0000",
                "cpf": cpf,
                "pis": somente_digitos(r.PIS),
                "email": normalizar(r.EMAIL),
                "status": r.STATUS if r.STATUS is not None else 0,
                "admissionDate": data_adm,
                "webAccessExpirationDate": None,
                "cnpj": somente_digitos(r.CNPJ),
                "cpf_empresa": somente_digitos(r.CPF_EMPRESA),
                "cei_empresa": somente_digitos(r.CEI_EMPRESA),
                "cod_estrutura_org": normalizar(r.COD_ESTRUTURA_ORG)
            })
        log(f"✅ {len(colaboradores)} colaboradores encontrados para atualização (checkpoint={checkpoint})", "BANCO")
        return colaboradores
    except Exception as e:
        log(f"Erro ao buscar colaboradores para atualizar: {e}", "ERRO")
        return []
    finally:
        conn.close()

def get_todos_colaboradores_api():
    log("Buscando colaboradores na API...", "API")
    todos = []
    pagina = 0
    while pagina < MAX_PAGINAS:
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
            todos.extend(lista)
            if len(lista) < 1000:
                break
            pagina += 1
            time.sleep(0.2)
        else:
            break
    log(f"✅ Total na API: {len(todos)}", "API")
    resultado = {}
    for c in todos:
        cpf_norm = somente_digitos(c.get('cpf'))
        if cpf_norm:
            resultado[cpf_norm] = c
    return resultado

def get_colaborador_por_cpf(cpf):
    cpf = somente_digitos(cpf)
    if not cpf:
        return None
    resp = fazer_requisicao("GET", f"https://faceum-api.dtfaceum.com/api/colaborador/getByCpf?cpf={cpf}")
    if resp and resp.status_code == 200:
        dados = resp.json()
        colab = dados.get('colaborador')
        if colab:
            # Adiciona campos extras que vêm fora do objeto 'colaborador'
            colab['registrationNumberMdAccess'] = dados.get('registrationNumberMdAccess')
            colab['enabledMdAccess'] = dados.get('enabledMdAccess')
            colab['birthday'] = dados.get('birthday')
            colab['admissionDate'] = dados.get('admissionDate') or colab.get('admissionDate')
            colab['nrBindings'] = dados.get('nrBindings', [])
            colab['viewPendingDocuments'] = dados.get('viewPendingDocuments', False)
            colab['showOnlyTeamMembersDocuments'] = dados.get('showOnlyTeamMembersDocuments', False)
            return colab
    return None

# ---------- NOVAS FUNÇÕES DE EDIÇÃO COMPLETA ----------
def construir_payload_edit_completo(cpf, atualizacoes):
    """
    Obtém os dados atuais do colaborador via GET e constrói um payload
    completo para edição, contendo todos os campos mapeados.
    'atualizacoes' é um dicionário com os campos a serem alterados.

    Retorna None se o colaborador não for encontrado na API.
    """
    colab_api = get_colaborador_por_cpf(cpf)
    if not colab_api:
        log(f"❌ Colaborador {cpf} não encontrado na API - edição abortada", "EDIT")
        return None

    clock_atual = colab_api.get('clockMethod', 3)
    web_val = colab_api.get('web', False)
    app_val = colab_api.get('app', False)

    # Montagem do payload com TODOS os campos retornados pelo GET
    payload = {
        "name": colab_api.get('name'),
        "matricula": colab_api.get('matricula'),
        "cpf": cpf,
        "status": colab_api.get('status', 1),
        "lider": colab_api.get('lider', False),
        "funcionario": colab_api.get('funcionario', True),
        "app": app_val,
        "appEnabled": app_val or colab_api.get('appEnabled', False),
        "web": web_val,
        "webEnabled": web_val or colab_api.get('webEnabled', False),
        "clockMethod": clock_atual,
        "instructor": colab_api.get('instructor', False),
        "jobBindingEnabled": colab_api.get('jobBindingEnabled', False),
        "jobBindings": colab_api.get('jobBindings', []),
        "zoneIds": [z.get('id') for z in colab_api.get('zones', []) if z.get('enabled', True)],
        "zoneGroupIds": [g.get('id') for g in colab_api.get('zoneGroups', [])],
        "deviceIuds": [d.get('iud') for d in colab_api.get('devices', []) if d.get('iud')],
        "deviceGroupIds": [g.get('id') for g in colab_api.get('deviceGroups', [])],
        "appointmentEnabled": colab_api.get('appointmentEnabled', True),
        "allowSelfAppointment": colab_api.get('allowSelfAppointment', True),
        "appointmentUnitIds": [u.get('id') for u in colab_api.get('appointmentUnits', []) if u.get('enabled', True)],
        "technicalResponsible": colab_api.get('technicalResponsible', False),
        "education": colab_api.get('education', 0),
        "thirdPartyCompanyId": colab_api.get('thirdPartyCompanyId'),
        "registrationNumberMdAccess": colab_api.get('registrationNumberMdAccess'),
        "enabledMdAccess": colab_api.get('enabledMdAccess', False),
        "reminders": colab_api.get('reminders', []),
        "blockedRegisterType": colab_api.get('blockedRegisterType', 0),
        "initialBlockedRegister": colab_api.get('initialBlockedRegister'),
        "endBlockedRegister": colab_api.get('endBlockedRegister'),
        "allowDeliveryEpi": colab_api.get('allowDeliveryEpi', False),
        "allowUpdateCaWhenDelivering": colab_api.get('allowUpdateCaWhenDelivering', False),
        "allowDeliverOnlyOwnRequests": colab_api.get('allowDeliverOnlyOwnRequests', False),
        "nrBindings": colab_api.get('nrBindings', []),
        "webAccessExpirationDate": colab_api.get('webAccessExpirationDate'),
        "showOnlyTeamMembers": colab_api.get('showOnlyTeamMembers', False),
        "teamMembersViewType": colab_api.get('teamMembersViewType', 0),
        "restrictEpiCostCenters": colab_api.get('restrictEpiCostCenters', False),
        "epiCostCenterIds": [c.get('id') for c in colab_api.get('epiCostCenters', []) if c.get('enabled', True)],
        "fixedEpiCostCenterId": colab_api.get('fixedEpiCostCenterId'),
        "viewPendingDocuments": colab_api.get('viewPendingDocuments', False),
        "showOnlyTeamMembersDocuments": colab_api.get('showOnlyTeamMembersDocuments', False),
        "livenessWebEnabled": colab_api.get('livenessWebEnabled', False),
        "hasCreatePermission": colab_api.get('hasCreatePermission', True),
        "warningMessageId": colab_api.get('warningMessageId'),
        "companyId": colab_api.get('companyId'),
        "organizationalStructureId": colab_api.get('organizationalStructureId'),
        "admissionDate": colab_api.get('admissionDate'),
        "email": colab_api.get('email'),
        "pis": colab_api.get('pis'),
        "allowDeliveryMaintenance": colab_api.get('allowDeliveryMaintenance', False),
        "twin": colab_api.get('twin', False)
    }

    # Aplica as atualizações com regra especial para clockMethod
    for chave, valor in atualizacoes.items():
        if valor is None:
            continue

        if chave == 'clockMethod':
            # Só sobrescreve se o valor atual da API for 1 (padrão)
            if clock_atual != 1:
                log(f"⏱️ clockMethod atual ({clock_atual}) != 1, mantendo o da API", "EDIT")
                continue
            # Se clock_atual == 1, permite a atualização
            payload[chave] = valor
        else:
            payload[chave] = valor

    # Reforça consistência web/app
    if payload.get("web") is True:
        payload["webEnabled"] = True
    if payload.get("app") is True:
        payload["appEnabled"] = True

    return payload

def editar_colaborador_completo(cpf, atualizacoes):
    """
    Envia um edit com payload completo baseado no GET + atualizações.
    Se o GET não retornar o colaborador, a operação é abortada.
    """
    payload = construir_payload_edit_completo(cpf, atualizacoes)
    if not payload:
        return False

    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        log(f"✅ Edição completa realizada para CPF {cpf}", "EDIT")
        return True
    else:
        msg = f"Falha na edição completa - status {resp.status_code if resp else 'sem resposta'}"
        registrar_erro_edicao(cpf, msg)
        return False

# ---------- FUNÇÕES DE ATUALIZAÇÃO (usam a edição completa) ----------
def atualizar_colaborador(registro, cpf, company_id, estrutura_id, status=1):
    atualizacoes = {
        "name": registro.get('name'),
        "matricula": registro.get('matricula'),
        "status": status,
        "companyId": company_id,
        "organizationalStructureId": estrutura_id,
        "admissionDate": registro.get('admissionDate'),
        "email": registro.get('email') if email_valido(registro.get('email')) else None,
        "pis": registro.get('pis')
    }
    # Remove chaves com None para não sobrescrever com vazio
    atualizacoes = {k: v for k, v in atualizacoes.items() if v is not None}
    return editar_colaborador_completo(cpf, atualizacoes)

def atualizar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
    # Prepara jobBindings
    job_bindings = []
    for i, v in enumerate(vinculos, 1):
        binding = {
            "colaboradorCpf": cpf,
            "bindingNumber": i,
            "visible": True,
            "function": v.get('function', 'FUNÇÃO'),
            "isDeletable": False
        }
        if company_id:
            binding["companyId"] = company_id
        job_bindings.append(binding)

    atualizacoes = {
        "name": registro.get('name'),
        "matricula": registro.get('matricula'),
        "status": 1,
        "companyId": company_id,
        "organizationalStructureId": estrutura_id,
        "admissionDate": registro.get('admissionDate'),
        "pis": registro.get('pis'),
        "jobBindingEnabled": True,
        "jobBindings": job_bindings
    }
    atualizacoes = {k: v for k, v in atualizacoes.items() if v is not None}
    return editar_colaborador_completo(cpf, atualizacoes)

def atualizar_colaborador_com_vinculos(registro, cpf, company_id, estrutura_id, vinculos_novos):
    # Usa a mesma lógica de atualizar_colaborador_dv
    return atualizar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos_novos)

# ---------- FUNÇÕES DE CRIAÇÃO (também usam edição completa após criar) ----------
def criar_colaborador(registro, cpf, company_id, estrutura_id):
    if not checar_limite_licenca("criar"):
        registrar_erro_criacao(cpf, "Limite de licença atingido")
        return False
    nome = registro.get('name', f"Colaborador {cpf}")
    matricula = registro.get('matricula', '0000')
    payload = {
        "name": nome,
        "matricula": matricula,
        "cpf": cpf,
        "status": 1,
        "lider": False,
        "funcionario": True,
        "app": False,
        "web": False,
        "clockMethod": 3,
        "webAccessExpirationDate": None,
        "instructor": False
    }
    if company_id is not None:
        payload["companyId"] = company_id
    if registro.get('admissionDate'):
        payload["admissionDate"] = registro['admissionDate']
    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/createApi", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        # Agora edita com todos os campos
        atualizacoes = {
            "name": nome,
            "matricula": matricula,
            "status": 1,
            "companyId": company_id,
            "organizationalStructureId": estrutura_id,
            "admissionDate": registro.get('admissionDate'),
            "email": registro.get('email') if email_valido(registro.get('email')) else None,
            "pis": registro.get('pis')
        }
        atualizacoes = {k: v for k, v in atualizacoes.items() if v is not None}
        return editar_colaborador_completo(cpf, atualizacoes)
    elif resp and resp.status_code == 409:
        log(f"⚠️ Colaborador já existe: {cpf}", "CRIAR")
        return True
    else:
        msg = f"Falha na criação - status {resp.status_code if resp else 'sem resposta'}"
        registrar_erro_criacao(cpf, msg)
        return False

def criar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
    if not checar_limite_licenca("criar"):
        registrar_erro_criacao(cpf, "Limite de licença atingido")
        return False
    nome = registro.get('name', f"Colaborador {cpf}")
    matricula = registro.get('matricula', '0000')
    payload = {
        "name": nome,
        "matricula": matricula,
        "cpf": cpf,
        "status": 1,
        "lider": False,
        "funcionario": True,
        "app": False,
        "web": False,
        "clockMethod": 3,
        "instructor": False
    }
    if company_id:
        payload["companyId"] = company_id
    if registro.get('admissionDate'):
        payload["admissionDate"] = registro['admissionDate']
    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/createApi", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        job_bindings = []
        for i, v in enumerate(vinculos, 1):
            binding = {
                "colaboradorCpf": cpf,
                "bindingNumber": i,
                "visible": True,
                "function": v.get('function', 'FUNÇÃO'),
                "isDeletable": False
            }
            if company_id:
                binding["companyId"] = company_id
            job_bindings.append(binding)
        atualizacoes = {
            "name": nome,
            "matricula": matricula,
            "status": 1,
            "companyId": company_id,
            "organizationalStructureId": estrutura_id,
            "admissionDate": registro.get('admissionDate'),
            "pis": registro.get('pis'),
            "jobBindingEnabled": True,
            "jobBindings": job_bindings
        }
        atualizacoes = {k: v for k, v in atualizacoes.items() if v is not None}
        return editar_colaborador_completo(cpf, atualizacoes)
    elif resp and resp.status_code == 409:
        log(f"⚠️ Colaborador já existe (DV): {cpf}", "CRIAR")
        return True
    else:
        msg = f"Falha na criação DV - status {resp.status_code if resp else 'sem resposta'}"
        registrar_erro_criacao(cpf, msg)
        return False

# ========================== DUPLO VÍNCULO (APOIO) ==========================
def verificar_views_existem():
    conn = conectar_banco()
    if not conn:
        return False, False
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT OBJECT_ID('dbo.DT_INT_CARGOS_PIS_DUPLOV')")
        row = cursor.fetchone()
        v1 = row[0] is not None if row else False
        cursor.execute("SELECT OBJECT_ID('dbo.DT_INTEGRA_SATURNO_FACEUM_DUPLOVINCULO')")
        row = cursor.fetchone()
        v2 = row[0] is not None if row else False
        return v1, v2
    except Exception as e:
        log(f"Erro ao verificar views: {e}", "DUPLOV")
        return False, False
    finally:
        conn.close()

def buscar_todos_colaboradores_com_vinculos(view_cadastro_existe=False, checkpoint=None):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT NULLIF(LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))), '') AS CPF,
                   MATRICULA,
                   NULLIF(LTRIM(RTRIM(CAST(COD_CARGO AS VARCHAR(20)))), '') AS COD_CARGO,
                   NULLIF(LTRIM(RTRIM(CAST(DESC_CARGO AS VARCHAR(100)))), '') AS DESC_CARGO,
                   NULLIF(LTRIM(RTRIM(CAST(PIS AS VARCHAR(20)))), '') AS PIS,
                   NULLIF(LTRIM(RTRIM(CAST(CNPJ_EMPRESA AS VARCHAR(20)))), '') AS CNPJ_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(CPF_EMPRESA AS VARCHAR(20)))), '') AS CPF_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(CEI_EMPRESA AS VARCHAR(20)))), '') AS CEI_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(COD_EMPRESA AS VARCHAR(20)))), '') AS COD_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(DESC_EMPRESA AS VARCHAR(100)))), '') AS DESC_EMPRESA,
                   NULLIF(LTRIM(RTRIM(CAST(RAZAO_SOCIAL AS VARCHAR(100)))), '') AS RAZAO_SOCIAL,
                   NULLIF(LTRIM(RTRIM(CAST(ENDERECO_EMPRESA AS VARCHAR(200)))), '') AS ENDERECO_EMPRESA,
                   VINCULO
            FROM DT_INT_CARGOS_PIS_DUPLOV
            WHERE CPF IS NOT NULL
        """
        params = []
        if checkpoint:
            query += " AND DATA_ULTIMA_ALTERACAO > ?"
            params.append(checkpoint)
        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada. Buscando todos.", "DUPLOV")
                cursor.execute(query.replace(" AND DATA_ULTIMA_ALTERACAO > ?", ""))
            else:
                raise
        cols_por_cpf = {}
        for row in cursor.fetchall():
            cpf = somente_digitos(row.CPF)
            if not cpf:
                continue
            if cpf not in cols_por_cpf:
                nome = f"COLABORADOR {cpf}"
                try:
                    cursor2 = conn.cursor()
                    cursor2.execute("SELECT TOP 1 NOME FROM DT_NEW_INT_SATURNO_FACEUM WHERE CPF = ?", cpf)
                    r2 = cursor2.fetchone()
                    if r2 and r2[0]:
                        nome = normalizar(r2[0])
                    cursor2.close()
                except:
                    pass
                cols_por_cpf[cpf] = {
                    "cpf": cpf,
                    "name": nome,
                    "matricula": str(row.MATRICULA) if row.MATRICULA else "0000",
                    "pis": somente_digitos(row.PIS),
                    "email": None,
                    "admissionDate": None,
                    "cnpj": somente_digitos(row.CNPJ_EMPRESA),
                    "cpf_empresa": somente_digitos(row.CPF_EMPRESA),
                    "cei_empresa": somente_digitos(row.CEI_EMPRESA),
                    "cod_estrutura_org": None,
                    "status": 1,
                    "jobBindings": []
                }
                if view_cadastro_existe:
                    try:
                        cursor3 = conn.cursor()
                        cursor3.execute("SELECT NOME, MATRICULA, PIS FROM DT_INTEGRA_SATURNO_FACEUM_DUPLOVINCULO WHERE CPF = ?", cpf)
                        r3 = cursor3.fetchone()
                        if r3:
                            if r3[0]:
                                cols_por_cpf[cpf]["name"] = normalizar(r3[0])
                            if r3[1]:
                                cols_por_cpf[cpf]["matricula"] = str(r3[1])
                            if r3[2]:
                                cols_por_cpf[cpf]["pis"] = somente_digitos(r3[2])
                        cursor3.close()
                    except:
                        pass
            funcao = normalizar(row.DESC_CARGO) or normalizar(row.COD_CARGO) or "FUNÇÃO"
            cols_por_cpf[cpf]["jobBindings"].append({
                "colaboradorCpf": cpf,
                "companyId": None,
                "bindingNumber": 0,
                "visible": True,
                "function": funcao,
                "isDeletable": False,
                "vinculo": row.VINCULO
            })
        return list(cols_por_cpf.values())
    except Exception as e:
        log(f"Erro ao buscar vínculos: {e}", "DUPLOV")
        return []
    finally:
        conn.close()

# ========================== INATIVAR DESLIGADOS ==========================
def inativar_colaborador_simples(cpf):
    """
    Tenta inativar o colaborador enviando apenas CPF e status.
    Usado quando a empresa não é encontrada.
    """
    payload = {
        "cpf": cpf,
        "status": 2
    }
    log(f"➡️ Tentando inativação simples para CPF {cpf} (sem companyId)", "INATIVAR")
    resp = fazer_requisicao("POST", "https://faceum-api.dtfaceum.com/api/colaborador/edit", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        log(f"✅ Inativação simples bem-sucedida para CPF {cpf}", "INATIVAR")
        return True
    else:
        msg = f"Falha na inativação simples - status {resp.status_code if resp else 'sem resposta'}"
        registrar_erro_edicao(cpf, msg)
        log(f"❌ {msg}", "INATIVAR")
        return False

def buscar_cpfs_desligados(dias=None):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        # Query exata conforme solicitado
        sql = """
            SELECT
                LTRIM(RTRIM(CAST(CPF AS VARCHAR(20)))) AS CPF,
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
            WHERE CPF IS NOT NULL
        """
        # Adiciona filtro por data se necessário
        params = []
        if dias and dias > 0:
            sql += " AND DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)
        sql += " GROUP BY CPF"

        cursor.execute(sql, params)
        desligados = []
        for r in cursor.fetchall():
            cpf = somente_digitos(r.CPF)
            if cpf:
                desligados.append({
                    "cpf": cpf,
                    "name": normalizar(r.NOME) or "NOME",
                    "matricula": str(r.MATRICULA) if r.MATRICULA else "0000",
                    "pis": somente_digitos(r.PIS),
                    "email": normalizar(r.EMAIL),
                    "admissionDate": r.DATA_ADMISSAO,
                    "cnpj": somente_digitos(r.CNPJ),
                    "cpf_empresa": somente_digitos(r.CPF_EMPRESA),
                    "cei_empresa": somente_digitos(r.CEI_EMPRESA),
                    "cod_estrutura_org": normalizar(r.COD_ESTRUTURA_ORG)
                })
        return desligados
    except Exception as e:
        log(f"Erro buscar desligados: {e}", "INATIVAR")
        return []
    finally:
        conn.close()

def inativar_desligados(cache_empresas, cache_estruturas, dias=None):
    log("="*50, "INATIVAR DESLIGADOS")
    desligados = buscar_cpfs_desligados(dias)
    inativados = 0
    for d in desligados:
        cpf = d['cpf']
        colab = get_colaborador_por_cpf(cpf)
        if not colab or colab.get('status') == 2:
            continue
        chave = montar_chave_empresa(d['cnpj'], d['cpf_empresa'], d['cei_empresa'])
        company_id = buscar_empresa_por_chave(chave, cache_empresas)
        estrutura_id = None
        if company_id and d.get('cod_estrutura_org'):
            estrutura_id = buscar_estrutura_por_codigo(d['cod_estrutura_org'], company_id, cache_estruturas)

        # Se não encontrou a empresa, tenta inativação simples (apenas CPF + status)
        if company_id is None:
            log(f"⚠️ Empresa não encontrada para CPF {cpf}, tentando inativação simples", "INATIVAR")
            if inativar_colaborador_simples(cpf):
                inativados += 1
            continue   # pula para o próximo, não tenta a edição completa

        # Caso contrário, usa a edição completa (com companyId)
        if atualizar_colaborador(d, cpf, company_id, estrutura_id, status=2):
            inativados += 1
        else:
            log(f"❌ Falha na inativação via edição completa para CPF {cpf}", "INATIVAR")
    estatisticas['inativados'] = inativados
    log(f"Inativados agora: {inativados}", "INATIVAR")

# ========================== AFASTAMENTO (AGORA USA EDIÇÃO COMPLETA) ==========================
def buscar_afastamento(dias=None):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT REPLACE(REPLACE(REPLACE(f2.DS_CPF_NUMERO, '.', ''), '-', ''), ',', '') AS CPF,
                   af.DS_SITAC_TB_01171, 
                   af.CD_HDE_TB_01171,
                   af.CD_HATE_TB_01171
            FROM HS_TB_01171 AF
            INNER JOIN HS_TB_01175 F2 ON F2.FK_ID_TB_01170 = FK_FUNC_TB_01171
            WHERE DS_SITAC_TB_01171 IN ('Afastado','Férias')
              AND af.CD_HATE_TB_01171 >= GETDATE()
              AND af.CK_EXCL_01171 <> 1
        """
        params = []
        if dias and dias > 0:
            query += " AND af.DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)
        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada. Buscando todos.", "AFASTAMENTO")
                cursor.execute(query.replace(" AND af.DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", ""))
            else:
                raise
        return cursor.fetchall()
    except Exception as e:
        log(f"Erro buscar afastamentos: {e}", "AFASTAMENTO")
        return []
    finally:
        conn.close()

def buscar_colaboradores_com_bloqueio_api():
    log("Buscando bloqueios na API...", "AFASTAMENTO")
    todos = {}
    pagina = 0
    while pagina < MAX_PAGINAS:
        params = {"paginated": True, "page": pagina, "size": 1000, "timezone": "America/Sao_Paulo", "filterIncomplete": False}
        resp = fazer_requisicao("GET", "https://faceum-api.dtfaceum.com/api/colaborador/list", params=params)
        if resp and resp.status_code == 200:
            data = resp.json()
            lista = data if isinstance(data, list) else data.get('colaboradores', [])
            if not lista:
                break
            for colab in lista:
                tipo = colab.get('blockedRegisterType')
                if tipo not in (None, 0):
                    cpf = somente_digitos(colab.get('cpf'))
                    if cpf:
                        todos[cpf] = {'tipo': tipo, 'inicio': colab.get('initialBlockedRegister'), 'fim': colab.get('endBlockedRegister')}
            if len(lista) < 1000:
                break
            pagina += 1
        else:
            break
    return todos

def executar_afastamento(dias=None):
    log("="*50, "PROCESSANDO AFASTAMENTOS")
    try:
        hoje = datetime.now().date()
        rows = buscar_afastamento(dias)
        bloqueios_banco = {}
        for r in rows:
            cpf = normalizar(r[0])
            if cpf:
                dt_fim = r[3].date() if hasattr(r[3], 'date') else r[3]
                if dt_fim > hoje:
                    bloqueios_banco[cpf] = {
                        "situacao": r[1],
                        "dt_inicio": r[2],
                        "dt_fim": r[3],
                        "tipo": 1 if r[1] == "Férias" else 2
                    }
        bloqueios_api = buscar_colaboradores_com_bloqueio_api()

        # Remover bloqueios expirados (usando edição completa)
        removidos = 0
        for cpf in list(bloqueios_api.keys()):
            if cpf not in bloqueios_banco:
                # Remove o bloqueio via edição completa
                if editar_colaborador_completo(cpf, {
                    "blockedRegisterType": 0,
                    "initialBlockedRegister": None,
                    "endBlockedRegister": None
                }):
                    removidos += 1

        # Atualizar/criar bloqueios ativos (usando edição completa)
        atualizados = 0
        for cpf, dados in bloqueios_banco.items():
            # Verifica se existe antes de editar (editar_colaborador_completo já faz isso)
            if editar_colaborador_completo(cpf, {
                "blockedRegisterType": dados['tipo'],
                "initialBlockedRegister": str(dados['dt_inicio']).split()[0] if dados['dt_inicio'] else None,
                "webAccessExpirationDate": None,
                "endBlockedRegister": str(dados['dt_fim']).split()[0] if dados['dt_fim'] else None
            }):
                atualizados += 1
            else:
                log(f"❌ Falha ao atualizar bloqueio para CPF {cpf}", "AFASTAMENTO")

        log(f"Removidos: {removidos}, Atualizados: {atualizados}", "AFASTAMENTO")
        return True
    except Exception as e:
        log(f"Erro afastamento: {e}", "AFASTAMENTO")
        return False

# ========================== PROCESSAMENTO PRINCIPAL ==========================
def processar_colaboradores(cache_empresas, cache_estruturas, checkpoint, dias_inativacao, full_update=False):
    log("="*60, "PROCESSANDO COLABORADORES")
    
    # 0. INATIVAR DESLIGADOS ANTES DE QUALQUER COISA
    log("🔴 INATIVANDO DESLIGADOS (PRIORIDADE MÁXIMA)")
    inativar_desligados(cache_empresas, cache_estruturas, dias_inativacao)

    # 1. Mapear CPFs existentes na API
    colaboradores_api = get_todos_colaboradores_api()
    cpfs_existentes = set(colaboradores_api.keys())
    stats = {'criados': 0, 'criados_dv': 0, 'atualizados': 0, 'atualizados_dv': 0, 'ativados': 0, 'erros': 0}

    # 2. Criar todos os que não existem (sem filtro de data)
    log("🔵 CRIANDO COLABORADORES FALTANTES")
    todos_banco = buscar_todos_colaboradores_banco_para_criar()
    for reg in todos_banco:
        cpf = reg['cpf']
        if cpf in cpfs_existentes:
            continue
        chave_emp = montar_chave_empresa(reg['cnpj'], reg['cpf_empresa'], reg['cei_empresa'])
        company_id = buscar_empresa_por_chave(chave_emp, cache_empresas)
        estrutura_id = None
        if company_id and reg.get('cod_estrutura_org'):
            estrutura_id = buscar_estrutura_por_codigo(reg['cod_estrutura_org'], company_id, cache_estruturas)
        if criar_colaborador(reg, cpf, company_id, estrutura_id):
            stats['criados'] += 1
            cpfs_existentes.add(cpf)
        else:
            stats['erros'] += 1

    # 3. Atualizar colaboradores existentes
    colaboradores_para_atualizar = None
    if full_update:
        log("🟡 ATUALIZAÇÃO COMPLETA: todos os colaboradores existentes serão atualizados")
        colaboradores_para_atualizar = [reg for reg in todos_banco if reg['cpf'] in cpfs_existentes]
    elif checkpoint:
        log(f"🟡 ATUALIZANDO COLABORADORES MODIFICADOS APÓS {checkpoint}")
        colaboradores_para_atualizar = buscar_colaboradores_banco_para_atualizar(checkpoint)
    else:
        log("Sem checkpoint e sem full_update, nenhuma atualização incremental.")

    if colaboradores_para_atualizar:
        for reg in colaboradores_para_atualizar:
            cpf = reg['cpf']
            if cpf not in cpfs_existentes:
                log(f"CPF {cpf} não existe na API - ignorado (deveria existir)", "ATUALIZAR")
                continue
            chave_emp = montar_chave_empresa(reg['cnpj'], reg['cpf_empresa'], reg['cei_empresa'])
            company_id = buscar_empresa_por_chave(chave_emp, cache_empresas)
            estrutura_id = None
            if company_id and reg.get('cod_estrutura_org'):
                estrutura_id = buscar_estrutura_por_codigo(reg['cod_estrutura_org'], company_id, cache_estruturas)
            if reg['status'] == 1:
                if atualizar_colaborador(reg, cpf, company_id, estrutura_id, status=1):
                    stats['atualizados'] += 1
                else:
                    stats['erros'] += 1

    # 4. Duplo vínculo
    log("🟣 PROCESSANDO DUPLO VÍNCULO")
    view_cad, view_vin = verificar_views_existem()
    if view_vin:
        dv_list = buscar_todos_colaboradores_com_vinculos(view_cad, checkpoint)
        stats['total_dv'] = len(dv_list)
        for reg in dv_list:
            cpf = reg['cpf']
            chave_emp = montar_chave_empresa(reg['cnpj'], reg['cpf_empresa'], reg['cei_empresa'])
            company_id = buscar_empresa_por_chave(chave_emp, cache_empresas)
            estrutura_id = None
            if company_id and reg.get('cod_estrutura_org'):
                estrutura_id = buscar_estrutura_por_codigo(reg['cod_estrutura_org'], company_id, cache_estruturas)
            vinculos = reg.get('jobBindings', [])
            if cpf not in cpfs_existentes:
                if criar_colaborador_dv(reg, cpf, company_id, estrutura_id, vinculos):
                    stats['criados_dv'] += 1
                    cpfs_existentes.add(cpf)
                else:
                    stats['erros'] += 1
            else:
                colab_api = colaboradores_api.get(cpf, {})
                if colab_api.get('status') != 1:
                    if atualizar_colaborador_dv(reg, cpf, company_id, estrutura_id, vinculos):
                        stats['ativados'] += 1
                    else:
                        stats['erros'] += 1
                else:
                    if atualizar_colaborador_com_vinculos(reg, cpf, company_id, estrutura_id, vinculos):
                        stats['atualizados_dv'] += 1
                    else:
                        stats['erros'] += 1

    log(f"RESULTADO: Criados {stats['criados']}, Atualizados {stats['atualizados']}, DV Criados {stats['criados_dv']}, DV Atualizados {stats['atualizados_dv']}, Erros {stats['erros']}")
    return stats

def executar_cadastro(checkpoint, dias_inativacao, full_update=False):
    global estatisticas
    log("=== INICIANDO CADASTRO ===")
    cache_emp = processar_empresas()
    cache_est = processar_estruturas(cache_emp)

    # Verifica licença e armazena status
    estatisticas['licenca_disponivel'] = checar_limite_licenca("criar")

    stats = processar_colaboradores(cache_emp, cache_est, checkpoint, dias_inativacao, full_update)

    # Atualiza estatísticas globais
    estatisticas['criados'] = stats.get('criados', 0) + stats.get('criados_dv', 0)
    estatisticas['editados'] = stats.get('atualizados', 0) + stats.get('atualizados_dv', 0)
    # 'inativados' já foi atualizado dentro de inativar_desligados

    # Exibe relatório final
    log("\n" + "="*60)
    log("RELATÓRIO FINAL DA INTEGRAÇÃO")
    log("="*60)
    log(f"✅ Colaboradores criados com sucesso: {estatisticas['criados']}")
    log(f"✅ Colaboradores editados com sucesso: {estatisticas['editados']}")
    log(f"⚠️ Colaboradores inativados: {estatisticas['inativados']}")
    log(f"🔒 Licença disponível para novas criações: {estatisticas['licenca_disponivel']}")

    if estatisticas['erros_criacao']:
        log(f"\n❌ ERROS DE CRIAÇÃO ({len(estatisticas['erros_criacao'])}):")
        for cpf, msg in estatisticas['erros_criacao']:
            log(f"   CPF {cpf}: {msg}")

    if estatisticas['erros_edicao']:
        log(f"\n❌ ERROS DE EDIÇÃO ({len(estatisticas['erros_edicao'])}):")
        for cpf, msg in estatisticas['erros_edicao']:
            log(f"   CPF {cpf}: {msg}")

    if not estatisticas['erros_criacao'] and not estatisticas['erros_edicao']:
        log("\n✨ Nenhum erro registrado.")

    log("="*60)
    return True, stats

def main():
    global CONFIG
    parser = argparse.ArgumentParser()
    parser.add_argument('--dias', type=int, default=60, help='Dias para buscar alterações (inativação/afastamento)')
    parser.add_argument('--reset-checkpoint', action='store_true', help='Ignorar checkpoint e atualizar todos')
    parser.add_argument('--no-checkpoint', action='store_true', help='Não usar checkpoint (apenas criação)')
    args = parser.parse_args()

    rotacionar_log()

    try:
        CONFIG = carregar_config()
    except Exception as e:
        log(f"Erro config: {e}", "MAIN")
        return

    dias = args.dias if args.dias > 0 else None
    checkpoint = None
    full_update = False

    if args.reset_checkpoint:
        full_update = True
        log("--reset-checkpoint ativado: execução completa (todos colaboradores serão atualizados)", "MAIN")
    elif args.no_checkpoint:
        checkpoint = None
        full_update = False
        log("--no-checkpoint ativado: apenas criação de novos colaboradores", "MAIN")
    else:
        checkpoint = ler_checkpoint_colaborador()
        if checkpoint is None:
            full_update = True
            log("Arquivo de checkpoint não encontrado. Executando atualização completa (full update).", "MAIN")
        else:
            full_update = False
            log(f"Checkpoint encontrado: {checkpoint}", "MAIN")

    log(f"Dias para inativação/afastamento: {dias if dias else 'TODOS'}")
    sucesso, stats = executar_cadastro(checkpoint, dias, full_update)
    afast_sucesso = executar_afastamento(dias)

    if sucesso and not args.no_checkpoint:
        escrever_checkpoint_colaborador()
    log("FIM DA INTEGRAÇÃO")

if __name__ == "__main__":
    main()