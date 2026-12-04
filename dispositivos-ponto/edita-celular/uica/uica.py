import requests
import json

# =====================================
# CONFIGURAÇÕES
# =====================================

BASE_URL = "https://faceum-api.dtfaceum.com"
LOGIN_URL = f"{BASE_URL}/api/user/login"

USERNAME = "usuario@empresa.com.br"
PASSWORD = "SUA_SENHA_AQUI"

IUDS_PERMITIDOS = {
    "825ca049f3748b05",
    "eb43d00ae8ddbc94",
    "308606bd0fd27cde",
    "a849d775e9927e28",
    "891f70c26af5191a",
    "06c915c098a017f5",
    "c3ec5946ae4bf7a",
    "e1410e17e9813077",
    "08266a38b4a66bfe",
    "b4b82c2834176aad",
    "e17976a5bfb9ed6c",
    "f58beb1043e0360a",
    "1e016574dc732b28",
    "d2717de28d9e085d",
    "9fdfa2d3044cb697",
    "4c8fb2b22cda53bO",
    "6ae904a7d9cbc527",
    "e3e3753440ef3366",
    "85c61cc3674d5c2b",
    "6d21c19713cb0520",
    "6cfbd9bef833140b",
    "d424dab8eca3e3c7",
    "6b2d5e979dddc490",
    "a316fc2c6b4e0387",
    "a6d09d298d758706",
    "320a9854e455b03c",
    "d497875192751b75",
    "7406615907eff6f25",
    "b27078c29cd03fb5",
    "85b4469a5c457a51",
    "2ea40584ddb5bbb3",
    "c93f901a588ccbcf",
    "a0772beb15bf771b",
    "8cef9fc95d8293e5",
    "bafc62431cac6ab1",
    "643825a0a7606878",
    "1ce31fd205a53ff2",
    "e7f7c21bcc8ec23a",
    "a03e676177a07a6f",
    "734db8c4081d809a",
    "274ee86563c01cc5",
    "8c67a166d0107b43",
    "1eed5c9d124f2e1f",
    "99f9dc7659067a8c",
    "fa5b8a799fbea092",
    "879749ddb994b5da",
    "ddbb772b7887c74c",
    "6b5a6489e03767e8",
    "217803a2277d033e",
    "BF9096d31e73fe57",
    "1c465613e12c7bdc",
    "b1b8c08fc55d8e4d",
    "9f59c1faf279d64c",
    "8ea74b8e22e600c",
    "f705a2684752cfa1"
}

# =====================================
# LOGIN
# =====================================

def get_token():
    payload = {
        "username": USERNAME,
        "password": PASSWORD
    }

    response = requests.post(LOGIN_URL, json=payload)
    response.raise_for_status()

    token = response.headers.get("Authorization")

    if not token:
        raise Exception("Token não encontrado no header Authorization")

    return token

# =====================================
# LISTA DISPOSITIVOS
# =====================================

def list_devices(token):
    headers = {
        "Authorization": token,
        "Content-Type": "application/json"
    }

    response = requests.get(
        f"{BASE_URL}/api/device/list",
        headers=headers
    )

    response.raise_for_status()

    return response.json().get("devices", [])

# =====================================
# DETALHES DO DISPOSITIVO
# =====================================

def get_device_details(token, iud):
    headers = {
        "Authorization": token,
        "Content-Type": "application/json"
    }

    response = requests.get(
        f"{BASE_URL}/api/device/getByIud",
        headers=headers,
        params={
            "iud": iud,
            "showZoneDetails": "true"
        }
    )

    response.raise_for_status()

    return response.json()

# =====================================
# MONTA PAYLOAD NO FORMATO DO EDIT
# =====================================

def build_update_payload(device_data):
    device = device_data["device"]

    identification = device.get("identification", "").strip()

    if identification and not identification.startswith("UICA - "):
        identification = f"UICA - {identification}"

    return {
        "brand": device.get("brand"),
        "deviceModel": device.get("deviceModel"),
        "enabled": device.get("enabled"),
        "iud": device.get("iud"),
        "observation": device.get("observation"),
        "serialNumber": device.get("serialNumber"),
        "afdSerialNumber": device.get("afdSerialNumber"),
        "smallPagination": device.get("smallPagination"),
        "deviceProfilesId": device.get("deviceProfilesId"),
        "fixedGeolocation": {
            "latitude": device.get("fixedGeolocation", {}).get("latitude", 0),
            "longitude": device.get("fixedGeolocation", {}).get("longitude", 0)
        },
        "individualSettings": device.get("individualSettings", False),
        "zoneIds": device.get("zoneIds", []),
        "zoneGroupIds": [],
        "allowClockRegister": device.get("allowClockRegister"),
        "enableSmartmach": device.get("enableSmartmach"),
        "docsignEnabled": device.get("docsignEnabled"),
        "oldIud": device.get("iud"),
        "imei": device.get("imei"),
        "identification": identification
    }

# =====================================
# EXECUÇÃO
# =====================================

try:

    print("Fazendo login...")
    token = get_token()
    print("Login realizado com sucesso.")

    print("Listando dispositivos...")
    devices = list_devices(token)

    update_url = f"{BASE_URL}/api/device/update"

    headers = {
        "Authorization": token,
        "Content-Type": "application/json"
    }

    processados = 0

    for dev in devices:

        iud = dev.get("iud")

        if iud not in IUDS_PERMITIDOS:
            continue

        print(f"\nProcessando IUD: {iud}")

        try:

            details = get_device_details(token, iud)

            payload = build_update_payload(details)

            print(
                f"Identificação: "
                f"{payload['identification']}"
            )

            response = requests.post(
                update_url,
                headers=headers,
                json=payload
            )

            print(
                f"Status: {response.status_code}"
            )

            print(
                f"Resposta: {response.text}"
            )

            processados += 1

        except Exception as erro:
            print(
                f"Erro ao processar {iud}: {erro}"
            )

    print("\n====================================")
    print(f"Finalizado. Total processado: {processados}")
    print("====================================")

except Exception as erro:
    print(f"ERRO GERAL: {erro}")