#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SERVIÇO DO WINDOWS (services.msc) — MyDhas Facial Device
Roda o sincronizador como SERVIÇO real: inicia no boot (sem login), reinicia
sozinho em caso de falha e é controlável pelo Serviços do Windows.

Requisitos:  pip install pywin32 requests pillow

Instalar/usar (como Administrador):
  python SERVICO_WINDOWS.py --startup auto install
  python SERVICO_WINDOWS.py start
  python SERVICO_WINDOWS.py stop
  python SERVICO_WINDOWS.py remove

A lógica de sincronização é a mesma do SERVICO_AUTO.py (reaproveitada).
Configuração e período continuam no sincronizador_config.json (seção auto_sync).
"""

import os
import sys
import json

PASTA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PASTA)
os.chdir(PASTA)

try:
    import win32serviceutil
    import win32service
    import win32event
    import servicemanager
except ImportError:
    print("❌ Falta o pywin32. Instale com:  pip install pywin32")
    sys.exit(1)


class MyDhasService(win32serviceutil.ServiceFramework):
    _svc_name_ = "MyDhasFacialDevice"
    _svc_display_name_ = "MyDhas Facial Device (Sincronizador)"
    _svc_description_ = ("Sincroniza ponto e cadastros dos equipamentos "
                         "(Control iD / EVO / Intelbras) com o MyDhas.")

    def __init__(self, args):
        win32serviceutil.ServiceFramework.__init__(self, args)
        self.hstop = win32event.CreateEvent(None, 0, 0, None)
        self.running = True

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self.running = False
        win32event.SetEvent(self.hstop)

    def SvcDoRun(self):
        servicemanager.LogMsg(servicemanager.EVENTLOG_INFORMATION_TYPE,
                              servicemanager.PYS_SERVICE_STARTED,
                              (self._svc_name_, ""))
        self._loop()

    def _loop(self):
        # importa a lógica do SERVICO_AUTO (sem rodar o main dele)
        import importlib
        auto = importlib.import_module("SERVICO_AUTO")
        auto.log("🟢 SERVIÇO DO WINDOWS iniciado.")

        def ler_intervalo():
            try:
                cfg = json.load(open(auto.CONFIG_PATH, encoding="utf-8"))
                a = cfg.get("auto_sync", {})
                return a, max(1, int(a.get("interval_hours", 1))) * 3600
            except Exception as e:
                auto.log(f"❌ Config: {e}")
                return {}, 3600

        aut, intervalo = ler_intervalo()
        if aut.get("run_on_start", True):
            try:
                auto.um_ciclo()
            except Exception as e:
                auto.log(f"❌ Erro no ciclo inicial: {e}")

        while self.running:
            # espera o intervalo OU um pedido de parada (responde na hora ao stop)
            rc = win32event.WaitForSingleObject(self.hstop, intervalo * 1000)
            if rc == win32event.WAIT_OBJECT_0:
                break
            aut, intervalo = ler_intervalo()
            if not aut.get("enabled", True):
                auto.log("⏸️ auto_sync desativado no config. Parando serviço.")
                break
            try:
                auto.um_ciclo()
            except Exception as e:
                auto.log(f"❌ Erro no ciclo: {e}")

        auto.log("🔴 SERVIÇO DO WINDOWS parado.")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        # chamado pelo Gerenciador de Serviços
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(MyDhasService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(MyDhasService)
