#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Script para extrair todos os dados da API de Integração de Ponto (SmarAPD).
Endpoints:
- /funcionarios          (sempre carga completa)
- /afastamento           (carga inicial sem parâmetro; depois incremental com datadia)
- /pontoferias           (carga inicial sem parâmetro; depois incremental com datadia)
- /alteracaocadastral    (carga inicial sem parâmetro; depois incremental com datadia)

Controle automático de última execução:
    - O arquivo 'last_run.txt' armazena a última data de execução bem-sucedida.
    - Se o arquivo não existir, faz carga completa nos endpoints incrementais.
    - Se existir, usa a data armazenada como parâmetro 'datadia' para obter apenas
      os registros a partir daquela data.

Uso:
    python extrair_tudo.py                  # execução normal (usa última data)
    python extrair_tudo.py --data 2026-01-01  # força uma data específica
"""

import requests
import json
import argparse
import os
from datetime import datetime
from requests.auth import HTTPBasicAuth

# ========================= CONFIGURAÇÕES FIXAS =========================
AUTH_URL = "https://pm-cidade.smarapd.com.br/authserver/OAuth20/Token"
BASE_URL = "https://pm-cidade.smarapd.com.br/rhserver/IntegracaoSistemaPonto"

# Credenciais do cliente (Basic Auth)
CLIENT_ID = "WebSmarAPD"
CLIENT_SECRET = "SEU_TOKEN_AQUI"

# Credenciais do usuário (grant_type=password)
USERNAME = "rhponto"
PASSWORD = "SUA_SENHA_AQUI"

GRANT_TYPE = "password"

# Arquivo para armazenar a data da última execução bem-sucedida
LAST_RUN_FILE = "last_run.txt"

# ========================= FUNÇÕES =========================
def obter_token():
    """Obtém um token de acesso via OAuth2 password grant."""
    auth = HTTPBasicAuth(CLIENT_ID, CLIENT_SECRET)
    payload = {
        "username": USERNAME,
        "password": PASSWORD,
        "grant_type": GRANT_TYPE
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    try:
        response = requests.post(AUTH_URL, auth=auth, data=payload, headers=headers)
        response.raise_for_status()
        token_data = response.json()
        return token_data.get("access_token")
    except requests.exceptions.RequestException as e:
        print(f"Erro ao obter token: {e}")
        if response.text:
            print("Detalhes:", response.text)
        return None

def consultar_endpoint(token, endpoint, params=None):
    """Faz uma requisição GET autenticada para um endpoint da API."""
    url = f"{BASE_URL}/{endpoint}"
    headers = {"Authorization": f"Bearer {token}"}

    try:
        response = requests.get(url, headers=headers, params=params)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        print(f"Erro ao consultar {endpoint} com parâmetros {params}: {e}")
        if response.text:
            print("Detalhes:", response.text)
        return None

def salvar_json(dados, nome_base):
    """Salva os dados em um arquivo JSON com timestamp."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{nome_base}_{timestamp}.json"
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
    print(f"Dados salvos em: {filename}")

def ler_ultima_data():
    """Retorna a última data de execução (formato YYYY-MM-DD) ou None se não existir."""
    if os.path.exists(LAST_RUN_FILE):
        with open(LAST_RUN_FILE, "r") as f:
            data = f.read().strip()
            if data:
                return data
    return None

def escrever_ultima_data(data):
    """Grava a data de execução no arquivo de controle."""
    with open(LAST_RUN_FILE, "w") as f:
        f.write(data)

# ========================= MAIN =========================
def main():
    parser = argparse.ArgumentParser(description="Extrai todos os dados da API de Ponto.")
    parser.add_argument("--data", type=str, help="Data no formato YYYY-MM-DD (padrão: usa última data salva ou carga completa)")
    args = parser.parse_args()

    # Determina se o usuário forneceu uma data explicitamente
    data_forcada = args.data is not None

    if data_forcada:
        data_param = args.data
        print(f"Data fornecida pelo usuário: {data_param}")
    else:
        # Tenta obter a última data de execução
        data_param = ler_ultima_data()
        if data_param:
            print(f"Usando última data de execução: {data_param}")
        else:
            print("Nenhuma data encontrada. Será feita carga completa (sem parâmetro) nos endpoints incrementais.")

    # 1. Obter token
    token = obter_token()
    if not token:
        print("Não foi possível obter o token. Encerrando.")
        return

    print("Token obtido com sucesso!\n")

    # 2. Lista de endpoints a serem consultados
    endpoints = [
        {
            "nome": "funcionarios",
            "endpoint": "funcionarios",
            "incremental": False  # sempre sem parâmetro
        },
        {
            "nome": "afastamento",
            "endpoint": "afastamento",
            "incremental": True
        },
        {
            "nome": "ferias",
            "endpoint": "pontoferias",
            "incremental": True
        },
        {
            "nome": "alteracao_cadastral",
            "endpoint": "alteracaocadastral",
            "incremental": True
        }
    ]

    sucesso_incremental = True  # assumimos sucesso até que um falhe

    # 3. Consultar cada endpoint
    for item in endpoints:
        print(f"Consultando {item['nome']}...")

        # Define os parâmetros da requisição
        if item["incremental"] and data_param and not data_forcada:
            # Uso normal: se temos data_param (última execução) e não é uma data forçada,
            # passamos datadia para obter apenas os registros a partir daquela data.
            params = {"datadia": data_param}
            print(f"  Modo incremental (a partir de {data_param})")
        elif item["incremental"] and data_forcada:
            # Data forçada pelo usuário: usa a data fornecida, mas não atualiza o arquivo
            params = {"datadia": args.data}
            print(f"  Modo manual com data {args.data}")
        else:
            # Carga completa (funcionários ou endpoints incrementais sem data)
            params = None
            if item["incremental"]:
                print("  Modo carga completa (sem parâmetro)")

        dados = consultar_endpoint(token, item["endpoint"], params=params)

        if dados is not None:
            salvar_json(dados, item["nome"])
        else:
            print(f"Falha ao obter dados de {item['nome']}")
            if item["incremental"]:
                sucesso_incremental = False  # marca falha em endpoint incremental

        print("-" * 50)

    # 4. Atualiza a data da última execução somente se:
    #    - não foi uma execução com data forçada,
    #    - todos os endpoints incrementais obtiveram sucesso,
    #    - e temos uma data para armazenar (a data atual).
    if not data_forcada and sucesso_incremental:
        hoje = datetime.now().strftime("%Y-%m-%d")
        escrever_ultima_data(hoje)
        print(f"Data da última execução atualizada para: {hoje}")
    elif data_forcada:
        print("Execução com data forçada: arquivo de última execução NÃO foi alterado.")
    elif not sucesso_incremental:
        print("Houve falha em um ou mais endpoints incrementais. Data da última execução NÃO foi atualizada.")

if __name__ == "__main__":
    main()