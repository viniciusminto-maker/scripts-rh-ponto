#!/usr/bin/env python3
import sys
import subprocess
import ensurepip
import os
import argparse
import json
from datetime import datetime, timedelta
import configparser
from importlib.metadata import distribution, PackageNotFoundError
import requests
import pyodbc
import time
import ctypes
import zipfile

# --- Esconder janela do console ---
def esconder_janela():
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except:
        pass

try:
    esconder_janela()
except:
    pass

# --- Dependências & Sessão HTTP ---
def garantir_pip():
    try:
        import pip
    except ImportError:
        ensurepip.bootstrap(upgrade=True)

def checar_e_instalar(pkg, spec=None):
    try:
        distribution(pkg)
    except PackageNotFoundError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", spec or pkg])

garantir_pip()
checar_e_instalar("requests", "requests>=2.25.0")
checar_e_instalar("pyodbc", "pyodbc>=4.0.0")
checar_e_instalar("configparser", "configparser>=5.0.0")

SESSION = requests.Session()
SESSION.headers.update({"Content-Type": "application/json"})

# --- Cache de Token ---
TOKEN_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token_cache.json")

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

# --- Rotação de logs (a cada 3 dias) - CORRIGIDA ---
ULTIMA_ROTACAO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ultima_rotacao_log_ponto.txt")
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "integracao_ponto.log")

def rotacionar_log():
    """Verifica se o último log tem mais de 3 dias e, se sim, zipa e limpa o arquivo atual."""
    os.makedirs(LOG_DIR, exist_ok=True)
    if not os.path.exists(LOG_FILE):
        return

    ultima_rotacao = None
    if os.path.exists(ULTIMA_ROTACAO_FILE):
        with open(ULTIMA_ROTACAO_FILE, "r", encoding="utf-8") as f:
            try:
                dt_str = f.read().strip()
                # Converte para datetime e depois extrai a data (date)
                ultima_rotacao = datetime.strptime(dt_str, "%Y-%m-%d").date()
            except:
                pass

    hoje = datetime.now().date()
    if ultima_rotacao is None or (hoje - ultima_rotacao).days >= 3:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_name = f"ponto_{timestamp}.zip"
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

# --- Argumentos CLI ---
def valid_days(s):
    try:
        v = int(s)
        if v < 1:
            raise ValueError
        return v
    except:
        raise argparse.ArgumentTypeError(f"Número inválido de dias: '{s}'. Deve ser inteiro ≥ 1.")

parser = argparse.ArgumentParser(description="Módulo de Ponto - Execução Única")
parser.add_argument('-d', '--days', type=valid_days, default=7,
                    help='Qtd de dias anteriores a serem processados (padrão: 7)')
args = parser.parse_args()

# --- Log (função após definição da rotação) ---
def log(msg, script="PONTO"):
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
    script_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(script_dir, "config.ini")
    
    if not os.path.exists(config_path):
        raise Exception(f"Arquivo config.ini não encontrado em: {config_path}")
    
    cfg.read(config_path, encoding="utf-8")
    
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
        conn_str = (
            f"DRIVER={{ODBC Driver 17 for SQL Server}};"
            f"SERVER={CONFIG['db_server']};"
            f"DATABASE={CONFIG['db_database']};"
            f"UID={CONFIG['db_username']};PWD={CONFIG['db_password']};"
        )
        return pyodbc.connect(conn_str, autocommit=False)
    except Exception as e:
        log(f"ERRO conexão banco: {e}", "DATABASE")
        return None

def obter_token(force_new=False):
    """Obtém um token válido, usando cache se possível."""
    if not force_new:
        token_cache = carregar_token_do_cache()
        if token_cache:
            return token_cache

    url = 'https://faceum-api.dtfaceum.com/api/user/login'
    creds = {'username': CONFIG['api_username'], 'password': CONFIG['api_password']}
    
    try:
        r = SESSION.post(url, json=creds, timeout=30)
        r.raise_for_status()
        t = r.headers.get('Authorization')
        if not t:
            raise Exception("Token não retornado")
        t = t.replace('Bearer ', '')
        log("Token obtido com sucesso", "AUTH")
        salvar_token_no_cache(t)
        return t
    except Exception as e:
        log(f"Falha ao obter token: {e}", "AUTH")
        return None

def obter_intervalo():
    dias = args.days
    agora = datetime.now()
    inicio = agora - timedelta(days=dias)
    return int(inicio.timestamp() * 1000), int(agora.timestamp() * 1000)

def inserir_dados(dados, inicio_ms, fim_ms):
    """Insere os dados na TAB_INTEGRACAO_SAIDA sem duplicar - Versão SQL 2014"""
    log("Conectando banco...", "MARCACOES")
    
    conn = None
    try:
        conn = conectar_banco()
        if not conn:
            return False
        
        cur = conn.cursor()

        # Buscar máximo SEQ_REGISTRO
        cur.execute("SELECT ISNULL(MAX(SEQ_REGISTRO), 0) FROM dbo.TAB_INTEGRACAO_SAIDA")
        row = cur.fetchone()
        seq = row[0] if row else 0

        cutoff = datetime.fromtimestamp(inicio_ms / 1000)
        
        # Buscar registros existentes usando a UNIQUE constraint da tabela
        log("Verificando registros existentes...", "MARCACOES")
        cur.execute("""
            SELECT CPF, DATA_HORA_REGISTRO 
            FROM dbo.TAB_INTEGRACAO_SAIDA
            WHERE DATA_HORA_REGISTRO >= ?
        """, cutoff)
        
        existentes = set()
        for r in cur.fetchall():
            cpf_banco = str(r[0]) if r[0] is not None else ""
            dt_minuto = r[1].replace(second=0, microsecond=0)
            existentes.add((cpf_banco, dt_minuto))

        batch = []
        registros_novos = 0
        registros_ignorados = 0
        cpfs_concatenados = 0
        
        for ent in dados.get('data', []):
            cnpj = ent.get('cpfOrCnpj') or ent.get('CNPJ')
            afd = ent.get('afdSerialNumber')

            # Correção do afd/nro
            if afd is None or str(afd).lower() == "null" or not str(afd).isdigit():
                nro = 34714920001910000
            else:
                nro = int(f"3471492000191{str(afd).zfill(4)}")

            for clk in ent.get('clocks', []):
                cpf = clk.get('colaboradorCpf')
                pis = clk.get('colaboradorPis')
                dt_str = clk.get('dateTime')
                job_binding = clk.get('jobBindingNumber')
                
                if not dt_str or cpf is None:
                    continue
                    
                try:
                    # Converter para datetime e arredondar para o minuto
                    dt = datetime.fromisoformat(dt_str.replace('Z', '+00:00'))
                    dt = dt.replace(second=0, microsecond=0)
                except:
                    continue
                
                # CONVERTER CPF PARA STRING
                cpf_str = str(cpf)
                
                # --- REGRA DE DUPLO VÍNCULO (CORRIGIDA) ---
                vinculo_num = None
                if job_binding is not None:
                    # Verifica se é booleano False (deve ser tratado como sem vínculo)
                    if isinstance(job_binding, bool) and job_binding is False:
                        log(f"ℹ️ jobBindingNumber=false (booleano), CPF puro: {cpf_str}", "MARCACOES")
                    else:
                        # Tenta converter para número (aceita int, float e string numérica)
                        try:
                            num = float(job_binding)
                            if num.is_integer():
                                vinculo_num = int(num)
                            else:
                                vinculo_num = num  # raro, mas pode acontecer
                        except (ValueError, TypeError):
                            # Não é número
                            pass

                if vinculo_num is not None:
                    cpf_str = str(vinculo_num) + cpf_str
                    cpfs_concatenados += 1
                    log(f"🔗 Com vínculo {vinculo_num} -> CPF: {cpf_str}", "MARCACOES")
                else:
                    # Sem vínculo (log adicional para debug)
                    if job_binding is not None and not (isinstance(job_binding, bool) and job_binding is False):
                        log(f"ℹ️ Sem vínculo (valor recebido: {job_binding}), CPF puro: {cpf_str}", "MARCACOES")
                    # Caso contrário, já foi logado acima
                
                # Verificar se já existe (pela UNIQUE constraint)
                chave = (cpf_str, dt)
                if chave in existentes:
                    registros_ignorados += 1
                    continue
                    
                seq += 1
                batch.append((
                    str(pis)[:12] if pis is not None else None,
                    cpf_str[:12],   # Agora o CPF pode ter 12 caracteres
                    dt, 
                    seq, 
                    nro, 
                    0, 
                    str(cnpj)[:14] if cnpj is not None else None,
                    datetime.now()  # DT_INSERCAO
                ))
                existentes.add(chave)
                registros_novos += 1

        if not batch:
            log(f"Nada a inserir (ignorados: {registros_ignorados})", "MARCACOES")
            return True

        log(f"Preparando {len(batch)} registros para inserção...", "MARCACOES")
        log(f"📊 Estatísticas: {registros_novos} novos, {registros_ignorados} ignorados, {cpfs_concatenados} com vínculo", "MARCACOES")

        # Inserir em blocos de 100 registros
        registros_inseridos = 0
        for i in range(0, len(batch), 100):
            bloco = batch[i:i+100]
            try:
                cur.executemany("""
                    INSERT INTO dbo.TAB_INTEGRACAO_SAIDA 
                    (PIS, CPF, DATA_HORA_REGISTRO, SEQ_REGISTRO, NRO_SERIE_AFD, STATUS_IMPORT, CNPJ, DT_INSERCAO)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, bloco)
                conn.commit()
                registros_inseridos += len(bloco)
                log(f"⏳ {registros_inseridos} registros inseridos...", "MARCACOES")
            except pyodbc.IntegrityError as e:
                # Erro de unique constraint - ignorar duplicatas
                if "Violation of UNIQUE KEY constraint" in str(e):
                    log(f"⚠️ Registro duplicado ignorado no bloco", "MARCACOES")
                    conn.rollback()
                    # Inserir um por um para identificar duplicatas
                    for reg in bloco:
                        try:
                            cur.execute("""
                                INSERT INTO dbo.TAB_INTEGRACAO_SAIDA 
                                (PIS, CPF, DATA_HORA_REGISTRO, SEQ_REGISTRO, NRO_SERIE_AFD, STATUS_IMPORT, CNPJ, DT_INSERCAO)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """, reg)
                            conn.commit()
                            registros_inseridos += 1
                        except pyodbc.IntegrityError:
                            conn.rollback()
                            registros_ignorados += 1
                        except Exception as e2:
                            log(f"❌ Erro ao inserir registro: {e2}", "MARCACOES")
                            conn.rollback()
                else:
                    raise
        
        log(f"✅ Inseridos: {registros_inseridos} (ignorados: {registros_ignorados})", "MARCACOES")
        
        if cpfs_concatenados > 0:
            log(f"✅ {cpfs_concatenados} registros com duplo vínculo inseridos!", "MARCACOES")
        
        return True

    except Exception as e:
        log(f"❌ Erro na inserção: {e}", "MARCACOES")
        if conn:
            try:
                conn.rollback()
            except:
                pass
        return False
    finally:
        if conn:
            try:
                conn.close()
            except:
                pass

def executar_marcacoes():
    log("="*50, "MARCACOES")
    log("Iniciando coleta de marcações...", "MARCACOES")
    
    token = obter_token()
    if not token:
        log("❌ Falha ao obter token", "MARCACOES")
        return False
    
    inicio_ms, fim_ms = obter_intervalo()
    body = {
        'beginningMilliseconds': inicio_ms,
        'endingMilliseconds': fim_ms,
        'timezone': 'America/Sao_Paulo',
        'sentAfterMilliseconds': inicio_ms,
        'showEvents': True,
        'hideExportAfd': True
    }
    
    url = 'https://faceum-api.dtfaceum.com/api/report/getClocksForApi'
    
    try:
        log("Solicitando dados da API...", "MARCACOES")
        r = SESSION.post(url, 
                        headers={'Authorization': f'Bearer {token}'}, 
                        json=body, 
                        timeout=120)
        
        # Se 401, tenta renovar o token uma vez
        if r.status_code == 401:
            log("Token expirou durante a requisição, renovando...", "MARCACOES")
            token = obter_token(force_new=True)
            if not token:
                log("❌ Não foi possível renovar o token", "MARCACOES")
                return False
            # Refaz a requisição com o novo token
            r = SESSION.post(url,
                            headers={'Authorization': f'Bearer {token}'},
                            json=body,
                            timeout=120)
        
        r.raise_for_status()
        dados = r.json()
        
        total_empresas = len(dados.get('data', []))
        log(f"Registros recebidos: {total_empresas} empresas", "MARCACOES")
        
        if total_empresas > 0:
            return inserir_dados(dados, inicio_ms, fim_ms)
        else:
            log("Nenhum dado retornado pela API", "MARCACOES")
            return True
            
    except Exception as e:
        log(f"❌ Erro na requisição: {e}", "MARCACOES")
        return False

# --- MAIN ---
def main():
    global CONFIG
    
    # Rotação de log (antes de qualquer gravação)
    rotacionar_log()
    
    try:
        CONFIG = carregar_config()
        log("✅ Configurações carregadas", "SISTEMA")
    except Exception as e:
        log(f"❌ Erro config: {e}", "SISTEMA")
        return
    
    log("="*60, "SISTEMA")
    log("🚀 EXECUÇÃO ÚNICA - INTEGRAÇÃO PONTO", "SISTEMA")
    log(f"📊 Processando últimos {args.days} dias", "SISTEMA")
    log("="*60, "SISTEMA")
    
    resultado = executar_marcacoes()
    
    if resultado:
        log("✅ Execução concluída com sucesso!", "SISTEMA")
    else:
        log("❌ Execução finalizada com erros", "SISTEMA")
    
    log("="*60, "SISTEMA")

if __name__ == "__main__":
    main()
