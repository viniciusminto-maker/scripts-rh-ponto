import requests
import time
import sys
import copy

# ================= CONFIGURAÇÕES =================
USERNAME = "usuario@empresa.com.br"
PASSWORD = "SUA_SENHA_AQUI"

BASE_URL = "https://faceum-api.dtfaceum.com/api"
LOGIN_URL = f"{BASE_URL}/user/login"
LIST_URL = f"{BASE_URL}/colaborador/list"
EDIT_URL = f"{BASE_URL}/colaborador/edit"

GRUPO_EPI_ID_PARA_ADICIONAR = 9
PAGE_SIZE = 50
MAX_PAGINAS_SEGURANCA = 500

# ================= FUNÇÕES =================

def fazer_login():
    print("🔐 Fazendo login na API...")
    payload = {"username": USERNAME, "password": PASSWORD}
    try:
        response = requests.post(LOGIN_URL, json=payload)
        if response.status_code != 200:
            print(f"❌ Erro no login: {response.status_code} - {response.text}")
            return None
        auth_header = response.headers.get('Authorization')
        token = auth_header.replace("Bearer ", "").strip() if auth_header else None
        if not token:
            dados = response.json()
            token = dados.get('token') or dados.get('accessToken')
        if not token:
            print("❌ Token não encontrado na resposta do login.")
            return None
        print("✅ Login realizado com sucesso!")
        return token
    except Exception as e:
        print(f"❌ Erro de conexão ao tentar logar: {e}")
        return None


def listar_todos_funcionarios(headers):
    todos_funcionarios = []
    page = 0

    while page < MAX_PAGINAS_SEGURANCA:
        params = {
            "page": page,
            "size": PAGE_SIZE,
            "personsWithoutPis": "false",
            "sort": "status,asc",
            "timezone": "America/Sao_Paulo",
            "simplify": "false",
            "showDevices": "true"
        }

        print(f"📄 Buscando página {page + 1}...")
        response = requests.get(LIST_URL, headers=headers, params=params)

        if response.status_code != 200:
            print(f"❌ Erro ao listar (Página {page}): {response.status_code} - {response.text}")
            break

        dados = response.json()
        colaboradores = dados.get('colaboradores', [])
        pagination = dados.get('pagination', {})

        if page == 0:
            total = pagination.get('totalElements', '?')
            total_pag = pagination.get('totalPages', '?')
            print(f"📊 Total: {total} funcionários em {total_pag} páginas.\n")

        if not colaboradores:
            break

        todos_funcionarios.extend(colaboradores)

        if pagination.get('last', False):
            print(f"🏁 Última página alcançada ({page + 1}).\n")
            break

        page += 1
        time.sleep(0.3)

    return todos_funcionarios


def extrair_ids(lista):
    """Extrai os IDs de uma lista que pode ser de IDs diretos ou de objetos {name, id}."""
    ids = []
    if not lista:
        return ids
    for item in lista:
        if isinstance(item, dict):
            if 'id' in item:
                ids.append(item['id'])
        else:
            ids.append(item)
    return ids


def editar_funcionario(funcionario_original, headers):
    """
    Mapeia devices → deviceIuds, deviceGroups → deviceGroupIds,
    adiciona o grupo EPI 9 e envia mantendo todos os outros campos.
    """
    func = copy.deepcopy(funcionario_original)

    # Extrai IDs dos campos novos
    device_ids = extrair_ids(func.get('devices'))
    group_ids = extrair_ids(func.get('deviceGroups'))

    # Remove os campos 'devices' e 'deviceGroups' (a API não espera eles)
    func.pop('devices', None)
    func.pop('deviceGroups', None)

    # Mapeia para os nomes que a API de edição espera
    func['deviceIuds'] = device_ids
    func['deviceGroupIds'] = list(group_ids)

    # ADICIONA o grupo 9 MANTENDO todos os outros
    if GRUPO_EPI_ID_PARA_ADICIONAR not in func['deviceGroupIds']:
        func['deviceGroupIds'].append(GRUPO_EPI_ID_PARA_ADICIONAR)

    grupos_antes = group_ids
    grupos_depois = func['deviceGroupIds']

    response = requests.post(EDIT_URL, headers=headers, json=func)

    if response.status_code in [200, 201, 204]:
        print(f"   ✅ {func.get('name')} | Grupos: {grupos_antes} → {grupos_depois}")
        return True
    else:
        print(f"   ❌ Erro em {func.get('name')}: {response.status_code} - {response.text[:200]}")
        return False


# ================= EXECUÇÃO PRINCIPAL =================

def main():
    token = fazer_login()
    if not token:
        sys.exit(1)

    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7,en-GB;q=0.6",
        "authorization": f"Bearer {token}",
        "content-type": "application/json;charset=UTF-8",
        "origin": "https://dtfaceum.com",
        "referer": "https://dtfaceum.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.1 Safari/537.36 Edg/127.0.0.1"
    }

    print("\n🔍 Iniciando busca de funcionários (showDevices=true)...")
    funcionarios = listar_todos_funcionarios(headers)
    print(f"👥 Total carregado: {len(funcionarios)}\n")

    editados = 0
    pulados = 0
    sem_dispositivos = 0
    erros = 0

    for func in funcionarios:
        device_ids = extrair_ids(func.get('devices'))
        group_ids = extrair_ids(func.get('deviceGroups'))

        tem_dispositivos = len(device_ids) > 0
        tem_grupos = len(group_ids) > 0

        # REGRA: tem dispositivos OU tem grupos
        if tem_dispositivos or tem_grupos:
            if GRUPO_EPI_ID_PARA_ADICIONAR in group_ids:
                pulados += 1
            else:
                print(f"✏️  Editando {func.get('name')} (ID: {func.get('id')}) | devices={device_ids} | grupos={group_ids}")
                if editar_funcionario(func, headers):
                    editados += 1
                else:
                    erros += 1
                time.sleep(0.4)
        else:
            sem_dispositivos += 1

    print("\n" + "=" * 60)
    print("🎉 FINALIZADO!")
    print(f"   ✅ Editados (grupo 9 adicionado): {editados}")
    print(f"   ⏭️  Já tinham o grupo 9:           {pulados}")
    print(f"   ➖ Sem dispositivos/grupos:         {sem_dispositivos}")
    print(f"   ❌ Erros:                          {erros}")
    print(f"   👥 Total processado:                {len(funcionarios)}")
    print("=" * 60)


if __name__ == "__main__":
    main()