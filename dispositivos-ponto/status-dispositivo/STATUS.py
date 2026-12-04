#!/usr/bin/env python3
import requests
import json
import configparser
import os
import sys
import time
import xlrd

def carregar_configuracoes():
    config = configparser.ConfigParser()
    if not os.path.exists('config.ini'):
        print("Erro: config.ini não encontrado.")
        sys.exit(1)
    config.read('config.ini')
    username = config['API'].get('username')
    password = config['API'].get('password')
    if not username or not password:
        print("Erro: usuário/senha não informados")
        sys.exit(1)
    return username, password

def obter_token(username, password):
    url = 'https://faceum-api.dtfaceum.com/api/user/login'
    payload = {'username': username, 'password': password}
    try:
        resp = requests.post(url, json=payload)
        resp.raise_for_status()
        token = resp.headers.get('Authorization').replace('Bearer ', '')
        print("✓ Token obtido")
        return token
    except Exception as e:
        print(f"✗ Falha no login: {e}")
        sys.exit(1)

def ler_cpf_status_duas_colunas(caminho='cpfariranha.xls'):
    """
    Lê a primeira aba do arquivo .xls.
    Assume que a coluna A (0) é CPF, coluna B (1) é STATUS.
    Retorna lista de dicionários {'cpf': ..., 'status': ...}
    """
    dados = []
    try:
        wb = xlrd.open_workbook(caminho)
        sheet = wb.sheet_by_index(0)
        print(f"📄 Lendo aba: '{sheet.name}'")
        
        # Verifica se a primeira linha é cabeçalho
        primeira_linha_eh_cabecalho = False
        if sheet.nrows > 0:
            val0 = str(sheet.cell_value(0, 0)).strip().lower()
            val1 = str(sheet.cell_value(0, 1)).strip().lower() if sheet.ncols > 1 else ''
            if val0 in ('cpf', 'cpfs', 'documento') or val1 in ('status', 'ativo', 'situacao'):
                primeira_linha_eh_cabecalho = True
                print("ℹ️ Cabeçalho detectado, pulando primeira linha.")
        
        inicio = 1 if primeira_linha_eh_cabecalho else 0
        
        for row in range(inicio, sheet.nrows):
            cpf_val = sheet.cell_value(row, 0)
            status_val = sheet.cell_value(row, 1) if sheet.ncols > 1 else None
            
            if not cpf_val or status_val is None:
                continue
            
            cpf = ''.join(filter(str.isdigit, str(cpf_val).strip()))
            if not cpf:
                continue
            
            # Converte status para inteiro (0 ou 1)
            try:
                if isinstance(status_val, bool):
                    status = 1 if status_val else 0
                elif isinstance(status_val, (int, float)):
                    status = int(status_val)
                else:
                    s = str(status_val).strip().lower()
                    if s in ('1', 'sim', 'true', 'ativo', 'yes'):
                        status = 1
                    else:
                        status = 0
            except:
                status = 0
            
            dados.append({'cpf': cpf, 'status': status})
        
        print(f"✓ {len(dados)} registros (CPF + status) carregados.")
        return dados
    except Exception as e:
        print(f"Erro ao ler .xls: {e}")
        sys.exit(1)

def enviar_status(token, cpf, status):
    url = 'https://faceum-api.dtfaceum.com/api/colaborador/edit'
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    payload = {"cpf": cpf, "status": status}
    try:
        resp = requests.post(url, json=payload, headers=headers)
        if resp.status_code in (200, 201):
            return True, resp.json()
        # Tenta extrair o código de erro do JSON (se existir)
        try:
            erro_json = resp.json()
            codigo_erro = erro_json.get('message', {}).get('returnCode', '')
            descricao = erro_json.get('message', {}).get('description', '')
            return False, f"{codigo_erro} - {descricao}"
        except:
            return False, f"Status {resp.status_code}: {resp.text}"
    except Exception as e:
        return False, str(e)

def main():
    username, password = carregar_configuracoes()
    token = obter_token(username, password)
    
    registros = ler_cpf_status_duas_colunas('cpfariranha.xls')
    if not registros:
        print("Nenhum registro encontrado.")
        return
    
    print(f"\n🚀 Enviando {len(registros)} registros (CPF + status)...\n")
    sucessos = 0
    falhas = 0
    relatorio = []
    problemas_edicao = []   # lista específica para CPFs com erro 'colaborador not found'
    
    for i, reg in enumerate(registros, 1):
        cpf = reg['cpf']
        status = reg['status']
        print(f"[{i}/{len(registros)}] CPF: {cpf} -> status {status}")
        ok, resultado = enviar_status(token, cpf, status)
        if ok:
            sucessos += 1
            print("  ✅ Sucesso")
            relatorio.append({"cpf": cpf, "status_enviado": status, "resultado": "sucesso"})
        else:
            falhas += 1
            print(f"  ❌ Falha: {resultado}")
            relatorio.append({"cpf": cpf, "status_enviado": status, "resultado": "falha", "erro": resultado})
            
            # Verifica se o erro é exatamente "0046 - Colaborador not found"
            if "0046" in resultado and "Colaborador not found" in resultado:
                problemas_edicao.append(cpf)
        
        time.sleep(0.2)
    
    print("\n" + "="*50)
    print(f"✅ Sucessos: {sucessos}   ❌ Falhas: {falhas}")
    
    if problemas_edicao:
        print(f"\n⚠️  CPFs com problema de edição (colaborador não encontrado): {len(problemas_edicao)}")
        for cpf in problemas_edicao:
            print(f"   - {cpf}")
        # Salva a lista em um arquivo separado
        with open('problemas_edicao.json', 'w', encoding='utf-8') as f:
            json.dump(problemas_edicao, f, indent=2, ensure_ascii=False)
        print("📄 Lista de problemas de edição salva em 'problemas_edicao.json'")
    else:
        print("\n✓ Nenhum CPF com erro 'colaborador não encontrado'.")
    
    with open('relatorio_completo.json', 'w', encoding='utf-8') as f:
        json.dump(relatorio, f, indent=2, ensure_ascii=False)
    print("📄 Relatório completo salvo em 'relatorio_completo.json'")

if __name__ == '__main__':
    main()