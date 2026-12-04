import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
import time
import csv

BASE_URL = "https://faceum-api.dtfaceum.com"
USERNAME = "usuario@empresa.com.br"
PASSWORD = "SUA_SENHA_AQUI"

LOG_FILE = "log_clockmethod.txt"
ERROR_FILE = "erros_clockmethod.csv"

def log(msg):
    print(msg)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(msg + "\n")

def login():
    r = requests.post(f"{BASE_URL}/api/user/login", json={
        "username": USERNAME,
        "password": PASSWORD
    })
    if r.status_code != 200:
        raise Exception(f"Erro login: {r.text}")
    auth = r.headers.get("Authorization")
    if not auth:
        raise Exception("Token não veio no header")
    token = auth.replace("Bearer ", "").strip()
    log("🔐 Login OK")
    return token

def listar_colaboradores_com_email(token, status_id=None):
    """
    Retorna lista completa de colaboradores que possuem email.
    Cada item é um dicionário com todos os campos retornados pela API.
    """
    headers = {"Authorization": f"Bearer {token}"}
    page = 0
    size = 100
    todos = []

    while True:
        params = {
            "paginated": "true",
            "page": page,
            "size": size
        }
        if status_id is not None:
            params["statusId"] = status_id

        resp = requests.get(f"{BASE_URL}/api/colaborador/list", headers=headers, params=params)
        if resp.status_code != 200:
            log(f"❌ Erro ao listar página {page}: {resp.text}")
            break

        data = resp.json()
        colaboradores = data.get("colaboradores", [])
        pagination = data.get("pagination", {})

        for colab in colaboradores:
            if colab.get("email"):   # só considera quem tem email
                todos.append(colab)

        if pagination.get("last", True):
            break
        page += 1
        time.sleep(0.2)

    log(f"📋 Total de colaboradores com email encontrados: {len(todos)}")
    return todos

def montar_payload_update(colaborador_original, novo_clock_method):
    """
    Monta o payload para o endpoint /api/colaborador/edit
    Mantém todos os campos originais, mas substitui clockMethod.
    Preenche com valores padrão seguros para campos que podem faltar.
    """
    payload = {
        "cpf": colaborador_original.get("cpf"),
        "email": colaborador_original.get("email"),
        "status": colaborador_original.get("statusId", 1),
        "lider": colaborador_original.get("lider", False),
        "funcionario": colaborador_original.get("funcionario", True),
        "app": colaborador_original.get("app", True),
        "web": colaborador_original.get("web", True),
        "clockMethod": novo_clock_method,   # <-- ALTERADO AQUI
        "hasCreatePermission": colaborador_original.get("hasCreatePermission", False),
        "jobBindingEnabled": colaborador_original.get("jobBindingEnabled", False),
        "livenessWebEnabled": colaborador_original.get("livenessWebEnabled", False),
        "thirdPartyCompanyId": colaborador_original.get("thirdPartyCompanyId"),
        "reminderId": colaborador_original.get("reminderId"),
        "observation": colaborador_original.get("observation"),
        "blockedRegisterType": colaborador_original.get("blockedRegisterType"),
        "managementGroupId": colaborador_original.get("managementGroupId"),
        "twin": colaborador_original.get("twin", False),
        "webAccessExpirationDate": colaborador_original.get("webAccessExpirationDate")
    }
    # Remove chaves com valor None (a API pode aceitar, mas por segurança)
    payload = {k: v for k, v in payload.items() if v is not None}
    return payload

def atualizar_colaborador(token, colaborador, novo_clock_method, tentativas=3):
    """
    Atualiza UM colaborador com o novo clockMethod.
    Retorna (sucesso_boolean, email, motivo_erro)
    """
    payload = montar_payload_update(colaborador, novo_clock_method)
    email = colaborador.get("email", "sem_email")

    for _ in range(tentativas):
        try:
            r = requests.post(
                f"{BASE_URL}/api/colaborador/edit",
                json=payload,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                }
            )
            if r.status_code == 200:
                return True, email, None
            else:
                erro_msg = f"HTTP {r.status_code}: {r.text[:100]}"
                time.sleep(1)
        except Exception as e:
            erro_msg = str(e)
            time.sleep(1)
    return False, email, erro_msg

def main():
    start = time.time()
    log("\n🚀 INICIANDO ATUALIZAÇÃO EM MASSA DE CLOCKMETHOD\n")

    token = login()

    # 1. Listar todos os colaboradores com email
    colaboradores = listar_colaboradores_com_email(token, status_id=1)  # apenas ativos

    if not colaboradores:
        log("⚠️ Nenhum colaborador com email encontrado. Encerrando.")
        return

    # 2. Definir o NOVO clockMethod (ex: 81, 73, etc.)
    NOVO_CLOCK_METHOD = 81   # <-- ALTERE AQUI PARA O VALOR DESEJADO
    log(f"🕒 Novo clockMethod a ser aplicado: {NOVO_CLOCK_METHOD}\n")

    sucesso = 0
    erro = 0
    erros_lista = []

    # 3. Atualizar cada um (usando ThreadPool para velocidade)
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {
            executor.submit(atualizar_colaborador, token, colab, NOVO_CLOCK_METHOD): colab
            for colab in colaboradores
        }

        total = len(colaboradores)
        for i, future in enumerate(as_completed(futures), 1):
            ok, email, erro_msg = future.result()
            if ok:
                sucesso += 1
                log(f"[{i}/{total}] ✅ {email} -> clockMethod={NOVO_CLOCK_METHOD}")
            else:
                erro += 1
                erros_lista.append({"email": email, "erro": erro_msg})
                log(f"[{i}/{total}] ❌ {email} - {erro_msg}")

    # 4. Exportar erros
    if erros_lista:
        with open(ERROR_FILE, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["email", "erro"])
            writer.writeheader()
            writer.writerows(erros_lista)
        log(f"\n📁 Erros exportados: {ERROR_FILE}")

    end = time.time()
    log("\n====================")
    log("🏁 FINALIZADO")
    log(f"✅ Sucesso: {sucesso}")
    log(f"❌ Erros: {erro}")
    log(f"⏱ Tempo: {round(end - start, 2)}s")
    log("====================\n")

if __name__ == "__main__":
    main()