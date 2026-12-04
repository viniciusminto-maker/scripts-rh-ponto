import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

host = input("Host/IP (ex: 127.0.0.1): ").strip()
usuario = input("Login: ")
senha = input("Senha: ")

if not host.startswith("http"):
    base_url = f"http://{host}"
else:
    base_url = host


def realizar_login():
    print("Tentando autenticação...")

    payload = {
        "login": usuario,
        "password": senha
    }

    r = requests.post(
        f"{base_url}/login.fcgi",
        json=payload,
        verify=False,
        timeout=30
    )

    r.raise_for_status()

    dados = r.json()

    session = dados.get("session")

    if not session:
        raise Exception(f"Resposta inesperada: {dados}")

    return session


def baixar_metodo_1(session):
    print("Tentando get_afd.fcgi...")

    r = requests.post(
        f"{base_url}/get_afd.fcgi",
        json={"session": session},
        verify=False,
        timeout=60
    )

    if r.status_code == 200 and len(r.content) > 0:
        with open("AFD.txt", "wb") as f:
            f.write(r.content)

        return True

    return False


def baixar_metodo_2(session):
    print("Tentando export_afd.fcgi...")

    r = requests.post(
        f"{base_url}/export_afd.fcgi",
        params={
            "session": session,
            "mode": 671
        },
        json={},
        verify=False,
        timeout=60
    )

    if r.status_code == 200 and len(r.content) > 0:
        with open("AFD.txt", "wb") as f:
            f.write(r.content)

        return True

    return False


try:
    session = realizar_login()

    print(f"Sessão obtida: {session}")

    if baixar_metodo_1(session):
        print("AFD salvo via get_afd.fcgi")
    elif baixar_metodo_2(session):
        print("AFD salvo via export_afd.fcgi")
    else:
        print("Nenhum método retornou arquivo.")

except Exception as e:
    print(f"Erro: {e}")
