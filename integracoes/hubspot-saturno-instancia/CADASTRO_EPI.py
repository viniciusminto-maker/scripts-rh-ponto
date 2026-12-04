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
import difflib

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
        "api_base_url": cfg.get("API", "base_url", fallback="https://faceum-api.dtfaceum.com/api"),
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
    url_teste = f"{CONFIG['api_base_url']}/company/list?limit=1"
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
    url = f"{CONFIG['api_base_url']}/user/login"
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

            # ========== PÓS-PROCESSAMENTO: GARANTE restrictEpiCostCenters ==========
            if method.upper() == "GET" and status == 200:
                try:
                    data = resp.json()
                    if isinstance(data, dict) and "restrictEpiCostCenters" not in data:
                        data["restrictEpiCostCenters"] = False
                        resp._content = json.dumps(data).encode('utf-8')
                        log("Campo 'restrictEpiCostCenters' adicionado como False na resposta GET.", "REQUEST")
                except:
                    pass
            # ======================================================================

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

def padronizar_cpf(cpf):
    """Retorna CPF com 11 dígitos (usa somente_digitos e zfill)."""
    if not cpf:
        return None
    digitos = somente_digitos(cpf)
    if digitos:
        return digitos.zfill(11)
    return None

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
    url  = f"{CONFIG['api_base_url']}/company/list"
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
    url         = f"{CONFIG['api_base_url']}/company/create"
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
    url  = f"{CONFIG['api_base_url']}/organizationalStructure/list"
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

    url     = f"{CONFIG['api_base_url']}/organizationalStructure/create"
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

# ========================== EPI FUNCTIONS CACHE ==========================
EPI_FUNCTIONS_CACHE = None

def carregar_funcoes_epi(token, base_url):
    global EPI_FUNCTIONS_CACHE
    if EPI_FUNCTIONS_CACHE is not None:
        return EPI_FUNCTIONS_CACHE
    EPI_FUNCTIONS_CACHE = buscar_todas_funcoes_epi(token, base_url)
    return EPI_FUNCTIONS_CACHE

def obter_epi_function_id_por_cargo(cargo_desc, token, base_url):
    """
    Retorna o ID da função EPI mais similar à descrição do cargo.
    Se não houver funções cadastradas, interrompe o script com erro.
    Se cargo_desc estiver vazio, retorna a primeira função disponível.
    """
    funcoes = carregar_funcoes_epi(token, base_url)
    if not funcoes:
        log("ERRO CRÍTICO: Nenhuma função EPI cadastrada na API. Não é possível determinar epiFunctionId.", "EPI")
        sys.exit(1)  # Interrompe a execução

    if not cargo_desc:
        # Sem descrição de cargo, usa a primeira função da lista (a mais "genérica")
        log(f"⚠️ Cargo vazio para colaborador. Usando primeira função EPI (ID {funcoes[0]['id']}).", "EPI")
        return funcoes[0]['id']

    desc_norm = normalizar_texto_epi(expandir_abreviacoes_epi(cargo_desc))
    if not desc_norm:
        log(f"⚠️ Descrição de cargo '{cargo_desc}' não pôde ser normalizada. Usando primeira função EPI.", "EPI")
        return funcoes[0]['id']

    melhor_id = None
    melhor_sim = -1
    for func in funcoes:
        sim = difflib.SequenceMatcher(None, desc_norm, func['norm']).ratio() * 100
        if sim > melhor_sim:
            melhor_sim = sim
            melhor_id = func['id']

    # Sempre retorna o melhor ID (se houver funções)
    if melhor_id is None:
        log(f"⚠️ Nenhuma similaridade encontrada para '{cargo_desc}'. Usando primeira função EPI.", "EPI")
        return funcoes[0]['id']

    return melhor_id

# ========================== COLABORADORES ==========================
def checar_limite_licenca(acao="criar"):
    if acao in ["inativar", "desligar", "editar", "atualizar"]:
        return True
    url  = f"{CONFIG['api_base_url']}/colaborador/checkCount"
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
    """
    Retorna todos os colaboradores do banco com a função (cargo) obtida via JOIN
    com hs_tb_01170 e HS_TB_01160.
    """
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT 
                NULLIF(LTRIM(RTRIM(CAST(F.NOME AS VARCHAR(100)))), '') AS NOME,
                F.MATRICULA,
                NULLIF(LTRIM(RTRIM(CAST(F.CPF AS VARCHAR(20)))), '') AS CPF,
                NULLIF(LTRIM(RTRIM(CAST(F.PIS AS VARCHAR(20)))), '') AS PIS,
                NULLIF(LTRIM(RTRIM(CAST(F.EMAIL AS VARCHAR(200)))), '') AS EMAIL,
                F.STATUS,
                F.DATA_ADMISSAO,
                NULLIF(LTRIM(RTRIM(CAST(F.CNPJ AS VARCHAR(20)))), '') AS CNPJ,
                NULLIF(LTRIM(RTRIM(CAST(F.CPF_EMPRESA AS VARCHAR(20)))), '') AS CPF_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(F.CEI_EMPRESA AS VARCHAR(20)))), '') AS CEI_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(F.COD_ESTRUTURA_ORG AS VARCHAR(50)))), '') AS COD_ESTRUTURA_ORG,
                NULLIF(LTRIM(RTRIM(CAST(C.DS_DESC_01160 AS VARCHAR(100)))), '') AS FUNCAO
            FROM DT_NEW_INT_SATURNO_FACEUM F
            LEFT JOIN hs_tb_01170 H ON H.NM_CODCH_HS_TB_01170 = F.MATRICULA
            LEFT JOIN HS_TB_01160 C ON C.PK_ID_01160 = H.FK_CARG_HS_TB_01170
            WHERE F.CPF IS NOT NULL
        """
        cursor.execute(query)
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
                "cod_estrutura_org": normalizar(r.COD_ESTRUTURA_ORG),
                "cargo": normalizar(r.FUNCAO)
            })
        log(f"✅ {len(colaboradores)} colaboradores encontrados no banco (total para criar)", "BANCO")
        return colaboradores
    except Exception as e:
        log(f"Erro ao buscar todos colaboradores: {e}", "ERRO")
        return []
    finally:
        conn.close()

def buscar_colaboradores_banco_para_atualizar(checkpoint):
    """Retorna colaboradores com DT_ULTIMA_ATUALIZACAO > checkpoint (sem instructor)."""
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        query = """
            SELECT 
                NULLIF(LTRIM(RTRIM(CAST(F.NOME AS VARCHAR(100)))), '') AS NOME,
                F.MATRICULA,
                NULLIF(LTRIM(RTRIM(CAST(F.CPF AS VARCHAR(20)))), '') AS CPF,
                NULLIF(LTRIM(RTRIM(CAST(F.PIS AS VARCHAR(20)))), '') AS PIS,
                NULLIF(LTRIM(RTRIM(CAST(F.EMAIL AS VARCHAR(200)))), '') AS EMAIL,
                F.STATUS,
                F.DATA_ADMISSAO,
                F.DT_ULTIMA_ATUALIZACAO,
                NULLIF(LTRIM(RTRIM(CAST(F.CNPJ AS VARCHAR(20)))), '') AS CNPJ,
                NULLIF(LTRIM(RTRIM(CAST(F.CPF_EMPRESA AS VARCHAR(20)))), '') AS CPF_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(F.CEI_EMPRESA AS VARCHAR(20)))), '') AS CEI_EMPRESA,
                NULLIF(LTRIM(RTRIM(CAST(F.COD_ESTRUTURA_ORG AS VARCHAR(50)))), '') AS COD_ESTRUTURA_ORG,
                NULLIF(LTRIM(RTRIM(CAST(C.DS_DESC_01160 AS VARCHAR(100)))), '') AS FUNCAO
            FROM DT_NEW_INT_SATURNO_FACEUM F
            LEFT JOIN hs_tb_01170 H ON H.NM_CODCH_HS_TB_01170 = F.MATRICULA
            LEFT JOIN HS_TB_01160 C ON C.PK_ID_01160 = H.FK_CARG_HS_TB_01170
            WHERE F.CPF IS NOT NULL
        """
        params = []
        if checkpoint:
            query += " AND F.DT_ULTIMA_ATUALIZACAO > ?"
            params.append(checkpoint)

        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e) or "Error converting" in str(e):
                log("Coluna DT_ULTIMA_ATUALIZACAO não encontrada. Buscando todos os colaboradores sem filtro.", "BANCO")
                cursor.execute(query.replace(" AND F.DT_ULTIMA_ATUALIZACAO > ?", ""))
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
                "cod_estrutura_org": normalizar(r.COD_ESTRUTURA_ORG),
                "cargo": normalizar(r.FUNCAO)
            })
        log(f"✅ {len(colaboradores)} colaboradores encontrados para atualização (checkpoint={checkpoint})", "BANCO")
        return colaboradores
    except Exception as e:
        log(f"Erro ao buscar colaboradores para atualizar: {e}", "ERRO")
        return []
    finally:
        conn.close()

def get_todos_colaboradores_api():
    """Busca todos os colaboradores da API com paginação segura."""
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
        resp = fazer_requisicao("GET", f"{CONFIG['api_base_url']}/colaborador/list", params=params)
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
    resp = fazer_requisicao("GET", f"{CONFIG['api_base_url']}/colaborador/getByCpf?cpf={cpf}")
    if resp and resp.status_code == 200:
        dados = resp.json()
        return dados.get('colaborador')
    return None

def criar_colaborador(registro, cpf, company_id, estrutura_id):
    if not checar_limite_licenca("criar"):
        log(f"❌ Limite de licença atingido para CPF {cpf}", "CRIAR")
        return False
    nome = registro.get('name', f"Colaborador {cpf}")
    matricula = registro.get('matricula', '0000')
    
    token = get_token_atual()
    epi_function_id = obter_epi_function_id_por_cargo(registro.get('cargo'), token, CONFIG['api_base_url'])  # nunca None
    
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
        "instructor": False,
        "epiFunctionId": epi_function_id,
        "epiModuleEnabled": True
    }
    if company_id is not None:
        payload["companyId"] = company_id
    if registro.get('admissionDate'):
        payload["admissionDate"] = registro['admissionDate']
    resp = fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/createApi", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        # Editar para adicionar email, pis, estrutura
        edit_payload = {
            "name": nome,
            "matricula": matricula,
            "cpf": cpf,
            "status": 1,
            "lider": False,
            "funcionario": True,
            "app": False,
            "web": False,
            "webAccessExpirationDate": None,
            "instructor": False,
            "epiFunctionId": epi_function_id,
            "epiModuleEnabled": True
        }
        if company_id is not None:
            edit_payload["companyId"] = company_id
        if estrutura_id is not None:
            edit_payload["organizationalStructureId"] = estrutura_id
        if registro.get('admissionDate'):
            edit_payload["admissionDate"] = registro['admissionDate']
        if registro.get('email') and email_valido(registro['email']):
            edit_payload["email"] = registro['email']
        if registro.get('pis'):
            edit_payload["pis"] = registro['pis']
        fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/edit", json_payload=edit_payload)
        return True
    elif resp and resp.status_code == 409:
        log(f"⚠️ Colaborador já existe: {cpf}", "CRIAR")
        return True
    return False

def atualizar_colaborador(registro, cpf, company_id, estrutura_id, status=1):
    """Atualiza dados do colaborador, preservando instructor, app, web da API."""
    colab_api = get_colaborador_por_cpf(cpf)
    if not colab_api:
        log(f"Colaborador {cpf} não encontrado na API - skip atualização", "ATUALIZAR")
        return False
    
    instructor_atual = colab_api.get('instructor', False)
    app_atual = colab_api.get('app', False)
    web_atual = colab_api.get('web', False)
    email_existente = colab_api.get('email')

    # Determinar epiFunctionId a partir do cargo (sempre retorna número)
    token = get_token_atual()
    epi_function_id = obter_epi_function_id_por_cargo(registro.get('cargo'), token, CONFIG['api_base_url'])

    if status == 2:
        payload = {
            "cpf": cpf,
            "status": 2,
            "epiFunctionId": epi_function_id,
            "epiModuleEnabled": True
        }
        acao = "INATIVAR"
    else:
        admission_date = registro.get('admissionDate')
        if admission_date and isinstance(admission_date, str) and len(admission_date) > 10:
            admission_date = admission_date[:10]
        
        payload = {
            "name": registro.get('name', f"Colaborador {cpf}"),
            "matricula": registro.get('matricula', '0000'),
            "cpf": cpf,
            "status": status,
            "lider": False,
            "funcionario": True,
            "app": app_atual,
            "web": web_atual,
            "webAccessExpirationDate": None,
            "instructor": instructor_atual,
            "epiFunctionId": epi_function_id,
            "epiModuleEnabled": True
        }
        
        # Define clockMethod baseado nos atributos atuais
        if email_existente and web_atual and app_atual:
            payload["clockMethod"] = 91
            log(f"Colaborador {cpf} possui email, web e app ativos → clockMethod=91")
        elif email_existente and web_atual and not app_atual:
            payload["clockMethod"] = 89
            log(f"Colaborador {cpf} possui email e web ativos, mas app inativo → clockMethod=89")
        elif email_existente and not web_atual and app_atual:
            payload["clockMethod"] = 3
            log(f"Colaborador {cpf} possui email e app ativos, mas web inativo → clockMethod=3")
        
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
        
        acao = "ATUALIZAR"

    resp = fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/edit", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        log(f"✅ Colaborador {acao}DO: {cpf}", "ATUALIZAR")
        return True
    else:
        log(f"❌ Falha ao {acao.lower()} colaborador: {cpf}", "ATUALIZAR")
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
                    cursor2.execute("""
                        SELECT TOP 1 F.NOME, C.DS_DESC_01160
                        FROM DT_NEW_INT_SATURNO_FACEUM F
                        LEFT JOIN hs_tb_01170 H ON H.NM_CODCH_HS_TB_01170 = F.MATRICULA
                        LEFT JOIN HS_TB_01160 C ON C.PK_ID_01160 = H.FK_CARG_HS_TB_01170
                        WHERE F.CPF = ?
                    """, cpf)
                    r2 = cursor2.fetchone()
                    if r2 and r2[0]:
                        nome = normalizar(r2[0])
                    cargo_banco = normalizar(r2[1]) if r2 and len(r2) > 1 else None
                    cursor2.close()
                except:
                    cargo_banco = None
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
                    "jobBindings": [],
                    "cargo": cargo_banco
                }
                if view_cadastro_existe:
                    try:
                        cursor3 = conn.cursor()
                        cursor3.execute("""
                            SELECT NOME, MATRICULA, PIS, DESC_CARGO
                            FROM DT_INTEGRA_SATURNO_FACEUM_DUPLOVINCULO
                            WHERE CPF = ?
                        """, cpf)
                        r3 = cursor3.fetchone()
                        if r3:
                            if r3[0]:
                                cols_por_cpf[cpf]["name"] = normalizar(r3[0])
                            if r3[1]:
                                cols_por_cpf[cpf]["matricula"] = str(r3[1])
                            if r3[2]:
                                cols_por_cpf[cpf]["pis"] = somente_digitos(r3[2])
                            if r3[3]:
                                cols_por_cpf[cpf]["cargo"] = normalizar(r3[3])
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

def get_vinculos_atuais_colaborador(cpf):
    colab = get_colaborador_por_cpf(cpf)
    if colab:
        return colab.get('jobBindings', [])
    return []

def comparar_vinculos(atuais, novos):
    atuais_dict = {f"{v.get('bindingNumber')}_{v.get('colaboradorCpf')}": v for v in atuais}
    novos_dict = {}
    for i, v in enumerate(novos, 1):
        chave = f"{i}_{v.get('colaboradorCpf')}"
        novos_dict[chave] = {
            "colaboradorCpf": v.get('colaboradorCpf'),
            "bindingNumber": i,
            "visible": True,
            "function": v.get('function', 'FUNÇÃO'),
            "isDeletable": False
        }
    cpfs_atuais = {v.get('colaboradorCpf') for v in atuais_dict.values()}
    cpfs_novos = {v.get('colaboradorCpf') for v in novos_dict.values()}
    remover = [v for v in atuais_dict.values() if v.get('colaboradorCpf') not in cpfs_novos]
    adicionar = [v for v in novos_dict.values() if v.get('colaboradorCpf') not in cpfs_atuais]
    manter = [v for v in atuais_dict.values() if v.get('colaboradorCpf') in cpfs_novos]
    return adicionar, remover, manter

def atualizar_colaborador_com_vinculos(registro, cpf_principal, company_id, estrutura_id, vinculos_novos):
    log(f"Atualizando vínculos para CPF: {cpf_principal}", "DUPLOV")
    colab_api = get_colaborador_por_cpf(cpf_principal)
    if not colab_api:
        return False
    instructor_atual = colab_api.get('instructor', False)
    app_atual = colab_api.get('app', False)
    web_atual = colab_api.get('web', False)
    email_existente = colab_api.get('email')

    token = get_token_atual()
    epi_function_id = obter_epi_function_id_por_cargo(registro.get('cargo'), token, CONFIG['api_base_url'])

    vinculos_atuais = get_vinculos_atuais_colaborador(cpf_principal)
    adicionar, remover, manter = comparar_vinculos(vinculos_atuais, vinculos_novos)
    if not adicionar and not remover:
        log(f"Nenhuma alteração nos vínculos", "DUPLOV")
        return True
    todos_vinculos = list(manter)
    next_binding = len(todos_vinculos) + 1
    for v in adicionar:
        v['bindingNumber'] = next_binding
        todos_vinculos.append(v)
        next_binding += 1
    matricula = vinculos_novos[0].get('matricula', '0000') if vinculos_novos else registro.get('matricula', '0000')
    payload = {
        "name": registro.get('name', 'NOME'),
        "matricula": matricula,
        "cpf": cpf_principal,
        "status": 1,
        "lider": False,
        "funcionario": True,
        "app": app_atual,
        "web": web_atual,
        "instructor": instructor_atual,
        "jobBindingEnabled": True,
        "jobBindings": todos_vinculos,
        "epiFunctionId": epi_function_id,
        "epiModuleEnabled": True
    }
    
    if email_existente and web_atual and app_atual:
        payload["clockMethod"] = 91
        log(f"Colaborador {cpf_principal} possui email, web e app ativos → clockMethod=91")
    elif email_existente and web_atual and not app_atual:
        payload["clockMethod"] = 89
        log(f"Colaborador {cpf_principal} possui email e web ativos, mas app inativo → clockMethod=89")
    elif email_existente and not web_atual and app_atual:
        payload["clockMethod"] = 3
        log(f"Colaborador {cpf_principal} possui email e app ativos, mas web inativo → clockMethod=3")

    if company_id:
        payload["companyId"] = company_id
    if estrutura_id:
        payload["organizationalStructureId"] = estrutura_id
    if registro.get('admissionDate'):
        payload["admissionDate"] = registro['admissionDate']
    if registro.get('pis'):
        payload["pis"] = registro['pis']
    resp = fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/edit", json_payload=payload)
    return resp and resp.status_code in (200, 201)

def criar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
    if not checar_limite_licenca("criar"):
        return False
    nome = registro.get('name', f"Colaborador {cpf}")
    matricula = registro.get('matricula', '0000')
    admission_date = registro.get('admissionDate')
    
    token = get_token_atual()
    epi_function_id = obter_epi_function_id_por_cargo(registro.get('cargo'), token, CONFIG['api_base_url'])
    
    payload = {
        "name": nome, "matricula": matricula, "cpf": cpf,
        "status": 1, "lider": False, "funcionario": True,
        "app": False, "web": False, "clockMethod": 3,
        "instructor": False,
        "epiFunctionId": epi_function_id,
        "epiModuleEnabled": True
    }
    if company_id:
        payload["companyId"] = company_id
    if admission_date:
        payload["admissionDate"] = admission_date
    resp = fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/createApi", json_payload=payload)
    if resp and resp.status_code in (200, 201):
        job_bindings = []
        for i, v in enumerate(vinculos, 1):
            binding = {
                "colaboradorCpf": cpf, "bindingNumber": i,
                "visible": True, "function": v.get('function', 'FUNÇÃO'),
                "isDeletable": False
            }
            if company_id:
                binding["companyId"] = company_id
            job_bindings.append(binding)
        edit_payload = {
            "name": nome, "matricula": matricula, "cpf": cpf,
            "status": 1, "lider": False, "funcionario": True,
            "app": False, "web": False, "instructor": False,
            "jobBindingEnabled": True, "jobBindings": job_bindings,
            "epiFunctionId": epi_function_id,
            "epiModuleEnabled": True
        }
        if company_id:
            edit_payload["companyId"] = company_id
        if estrutura_id:
            edit_payload["organizationalStructureId"] = estrutura_id
        if admission_date:
            edit_payload["admissionDate"] = admission_date
        if registro.get('pis'):
            edit_payload["pis"] = registro['pis']
        fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/edit", json_payload=edit_payload)
        return True
    elif resp and resp.status_code == 409:
        return True
    return False

def atualizar_colaborador_dv(registro, cpf, company_id, estrutura_id, vinculos):
    colab_api = get_colaborador_por_cpf(cpf)
    if not colab_api:
        return False
    app_atual = colab_api.get('app', False)
    web_atual = colab_api.get('web', False)
    instructor_atual = colab_api.get('instructor', False)
    email_existente = colab_api.get('email')

    token = get_token_atual()
    epi_function_id = obter_epi_function_id_por_cargo(registro.get('cargo'), token, CONFIG['api_base_url'])

    job_bindings = []
    for i, v in enumerate(vinculos, 1):
        binding = {
            "colaboradorCpf": cpf, "bindingNumber": i,
            "visible": True, "function": v.get('function', 'FUNÇÃO'),
            "isDeletable": False
        }
        if company_id:
            binding["companyId"] = company_id
        job_bindings.append(binding)
    payload = {
        "name": registro.get('name', f"Colaborador {cpf}"),
        "matricula": registro.get('matricula', '0000'),
        "cpf": cpf,
        "status": 1,
        "lider": False,
        "funcionario": True,
        "app": app_atual,
        "web": web_atual,
        "instructor": instructor_atual,
        "webAccessExpirationDate": None,
        "jobBindingEnabled": True,
        "jobBindings": job_bindings,
        "epiFunctionId": epi_function_id,
        "epiModuleEnabled": True
    }
    
    if email_existente and web_atual and app_atual:
        payload["clockMethod"] = 91
        log(f"Colaborador {cpf} possui email, web e app ativos → clockMethod=91")
    elif email_existente and web_atual and not app_atual:
        payload["clockMethod"] = 89
        log(f"Colaborador {cpf} possui email e web ativos, mas app inativo → clockMethod=89")
    elif email_existente and not web_atual and app_atual:
        payload["clockMethod"] = 3
        log(f"Colaborador {cpf} possui email e app ativos, mas web inativo → clockMethod=3")

    if company_id:
        payload["companyId"] = company_id
    if estrutura_id:
        payload["organizationalStructureId"] = estrutura_id
    if registro.get('admissionDate'):
        payload["admissionDate"] = registro['admissionDate']
    if registro.get('pis'):
        payload["pis"] = registro['pis']
    resp = fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/edit", json_payload=payload)
    return resp and resp.status_code in (200, 201)

# ========================== INATIVAR DESLIGADOS ==========================
def buscar_cpfs_desligados(dias=None):
    conn = conectar_banco()
    if not conn:
        return []
    try:
        cursor = conn.cursor()
        subquery = """
            SELECT
                F.CPF,
                MAX(NULLIF(LTRIM(RTRIM(CAST(F.NOME AS VARCHAR(100)))), '')) AS NOME,
                MAX(F.MATRICULA) AS MATRICULA,
                MAX(NULLIF(LTRIM(RTRIM(CAST(F.PIS AS VARCHAR(20)))), '')) AS PIS,
                MAX(NULLIF(LTRIM(RTRIM(CAST(F.EMAIL AS VARCHAR(200)))), '')) AS EMAIL,
                MAX(F.DATA_ADMISSAO) AS DATA_ADMISSAO,
                MAX(NULLIF(LTRIM(RTRIM(CAST(F.CNPJ AS VARCHAR(20)))), '')) AS CNPJ,
                MAX(NULLIF(LTRIM(RTRIM(CAST(F.CPF_EMPRESA AS VARCHAR(20)))), '')) AS CPF_EMPRESA,
                MAX(NULLIF(LTRIM(RTRIM(CAST(F.CEI_EMPRESA AS VARCHAR(20)))), '')) AS CEI_EMPRESA,
                MAX(NULLIF(LTRIM(RTRIM(CAST(F.COD_ESTRUTURA_ORG AS VARCHAR(50)))), '')) AS COD_ESTRUTURA_ORG,
                MAX(NULLIF(LTRIM(RTRIM(CAST(C.DS_DESC_01160 AS VARCHAR(100)))), '')) AS FUNCAO,
                MAX(CASE WHEN F.STATUS = 1 THEN 1 ELSE 0 END) AS TEM_ATIVO
            FROM DT_NEW_INT_SATURNO_FACEUM F
            LEFT JOIN hs_tb_01170 H ON H.NM_CODCH_HS_TB_01170 = F.MATRICULA
            LEFT JOIN HS_TB_01160 C ON C.PK_ID_01160 = H.FK_CARG_HS_TB_01170
            WHERE F.CPF IS NOT NULL
        """
        params = []
        if dias and dias > 0:
            subquery += " AND F.DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())"
            params.append(dias)
        subquery += " GROUP BY F.CPF"
        query = f"""
            SELECT CPF, NOME, MATRICULA, PIS, EMAIL, DATA_ADMISSAO,
                   CNPJ, CPF_EMPRESA, CEI_EMPRESA, COD_ESTRUTURA_ORG, FUNCAO
            FROM ({subquery}) AS CPF_STATUS
            WHERE TEM_ATIVO = 0
        """
        try:
            cursor.execute(query, params)
        except Exception as e:
            if "Invalid column name" in str(e):
                log("Coluna DATA_ULTIMA_ALTERACAO não encontrada. Buscando todos.", "INATIVAR")
                query_sem = query.replace(" AND F.DATA_ULTIMA_ALTERACAO >= DATEADD(day, -?, GETDATE())", "")
                cursor.execute(query_sem)
            else:
                raise
        desligados = []
        for r in cursor.fetchall():
            cpf = somente_digitos(r.CPF)
            if cpf:
                desligados.append({
                    "cpf": cpf, "name": normalizar(r.NOME) or "NOME",
                    "matricula": str(r.MATRICULA) if r.MATRICULA else "0000",
                    "pis": somente_digitos(r.PIS), "email": normalizar(r.EMAIL),
                    "admissionDate": r.DATA_ADMISSAO,
                    "cnpj": somente_digitos(r.CNPJ), "cpf_empresa": somente_digitos(r.CPF_EMPRESA),
                    "cei_empresa": somente_digitos(r.CEI_EMPRESA),
                    "cod_estrutura_org": normalizar(r.COD_ESTRUTURA_ORG),
                    "cargo": normalizar(r.FUNCAO)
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
        if atualizar_colaborador(d, cpf, company_id, estrutura_id, status=2):
            inativados += 1
    log(f"Inativados agora: {inativados}", "INATIVAR")

# ========================== AFASTAMENTO ==========================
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
        resp = fazer_requisicao("GET", f"{CONFIG['api_base_url']}/colaborador/list", params=params)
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
        removidos = 0
        for cpf in list(bloqueios_api.keys()):
            if cpf not in bloqueios_banco:
                # Busca o colaborador atual para obter o cargo
                colab = get_colaborador_por_cpf(cpf)
                cargo = colab.get('cargo') if colab else None  # a API pode não ter esse campo; tentaremos do banco
                # Para este caso, como não temos o cargo do banco aqui, usamos a função padrão:
                # O ideal seria buscar o cargo do banco, mas como fallback usamos a primeira função
                token = get_token_atual()
                # Tentamos obter o cargo do banco via consulta
                cargo_banco = None
                if cpf:
                    conn = conectar_banco()
                    if conn:
                        try:
                            cursor = conn.cursor()
                            cursor.execute("""
                                SELECT TOP 1 C.DS_DESC_01160
                                FROM DT_NEW_INT_SATURNO_FACEUM F
                                LEFT JOIN hs_tb_01170 H ON H.NM_CODCH_HS_TB_01170 = F.MATRICULA
                                LEFT JOIN HS_TB_01160 C ON C.PK_ID_01160 = H.FK_CARG_HS_TB_01170
                                WHERE F.CPF = ?
                            """, cpf)
                            row = cursor.fetchone()
                            if row and row[0]:
                                cargo_banco = normalizar(row[0])
                            conn.close()
                        except:
                            pass
                epi_id = obter_epi_function_id_por_cargo(cargo_banco, token, CONFIG['api_base_url'])
                payload = {
                    "cpf": cpf,
                    "blockedRegisterType": 0,
                    "initialBlockedRegister": None,
                    "endBlockedRegister": None,
                    "epiFunctionId": epi_id,
                    "epiModuleEnabled": True
                }
                resp = fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/edit", json_payload=payload)
                if resp and resp.status_code == 200:
                    removidos += 1
        atualizados = 0
        for cpf, dados in bloqueios_banco.items():
            # Busca o cargo do banco para este CPF
            cargo_banco = None
            conn = conectar_banco()
            if conn:
                try:
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT TOP 1 C.DS_DESC_01160
                        FROM DT_NEW_INT_SATURNO_FACEUM F
                        LEFT JOIN hs_tb_01170 H ON H.NM_CODCH_HS_TB_01170 = F.MATRICULA
                        LEFT JOIN HS_TB_01160 C ON C.PK_ID_01160 = H.FK_CARG_HS_TB_01170
                        WHERE F.CPF = ?
                    """, cpf)
                    row = cursor.fetchone()
                    if row and row[0]:
                        cargo_banco = normalizar(row[0])
                    conn.close()
                except:
                    pass
            token = get_token_atual()
            epi_id = obter_epi_function_id_por_cargo(cargo_banco, token, CONFIG['api_base_url'])
            payload = {
                "cpf": cpf,
                "blockedRegisterType": dados['tipo'],
                "initialBlockedRegister": str(dados['dt_inicio']).split()[0] if dados['dt_inicio'] else None,
                "webAccessExpirationDate": None,
                "endBlockedRegister": str(dados['dt_fim']).split()[0] if dados['dt_fim'] else None,
                "epiFunctionId": epi_id,
                "epiModuleEnabled": True
            }
            resp = fazer_requisicao("POST", f"{CONFIG['api_base_url']}/colaborador/edit", json_payload=payload)
            if resp and resp.status_code == 200:
                atualizados += 1
        log(f"Removidos: {removidos}, Atualizados: {atualizados}", "AFASTAMENTO")
        return True
    except Exception as e:
        log(f"Erro afastamento: {e}", "AFASTAMENTO")
        return False

# ========================== VINCULAÇÃO EPI (integrado do EPI) ==========================
ABREVIACOES_EPI = {
    r'\beng\.?\b': 'engenheiro',
    r'\baux\.?\b': 'auxiliar',
    r'\bjr\b': 'junior',
    r'\binst\b': 'instalador',
    r'\bsr\b': 'senior',
    r'\bsnr\b': 'senior',
    r'\balmox\b': 'almoxarifado',
    r'\badm\.?\b': 'administrador',
    r'\btec\.?\b': 'tecnico',
}

def expandir_abreviacoes_epi(texto: str) -> str:
    if not texto:
        return texto
    texto_exp = texto.lower()
    for padrao, extenso in ABREVIACOES_EPI.items():
        texto_exp = re.sub(padrao, extenso, texto_exp, flags=re.IGNORECASE)
    return texto_exp

def normalizar_texto_epi(texto: str) -> str:
    if not texto:
        return ""
    texto = texto.lower().strip()
    substituicoes = {
        'á': 'a', 'à': 'a', 'ã': 'a', 'â': 'a',
        'é': 'e', 'è': 'e', 'ê': 'e',
        'í': 'i', 'ì': 'i', 'î': 'i',
        'ó': 'o', 'ò': 'o', 'õ': 'o', 'ô': 'o',
        'ú': 'u', 'ù': 'u', 'û': 'u',
        'ç': 'c',
    }
    for orig, dest in substituicoes.items():
        texto = texto.replace(orig, dest)
    texto = re.sub(r'[^\w\s]', ' ', texto)
    texto = re.sub(r'\s+', ' ', texto)
    return texto.strip()

def buscar_todas_funcoes_epi(token, base_url):
    url = f"{base_url}/epiFunction"
    headers = {'Authorization': f'Bearer {token}'}
    todas = []
    page = 0
    size = 100

    log("Carregando todas as funções EPI da API...", "EPI")
    while True:
        params = {'page': page, 'size': size, 'showInactive': False}
        try:
            resp = SESSION.get(url, headers=headers, params=params, timeout=30)
            if resp.status_code != 200:
                log(f"Erro ao buscar funções EPI (status {resp.status_code})", "EPI")
                break

            data = resp.json()
            if isinstance(data, dict):
                items = data.get('data', [])
                total_pages = data.get('totalPages', 1)
            else:
                items = data
                total_pages = 1

            if not items:
                break

            for item in items:
                if item.get('description'):
                    desc_raw = item['description']
                    desc_norm = normalizar_texto_epi(expandir_abreviacoes_epi(desc_raw))
                    todas.append({
                        'id': item['id'],
                        'description': desc_raw,
                        'code': item.get('code', ''),
                        'norm': desc_norm
                    })

            log(f"Página {page} carregada ({len(items)} funções EPI)", "EPI")
            page += 1
            if page >= total_pages:
                break
            time.sleep(0.5)
        except Exception as e:
            log(f"Exceção ao buscar funções EPI: {e}", "EPI")
            break

    log(f"Total de funções EPI carregadas: {len(todas)}", "EPI")
    return todas

# ========================== PROCESSAMENTO PRINCIPAL ==========================
def processar_colaboradores(cache_empresas, cache_estruturas, checkpoint, dias_inativacao):
    log("="*60, "PROCESSANDO COLABORADORES")
    colaboradores_api = get_todos_colaboradores_api()
    cpfs_existentes = set(colaboradores_api.keys())
    stats = {'criados': 0, 'criados_dv': 0, 'atualizados': 0, 'atualizados_dv': 0, 'ativados': 0, 'erros': 0}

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

    if checkpoint:
        log(f"🟡 ATUALIZANDO COLABORADORES MODIFICADOS APÓS {checkpoint}")
        alterados = buscar_colaboradores_banco_para_atualizar(checkpoint)
        for reg in alterados:
            cpf = reg['cpf']
            if cpf not in cpfs_existentes:
                log(f"CPF {cpf} não existe na API - ignorado")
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
    else:
        log("Sem checkpoint, nenhuma atualização incremental.")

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

    inativar_desligados(cache_empresas, cache_estruturas, dias_inativacao)

    log(f"RESULTADO: Criados {stats['criados']}, Atualizados {stats['atualizados']}, DV Criados {stats['criados_dv']}, DV Atualizados {stats['atualizados_dv']}, Erros {stats['erros']}")
    return stats

def executar_cadastro(checkpoint, dias_inativacao):
    log("=== INICIANDO CADASTRO ===")
    cache_emp = processar_empresas()
    cache_est = processar_estruturas(cache_emp)
    stats = processar_colaboradores(cache_emp, cache_est, checkpoint, dias_inativacao)

    log("🔗 Vinculação EPI integrada ao fluxo de colaboradores.", "EPI")
    return True, stats

def main():
    global CONFIG
    parser = argparse.ArgumentParser()
    parser.add_argument('--dias', type=int, default=30, help='Dias para buscar alterações (inativação/afastamento)')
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
    if args.reset_checkpoint:
        checkpoint = None
    elif args.no_checkpoint:
        checkpoint = None
    else:
        checkpoint = ler_checkpoint_colaborador()
    log(f"Checkpoint: {checkpoint or 'NENHUM'}")
    log(f"Dias para inativação/afastamento: {dias if dias else 'TODOS'}")
    sucesso, stats = executar_cadastro(checkpoint, dias)
    afast_sucesso = executar_afastamento(dias)
    if sucesso and not args.no_checkpoint and not args.reset_checkpoint:
        escrever_checkpoint_colaborador()
    log("FIM DA INTEGRAÇÃO")

if __name__ == "__main__":
    main()
