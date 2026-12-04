#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ENVIAR CADASTROS + FOTOS  (MyDhas -> equipamentos)  — versão direta (sem interface)

Faz, para TODOS os dispositivos do sincronizador_config.json:
  1) login no MyDhas
  2) varre as pessoas (person/getById) -> nome, cpf, foto (getCdnResource)
  3) cria o usuário no equipamento e sobe a foto:
       controlid: create_or_modify_objects + create_objects + user_set_image.fcgi
       aiface/EVO: setuserinfo { ..., "face": <jpeg base64> }
       auto: detecta o protocolo sozinho

Basta rodar:  python ENVIAR_CADASTROS_FOTOS.py
Reaproveita toda a lógica já validada do SINCRONIZADOR_UNIFICADO.py.
"""

import os
import sys
import json
from datetime import datetime

PASTA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PASTA)

# importa a lógica do app unificado (sem abrir a interface)
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "sinc", os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py"))
_m = importlib.util.module_from_spec(_spec)
# evita iniciar a GUI: só precisamos das funções/classe MyDhasAPI
import types
_src = open(os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py"), encoding="utf-8").read()
_cut = _src.find("# ====================================================================\n# GUI")
exec(compile(_src[:_cut], "SINCRONIZADOR_UNIFICADO.py", "exec"), _m.__dict__)

MyDhasAPI = _m.MyDhasAPI
enviar_cadastros = _m.enviar_cadastros
CONFIG_PATH = _m.CONFIG_PATH


def log(msg, tag=""):
    print(msg, flush=True)


def main():
    print("=" * 60)
    print("👤 ENVIAR CADASTROS + FOTOS  (MyDhas -> equipamentos)")
    print(f"📅 {datetime.now():%Y-%m-%d %H:%M:%S}")
    print("=" * 60)

    if not os.path.exists(CONFIG_PATH):
        print(f"❌ Config não encontrado: {CONFIG_PATH}")
        sys.exit(1)

    cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
    devices = cfg.get("devices", [])
    gen = cfg.get("general", {})

    md = MyDhasAPI(log)
    if not md.login(cfg.get("mydhas", {})):
        print("❌ Falha no login do MyDhas. Abortando.")
        sys.exit(1)

    usuarios = md.varrer_pessoas(gen.get("max_id_scan", 2000),
                                 gen.get("max_consecutive_fails", 30))
    if not usuarios:
        print("⚠️ Nenhuma pessoa encontrada no MyDhas.")
        sys.exit(0)

    total_ok = total_fotos = 0
    for d in devices:
        desc = d.get("description", d.get("id", "?"))
        print("\n" + "=" * 60)
        print(f"👤 {desc}  [{d.get('tipo','controlid')}]  -> {d.get('ip','')}")
        print("=" * 60)
        try:
            ok, fotos = enviar_cadastros(d, usuarios, md, log)
            total_ok += ok
            total_fotos += fotos
        except Exception as e:
            print(f"❌ Falhou em {desc}: {e}")

    print("\n" + "=" * 60)
    print(f"🏁 FIM — {total_ok} cadastro(s), {total_fotos} foto(s) no total.")
    print("=" * 60)
    try:
        input("\nPressione ENTER para sair...")
    except EOFError:
        pass


if __name__ == "__main__":
    main()
