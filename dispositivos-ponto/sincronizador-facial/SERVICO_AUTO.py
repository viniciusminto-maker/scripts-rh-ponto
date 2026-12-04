#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SERVIÇO AUTOMÁTICO (segundo plano) — MyDhas Facial Device
Roda em loop, sem janela, no intervalo definido no config (auto_sync.interval_hours).

A cada ciclo:
  - (opcional) Enviar Cadastros + Fotos  (MyDhas -> equipamentos)   [run_cadastros]
  - (opcional) Executar Ponto            (equipamentos -> MyDhas)   [run_ponto]

Período do ponto: auto_sync.periodo = mes_fechado | mes_atual | batidas | custom
  (custom usa import.start_date / import.end_date)

Config: sincronizador_config.json  (seção auto_sync)
Log:    servico_log.txt  (rotativo simples)

Inicie em segundo plano com INSTALAR_SERVICO.bat (Agendador de Tarefas do Windows)
ou manualmente:  pythonw SERVICO_AUTO.py
"""

import os
import sys
import time
import json
from datetime import datetime

PASTA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PASTA)

# importa a lógica do app unificado (sem GUI)
_src = open(os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py"), encoding="utf-8").read()
_cut = _src.find("# ====================================================================\n# GUI")
_m = {"__file__": os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py")}
exec(compile(_src[:_cut], "SINCRONIZADOR_UNIFICADO.py", "exec"), _m)

MyDhasAPI = _m["MyDhasAPI"]
enviar_cadastros = _m["enviar_cadastros"]
extrair_ponto = _m["extrair_ponto"]
ids_do_afd = _m["ids_do_afd"]
datas_do_afd = _m["datas_do_afd"]
mes_fechado_anterior = _m["mes_fechado_anterior"]
CONFIG_PATH = _m["CONFIG_PATH"]

LOG_PATH = os.path.join(PASTA, "servico_log.txt")
_MAX_LOG = 2_000_000  # ~2 MB -> rotaciona


def log(msg, tag=""):
    linha = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    try:
        print(linha, flush=True)
    except Exception:
        pass
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > _MAX_LOG:
            os.replace(LOG_PATH, LOG_PATH + ".old")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
    except Exception:
        pass


def periodo_datas(cfg, texto_afd):
    modo = cfg.get("auto_sync", {}).get("periodo", "mes_atual")
    if modo == "mes_fechado":
        return mes_fechado_anterior()
    if modo == "mes_atual":
        h = datetime.now()
        return (h.strftime("%Y-%m-01T00:00:00"), h.strftime("%Y-%m-%dT23:59:59"))
    if modo == "batidas":
        di, dfim = datas_do_afd(texto_afd)
        return (di, dfim) if di else mes_fechado_anterior()
    imp = cfg.get("import", {})
    return imp.get("start_date"), imp.get("end_date")


def um_ciclo():
    cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
    aut = cfg.get("auto_sync", {})
    devices = cfg.get("devices", [])
    gen = cfg.get("general", {})
    imp = cfg.get("import", {})

    md = MyDhasAPI(log)
    if not md.login(cfg.get("mydhas", {})):
        log("❌ Login MyDhas falhou neste ciclo.")
        return

    # 1) Cadastros + fotos (opcional)
    if aut.get("run_cadastros", False):
        log("👤 Enviando cadastros + fotos...")
        usuarios = md.varrer_pessoas(gen.get("max_id_scan", 2000),
                                     gen.get("max_consecutive_fails", 30))
        for d in devices:
            desc = d.get("description", d.get("id", "?"))
            try:
                ok, fotos = enviar_cadastros(d, usuarios, md, log)
                log(f"   {desc}: {ok} cad / {fotos} fotos")
            except Exception as e:
                log(f"   ❌ {desc}: {str(e)[:120]}")

    # 2) Ponto (opcional)
    if aut.get("run_ponto", True):
        log("▶️ Executando ponto...")
        mapa = md.mapa_cpf_id()
        for d in devices:
            desc = d.get("description", d.get("id", "?"))
            try:
                afd_path, texto = extrair_ponto(d, log)
            except Exception as e:
                log(f"   ❌ {desc} extração: {str(e)[:120]}")
                continue
            cpfs = ids_do_afd(texto)
            emp_ids = [mapa[c.lstrip("0")] for c in cpfs if c.lstrip("0") in mapa]
            if not emp_ids:
                log(f"   ⚠️ {desc}: nenhum CPF casou no MyDhas.")
                continue
            di, dfim = periodo_datas(cfg, texto)
            imp_run = dict(imp); imp_run["start_date"], imp_run["end_date"] = di, dfim
            log(f"   {desc}: {len(emp_ids)} func, período {di[:10]} a {dfim[:10]}")
            try:
                md.import_afd(afd_path, emp_ids, imp_run)
            except Exception as e:
                log(f"   ❌ {desc} import: {str(e)[:120]}")


def main():
    log("=" * 60)
    log("🟢 SERVIÇO AUTO iniciado.")
    try:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
    except Exception as e:
        log(f"❌ Config inválido: {e}")
        return
    aut = cfg.get("auto_sync", {})
    intervalo = max(1, int(aut.get("interval_hours", 1))) * 3600

    if aut.get("run_on_start", True):
        log("▶️ Rodando ciclo inicial...")
        try:
            um_ciclo()
        except Exception as e:
            log(f"❌ Erro no ciclo: {e}")

    while True:
        log(f"⏳ Próximo ciclo em {intervalo // 3600}h...")
        time.sleep(intervalo)
        # recarrega config a cada ciclo (pega mudanças sem reiniciar)
        try:
            cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
            if not cfg.get("auto_sync", {}).get("enabled", True):
                log("⏸️ auto_sync desativado no config. Encerrando serviço.")
                break
            intervalo = max(1, int(cfg["auto_sync"].get("interval_hours", 1))) * 3600
        except Exception:
            pass
        try:
            um_ciclo()
        except Exception as e:
            log(f"❌ Erro no ciclo: {e}")


if __name__ == "__main__":
    # --once: roda apenas UM ciclo e sai (usado pelo agendamento oculto de 30 min)
    if "--once" in sys.argv:
        log("▶️ Ciclo único (--once)...")
        try:
            um_ciclo()
        except Exception as e:
            log(f"❌ Erro no ciclo: {e}")
        log("🏁 Ciclo único concluído.")
    else:
        main()
