import requests
import pandas as pd
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
import random
from datetime import datetime, timedelta
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
import io
import json
import os

# Configurações de Email
EMAIL_CONFIG = {
    'smtp_server': 'smtp.gmail.com',
    'smtp_port': 587,
    'smtp_user': 'usuario@empresa.com.br',
    'smtp_password': 'SUA_SENHA_AQUI',
    'from_email': 'usuario@empresa.com.br'
}

# Vendedores com IDs reais
SELLERS = [
    {"name": "Francielle Lima", "id": "SEU_TOKEN_AQUI", "email": "usuario@empresa.com.br", "weight": 1},
    {"name": "Ederson Piriziario", "id": "SEU_TOKEN_AQUI", "email": "usuario@empresa.com.br", "weight": 1},
    {"name": "Daniela Martins", "id": "SEU_TOKEN_AQUI", "email": "usuario@empresa.com.br", "weight": 1}
]

# Estágios alvo (Apenas Proposta)
TARGET_STAGE_IDS = [
    "SEU_TOKEN_AQUI"  # Proposta
]

PAUSED_STAGE_ID = "SEU_TOKEN_AQUI"
API_TOKEN = "SEU_TOKEN_AQUI"
print_lock = Lock()

def safe_print(message):
    with print_lock:
        print(message)

def calculate_priority(valor, dias_parado):
    if valor >= 50000:
        nivel, cor, rec = "🔴 ALTÍSSIMA", "#e74c3c", "Contatar URGENTE (primeiras 2h)"
    elif valor >= 20000:
        nivel, cor, rec = "🟠 ALTA", "#e67e22", "Contatar HOJE"
    elif valor >= 10000:
        nivel, cor, rec = "🟡 MÉDIA-ALTA", "#f39c12", "Contatar em até 24h"
    elif valor >= 5000:
        nivel, cor, rec = "🟢 MÉDIA", "#27ae60", "Contatar em até 48h"
    else:
        nivel, cor, rec = "⚪ BAIXA", "#7f8c8d", "Rotina normal"
    
    if dias_parado >= 60:
        tempo_desc = "⏰⏰⏰ 60+ dias"
    elif dias_parado >= 45:
        tempo_desc = "⏰⏰ 45-59 dias"
    elif dias_parado >= 30:
        tempo_desc = "⏰ 30-44 dias"
    elif dias_parado >= 20:
        tempo_desc = "🕐 20-29 dias"
    else:
        tempo_desc = "🕐 15-19 dias"
    
    return {"nivel": nivel, "cor": cor, "recomendacao": rec, "tempo_desc": tempo_desc}

def get_deal_by_id(deal_id):
    """Busca detalhes completos de um deal pelo ID"""
    try:
        url = f"https://crm.rdstation.com/api/v1/deals/{deal_id}?token={API_TOKEN}"
        r = requests.get(url, headers={"accept": "application/json"}, timeout=15)
        
        if r.status_code == 200:
            return r.json()
        return None
    except Exception as e:
        safe_print(f"⚠️ Erro ao buscar deal {deal_id}: {e}")
        return None

def get_deal_comments(deal_id):
    """Busca comentários do card nos últimos 15 dias"""
    try:
        url = f"https://crm.rdstation.com/api/v1/deals/{deal_id}/comments?token={API_TOKEN}"
        r = requests.get(url, headers={"accept": "application/json"}, timeout=15)
        
        if r.status_code == 200:
            comments = r.json().get('comments', [])
            cutoff = datetime.now() - timedelta(days=15)
            
            # Filtra comentários dos últimos 15 dias
            recent_comments = []
            for comment in comments:
                created_at = comment.get('created_at')
                if created_at:
                    try:
                        d = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
                        if d.tzinfo:
                            d = d.replace(tzinfo=None)
                        if d > cutoff:
                            recent_comments.append(comment)
                    except:
                        continue
            
            return recent_comments
        return []
    except Exception as e:
        safe_print(f"⚠️ Erro ao buscar comentários do card {deal_id}: {e}")
        return []

def save_simulation_to_excel(assignments, modo_teste=False):
    """Salva a simulação em Excel igual ao que seria enviado para o admin"""
    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"simulacao_cards_{timestamp}.xlsx"
        
        rows = []
        for seller, deals in assignments.items():
            for d in deals:
                p = calculate_priority(d['valor'], d['dias_parado'])
                rows.append({
                    'Vendedor Novo': seller,
                    'Vendedor Antigo': d.get('vendedor_antigo', 'N/A'),
                    'ID': d['id'],
                    'Card': d['nome'],
                    'Contato': d['contato'],
                    'Email Contato': d['email'],
                    'Valor (R$)': d['valor'],
                    'Dias Parado': d['dias_parado'],
                    'Estágio': d['estagio'],
                    'Prioridade': p['nivel'],
                    'Recomendação': p['recomendacao']
                })
        
        if rows:
            df = pd.DataFrame(rows)
            
            # Ordenar por valor
            df = df.sort_values('Valor (R$)', ascending=False)
            
            # Salvar Excel
            with pd.ExcelWriter(filename, engine='openpyxl') as writer:
                df.to_excel(writer, sheet_name='Cards', index=False)
                
                # Aba de resumo
                resumo = []
                for seller, deals in assignments.items():
                    if deals:
                        v = sum(d['valor'] for d in deals)
                        resumo.append({
                            'Vendedor': seller,
                            'Qtd Cards': len(deals),
                            'Valor Total (R$)': v,
                            'Média (R$)': v/len(deals)
                        })
                if resumo:
                    pd.DataFrame(resumo).to_excel(writer, sheet_name='Resumo', index=False)
            
            print(f"✅ Simulação salva em: {filename}")
            return filename
    except Exception as e:
        print(f"❌ Erro ao salvar simulação: {e}")
        return None

def send_email_to_seller(seller_email, seller_name, assigned_deals, modo_teste=False):
    if not assigned_deals:
        return
    try:
        total_valor = sum(d['valor'] for d in assigned_deals)
        msg = MIMEMultipart()
        msg['From'] = EMAIL_CONFIG['from_email']
        msg['To'] = seller_email
        msg['Subject'] = f"{'🧪 [TESTE] ' if modo_teste else ''}🎯 {len(assigned_deals)} cards - {datetime.now().strftime('%d/%m/%Y')}"
        
        body = f"""
        <html><body style="font-family:Arial">
        <h2>Olá {seller_name},</h2>
        <p>Você recebeu {len(assigned_deals)} cards com +15 dias sem atualização.</p>
        <p><strong>Valor total: R$ {total_valor:,.2f}</strong></p>
        <hr>"""
        
        for deal in assigned_deals:
            p = deal['priority']
            body += f"""
            <div style="border-left:6px solid {p['cor']}; padding:10px; margin:10px 0; background:#f9f9f9">
                <h3>{deal['nome']}</h3>
                <p><strong>{p['nivel']}</strong> - {p['recomendacao']}</p>
                <p>Contato: {deal['contato']} | {deal['email']}</p>
                <p>Valor: R$ {deal['valor']:,.2f} | Dias: {deal['dias_parado']} | {p['tempo_desc']}</p>
            </div>"""
        
        body += "</body></html>"
        msg.attach(MIMEText(body, 'html'))
        
        with smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port']) as server:
            server.starttls()
            server.login(EMAIL_CONFIG['smtp_user'], EMAIL_CONFIG['smtp_password'])
            server.send_message(msg)
        safe_print(f"✅ Email {seller_name}")
    except Exception as e:
        safe_print(f"❌ Erro email: {e}")

def send_summary_email(all_assignments, modo_teste=False):
    try:
        total_cards = sum(len(d) for d in all_assignments.values())
        total_valor = sum(d['valor'] for deals in all_assignments.values() for d in deals)
        
        # Criar Excel com dados completos (incluindo vendedor antigo)
        excel_buffer = io.BytesIO()
        with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:
            rows = []
            for seller, deals in all_assignments.items():
                for d in deals:
                    p = calculate_priority(d['valor'], d['dias_parado'])
                    rows.append({
                        'Vendedor Novo': seller,
                        'Vendedor Antigo': d.get('vendedor_antigo', 'N/A'),
                        'ID': d['id'],
                        'Card': d['nome'],
                        'Contato': d['contato'],
                        'Email': d['email'],
                        'Valor': d['valor'],
                        'Dias Parado': d['dias_parado'],
                        'Estágio': d['estagio'],
                        'Prioridade': p['nivel'],
                        'Recomendação': p['recomendacao']
                    })
            if rows:
                df = pd.DataFrame(rows)
                df.to_excel(writer, sheet_name='Cards', index=False)
                
                # Aba de resumo por vendedor
                resumo = []
                for seller, deals in all_assignments.items():
                    if deals:
                        v = sum(d['valor'] for d in deals)
                        resumo.append({
                            'Vendedor': seller,
                            'Qtd Cards': len(deals),
                            'Valor Total': v,
                            'Média': v/len(deals)
                        })
                if resumo:
                    pd.DataFrame(resumo).to_excel(writer, sheet_name='Resumo', index=False)
        
        excel_buffer.seek(0)
        
        # Email HTML com tabela mostrando antigo x novo
        msg = MIMEMultipart()
        msg['From'] = EMAIL_CONFIG['from_email']
        msg['To'] = 'usuario@empresa.com.br, usuario@empresa.com.br'
        msg['Subject'] = f"{'🧪 [TESTE] ' if modo_teste else ''}📊 Resumo Cards - {datetime.now().strftime('%d/%m/%Y')}"
        
        # Criar tabela HTML
        tabela = ""
        for seller, deals in all_assignments.items():
            if deals:
                for d in deals[:5]:  # Top 5 por vendedor
                    p = calculate_priority(d['valor'], d['dias_parado'])
                    tabela += f"""
                    <tr>
                        <td>{d['nome'][:30]}...</td>
                        <td>{d.get('vendedor_antigo', 'N/A')}</td>
                        <td><strong>{seller}</strong></td>
                        <td>R$ {d['valor']:,.2f}</td>
                        <td>{d['dias_parado']}</td>
                        <td style="color:{p['cor']}">{p['nivel']}</td>
                    </tr>
                    """
        
        body = f"""
        <html>
        <head>
            <style>
                body {{ font-family: Arial; }}
                table {{ border-collapse: collapse; width: 100%; }}
                th {{ background: #3498db; color: white; padding: 8px; }}
                td {{ padding: 8px; border-bottom: 1px solid #ddd; }}
                .summary {{ background: #ecf0f1; padding: 15px; border-radius: 5px; }}
            </style>
        </head>
        <body>
            <h2>📊 Resumo da Redistribuição</h2>
            <p>Data: {datetime.now().strftime('%d/%m/%Y %H:%M')}</p>
            
            <div class="summary">
                <p><strong>Total cards:</strong> {total_cards}</p>
                <p><strong>Valor total:</strong> R$ {total_valor:,.2f}</p>
            </div>
            
            <h3>Transferências realizadas:</h3>
            <table>
                <tr>
                    <th>Card</th>
                    <th>De (Antigo)</th>
                    <th>Para (Novo)</th>
                    <th>Valor</th>
                    <th>Dias</th>
                    <th>Prioridade</th>
                </tr>
                {tabela}
            </table>
            
            <p><em>Planilha completa em anexo com todos os detalhes.</em></p>
        </body>
        </html>
        """
        
        msg.attach(MIMEText(body, 'html'))
        
        # Anexar Excel
        part = MIMEBase('application', 'vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        part.set_payload(excel_buffer.getvalue())
        encoders.encode_base64(part)
        part.add_header('Content-Disposition', f'attachment; filename="cards_{datetime.now().strftime("%Y%m%d")}.xlsx"')
        msg.attach(part)
        
        with smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port']) as server:
            server.starttls()
            server.login(EMAIL_CONFIG['smtp_user'], EMAIL_CONFIG['smtp_password'])
            server.send_message(msg)
        safe_print("✅ Email resumo enviado")
    except Exception as e:
        safe_print(f"❌ Erro resumo: {e}")

def get_all_deals_rapido():
    base_url = "https://crm.rdstation.com/api/v1/deals"
    headers = {"accept": "application/json"}
    
    try:
        r = requests.get(f"{base_url}?token={API_TOKEN}&page=1&per_page=200", headers=headers, timeout=30)
        if r.status_code != 200:
            return []
        data = r.json()
        all_deals = data.get('deals', [])
        
        if data.get('has_more'):
            total_pages = (data.get('total', 0) // 200) + 1
            if total_pages > 1:
                with ThreadPoolExecutor(max_workers=5) as executor:
                    futures = []
                    for page in range(2, total_pages + 1):
                        url = f"{base_url}?token={API_TOKEN}&page={page}&per_page=200"
                        futures.append(executor.submit(requests.get, url, headers=headers, timeout=30))
                    
                    for future in as_completed(futures):
                        try:
                            resp = future.result()
                            if resp.status_code == 200:
                                all_deals.extend(resp.json().get('deals', []))
                        except:
                            continue
        return all_deals
    except:
        return []

def identify_target_deals(deals):
    """Identifica cards em PROPOSTA que:
    1. Não estão perdidos (sem lost_reason_id)
    2. Estão parados (+15 dias sem atualização)
    3. Não têm comentários nos últimos 15 dias
    """
    target = []
    cutoff = datetime.now() - timedelta(days=15)
    
    print("🔍 Analisando cards em PROPOSTA...")
    print("   Critérios: Não perdidos, +15 dias sem atualização, sem comentários")
    
    for i, deal in enumerate(deals):
        if i % 50 == 0:
            print(f"   Processando {i}/{len(deals)}...")
        
        # Verificar estágio (já filtramos, mas vamos confirmar)
        stage = deal.get('deal_stage', {}).get('id')
        if stage != TARGET_STAGE_IDS[0]:  # Só Proposta
            continue
        
        deal_id = deal.get('id')
        
        # Buscar dados completos do deal
        full_deal = get_deal_by_id(deal_id)
        if not full_deal:
            continue
        
        # 1️⃣ Verificar se tem lost_reason_id (perdido)
        if full_deal.get('lost_reason_id'):
            continue
        
        # 2️⃣ Verificar data de atualização
        updated = full_deal.get('updated_at')
        if not updated:
            continue
            
        try:
            d = datetime.fromisoformat(updated.replace('Z', '+00:00'))
            if d.tzinfo:
                d = d.replace(tzinfo=None)
            
            days_stalled = (datetime.now() - d).days
            
            # Se NÃO está parado (menos de 15 dias)
            if d >= cutoff:
                continue
            
            # 3️⃣ Verificar comentários nos últimos 15 dias
            recent_comments = get_deal_comments(deal_id)
            
            # Só adiciona se NÃO tiver comentários
            if len(recent_comments) == 0:
                target.append({
                    'id': deal_id,
                    'name': full_deal.get('name'),
                    'current_user': full_deal.get('user', {}).get('name', 'Sem vendedor'),
                    'current_user_id': full_deal.get('user', {}).get('id'),
                    'days_stalled': days_stalled,
                    'stage': full_deal.get('deal_stage', {}).get('name'),
                    'amount': full_deal.get('amount_total', full_deal.get('value', 0)),
                    'contact_name': full_deal.get('contact', {}).get('name', 'Sem contato'),
                    'contact_email': full_deal.get('contact', {}).get('email', 'Sem email')
                })
                    
        except Exception as e:
            continue
    
    # Ordenar por valor (maiores primeiro)
    target.sort(key=lambda x: x['amount'], reverse=True)
    
    return target

def weighted_random_seller(current_id):
    """Sorteia um vendedor DIFERENTE do atual"""
    available = [s for s in SELLERS if s['id'] != current_id]
    
    if not available:
        return None, None
        
    chosen = random.choices(available, weights=[s['weight'] for s in available])[0]
    return chosen['id'], chosen['name']

def update_deal_owner(deal_id, new_user_id):
    try:
        r = requests.put(
            f"https://crm.rdstation.com/api/v1/deals/{deal_id}?token={API_TOKEN}",
            headers={"accept": "application/json", "Content-Type": "application/json"},
            json={"user_id": new_user_id},
            timeout=15
        )
        return r.status_code == 200
    except:
        return False

def execute_reassignment(target, dry_run=True):
    assignments = {s['name']: [] for s in SELLERS}
    
    if not target:
        return assignments
    
    if dry_run:
        print("\n🧪 MODO TESTE - Simulando...")
        print(f"📊 {len(target)} cards elegíveis em PROPOSTA")
        
        for deal in target:
            new_id, new_name = weighted_random_seller(deal['current_user_id'])
            if new_id and new_name:  # Só adiciona se tiver outro vendedor
                assignments[new_name].append({
                    'id': deal['id'],
                    'nome': deal['name'],
                    'contato': deal['contact_name'],
                    'email': deal['contact_email'],
                    'valor': deal['amount'],
                    'dias_parado': deal['days_stalled'],
                    'estagio': deal['stage'],
                    'vendedor_antigo': deal['current_user'],
                    'ultima_atualizacao': datetime.now().strftime('%Y-%m-%d')
                })
        return assignments
    
    print("\n🚀 EXECUTANDO REAL...")
    success = 0
    total = len(target)
    
    for i, deal in enumerate(target, 1):
        print(f"   Processando {i}/{total}: {deal['name'][:30]}...")
        
        # Sorteia vendedor DIFERENTE do atual
        new_id, new_name = weighted_random_seller(deal['current_user_id'])
        
        if not new_id or not new_name:
            print(f"   ⏭️ Não há outro vendedor disponível")
            continue
            
        if update_deal_owner(deal['id'], new_id):
            success += 1
            assignments[new_name].append({
                'id': deal['id'],
                'nome': deal['name'],
                'contato': deal['contact_name'],
                'email': deal['contact_email'],
                'valor': deal['amount'],
                'dias_parado': deal['days_stalled'],
                'estagio': deal['stage'],
                'vendedor_antigo': deal['current_user'],
                'ultima_atualizacao': datetime.now().strftime('%Y-%m-%d')
            })
            print(f"   ✅ {deal['current_user']} → {new_name}")
            time.sleep(0.5)
        else:
            print(f"   ❌ Falha ao transferir")
        
    print(f"\n✅ Sucessos: {success} de {total}")
    return assignments

def main():
    print("🚀 Iniciando redistribuição de cards...")
    print("="*60)
    print("REGRAS DE TRANSFERÊNCIA:")
    print("✅ Cards em PROPOSTA que:")
    print("   1. NÃO estão perdidos (sem lost_reason_id)")
    print("   2. Estão parados (+15 dias sem atualização)")
    print("   3. NÃO têm comentários nos últimos 15 dias")
    print("   4. Transferidos para vendedor DIFERENTE do atual")
    print("="*60)
    
    start = time.time()
    
    # 1. Buscar dados
    print("\n📥 Buscando cards do RD Station...")
    all_deals = get_all_deals_rapido()
    print(f"📊 Total: {len(all_deals)} negócios")
    
    # 2. Filtrar apenas PROPOSTA
    proposta_deals = [d for d in all_deals if d.get('deal_stage', {}).get('id') == TARGET_STAGE_IDS[0]]
    print(f"🎯 Cards em PROPOSTA: {len(proposta_deals)}")
    
    # 3. Planilha rápida
    rows = [{
        'id': d.get('id'),
        'name': d.get('name'),
        'updated_at': d.get('updated_at'),
        'user': d.get('user', {}).get('name'),
        'stage': d.get('deal_stage', {}).get('name'),
        'amount': d.get('amount_total', 0),
        'contact': d.get('contact', {}).get('name')
    } for d in proposta_deals]
    pd.DataFrame(rows).to_excel('proposta_completo.xlsx', index=False)
    print("✅ Planilha 'proposta_completo.xlsx' salva")
    
    # 4. Identificar alvos
    print("\n🔎 Identificando cards elegíveis...")
    target_deals = identify_target_deals(proposta_deals)
    
    print(f"\n📊 RESULTADO DA ANÁLISE:")
    print(f"   ✅ Cards para TRANSFERIR: {len(target_deals)}")
    
    if target_deals:
        total_valor = sum(d['amount'] for d in target_deals)
        print(f"💰 Valor total: R$ {total_valor:,.2f}")
        print(f"📊 Média por card: R$ {total_valor/len(target_deals):,.2f}")
        
        # Mostrar top 5
        print("\n📈 Top 5 cards:")
        for i, d in enumerate(target_deals[:5], 1):
            print(f"   {i}. {d['name'][:30]}... R$ {d['amount']:,.2f} - {d['days_stalled']} dias - {d['current_user']}")
    
    # 5. Menu
    print("\n" + "="*50)
    print("1 - Apenas simular e salvar Excel")
    print("2 - Simular com emails de teste")
    print("3 - Executar REAL (altera RD Station)")
    print("0 - Sair")
    
    op = input("Escolha: ").strip()
    
    if op == "0":
        return
    elif op == "1":
        ass = execute_reassignment(target_deals, dry_run=True)
        print("\n📊 Resumo da simulação:")
        for s, d in ass.items():
            if d:
                val = sum(x['valor'] for x in d)
                print(f"   {s}: {len(d)} cards - R$ {val:,.2f}")
        
        # Salvar Excel da simulação
        save_simulation_to_excel(ass)
        
    elif op == "2":
        ass = execute_reassignment(target_deals, dry_run=True)
        if any(ass.values()):
            print("\n📧 Enviando emails de teste...")
            for s, deals in ass.items():
                if deals:
                    for d in deals:
                        d['priority'] = calculate_priority(d['valor'], d['dias_parado'])
                    email = next(v['email'] for v in SELLERS if v['name'] == s)
                    send_email_to_seller(email, s, deals, modo_teste=True)
            send_summary_email(ass, modo_teste=True)
            # Também salva o Excel local
            save_simulation_to_excel(ass, modo_teste=True)
            
    elif op == "3":
        if not target_deals:
            print("⚠️ Nenhum card elegível para transferência")
            return
            
        conf = input(f"⚠️ Digite 'CONFIRMAR' para transferir {len(target_deals)} cards (REAL): ")
        if conf == "CONFIRMAR":
            ass = execute_reassignment(target_deals, dry_run=False)
            if any(ass.values()):
                print("\n📧 Enviando emails reais...")
                for s, deals in ass.items():
                    if deals:
                        for d in deals:
                            d['priority'] = calculate_priority(d['valor'], d['dias_parado'])
                        email = next(v['email'] for v in SELLERS if v['name'] == s)
                        send_email_to_seller(email, s, deals)
                send_summary_email(ass)
                # Salva backup da execução real
                save_simulation_to_excel(ass)
    
    print(f"\n⏱️ Tempo total: {time.time()-start:.2f} segundos")

if __name__ == "__main__":
    main()