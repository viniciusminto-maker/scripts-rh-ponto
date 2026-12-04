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
import traceback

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

def verificar_estrutura_tabela():
    """Verificar estrutura da tabela TAB_INTEGRACAO_SAIDA"""
    conn = conectar_banco()
    if not conn:
        return
    
    try:
        cur = conn.cursor()
        
        # Verificar colunas e tipos
        log("Verificando estrutura da tabela TAB_INTEGRACAO_SAIDA...", "DATABASE")
        
        cur.execute("""
            SELECT 
                COLUMN_NAME,
                DATA_TYPE,
                IS_NULLABLE,
                CHARACTER_MAXIMUM_LENGTH,
                DATETIME_PRECISION
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_NAME = 'TAB_INTEGRACAO_SAIDA'
            ORDER BY ORDINAL_POSITION
        """)
        
        colunas = cur.fetchall()
        log("Estrutura da tabela:", "DATABASE")
        for col in colunas:
            log(f"  {col[0]}: {col[1]} (Nullable: {col[2]}, Length: {col[3]}, Precision: {col[4]})", "DATABASE")
        
        # Verificar constraints
        cur.execute("""
            SELECT 
                tc.CONSTRAINT_NAME,
                tc.CONSTRAINT_TYPE
            FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
            WHERE tc.TABLE_NAME = 'TAB_INTEGRACAO_SAIDA'
        """)
        
        constraints = cur.fetchall()
        if constraints:
            log("Constraints da tabela:", "DATABASE")
            for cons in constraints:
                log(f"  {cons[0]}: {cons[1]}", "DATABASE")
                
    except Exception as e:
        log(f"Erro ao verificar estrutura: {e}", "DATABASE")
    finally:
        conn.close()

def converter_data_api(dt_str):
    """Função robusta para converter datas da API"""
    if not dt_str:
        return None
    
    try:
        # Remover caracteres problemáticos
        dt_str = dt_str.strip()
        
        # Tentar vários formatos possíveis
        formatos = [
            '%Y-%m-%dT%H:%M:%S.%f%z',  # 2023-12-08T10:30:00.123456+00:00
            '%Y-%m-%dT%H:%M:%S%z',     # 2023-12-08T10:30:00+00:00
            '%Y-%m-%dT%H:%M:%S.%f',    # 2023-12-08T10:30:00.123456
            '%Y-%m-%dT%H:%M:%S',       # 2023-12-08T10:30:00
            '%Y-%m-%d %H:%M:%S.%f',    # 2023-12-08 10:30:00.123456
            '%Y-%m-%d %H:%M:%S',       # 2023-12-08 10:30:00
            '%d/%m/%Y %H:%M:%S',       # 08/12/2023 10:30:00
            '%d/%m/%Y %H:%M',          # 08/12/2023 10:30
        ]
        
        # Substituir Z por +00:00 se existir
        if dt_str.endswith('Z'):
            dt_str = dt_str[:-1] + '+00:00'
        
        for fmt in formatos:
            try:
                dt = datetime.strptime(dt_str, fmt)
                # Remover informações de timezone para SQL Server
                if dt.tzinfo is not None:
                    dt = dt.replace(tzinfo=None)
                # Arredondar para minutos (remover segundos e microssegundos)
                dt = dt.replace(second=0, microsecond=0)
                return dt
            except ValueError:
                continue
        
        # Se nenhum formato funcionar, tentar parser genérico
        try:
            from dateutil import parser
            dt = parser.parse(dt_str)
            if dt.tzinfo is not None:
                dt = dt.replace(tzinfo=None)
            dt = dt.replace(second=0, microsecond=0)
            return dt
        except:
            return None
            
    except Exception as e:
        log(f"Erro ao converter data '{dt_str}': {e}", "CONV_DATA")
        return None

def validar_data_sql(dt):
    """Validar se a data está dentro do intervalo aceito pelo SQL Server"""
    if not dt:
        return False
    
    # SQL Server datetime: 1753-01-01 a 9999-12-31
    min_date = datetime(1753, 1, 1)
    max_date = datetime(9999, 12, 31)
    
    if dt < min_date or dt > max_date:
        log(f"Data fora do intervalo SQL Server: {dt}", "VALIDACAO")
        return False
    
    return True

def debug_dados_api(dados):
    """Função para debug dos dados recebidos da API"""
    log(f"Total de entradas: {len(dados.get('data', []))}", "DEBUG")
    
    for i, ent in enumerate(dados.get('data', []), 1):
        cnpj = ent.get('cpfOrCnpj') or ent.get('CNPJ')
        afd = ent.get('afdSerialNumber')
        log(f"Entrada {i}: CNPJ={cnpj}, AFD={afd}", "DEBUG")
        
        clocks = ent.get('clocks', [])
        log(f"  Clocks: {len(clocks)}", "DEBUG")
        
        for j, clk in enumerate(clocks[:3], 1):  # Mostrar apenas 3 clocks
            cpf = clk.get('colaboradorCpf')
            pis = clk.get('colaboradorPis')
            dt_str = clk.get('dateTime')
            log(f"  Clock {j}: CPF={cpf}, PIS={pis}, DataString='{dt_str}'", "DEBUG")
            
            if dt_str:
                # Mostrar o formato exato
                log(f"    Formato raw: {repr(dt_str)}", "DEBUG")
                
                # Tentar converter
                dt_convertida = converter_data_api(dt_str)
                if dt_convertida:
                    log(f"    Convertido para: {dt_convertida}", "DEBUG")
                    
                    # Validar para SQL Server
                    if validar_data_sql(dt_convertida):
                        log(f"    ✓ Válida para SQL Server", "DEBUG")
                    else:
                        log(f"    ✗ Inválida para SQL Server", "DEBUG")
                else:
                    log(f"    ✗ Não foi possível converter", "DEBUG")
        break  # Analisar apenas a primeira entrada

def inserir_dados(dados, inicio_ms, fim_ms):
    log("Conectando banco (PONTO)...", "PONTO")
    conn = conectar_banco()
    if not conn:
        log("Falha na conexão com o banco", "PONTO")
        return False
    
    try:
        conn.autocommit = False
        cur = conn.cursor()
        cur.fast_executemany = False  # DESATIVAR para debug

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

        batch, ign, invalidos = [], 0, 0
        registros_inseridos = []
        
        # Coletar todos os registros primeiro
        log("Processando dados da API...", "PONTO")
        for ent_idx, ent in enumerate(dados.get('data', []), 1):
            cnpj = ent.get('cpfOrCnpj') or ent.get('CNPJ')
            afd = ent.get('afdSerialNumber')

            # 🔧 Correção do afd/nro
            if afd is None or str(afd).lower() == "null" or not str(afd).isdigit():
                nro = 34714920001910000
            else:
                nro = int(f"3471492000191{str(afd).zfill(4)}")

            for clk_idx, clk in enumerate(ent.get('clocks', []), 1):
                cpf = clk.get('colaboradorCpf')
                pis = clk.get('colaboradorPis')
                dt_str = clk.get('dateTime')
                if not dt_str or not cpf:
                    continue
                
                # 🔧 CONVERSÃO ROBUSTA DE DATA/HORA
                dt = converter_data_api(dt_str)
                if not dt:
                    log(f"Data inválida na entrada {ent_idx}, clock {clk_idx}: '{dt_str}'", "VALIDACAO")
                    invalidos += 1
                    continue
                
                # 🔧 VALIDAÇÃO PARA SQL SERVER
                if not validar_data_sql(dt):
                    log(f"Data fora do range SQL Server: {dt} (original: '{dt_str}')", "VALIDACAO")
                    invalidos += 1
                    continue
                    
                # Verificação apenas por CPF (sem PIS)
                chave = (cpf, dt)
                if chave in existentes:
                    ign += 1
                    continue
                    
                seq += 1
                registro = {
                    'pis': pis,
                    'cpf': cpf,
                    'data': dt,
                    'seq': seq,
                    'nro': nro,
                    'status': 0,
                    'cnpj': cnpj,
                    'original_date': dt_str,
                    'ent_idx': ent_idx,
                    'clk_idx': clk_idx
                }
                batch.append(registro)
                registros_inseridos.append(registro)
                existentes.add(chave)

        if invalidos > 0:
            log(f"Datas inválidas ignoradas: {invalidos}", "PONTO")
            
        if not batch:
            log(f"Nada a inserir (ignorados: {ign}, inválidos: {invalidos})", "PONTO")
            conn.rollback()
            return True

        log(f"Preparando {len(batch)} registros para inserção (ignorados: {ign}, inválidos: {invalidos})...", "PONTO")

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

        # Inserir cada registro individualmente para identificar o problema
        if batch:
            log("Inserindo dados na tabela temporária (um por um para debug)...", "PONTO")
            inseridos_temp = 0
            problemas = []
            
            for i, reg in enumerate(batch, 1):
                try:
                    # Preparar tupla para pyodbc
                    reg_tupla = (
                        reg['pis'],
                        reg['cpf'],
                        reg['data'],
                        reg['seq'],
                        reg['nro'],
                        reg['status'],
                        reg['cnpj']
                    )
                    
                    # Inserir um por um
                    cur.execute("""
                        INSERT INTO #TEMP_INSERT 
                        (PIS, CPF, DATA_HORA_REGISTRO, SEQ_REGISTRO, NRO_SERIE_AFD, STATUS_IMPORT, CNPJ)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, reg_tupla)
                    
                    inseridos_temp += 1
                    
                    # Log a cada 50 registros
                    if i % 50 == 0:
                        log(f"  Progresso: {i}/{len(batch)} registros inseridos", "PONTO")
                        
                except pyodbc.Error as e:
                    # Capturar detalhes do erro
                    erro_info = {
                        'indice': i,
                        'cpf': reg['cpf'],
                        'data_original': reg['original_date'],
                        'data_convertida': str(reg['data']),
                        'seq': reg['seq'],
                        'ent_idx': reg['ent_idx'],
                        'clk_idx': reg['clk_idx'],
                        'erro': str(e)
                    }
                    problemas.append(erro_info)
                    
                    log(f"❌ ERRO no registro {i}:", "PONTO")
                    log(f"   CPF: {reg['cpf']}", "PONTO")
                    log(f"   Data original: '{reg['original_date']}'", "PONTO")
                    log(f"   Data convertida: {reg['data']}", "PONTO")
                    log(f"   Seq: {reg['seq']}", "PONTO")
                    log(f"   Posição: entrada {reg['ent_idx']}, clock {reg['clk_idx']}", "PONTO")
                    log(f"   Erro pyodbc: {e}", "PONTO")
                    
                    # Pular este registro e continuar
                    continue
                    
                except Exception as e:
                    log(f"❌ ERRO geral no registro {i}: {e}", "PONTO")
                    problemas.append({'indice': i, 'erro': str(e)})
                    continue
            
            log(f"✅ Inseridos na tabela temporária: {inseridos_temp}/{len(batch)}", "PONTO")
            
            if problemas:
                log(f"⚠️  Problemas encontrados: {len(problemas)} registros", "PONTO")
                # Mostrar resumo dos problemas
                for p in problemas[:5]:  # Mostrar apenas os 5 primeiros problemas
                    log(f"  Problema {p['indice']}: CPF={p.get('cpf', 'N/A')}, Data='{p.get('data_original', 'N/A')}'", "PONTO")
        
        # Se não inserimos nenhum registro, não faz sentido continuar
        cur.execute("SELECT COUNT(*) FROM #TEMP_INSERT")
        count_temp = cur.fetchone()[0]
        
        if count_temp == 0:
            log("❌ Nenhum registro válido para inserir na tabela final", "PONTO")
            conn.rollback()
            return False
        
        # Fazer MERGE para a tabela final
        log("Executando MERGE para tabela final...", "PONTO")
        try:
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

            conn.commit()
            
            log(f"✅ Sucesso! Registros inseridos na tabela final: {inseridos}", "PONTO")
            log(f"Resumo: Inseridos={inseridos}, Ignorados={ign}, Inválidos={invalidos}, Problemas={len(problemas) if 'problemas' in locals() else 0}", "PONTO")
            
            return True
            
        except pyodbc.Error as e:
            conn.rollback()
            log(f"❌ ERRO SQL durante MERGE: {e}", "PONTO")
            
            # Verificar estrutura da tabela temporária
            try:
                cur.execute("SELECT TOP 5 DATA_HORA_REGISTRO, CPF, PIS FROM #TEMP_INSERT")
                amostra = cur.fetchall()
                log("Amostra da tabela temporária:", "PONTO")
                for row in amostra:
                    log(f"  Data: {row[0]}, CPF: {row[1]}, PIS: {row[2]}", "PONTO")
            except Exception as e2:
                log(f"Erro ao verificar temp table: {e2}", "PONTO")
                
            return False

    except pyodbc.Error as e:
        conn.rollback()
        log(f"Erro PONTO: {e}", "PONTO")
        return False
    except Exception as e:
        conn.rollback()
        log(f"Erro PONTO: {e}", "PONTO")
        log(f"Traceback: {traceback.format_exc()}", "PONTO")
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
        
        # 🔧 ADICIONAR DEBUG
        debug_dados_api(dados)
        
        return inserir_dados(dados, inicio_ms, fim_ms)
    except Exception as e:
        log(f"Erro fetch PONTO: {e}", "PONTO")
        log(f"Traceback: {traceback.format_exc()}", "PONTO")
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
        
        # 🔧 VERIFICAR ESTRUTURA DA TABELA
        verificar_estrutura_tabela()
        
    except Exception as e:
        log(f"Erro config: {e}", "PONTO")
        return
    
    resultado = executar_ponto()
    log(f"Processo terminado. Resultado: {resultado}", "PONTO")

if __name__ == "__main__":
    main()
