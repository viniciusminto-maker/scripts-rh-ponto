import requests
import json

# ===== CONFIGURAÇÕES ===============
BASE_URL = "https://faceum-api.dtfaceum.com"   
LOGIN_URL = f"{BASE_URL}/api/user/login"

# Credenciais fornecidas
USERNAME = "usuario@empresa.com.br"
PASSWORD = "SUA_SENHA_AQUI"

# ===================================

# 1. Fazer login e obter o token
def get_token():
    payload = {
        "username": USERNAME,
        "password": PASSWORD
    }
    resp = requests.post(LOGIN_URL, json=payload)
    resp.raise_for_status()
    token = resp.headers.get("Authorization")
    if not token:
        raise Exception("Token não encontrado no cabeçalho Authorization")
    return token

# 2. Listar dispositivos
def list_devices(token):
    headers = {
        "Authorization": token,
        "Content-Type": "application/json"
    }
    url = f"{BASE_URL}/api/device/list"
    resp = requests.get(url, headers=headers)
    resp.raise_for_status()
    return resp.json().get("devices", [])

# 3. Obter detalhes de um dispositivo
def get_device_details(token, iud):
    headers = {
        "Authorization": token,
        "Content-Type": "application/json"
    }
    url = f"{BASE_URL}/api/device/getByIud"
    params = {"iud": iud, "showZoneDetails": "true"}
    resp = requests.get(url, headers=headers, params=params)
    resp.raise_for_status()
    return resp.json()

# 4. Montar payload de atualização
def build_update_payload(device_data):
    device = device_data["device"]
    appointment_unit_ids = [u["id"] for u in device.get("appointmentUnits", [])]
    zone_group_ids = [zg["id"] for zg in device_data.get("zoneGroups", [])]

    payload = {
        "brand": device.get("brand", ""),
        "deviceModel": device.get("deviceModel", ""),
        "enabled": device.get("enabled", True),
        "oldIud": device.get("iud"),
        "iud": device.get("iud"),
        "serialNumber": device.get("serialNumber", ""),
        "observation": device.get("observation", ""),
        "identification": device.get("identification", ""),
        "imei": device.get("imei", ""),
        "afdSerialNumber": device.get("afdSerialNumber", 0),
        "smallPagination": device.get("smallPagination", False),
        "appointmentEnabled": device.get("appointmentEnabled", False),
        "appointmentUnitIds": appointment_unit_ids,
        "deviceProfilesId": device.get("profileId", 1),
        "fixedDevice": device_data.get("fixedDevice", False),
        "staticDevice": device_data.get("staticDevice", False),
        "fixedGeolocation": device_data.get("fixedGeolocation", {"latitude": 0, "longitude": 0}),
        "epiEnabled": device.get("epiEnabled", False),
        "fixedTimezone": device_data.get("fixedTimezone", "America/Sao_Paulo"),
        "zoneIds": device_data.get("zoneIds", []),
        "zoneGroupIds": zone_group_ids,
        "allowClockRegister": device.get("allowClockRegister", True),
        "enableSmartmach": device.get("enableSmartmach", False),
        "smartmachVmId": device.get("smartmachVmId", 0),
        "docsignEnabled": True,
        "enableMaintenance": device.get("enableMaintenance", False)
    }
    return payload

try:
    print("Fazendo login.......")
    token = get_token()
    print("Token obtido.")

    print("Listando dispositivos........")
    devices = list_devices(token)
    print(f"🔹 Encontrados {len(devices)} dispositivo(s).")

    for dev in devices:
        iud = dev["iud"]
        print(f"\n Processando por IUD: {iud}")
        detail = get_device_details(token, iud)
        payload = build_update_payload(detail)

        print(f"Payload criado para IUD {iud}:")
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        print("-" * 80)

        update_url = f"{BASE_URL}/api/device/update"
        headers = {"Authorization": token, "Content-Type": "application/json"}
        resp = requests.post(update_url, headers=headers, json=payload)
        print(f"Status: {resp.status_code} - {resp.text}")

except Exception as e:
    print(f" ERRO! : {e}")