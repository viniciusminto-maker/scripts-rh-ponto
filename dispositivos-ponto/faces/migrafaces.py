import requests
import json
import time
import re

API_BASE_URL = "https://faceum-api.dtfaceum.com/api"
API_LOGIN_URL = f"{API_BASE_URL}/user/login"
API_EDIT_URL = f"{API_BASE_URL}/colaborador/edit"

# Credenciais de login
API_USERNAME = "usuario@empresa.com.br"
API_PASSWORD = "SUA_SENHA_AQUI"


def obter_token():
    """Autentica na API e retorna o token de autorização."""
    payload = {
        "username": API_USERNAME,
        "password": API_PASSWORD
    }

    print(f"Enviando requisição de login para: {API_LOGIN_URL}")
    try:
        response = requests.post(API_LOGIN_URL, json=payload, timeout=30)
        
        if response.status_code in (200, 201):
            token = response.headers.get("Authorization")
            if token:
                print("✅ Token obtido com sucesso.")
                # Verificar se o token precisa do prefixo Bearer
                if not token.startswith("Bearer "):
                    token = f"Bearer {token}"
                return token
            else:
                # Tentar obter token do corpo da resposta
                response_data = response.json()
                token = response_data.get("token") or response_data.get("accessToken")
                if token:
                    print("✅ Token obtido do corpo da resposta.")
                    if not token.startswith("Bearer "):
                        token = f"Bearer {token}"
                    return token
                else:
                    print("❌ Erro: Token não encontrado nos cabeçalhos nem no corpo.")
                    print(f"Cabeçalhos: {dict(response.headers)}")
                    print(f"Resposta: {response.text}")
        else:
            print(f"❌ Falha no login ({response.status_code}): {response.text}")
            
    except requests.RequestException as e:
        print(f"❌ Erro de conexão no login: {e}")
    
    return None


def validar_cpf(cpf):
    """Valida e formata o CPF"""
    # Remover caracteres não numéricos
    cpf_limpo = re.sub(r'[^\d]', '', cpf)
    
    if len(cpf_limpo) != 11:
        print(f"⚠️  CPF {cpf} inválido (não tem 11 dígitos)")
        return None
    
    return cpf_limpo


def validar_base64(base64_str):
    """Valida a string base64"""
    if not base64_str or len(base64_str) < 100:
        print("⚠️  String base64 muito curta ou vazia")
        return False
    
    # Verificar formato básico de base64
    if not re.match(r'^[A-Za-z0-9+/]*={0,2}$', base64_str):
        print("⚠️  Formato base64 inválido")
        return False
    
    return True


def editar_foto_colaborador(token, cpf, image_base64):
    """Edita a foto de um colaborador via API."""
    cpf_validado = validar_cpf(cpf)
    if not cpf_validado:
        return False

    if not validar_base64(image_base64):
        print(f"❌ Base64 inválido para CPF: {cpf}")
        return False

    print(f"\n🔄 Tentando editar foto para o CPF: {cpf_validado}")

    headers = {
        "Content-Type": "application/json",
        "Authorization": token
    }

    body = {
        "cpf": cpf_validado,
        "imageBase64": image_base64,
        "blockedRegisterType": 0
    }

    try:
        response = requests.post(API_EDIT_URL, headers=headers, json=body, timeout=60)
        
        print(f"📊 Status Code: {response.status_code}")
        
        if response.status_code == 200:
            print("✅ Sucesso! Foto do colaborador editada.")
            response_data = response.json()
            if response_data:
                print(f"📋 Resposta: {response_data}")
            return True
        elif response.status_code == 403:
            print(f"❌ Acesso proibido (403) para CPF: {cpf_validado}")
            print(f"🔍 Detalhes: {response.text}")
            # Tentar obter mais informações do erro
            try:
                error_data = response.json()
                print(f"🚨 Erro detalhado: {error_data}")
            except:
                pass
        elif response.status_code == 401:
            print("❌ Token expirado ou inválido")
            return "token_expirado"
        elif response.status_code == 404:
            print(f"❌ CPF não encontrado: {cpf_validado}")
        else:
            print(f"❌ Erro {response.status_code}: {response.text}")
            
    except requests.Timeout:
        print("⏰ Timeout na requisição")
    except requests.RequestException as e:
        print(f"🌐 Erro de conexão: {e}")
    
    return False


def ler_arquivo_cpf_imagem(caminho_arquivo):
    """Lê um arquivo TXT no formato: cpf;base64string"""
    dados = []

    try:
        with open(caminho_arquivo, "r", encoding="utf-8") as arquivo:
            for i, linha in enumerate(arquivo, start=1):
                linha = linha.strip()
                if not linha:
                    continue

                # Usar split com maxsplit=1 para evitar dividir a string base64
                partes = linha.split(",", 1)
                if len(partes) != 2:
                    print(f"⚠️  Linha {i} mal formatada: {linha[:100]}...")
                    continue

                cpf, base64_str = partes[0].strip(), partes[1].strip()
                
                # Remover aspas se existirem
                cpf = cpf.strip('"\'')
                base64_str = base64_str.strip('"\'')
                
                if not cpf or not base64_str:
                    print(f"⚠️  Linha {i} ignorada (CPF ou Base64 vazio).")
                    continue

                dados.append({"cpf": cpf, "base64": base64_str})

        print(f"📁 Arquivo lido com sucesso. Total de registros: {len(dados)}")
        return dados
        
    except FileNotFoundError:
        print(f"❌ Arquivo não encontrado: {caminho_arquivo}")
    except Exception as e:
        print(f"❌ Erro ao ler arquivo: {e}")
    
    return []


def testar_api_com_exemplo(token):
    """Testa a API com dados de exemplo para diagnóstico"""
    print("\n🧪 TESTE DE DIAGNÓSTICO DA API")
    
    # Criar uma imagem base64 mínima válida (pixel vermelho 1x1)
    base64_teste = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    
    cpf_teste = "00000000000"  # CPF de teste
    
    resultado = editar_foto_colaborador(token, cpf_teste, base64_teste)
    
    if resultado == "token_expirado":
        return False
    return True


def main():
    token = obter_token()
    if not token:
        print("❌ Token inválido. Encerrando execução.")
        return

    # Primeiro, testar a API
    if not testar_api_com_exemplo(token):
        print("❌ Teste de diagnóstico falhou.")
        return

    caminho = r"C:\SCRIPT\SCRIPT\FACES\data.txt"
    registros = ler_arquivo_cpf_imagem(caminho)
    
    if not registros:
        print("❌ Nenhum registro válido encontrado.")
        return

    print("----------------------------------------------")

    sucessos = 0
    falhas = 0
    token_expirado = False

    for i, dado in enumerate(registros, 1):
        if token_expirado:
            print("\n🔄 Renovando token...")
            token = obter_token()
            if not token:
                print("❌ Falha ao renovar token. Parando execução.")
                break
            token_expirado = False

        cpf = dado["cpf"]
        base64_img = dado["base64"]

        print(f"\n📝 Processando {i}/{len(registros)}")
        print(f"👤 CPF: {cpf}")
        
        resultado = editar_foto_colaborador(token, cpf, base64_img)
        
        if resultado == True:
            sucessos += 1
        elif resultado == "token_expirado":
            token_expirado = True
            falhas += 1
        else:
            falhas += 1

        # Pausa entre requisições
        if i < len(registros):
            print("⏳ Aguardando 0.5 segundos...")
            time.sleep(0.5)

    print(f"\n📊 RESUMO FINAL:")
    print(f"✅ Sucessos: {sucessos}")
    print(f"❌ Falhas: {falhas}")
    print(f"📈 Total processado: {sucessos + falhas}")


if __name__ == "__main__":
    main()