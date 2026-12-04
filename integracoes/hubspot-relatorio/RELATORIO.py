import requests
import json
from datetime import datetime, timedelta
from collections import Counter
import webbrowser
import os
import time

# ============================================================
# CONFIGURAÇÕES – SUA CHAVE JÁ ESTÁ AQUI
# ============================================================
TOKEN = "SEU_TOKEN_AQUI"  # Sua chave ativa

# Data do relatório (formato YYYY-MM-DD). Deixe None para usar hoje.
DATA_RELATORIO = None  # Exemplo: "2026-09-08"

# ============================================================

if DATA_RELATORIO is None:
    DATA_RELATORIO = datetime.now().strftime("%Y-%m-%d")

headers = {
    "Authorization": f"Bearer {TOKEN}",
    "Content-Type": "application/json"
}

def buscar_tickets_fechados(data):
    """Busca todos os tickets fechados na data especificada (UTC)."""
    url = "https://api.hubapi.com/crm/v3/objects/tickets/search"
    
    payload = {
        "filterGroups": [{
            "filters": [{
                "propertyName": "closedate",
                "operator": "BETWEEN",
                "value": f"{data}T00:00:00Z, {data}T23:59:59Z"
            }]
        }],
        "properties": ["hs_ticket_owner_id", "closedate", "subject", "hs_pipeline"],
        "limit": 100,
        "after": 0
    }
    
    todos_tickets = []
    
    while True:
        response = requests.post(url, json=payload, headers=headers)
        response.raise_for_status()
        resultado = response.json()
        resultados = resultado.get("results", [])
        todos_tickets.extend(resultados)
        
        # Verifica se há mais páginas
        paging = resultado.get("paging")
        if paging and "next" in paging:
            payload["after"] = paging["next"]["after"]
        else:
            break
    
    return todos_tickets

def buscar_owners():
    """Busca todos os owners e retorna um dicionário {id: nome_completo}."""
    url = "https://api.hubapi.com/crm/v3/owners/"
    response = requests.get(url, headers=headers)
    response.raise_for_status()
    
    owners = response.json().get("results", [])
    owner_map = {}
    for o in owners:
        nome = f"{o.get('firstName', '')} {o.get('lastName', '')}".strip()
        if not nome:
            nome = o.get("email", "Sem nome")
        owner_map[o["id"]] = nome
    return owner_map

def buscar_associacao(ticket_id, tipo):
    """
    Busca a associação de um ticket com um tipo de objeto (contact ou company).
    Retorna o ID do objeto associado ou None.
    """
    url = f"https://api.hubapi.com/crm/v3/objects/tickets/{ticket_id}/associations/{tipo}"
    response = requests.get(url, headers=headers)
    if response.status_code == 200:
        data = response.json()
        if data.get("results"):
            return data["results"][0]["id"]
    return None

def buscar_propriedade_objeto(objeto_id, tipo, props):
    """
    Busca as propriedades de um objeto (contact ou company).
    """
    url = f"https://api.hubapi.com/crm/v3/objects/{tipo}/{objeto_id}"
    response = requests.get(url, headers=headers)
    if response.status_code == 200:
        data = response.json()
        return data.get("properties", {})
    return {}

def montar_relatorio(tickets, owner_map):
    """Monta a lista de dicionários com as informações do relatório."""
    dados = []
    
    for ticket in tickets:
        tid = ticket["id"]
        props = ticket["properties"]
        # Data de fechamento
        data_fech = props.get("closedate", "").split("T")[0]
        
        # Owner
        owner_id = props.get("hs_ticket_owner_id")
        nome_owner = owner_map.get(owner_id, "Não atribuído") if owner_id else "Não atribuído"
        
        # Associação com Contato
        contact_id = buscar_associacao(tid, "contact")
        email = "N/A"
        if contact_id:
            c_props = buscar_propriedade_objeto(contact_id, "contacts", ["email"])
            email = c_props.get("email", "N/A")
        
        # Associação com Empresa
        company_id = buscar_associacao(tid, "company")
        empresa = "N/A"
        if company_id:
            comp_props = buscar_propriedade_objeto(company_id, "companies", ["name"])
            empresa = comp_props.get("name", "N/A")
        
        dados.append({
            "ticket_id": tid,
            "empresa": empresa,
            "email": email,
            "data_fechamento": data_fech,
            "owner_id": owner_id,
            "owner_nome": nome_owner
        })
    
    return dados

def gerar_html(dados, data_relatorio):
    """Gera uma página HTML com a tabela e o gráfico de barras."""
    
    # Agrupa por owner para o gráfico
    contagem_owners = Counter()
    for d in dados:
        if d["owner_id"]:
            contagem_owners[d["owner_id"]] += 1
    
    # Ordena do maior para o menor
    sorted_owners = sorted(contagem_owners.items(), key=lambda x: x[1], reverse=True)
    
    # Prepara dados para o gráfico (labels e valores)
    labels = []
    values = []
    for oid, count in sorted_owners:
        nome = next((d["owner_nome"] for d in dados if d["owner_id"] == oid), "Desconhecido")
        labels.append(nome)
        values.append(count)
    
    # Constrói HTML
    html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Relatório de Atendimento - {data_relatorio}</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        body {{ font-family: Arial, sans-serif; margin: 30px; background-color: #f4f7fa; }}
        .container {{ max-width: 1200px; margin: auto; background: white; padding: 20px; border-radius: 8px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
        h1, h2 {{ color: #33475b; }}
        .filtro {{ background: #eaf0f6; padding: 10px; border-radius: 5px; margin-bottom: 20px; }}
        table {{ width: 100%; border-collapse: collapse; margin-top: 20px; }}
        th {{ background: #33475b; color: white; padding: 10px; text-align: left; }}
        td {{ padding: 10px; border-bottom: 1px solid #ddd; }}
        tr:hover {{ background-color: #f5f8fa; }}
        .grafico-container {{ margin-top: 40px; padding: 20px; background: #f9fbfd; border-radius: 8px; }}
        canvas {{ max-height: 400px; }}
        .footer {{ margin-top: 30px; color: #7c8b9a; font-size: 14px; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>📊 Desempenho da Equipe de Atendimento</h1>
        <div class="filtro">
            <strong>Filtros:</strong> Chamados Fechados em <strong>{data_relatorio}</strong> 
            <span style="margin-left: 20px;">Total: <strong>{len(dados)}</strong> tickets</span>
        </div>

        <h2>📋 Lista de Tickets Fechados</h2>
        <table>
            <thead>
                <tr>
                    <th>Nome da Empresa</th>
                    <th>E-mail do Contato</th>
                    <th>Data de Fechamento</th>
                    <th>Representante</th>
                </tr>
            </thead>
            <tbody>
    """
    
    for d in dados:
        html += f"""
                <tr>
                    <td>{d['empresa']}</td>
                    <td>{d['email']}</td>
                    <td>{d['data_fechamento']}</td>
                    <td>{d['owner_nome']}</td>
                </tr>
        """
    
    html += """
            </tbody>
        </table>

        <div class="grafico-container">
            <h2>📈 Total de Tickets Fechados por Representante</h2>
            <canvas id="graficoBarras"></canvas>
        </div>

        <div class="footer">
            Relatório gerado em: """ + datetime.now().strftime("%d/%m/%Y %H:%M") + """
        </div>
    </div>

    <script>
        const ctx = document.getElementById('graficoBarras').getContext('2d');
        new Chart(ctx, {
            type: 'bar',
            data: {
                labels: """ + json.dumps(labels) + """,
                datasets: [{
                    label: 'Tickets fechados',
                    data: """ + json.dumps(values) + """,
                    backgroundColor: 'rgba(51, 71, 91, 0.7)',
                    borderColor: 'rgba(51, 71, 91, 1)',
                    borderWidth: 1
                }]
            },
            options: {
                responsive: true,
                plugins: {
                    legend: { display: false },
                },
                scales: {
                    y: {
                        beginAtZero: true,
                        ticks: { stepSize: 1 }
                    }
                }
            }
        });
    </script>
</body>
</html>
    """
    return html

def salvar_e_abrir(html_content, data_relatorio):
    """Salva o HTML em um arquivo e abre no navegador."""
    nome_arquivo = f"relatorio_{data_relatorio}.html"
    with open(nome_arquivo, "w", encoding="utf-8") as f:
        f.write(html_content)
    caminho = os.path.abspath(nome_arquivo)
    webbrowser.open(f"file://{caminho}")
    print(f"✅ Relatório salvo em: {caminho}")
    print("🔗 Abrindo no navegador...")

def main():
    print(f"⏳ Gerando relatório para {DATA_RELATORIO}...")
    
    try:
        # 1. Buscar tickets
        print("  1️⃣ Buscando tickets fechados...")
        tickets = buscar_tickets_fechados(DATA_RELATORIO)
        print(f"     → {len(tickets)} tickets encontrados.")
        
        if not tickets:
            print("ℹ️ Nenhum ticket fechado nessa data. Relatório vazio será gerado.")
        
        # 2. Buscar owners
        print("  2️⃣ Buscando dados dos representantes...")
        owner_map = buscar_owners()
        print(f"     → {len(owner_map)} representantes carregados.")
        
        # 3. Montar dados (associações)
        print("  3️⃣ Buscando associações com contatos e empresas...")
        dados = montar_relatorio(tickets, owner_map)
        print(f"     → {len(dados)} registros processados.")
        
        # 4. Gerar HTML
        print("  4️⃣ Gerando página HTML...")
        html = gerar_html(dados, DATA_RELATORIO)
        
        # 5. Salvar e abrir
        salvar_e_abrir(html, DATA_RELATORIO)
        
        print("✨ Relatório concluído com sucesso!")
        
    except requests.exceptions.RequestException as e:
        print(f"❌ Erro na requisição: {e}")
        if hasattr(e, 'response') and e.response:
            print(f"   Detalhes: {e.response.text}")
    except Exception as e:
        print(f"❌ Erro inesperado: {e}")

if __name__ == "__main__":
    main()