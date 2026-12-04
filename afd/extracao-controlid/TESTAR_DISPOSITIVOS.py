#!/usr/bin/env python3
"""
Testador de dispositivos - replica EXATAMENTE o que o CONTROL_ID_MYDHAS.exe faz:
  1) POST {ip}/login.fcgi   {"login":user,"password":pass}  -> pega session
  2) POST {ip}/export_afd.fcgi?session=...   (json={})       -> baixa AFD

Lê os devices do mesmo arquivo sincronizador_config.json.
Basta dar duplo-clique ou rodar:  python TESTAR_DISPOSITIVOS.py
"""

import os
import json
import sys
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PASTA = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(PASTA, "sincronizador_config.json")
SAIDA = os.path.join(PASTA, "public", "afd")
os.makedirs(SAIDA, exist_ok=True)

TIMEOUT = 20

# Header que evita a pagina de aviso do ngrok-free (nao atrapalha os outros)
HEADERS = {
    "ngrok-skip-browser-warning": "true",
    "User-Agent": "empresaTeste/1.0",
}


def parece_html(resp):
    ct = resp.headers.get("Content-Type", "").lower()
    ini = resp.content[:200].lstrip().lower()
    return "text/html" in ct or ini.startswith(b"<!doctype html") or ini.startswith(b"<html")


def testar(device):
    desc = device.get("description", device.get("id", "?"))
    base = str(device.get("ip", "")).rstrip("/")
    user = device.get("user", "admin")
    pw = device.get("password", "admin")

    print("=" * 60)
    print(f"▶️  {desc}  ->  {base}")
    print("=" * 60)

    if not base:
        print("❌ Sem IP/URL configurado.\n")
        return

    s = requests.Session()
    s.headers.update(HEADERS)
    s.verify = False

    # 1) LOGIN
    try:
        print("🔑 login.fcgi ...")
        r = s.post(f"{base}/login.fcgi",
                   json={"login": user, "password": pw}, timeout=TIMEOUT)
        print(f"   status={r.status_code}  content-type={r.headers.get('Content-Type','?')}")
        if parece_html(r):
            print("   ⚠️ Resposta é HTML (provável aviso do ngrok ou página de login web).")
            print(f"   trecho: {r.text[:150]!r}")
            print("   ❌ Esse dispositivo NÃO respondeu o protocolo Control iD.\n")
            return
        try:
            dados = r.json()
        except ValueError:
            print(f"   ❌ Resposta não é JSON: {r.text[:150]!r}\n")
            return
        session = dados.get("session")
        if not session:
            print(f"   ❌ Login sem session: {dados}\n")
            return
        print(f"   ✅ Login OK (session={str(session)[:12]}...)")
    except Exception as e:
        print(f"   ❌ Erro no login: {e}\n")
        return

    # 2) EXPORT AFD
    try:
        print("📥 export_afd.fcgi ...")
        r = s.post(f"{base}/export_afd.fcgi",
                   params={"session": session}, json={}, timeout=TIMEOUT)
        print(f"   status={r.status_code}  bytes={len(r.content)}")
        if r.status_code == 200 and r.content and not parece_html(r):
            nome = os.path.join(SAIDA, f"TESTE_AFD_{desc}.txt")
            with open(nome, "wb") as f:
                f.write(r.content)
            print(f"   ✅ AFD exportado: {nome} ({len(r.content)} bytes)\n")
        else:
            print(f"   ❌ Falha na exportação. trecho: {r.text[:150]!r}\n")
    except Exception as e:
        print(f"   ❌ Erro na exportação: {e}\n")


def main():
    print("🧪 TESTE DE DISPOSITIVOS (igual ao CONTROL_ID_MYDHAS.exe)\n")
    if not os.path.exists(CONFIG_PATH):
        print(f"❌ Não achei {CONFIG_PATH}")
        sys.exit(1)

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    devices = cfg.get("devices", [])
    if not devices:
        print("❌ Nenhum device no config.")
        sys.exit(1)

    for d in devices:
        testar(d)

    print("🏁 Fim. Arquivos de teste (se baixaram) estão em: public\\afd\\")
    input("\nPressione ENTER para sair...")


if __name__ == "__main__":
    main()
