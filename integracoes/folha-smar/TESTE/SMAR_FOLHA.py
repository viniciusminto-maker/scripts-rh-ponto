#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import requests
import json
import argparse
import os
import time
from datetime import datetime
from requests.auth import HTTPBasicAuth
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

# ========================= CONFIGURAÇÕES SMARAPD =========================
AUTH_URL = "https://pm-cidade.smarapd.com.br/authserver/OAuth20/Token"
BASE_URL = "https://pm-cidade.smarapd.com.br/rhserver/IntegracaoSistemaPonto"

CLIENT_ID = "WebSmarAPD"
CLIENT_SECRET = "SEU_TOKEN_AQUI"
USERNAME = "rhponto"
PASSWORD = "SUA_SENHA_AQUI"
GRANT_TYPE = "password"

LAST_RUN_FILE = "last_run.txt"

# ========================= CONFIGURAÇÕES empresa =========================
empresa_BASE = "https://portal.hssaturno.com.br/ApiempresaTeste"
empresa_AUTH = HTTPBasicAuth("admin", "admin")

# ========================= CONFIGURAÇÕES DE PERFORMANCE =========================
MAX_WORKERS = 10
BATCH_SIZE = 50

# ========================= FUNÇÕES AUXILIARES =========================
def to_int(value, default=0):
    if value is None:
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default

def format_pis(value):
    if not value:
        return "00000000000"
    cleaned = ''.join(filter(str.isdigit, str(value)))
    if len(cleaned) >= 11:
        return cleaned[:11]
    else:
        return cleaned.zfill(11)

def limpar_documento(value):
    if not value:
        return ""
    return ''.join(filter(str.isdigit, str(value)))

def is_ativo(func_smarapd):
    """
    Verifica se o funcionário está ATIVO no SmarAPD
    Retorna True se ativo, False se desligado
    """
    # Verifica se tem data de desligamento
    data_deslig = func_smarapd.get("datadeslig")
    if data_deslig:
        return False
    
    # Verifica o campo de status
    st_status = func_smarapd.get("st_status", "").upper()
    if st_status in ["I", "INATIVO", "D", "DESLIGADO"]:
        return False
    
    # Verifica campo 'ativo'
    ativo = func_smarapd.get("ativo", 1)
    if ativo == 0:
        return False
    
    # Se passou por todas as verificações, está ativo
    return True

def mapear_status(func_smarapd):
    """
    Mapeia o status do SmarAPD para o formato do Saturno
    Retorna: (status, data_desligamento)
    """
    if not is_ativo(func_smarapd):
        # Desligado
        data_deslig = func_smarapd.get("datadeslig")
        if data_deslig:
            try:
                if isinstance(data_deslig, str):
                    dt = datetime.strptime(data_deslig, "%Y-%m-%dT%H:%M:%S")
                    return "I", dt.strftime("%d/%m/%Y")  # ou "D" se o Saturno usar D
            except:
                return "I", data_deslig
        return "I", None
    else:
        # Ativo
        return "A", None

# ========================= FUNÇÕES SMARAPD =========================
def obter_token():
    auth = HTTPBasicAuth(CLIENT_ID, CLIENT_SECRET)
    payload = {
        "username": USERNAME,
        "password": PASSWORD,
        "grant_type": GRANT_TYPE
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    try:
        response = requests.post(AUTH_URL, auth=auth, data=payload, headers=headers, timeout=30)
        response.raise_for_status()
        token_data = response.json()
        return token_data.get("access_token")
    except requests.exceptions.RequestException as e:
        print(f"Erro ao obter token: {e}")
        return None

def consultar_endpoint(token, endpoint, params=None):
    url = f"{BASE_URL}/{endpoint}"
    headers = {"Authorization": f"Bearer {token}"}

    try:
        response = requests.get(url, headers=headers, params=params, timeout=60)
        response.raise_for_status()
        try:
            return response.json()
        except json.JSONDecodeError:
            print(f"Resposta não é JSON válido para {endpoint}")
            return None
    except requests.exceptions.RequestException as e:
        print(f"Erro ao consultar {endpoint}: {e}")
        return None

def salvar_json(dados, nome_base):
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{nome_base}_{timestamp}.json"
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
    print(f"Dados salvos em: {filename}")

def ler_ultima_data():
    if os.path.exists(LAST_RUN_FILE):
        with open(LAST_RUN_FILE, "r") as f:
            data = f.read().strip()
            if data:
                return data
    return None

def escrever_ultima_data(data):
    with open(LAST_RUN_FILE, "w") as f:
        f.write(data)

# ========================= FUNÇÕES empresa =========================
def buscar_funcionario_empresa(codigo_folha):
    """Busca funcionário no Saturno"""
    url = f"{empresa_BASE}/Services/FuncionariosService.svc/JSON/BuscaFuncionario/{codigo_folha}"
    headers = {"Content-Type": "application/json"}
    try:
        response = requests.get(url, auth=empresa_AUTH, headers=headers, timeout=10)
        
        if response.status_code == 404:
            return None
        
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict) and "BuscaFuncionarioResult" in data:
                lista = data["BuscaFuncionarioResult"]
                return lista if isinstance(lista, list) else []
            if isinstance(data, list):
                return data
            if isinstance(data, dict) and data.get("Id"):
                return [data]
            return []
        
        return []
    except Exception as e:
        return []

def buscar_funcionarios_parallel(codigos):
    """Busca múltiplos funcionários em paralelo"""
    resultados = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_codigo = {executor.submit(buscar_funcionario_empresa, codigo): codigo for codigo in codigos}
        for future in as_completed(future_to_codigo):
            codigo = future_to_codigo[future]
            try:
                resultados[codigo] = future.result()
            except Exception as e:
                print(f"Erro ao buscar {codigo}: {e}")
                resultados[codigo] = None
    return resultados

def incluir_funcionarios_empresa(funcionarios):
    if not funcionarios:
        return None

    url = f"{empresa_BASE}/Services/FuncionariosService.svc/JSON/IncluiFuncionarios"
    payload = {"funcionarios": funcionarios}
    headers = {"Content-Type": "application/json"}

    try:
        response = requests.post(url, json=payload, auth=empresa_AUTH, headers=headers, timeout=30)
        if response.status_code == 200:
            return response.json()
        else:
            print(f"❌ Erro ao inserir lote: {response.status_code}")
            return None
    except Exception as e:
        print(f"❌ Erro ao inserir lote: {e}")
        return None

def alterar_funcionario_empresa(codigo_folha, campos_alterar):
    if not campos_alterar:
        return
    url = f"{empresa_BASE}/Services/FuncionariosService.svc/JSON/AlteraFuncionarios"
    payload = {"funcionarios": [campos_alterar]}
    headers = {"Content-Type": "application/json"}

    try:
        response = requests.put(url, json=payload, auth=empresa_AUTH, headers=headers, timeout=30)
        if response.status_code == 200:
            return response.json()
        else:
            return None
    except Exception as e:
        return None

def alterar_funcionarios_parallel(funcionarios_para_alterar):
    """Altera múltiplos funcionários em paralelo"""
    sucessos = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = []
        for codigo, dados in funcionarios_para_alterar:
            futures.append(executor.submit(alterar_funcionario_empresa, codigo, dados))
        
        for future in as_completed(futures):
            try:
                resultado = future.result()
                if resultado:
                    sucessos += 1
            except Exception as e:
                pass
    print(f"✅ {sucessos} funcionários alterados com sucesso")
    return sucessos

def incluir_afastamentos_empresa(afastamentos):
    if not afastamentos:
        return
    
    for i in range(0, len(afastamentos), BATCH_SIZE):
        lote = afastamentos[i:i+BATCH_SIZE]
        url = f"{empresa_BASE}/Services/AfastamentosService.svc/JSON/IncluiAfastamentos"
        payload = {"afastamentos": lote}
        headers = {"Content-Type": "application/json"}

        try:
            response = requests.post(url, json=payload, auth=empresa_AUTH, headers=headers, timeout=30)
            if response.status_code == 200:
                print(f"✅ Lote {i//BATCH_SIZE + 1}: {len(lote)} afastamentos inseridos")
            else:
                print(f"❌ Erro ao inserir lote {i//BATCH_SIZE + 1}: {response.status_code}")
        except Exception as e:
            print(f"❌ Erro ao inserir lote {i//BATCH_SIZE + 1}: {e}")

# ========================= TRANSFORMAÇÕES =========================
def transformar_funcionario_smarapd_para_empresa(func_smarapd, codigo_folha_gerado, registro_existente=None):
    dim = {}

    dim["Cd_folha"] = codigo_folha_gerado
    dim["Cd_cracha"] = codigo_folha_gerado
    dim["Nm_pis"] = format_pis(func_smarapd.get("pispasep", ""))
    dim["Ds_nome"] = func_smarapd.get("nomefunciona") or ""

    dim["Id_empresa"] = to_int(func_smarapd.get("idempresa"), 1)
    dim["Id_depto"] = to_int(func_smarapd.get("id_secreta"), 0)
    dim["Id_centro_custo"] = to_int(func_smarapd.get("id_ccusto"), 0)
    dim["Id_cargo"] = to_int(func_smarapd.get("id_cargo"), 0)
    dim["Cd_horario"] = to_int(func_smarapd.get("codhoratrab"), 1)

    dim["Mn_base_mensal"] = to_int(func_smarapd.get("mn_base_mensal"), 0)
    dim["Mn_base_folga"] = to_int(func_smarapd.get("mn_base_folga"), 0)
    dim["Mn_base_ferias"] = to_int(func_smarapd.get("mn_base_ferias"), 0)
    dim["Mn_base_feriado"] = to_int(func_smarapd.get("mn_base_feriado"), 0)

    dim["Nm_categoria"] = to_int(func_smarapd.get("nm_categoria"), 1)
    dim["Cd_estadocivil"] = to_int(func_smarapd.get("cd_estadocivil"), 0)
    dim["Cd_escolaridade"] = to_int(func_smarapd.get("cd_escolaridade"), 3)
    dim["Cd_racacor"] = to_int(func_smarapd.get("cd_racacor"), 1)
    dim["Cd_tipo_admissao"] = to_int(func_smarapd.get("cd_tipo_admissao"), 1)

    dim["Ck_insalubridade"] = to_int(func_smarapd.get("ck_insalubridade"), 0)
    dim["Ck_periculosidade"] = to_int(func_smarapd.get("ck_periculosidade"), 0)
    dim["Ck_duplo_vinculo"] = to_int(func_smarapd.get("ck_duplo_vinculo"), 0)
    dim["Ck_isento_marc"] = 0
    dim["Ck_horas_intineres"] = 0
    dim["Ck_feriado_dianormal"] = 0
    dim["Ck_horaextra_refeicao"] = 0
    dim["Ck_marcacoes_refeicao"] = 0
    dim["Ck_portador_necess"] = 0
    
    # Rec facial: mantém o que já está no Saturno
    if registro_existente and "Ck_Habilita_Rec_Facial" in registro_existente:
        dim["Ck_Habilita_Rec_Facial"] = registro_existente["Ck_Habilita_Rec_Facial"]
    elif func_smarapd.get("ck_habilita_rec_facial") is not None:
        dim["Ck_Habilita_Rec_Facial"] = bool(to_int(func_smarapd.get("ck_habilita_rec_facial"), 0))
    else:
        dim["Ck_Habilita_Rec_Facial"] = True

    dim["Ds_empresa"] = func_smarapd.get("dsc_secreta") or "PREFEITURA MUNICIPAL empresa"
    dim["Ds_cidade_empresa"] = "empresa"
    dim["Ds_fantasia"] = "Prefeitura"
    dim["Ds_cnpj"] = "60253663000140"
    dim["Ds_depto"] = func_smarapd.get("dsc_secreta") or ""
    dim["Ds_centro_custo"] = func_smarapd.get("dsc_ccusto") or ""
    dim["Ds_cargo"] = func_smarapd.get("dsc_cargo") or ""

    if func_smarapd.get("datadmissao"):
        try:
            dt_adm = datetime.strptime(func_smarapd["datadmissao"], "%Y-%m-%dT%H:%M:%S")
            dim["Dt_admissao"] = dt_adm.strftime("%d/%m/%Y")
        except:
            dim["Dt_admissao"] = func_smarapd["datadmissao"]
    else:
        dim["Dt_admissao"] = "01/01/1900"

    if func_smarapd.get("datanascime"):
        try:
            dt_nasc = datetime.strptime(func_smarapd["datanascime"], "%Y-%m-%dT%H:%M:%S")
            dim["Dt_nascimento"] = dt_nasc.strftime("%d/%m/%Y")
        except:
            dim["Dt_nascimento"] = func_smarapd["datanascime"]
    else:
        dim["Dt_nascimento"] = "01/01/1900"

    # Status (só vai processar ativos, mas mantém a função)
    st_status, dt_deslig = mapear_status(func_smarapd)
    dim["St_Status"] = st_status
    dim["Dt_Desligamento"] = dt_deslig

    dim["Vl_salario"] = "0.00"
    dim["Vl_insalubridade"] = 0
    dim["Vl_periculosidade"] = 0

    dim["Ds_rg"] = limpar_documento(func_smarapd.get("identidade", ""))
    dim["Dt_rg_emissao"] = "01/01/1900"
    dim["Ds_rg_orgao"] = "SSP"
    dim["Ds_rg_orgaoemissor"] = None
    dim["Ds_cpf_numero"] = limpar_documento(func_smarapd.get("cpf", ""))
    dim["Ds_cnh_numero"] = limpar_documento(func_smarapd.get("cnh", ""))
    dim["Dt_cnh_vencimento"] = None
    dim["Cd_cnh_categoria"] = 0
    dim["Ds_carteira_numero"] = limpar_documento(func_smarapd.get("cartprofiss", ""))
    dim["Ds_carteira_serie"] = limpar_documento(func_smarapd.get("seriecaprof", ""))
    dim["Ds_carteira_uf"] = func_smarapd.get("estado_cidade") or ""

    dim["Cd_sexo"] = func_smarapd.get("sexo") or "M"
    dim["Ds_nacionaldade"] = func_smarapd.get("nacionalidade") or "BRASIL"
    dim["Ds_naturalidade"] = func_smarapd.get("naturalidade") or ""
    dim["Ds_uf_natural"] = func_smarapd.get("estado_cidade") or ""

    dim["Ds_nome_pai"] = func_smarapd.get("nome_pai") or ""
    dim["Ds_nome_mae"] = func_smarapd.get("nome_mae") or ""
    dim["Ds_apelido"] = ""

    endereco = func_smarapd.get("deslogradou") or ""
    num = func_smarapd.get("numimovel") or ""
    if num:
        endereco += f", {num}"
    dim["Ds_endereco"] = endereco
    dim["Ds_bairro"] = func_smarapd.get("bairro") or ""
    dim["Ds_cep"] = limpar_documento(func_smarapd.get("cep", ""))
    dim["Ds_cidade"] = func_smarapd.get("nome_cidade") or ""
    dim["Ds_complemento"] = None

    telefone = func_smarapd.get("telefone") or ""
    if len(telefone) >= 10:
        dim["Ds_ddd_telefone"] = telefone[:2]
        dim["Ds_telefone"] = telefone[2:]
    else:
        dim["Ds_ddd_telefone"] = None
        dim["Ds_telefone"] = telefone
    dim["Ds_celular"] = func_smarapd.get("celular") or ""
    dim["Ds_ddd_celelular"] = None
    dim["Ds_email"] = func_smarapd.get("email") or ""

    dim["Cd_Parametro"] = "1"
    dim["Cd_Calendario"] = "1"
    dim["Gestores"] = []
    dim["Vinculos"] = []
    dim["Ds_obs"] = None
    dim["Mn_base_afasta"] = None

    return dim

def transformar_afastamento_smarapd_para_empresa(afast_smarapd):
    dt_inicio = None
    if afast_smarapd.get("dt_inicio"):
        try:
            dt_inicio = datetime.strptime(afast_smarapd["dt_inicio"], "%Y-%m-%dT%H:%M:%S")
        except:
            dt_inicio = datetime.strptime(afast_smarapd["dt_inicio"], "%Y-%m-%d")
    dt_fim = None
    if afast_smarapd.get("dt_fim"):
        try:
            dt_fim = datetime.strptime(afast_smarapd["dt_fim"], "%Y-%m-%dT%H:%M:%S")
        except:
            dt_fim = datetime.strptime(afast_smarapd["dt_fim"], "%Y-%m-%d")

    return {
        "Nm_Identificador": afast_smarapd.get("matricfunci", ""),
        "Dt_Inicial": dt_inicio.strftime("%d/%m/%Y") if dt_inicio else "",
        "Dt_Final": dt_fim.strftime("%d/%m/%Y") if dt_fim else None,
        "Ds_Justificativa": afast_smarapd.get("descr_motivo", ""),
        "Tp_Lancamento": "AM" if afast_smarapd.get("medicina") else "AF",
        "Tp_Dado": "FU"
    }

# ========================= PROCESSAMENTO PRINCIPAL =========================
def processar_funcionarios_otimizado(dados_funcionarios):
    if not dados_funcionarios:
        print("Nenhum funcionário para processar.")
        return

    if not isinstance(dados_funcionarios, list):
        print(f"dados_funcionarios não é uma lista: {type(dados_funcionarios)}")
        return

    # FILTRA APENAS FUNCIONÁRIOS ATIVOS
    funcionarios_ativos = [f for f in dados_funcionarios if isinstance(f, dict) and is_ativo(f)]
    
    print(f"\n📊 Total de funcionários: {len(dados_funcionarios)}")
    print(f"✅ Funcionários ATIVOS: {len(funcionarios_ativos)}")
    print(f"❌ Funcionários DESLIGADOS: {len(dados_funcionarios) - len(funcionarios_ativos)} (ignorados)")

    if not funcionarios_ativos:
        print("Nenhum funcionário ativo para processar.")
        return

    print(f"\n🔄 Processando {len(funcionarios_ativos)} funcionários ATIVOS...")
    inicio = time.time()

    # Prepara dados
    funcionarios_para_processar = []
    codigos_para_buscar = []
    
    for func in funcionarios_ativos:
        cod_original = str(func.get("matricfunci", ""))
        if not cod_original:
            continue

        idempresa = to_int(func.get("idempresa"), 1)

        # Verifica duplicados
        codigo_composto = to_int(cod_original, 0)
        if codigo_composto > 0:
            funcionarios_para_processar.append((func, codigo_composto))
            codigos_para_buscar.append(codigo_composto)

    print(f"📊 {len(funcionarios_para_processar)} funcionários ativos para processar")

    # Busca registros existentes em paralelo
    print(f"🔎 Buscando registros existentes no Saturno (paralelo com {MAX_WORKERS} threads)...")
    resultados_busca = buscar_funcionarios_parallel(codigos_para_buscar)

    # Processa cada funcionário
    print(f"🔄 Processando funcionários...")
    
    funcionarios_para_inserir = []
    funcionarios_para_alterar = []
    
    for func, codigo_composto in funcionarios_para_processar:
        encontrados = resultados_busca.get(codigo_composto)
        
        registro_existente = None
        if encontrados:
            id_empresa_smar = to_int(func.get("idempresa"), 1)
            for reg in encontrados:
                if reg.get("Id_empresa") == id_empresa_smar:
                    registro_existente = reg
                    break

        dados_dim = transformar_funcionario_smarapd_para_empresa(func, codigo_composto, registro_existente)
        
        if registro_existente:
            funcionarios_para_alterar.append((codigo_composto, dados_dim))
        else:
            funcionarios_para_inserir.append(dados_dim)

    # Inserir em lotes
    if funcionarios_para_inserir:
        print(f"📤 Inserindo {len(funcionarios_para_inserir)} novos funcionários em lotes...")
        for i in range(0, len(funcionarios_para_inserir), BATCH_SIZE):
            lote = funcionarios_para_inserir[i:i+BATCH_SIZE]
            incluir_funcionarios_empresa(lote)
            print(f"   Lote {i//BATCH_SIZE + 1}: {len(lote)} inseridos")

    # Alterar em paralelo
    if funcionarios_para_alterar:
        print(f"✏️ Alterando {len(funcionarios_para_alterar)} funcionários existentes (paralelo)...")
        alterar_funcionarios_parallel(funcionarios_para_alterar)

    fim = time.time()
    print(f"⏱️ Tempo total: {fim - inicio:.2f} segundos")

def processar_afastamentos(dados_afastamentos):
    if not dados_afastamentos:
        print("Nenhum afastamento para processar.")
        return

    if not isinstance(dados_afastamentos, list):
        print(f"dados_afastamentos não é uma lista: {type(dados_afastamentos)}")
        return

    print(f"\n🔄 Processando {len(dados_afastamentos)} afastamento(s)...")
    afastamentos_dim = []
    for af in dados_afastamentos:
        if not isinstance(af, dict):
            continue
        af_dim = transformar_afastamento_smarapd_para_empresa(af)
        afastamentos_dim.append(af_dim)

    incluir_afastamentos_empresa(afastamentos_dim)

def main():
    parser = argparse.ArgumentParser(description="Extrai dados do SmarAPD e envia para empresa (apenas ATIVOS).")
    parser.add_argument("--data", type=str, help="Data no formato YYYY-MM-DD")
    parser.add_argument("--workers", type=int, default=10, help="Número de threads (padrão: 10)")
    parser.add_argument("--batch", type=int, default=50, help="Tamanho do lote (padrão: 50)")
    args = parser.parse_args()
    
    global MAX_WORKERS, BATCH_SIZE
    MAX_WORKERS = args.workers
    BATCH_SIZE = args.batch
    print(f"⚡ Configuração: {MAX_WORKERS} threads, lotes de {BATCH_SIZE}")

    data_forcada = args.data is not None
    if data_forcada:
        data_param = args.data
        print(f"Data fornecida pelo usuário: {data_param}")
    else:
        data_param = ler_ultima_data()
        if data_param:
            print(f"Usando última data de execução: {data_param}")
        else:
            print("Nenhuma data encontrada. Carga completa.")

    token = obter_token()
    if not token:
        print("Não foi possível obter o token. Encerrando.")
        return
    print("Token obtido com sucesso!\n")

    endpoints = [
        {"nome": "funcionarios", "endpoint": "funcionarios", "incremental": False},
        {"nome": "afastamento", "endpoint": "afastamento", "incremental": True},
    ]

    sucesso_incremental = True
    dados_funcionarios = None
    dados_afastamentos = None

    for item in endpoints:
        print(f"Consultando {item['nome']}...")
        params = None
        if item["incremental"] and data_param and not data_forcada:
            params = {"datadia": data_param}
            print(f"  Modo incremental (a partir de {data_param})")
        elif item["incremental"] and data_forcada:
            params = {"datadia": args.data}
            print(f"  Modo manual com data {args.data}")
        else:
            if item["incremental"]:
                print("  Modo carga completa")

        dados = consultar_endpoint(token, item["endpoint"], params=params)
        if dados is not None:
            salvar_json(dados, item["nome"])

            if item["nome"] == "funcionarios":
                if isinstance(dados, dict) and "dataList" in dados:
                    dados_funcionarios = dados["dataList"]
                elif isinstance(dados, list):
                    dados_funcionarios = dados
                else:
                    dados_funcionarios = []
            elif item["nome"] == "afastamento":
                if isinstance(dados, list):
                    dados_afastamentos = dados
                else:
                    dados_afastamentos = []
        else:
            print(f"Falha ao obter dados de {item['nome']}")
            if item["incremental"]:
                sucesso_incremental = False
        print("-" * 50)

    print(f"🔍 dados_funcionarios: {len(dados_funcionarios) if dados_funcionarios else 0} registros")
    print(f"🔍 dados_afastamentos: {len(dados_afastamentos) if dados_afastamentos else 0} registros")

    if dados_funcionarios:
        processar_funcionarios_otimizado(dados_funcionarios)
    if dados_afastamentos:
        processar_afastamentos(dados_afastamentos)

    if not data_forcada and sucesso_incremental:
        hoje = datetime.now().strftime("%Y-%m-%d")
        escrever_ultima_data(hoje)
        print(f"Data da última execução atualizada para: {hoje}")

if __name__ == "__main__":
    main()