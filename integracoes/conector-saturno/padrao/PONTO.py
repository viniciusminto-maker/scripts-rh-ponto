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
from importlib.metadata import distribution, PackageNotFoundError
import requests
import pyodbc
import socket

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

# --- Argumentos CLI ---
def valid_days(s):
    try:
        v = int(s)
        if v < 1:
            raise ValueError
        return v
    except:
        raise argparse.ArgumentTypeError(f"Número inválido de dias: '{s}'. Deve ser inteiro ≥ 1.")

parser = argparse.ArgumentParser(description="Módulo de Ponto com dias customizáveis")
parser.add_argument('-d', '--days', type=valid_days, default=30,
                    help='Qtd de dias anteriores a serem processados (padrão: 7)')
args = parser.parse_args()

# --- Checkpoint e Configurações ---
CHECKPOINT = os.path.join(os.path.dirname(__file__), ".ponto_checkpoint")
LOG_FILE = os.path.join(os.getcwd(), "integracao_ponto.log")
MAX_LOG_LINES = 12000

def log(msg, script="PONTO"):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{script}] {msg}"
    print(line)
    
    # Escrever no log com UTF-8
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    
    # Rotação de logs com tratamento robusto de encoding
    if os.path.exists(LOG_FILE):
        try:
            # Tentar UTF-8 primeiro
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except UnicodeDecodeError:
            try:
                # Se falhar, tentar Latin-1
                with open(LOG_FILE, "r", encoding="latin-1") as f:
                    lines = f.readlines()
            except Exception as e:
                # Se ainda falhar, criar novo arquivo
                log(f"Erro ao ler log: {e}. Recriando arquivo.", "LOG")
                lines = []
        
        if len(lines) > MAX_LOG_LINES:
            try:
                # Escrever de volta com UTF-8
                with open(LOG_FILE, "w", encoding="utf-8") as f:
                    f.writelines(lines[-MAX_LOG_LINES:])
            except Exception as e:
                log(f"Erro ao truncar log: {e}", "LOG")

def carregar_config():
    cfg = configparser.ConfigParser()
    if not os.path.exists("config.ini"):
        raise Exception("Arquivo config.ini falta!")
    
    # Ler config.ini com encoding correto
    try:
        cfg.read("config.ini", encoding="utf-8")
    except UnicodeDecodeError:
        cfg.read("config.ini", encoding="latin-1")
    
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
        # Adicionar timeout de 30 segundos na conexão
        conn = pyodbc.connect(
            f"DRIVER={{ODBC Driver 17 for SQL Server}};"
            f"SERVER={CONFIG['db_server']};"
            f"DATABASE={CONFIG['db_database']};"
            f"UID={CONFIG['db_username']};PWD={CONFIG['db_password']};",
            timeout=30
        )
        log("Conexão com banco estabelecida com sucesso", "DATABASE")
        return conn
    except pyodbc.Error as e:
        log(f"ERRO SQL (pyodbc): {e}", "DATABASE")
        return None
    except Exception as e:
        log(f"ERRO conexão: {e}", "DATABASE")
        return None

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
        log(f"Token: {t[:30]}...", "AUTH")
        return t
    except Exception as e:
        log(f"Falha token: {e}", "AUTH")
        return None

# --- MÓDULO PONTO com days customizáveis ---
def obter_intervalo():
    dias = args.days
    agora = datetime.now()
    inicio = agora - timedelta(days=dias)
    return int(inicio.timestamp() * 1000), int(agora.timestamp() * 1000)

def verificar_collation():
    conn = conectar_banco()
    if conn:
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT c.name, c.collation_name, t.name as table_name
                FROM sys.columns c
                JOIN sys.tables t ON c.object_id = t.object_id
                WHERE c.name IN ('CPF', 'DATA_HORA_REGISTRO')
                AND t.name = 'TAB_INTEGRACAO_SAIDA'
            """)
            resultados = cur.fetchall()
            for coluna, collation, tabela in resultados:
                log(f"Collation {tabela}.{coluna}: {collation}", "DATABASE")
        except Exception as e:
            log(f"Erro ao verificar collation: {e}", "DATABASE")
        finally:
            conn.close()

def inserir_dados(dados, inicio_ms, fim_ms):
    log("Conectando banco (PONTO)...", "PONTO")
    conn = conectar_banco()
    if not conn:
        log("Falha na conexão com o banco", "PONTO")
        return False
    
    try:
        conn.autocommit = False
        cur = conn.cursor()
        cur.fast_executemany = True

        log("Obtendo máximo SEQ_REGISTRO...", "PONTO")
        cur.execute("SELECT ISNULL(MAX(SEQ_REGISTRO), 0) FROM dbo.TAB_INTEGRACAO_SAIDA")
        seq = cur.fetchone()[0]
        log(f"SEQ máximo encontrado: {seq}", "PONTO")

        cutoff = datetime.fromtimestamp(inicio_ms / 1000)
        
        # Buscar registros existentes apenas por CPF e data/hora
        log("Buscando registros existentes...", "PONTO")
        cur.execute("""
            SELECT CPF, 
            DATEADD(SECOND, -DATEPART(SECOND, DATA_HORA_REGISTRO), DATA_HORA_REGISTRO) AS DT_MINUTO
            FROM dbo.TAB_INTEGRACAO_SAIDA
            WHERE DATA_HORA_REGISTRO >= ?
        """, cutoff)
        existentes = {(r[0], r[1]) for r in cur.fetchall()}
        log(f"Registros existentes encontrados: {len(existentes)}", "PONTO")

        batch, ign = [], 0
        registros_inseridos = []
        
        for ent in dados.get('data', []):
            cnpj = ent.get('cpfOrCnpj') or ent.get('CNPJ')
            afd = ent.get('afdSerialNumber')

            # 🔧 Correção do afd/nro
            if afd is None or str(afd).lower() == "null" or not str(afd).isdigit():
                nro = 34714920001910000
            else:
                nro = int(f"3471492000191{str(afd).zfill(4)}")

            for clk in ent.get('clocks', []):
                cpf = clk.get('colaboradorCpf')
                pis = clk.get('colaboradorPis')
                dt_str = clk.get('dateTime')
                if not dt_str or not cpf:
                    continue
                try:
                    dt = datetime.fromisoformat(dt_str).replace(second=0, microsecond=0)
                except:
                    continue
                    
                # Verificação apenas por CPF (sem PIS)
                chave = (cpf, dt)
                if chave in existentes:
                    ign += 1
                    continue
                    
                seq += 1
                registro = (pis, cpf, dt, seq, nro, 0, cnpj)
                batch.append(registro)
                registros_inseridos.append(registro)
                existentes.add(chave)  # Adiciona ao cache de existentes

        if not batch:
            log(f"Nada a inserir (ignorados: {ign})", "PONTO")
            conn.rollback()
            return True

        log(f"Preparando {len(batch)} registros para inserção...", "PONTO")

        # Criar tabela temporária
        cur.execute("""
            CREATE TABLE #TEMP_INSERT (
                PIS VARCHAR(12) NULL,
                CPF VARCHAR(12) NULL,
                DATA_HORA_REGISTRO DATETIME NOT NULL,
                SEQ_REGISTRO BIGINT NOT NULL,
                NRO_SERIE_AFD BIGINT NOT NULL,
                STATUS_IMPORT BIT NOT NULL,
                CNPJ VARCHAR(14) NULL
            )
        """)

        # Inserir em bloco na tabela temporária
        if batch:
            log("Inserindo dados na tabela temporária...", "PONTO")
            cur.executemany("""
                INSERT INTO #TEMP_INSERT 
                (PIS, CPF, DATA_HORA_REGISTRO, SEQ_REGISTRO, NRO_SERIE_AFD, STATUS_IMPORT, CNPJ)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, batch)

        # Fazer MERGE para a tabela final usando COLLATE para resolver conflito
        log("Executando MERGE para tabela final...", "PONTO")
        cur.execute("""
            MERGE dbo.TAB_INTEGRACAO_SAIDA AS target
            USING #TEMP_INSERT AS source
            ON (target.CPF = source.CPF COLLATE SQL_Latin1_General_CP1_CI_AS 
                AND target.DATA_HORA_REGISTRO = source.DATA_HORA_REGISTRO)
            WHEN NOT MATCHED THEN
                INSERT (PIS, CPF, DATA_HORA_REGISTRO, SEQ_REGISTRO, NRO_SERIE_AFD, STATUS_IMPORT, CNPJ)
                VALUES (source.PIS, source.CPF, source.DATA_HORA_REGISTRO, source.SEQ_REGISTRO, 
                        source.NRO_SERIE_AFD, source.STATUS_IMPORT, source.CNPJ);
        """)

        # Contar registros inseridos
        cur.execute("SELECT @@ROWCOUNT")
        inseridos = cur.fetchone()[0]

        # REMOVIDA A EXECUÇÃO DAS PROCEDURES
        log("Pulando execução das procedures (apenas INSERT)", "PONTO")

        conn.commit()
        
        log(f"Registros inseridos ({inseridos}):", "PONTO")
        for i, reg in enumerate(registros_inseridos[:10], 1):  # Log apenas os 10 primeiros
            pis, cpf, dt, seq, nro, status, cnpj = reg
            log(f"  {i}: CPF={cpf}, Data={dt}, Seq={seq}, NS={nro}, CNPJ={cnpj}", "PONTO")
        
        if len(registros_inseridos) > 10:
            log(f"  ... e mais {len(registros_inseridos) - 10} registros", "PONTO")
            
        log(f"Inseridos: {inseridos} (ignorados: {ign})", "PONTO")
        return True

    except pyodbc.Error as e:
        conn.rollback()
        if 'collation conflict' in str(e):
            log("ERRO: Conflito de collation detectado. Verifique as collations das tabelas.", "PONTO")
        else:
            log(f"Erro PONTO: {e}", "PONTO")
        return False
    except Exception as e:
        conn.rollback()
        log(f"Erro PONTO: {e}", "PONTO")
        return False
    finally:
        try:
            cur.execute("DROP TABLE IF EXISTS #TEMP_INSERT")
        except:
            pass
        try:
            conn.autocommit = True
            conn.close()
        except:
            pass

def executar_ponto():
    log("Executando PONTO", "PONTO")
    token = obter_token()
    if not token:
        log("Token falhou (PONTO)", "PONTO")
        return False
    inicio_ms, fim_ms = obter_intervalo()
    body = {
        'beginningMilliseconds': inicio_ms,
        'endingMilliseconds': fim_ms,
        'timezone': 'America/Sao_Paulo',
        'sentAfterMilliseconds': inicio_ms,
        'showEvents': False,
        'hideExportAfd': False
    }
    url = 'https://faceum-api.dtfaceum.com/api/report/getClocksForApi'
    try:
        log("Solicitando dados da API...", "PONTO")
        r = SESSION.post(url, headers={'Authorization': f'Bearer {token}'}, json=body, timeout=120)
        r.raise_for_status()
        dados = r.json()
        log(f"Registros recebidos: {len(dados.get('data', []))}", "PONTO")
        return inserir_dados(dados, inicio_ms, fim_ms)
    except Exception as e:
        log(f"Erro fetch PONTO: {e}", "PONTO")
        return False

# --- Limpeza do arquivo de log corrompido ---
def limpar_log_corrompido():
    """Recria o arquivo de log se estiver corrompido"""
    if os.path.exists(LOG_FILE):
        try:
            # Testar se o arquivo pode ser lido com UTF-8
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                f.read()
            log("Arquivo de log está OK", "LOG")
        except UnicodeDecodeError:
            # Fazer backup do log corrompido e criar novo
            backup_name = f"{LOG_FILE}.backup.{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            os.rename(LOG_FILE, backup_name)
            log(f"Log corrompido renomeado para: {backup_name}", "LOG")
            # Criar novo arquivo de log
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.write(f"[{datetime.now()}] [LOG] Novo arquivo de log criado (UTF-8)\n")

# --- MAIN ---
def main():
    global CONFIG
    
    # Limpar log corrompido antes de começar
    limpar_log_corrompido()
    
    try:
        CONFIG = carregar_config()
        log("Config OK", "PONTO")
        
        # Verificar collation para diagnóstico
        verificar_collation()
    except Exception as e:
        log(f"Erro config: {e}", "PONTO")
        return
    
    resultado = executar_ponto()
    log(f"Processo terminado. Resultado: {resultado}", "PONTO")

if __name__ == "__main__":
    main()
