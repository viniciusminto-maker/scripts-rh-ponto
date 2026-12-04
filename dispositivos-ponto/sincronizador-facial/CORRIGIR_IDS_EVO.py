#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CORRIGIR IDs NO EVO (AiFace)
Troca os cadastros que ficaram com ID errado (ID do MyDhas) por CPF.

Passos:
  1) login no EVO
  2) lista todos os usuários (getuserlist)
  3) apaga os que NÃO estão com CPF (id != 11 dígitos) — detecta sozinho o
     comando de exclusão que o firmware aceita
  4) recria todos os cadastros corretos a partir do MyDhas, usando CPF (com foto)

Rode:  python CORRIGIR_IDS_EVO.py
Usa a lógica já validada do SINCRONIZADOR_UNIFICADO.py.
"""

import os
import sys
import json
from datetime import datetime

PASTA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PASTA)

import importlib.util  # noqa
_src = open(os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py"), encoding="utf-8").read()
_cut = _src.find("# ====================================================================\n# GUI")
_m = {"__file__": os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py")}
exec(compile(_src[:_cut], "SINCRONIZADOR_UNIFICADO.py", "exec"), _m)

MyDhasAPI = _m["MyDhasAPI"]
enviar_cadastros = _m["enviar_cadastros"]
corrigir_ids_aiface = _m["corrigir_ids_aiface"]
novo_http = _m["novo_http"]
parece_html = _m["parece_html"]
CONFIG_PATH = _m["CONFIG_PATH"]
import json as _json


def log(msg, tag=""):
    print(msg, flush=True)


def achar_device_evo(cfg):
    for d in cfg.get("devices", []):
        if str(d.get("tipo", "")).lower() in ("aiface", "evo", "facial"):
            return d
    return None


def api_cmd(s, api, payload, tentativas=3):
    ult = None
    for _ in range(tentativas):
        r = s.post(api, data=_json.dumps(payload), timeout=(6, 120))
        if parece_html(r):
            ult = "HTML (ngrok)"; continue
        return r.json()
    raise RuntimeError(ult or "falha")


def listar_usuarios(s, api, pw):
    todos, stn = [], 1
    for _ in range(1000):
        d = api_cmd(s, api, {"cmd": "getuserlist", "password": pw, "stn": stn})
        if not d.get("result"):
            break
        recs = d.get("record", []) or []
        todos.extend(recs)
        to, count = d.get("to"), d.get("count")
        if not recs or (to and count and to >= count):
            break
        stn = (to or stn + len(recs)) + 1
    return todos


def apagar_usuarios(s, api, pw, enrollids, chunk=50):
    """Apaga em lote via comando confirmado: deleteusers {list:[...]}."""
    apagados = 0
    for i in range(0, len(enrollids), chunk):
        lote = enrollids[i:i + chunk]
        try:
            r = api_cmd(s, api, {"cmd": "deleteusers", "list": lote, "password": pw})
            if r.get("result"):
                apagados += len(lote)
            else:
                log(f"   ⚠️ lote não apagou: {r.get('msg', r)}")
        except Exception as e:
            log(f"   ⚠️ erro apagando lote: {str(e)[:60]}")
    return apagados


def main():
    print("=" * 60)
    print("🔧 CORRIGIR IDs NO EVO (ID errado -> CPF)")
    print(f"📅 {datetime.now():%Y-%m-%d %H:%M:%S}")
    print("=" * 60)

    cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
    evo = achar_device_evo(cfg)
    if not evo:
        print("❌ Nenhum dispositivo tipo 'aiface' no config."); sys.exit(1)

    base = str(evo.get("ip", "")).rstrip("/")
    pw = evo.get("password", "12345")
    api = f"{base}/api"

    # Busca os cadastros corretos no MyDhas ANTES de mexer no equipamento.
    print("🔄 Buscando cadastros no MyDhas...")
    md = MyDhasAPI(log)
    if not md.login(cfg.get("mydhas", {})):
        print("❌ Login MyDhas falhou."); sys.exit(1)
    gen = cfg.get("general", {})
    usuarios = md.varrer_pessoas(gen.get("max_id_scan", 2000),
                                 gen.get("max_consecutive_fails", 30))
    print(f"📋 {len(usuarios)} cadastro(s) no MyDhas.")

    # Migração SEGURA: recria por CPF e só apaga o ID antigo quando o
    # substituto já está confirmado no equipamento. Nunca apaga quem não
    # será recriado (mesma lógica revisada do SINCRONIZADOR_UNIFICADO).
    ok, fotos = corrigir_ids_aiface(evo, usuarios, md, log)

    print("\n" + "=" * 60)
    print(f"🏁 FIM — {ok} cadastro(s) por CPF, {fotos} foto(s).")
    print("=" * 60)
    try:
        input("\nPressione ENTER para sair...")
    except EOFError:
        pass


if __name__ == "__main__":
    main()
