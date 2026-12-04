import requests
import pandas as pd
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
import random

# Dicionário mocado com as razões de perda (ID -> Nome)
LOST_REASONS_MAP = {
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI",
    "SEU_TOKEN_AQUI": "SEU_TOKEN_AQUI"
}

# Lock para prints não se embaralharem
print_lock = Lock()

def safe_print(message):
    """Print thread-safe"""
    with print_lock:
        print(message)

def fetch_with_retry(url, headers, max_retries=5, base_delay=2):
    """
    Faz uma requisição com retry exponencial para erros 429
    """
    for attempt in range(max_retries):
        try:
            response = requests.get(url, headers=headers, timeout=15)
            
            if response.status_code == 200:
                return response
            elif response.status_code == 429:
                # Erro de taxa limite - calcular delay exponencial com jitter
                delay = base_delay * (2 ** attempt) + random.uniform(0, 1)
                safe_print(f"⏳ Rate limit (429) na tentativa {attempt + 1}. Aguardando {delay:.2f}s...")
                time.sleep(delay)
            elif response.status_code == 404:
                safe_print(f"❌ Negócio não encontrado (404)")
                return response
            else:
                safe_print(f"❌ Erro {response.status_code} na tentativa {attempt + 1}")
                if attempt < max_retries - 1:
                    time.sleep(base_delay)
                else:
                    return response
        except Exception as e:
            safe_print(f"❌ Exceção na tentativa {attempt + 1}: {e}")
            if attempt < max_retries - 1:
                time.sleep(base_delay)
            else:
                raise
    
    return None

def get_all_deals():
    """Busca todos os negócios de forma otimizada"""
    base_url = "https://crm.rdstation.com/api/v1/deals"
    token = "SEU_TOKEN_AQUI"
    headers = {"accept": "application/json"}

    all_deals = []
    page = 1
    
    while True:
        url = f"{base_url}?token={token}&page={page}&per_page=200"
        response = requests.get(url, headers=headers)

        if response.status_code == 200:
            data = response.json()
            deals = data.get('deals', [])
            
            if not deals:
                break
                
            all_deals.extend(deals)
            print(f"Página {page} carregada — {len(deals)} negócios")
            
            if not data.get('next_page'):
                break
                
            page += 1
        elif response.status_code == 429:
            print(f"⏳ Rate limit na página {page}. Aguardando 5 segundos...")
            time.sleep(5)
        else:
            print(f"Erro na requisição: {response.status_code}")
            break

    return all_deals

def get_deal_details_with_retry(deal_id):
    """Busca detalhes de um negócio com retry para 429"""
    url = f"https://crm.rdstation.com/api/v1/deals/{deal_id}"
    token = "SEU_TOKEN_AQUI"
    headers = {"accept": "application/json"}
    
    try:
        response = fetch_with_retry(f"{url}?token={token}", headers)
        
        if response and response.status_code == 200:
            return response.json()
        else:
            return None
    except Exception as e:
        safe_print(f"❌ Erro fatal ao buscar {deal_id}: {e}")
        return None

def get_deal_details_batch(deal_ids, max_workers=5):
    """Busca detalhes de múltiplos negócios em paralelo com controle de taxa"""
    
    results = []
    failed_ids = []  # Lista para IDs que falharam permanentemente
    total = len(deal_ids)
    completed = 0
    
    # Primeiro, tenta buscar todos em paralelo
    safe_print(f"\n🚀 Iniciando busca paralela de {total} negócios...")
    
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_id = {executor.submit(get_deal_details_with_retry, deal_id): deal_id for deal_id in deal_ids}
        
        for future in as_completed(future_to_id):
            deal_id = future_to_id[future]
            completed += 1
            
            try:
                result = future.result()
                if result:
                    results.append(result)
                    safe_print(f"✅ Progresso: {completed}/{total} - ID: {deal_id}")
                else:
                    failed_ids.append(deal_id)
                    safe_print(f"⚠️  Falha: {completed}/{total} - ID: {deal_id} (será retentado depois)")
            except Exception as e:
                failed_ids.append(deal_id)
                safe_print(f"❌ Erro: {completed}/{total} - ID: {deal_id} - {e}")
    
    # Se houver falhas, tenta novamente em modo serial com mais calma
    if failed_ids:
        safe_print(f"\n🔄 Retentando {len(failed_ids)} negócios que falharam...")
        time.sleep(5)  # Pausa antes de começar os retries
        
        for i, deal_id in enumerate(failed_ids.copy(), 1):
            safe_print(f"Retry {i}/{len(failed_ids)} - ID: {deal_id}")
            
            # Em modo serial, com delays maiores
            result = get_deal_details_with_retry(deal_id)
            
            if result:
                results.append(result)
                failed_ids.remove(deal_id)
                safe_print(f"  ✅ Sucesso no retry!")
            else:
                safe_print(f"  ❌ Falha permanente no retry")
            
            # Delay entre retries seriais
            if i < len(failed_ids):
                time.sleep(3)
    
    # Se ainda houver falhas, tenta uma última vez com delays ainda maiores
    if failed_ids:
        safe_print(f"\n🔄 Última tentativa para {len(failed_ids)} negócios...")
        time.sleep(10)
        
        for deal_id in failed_ids.copy():
            safe_print(f"Tentativa final - ID: {deal_id}")
            
            # Última tentativa com timeout maior
            try:
                url = f"https://crm.rdstation.com/api/v1/deals/{deal_id}?token=SEU_TOKEN_AQUI"
                response = requests.get(url, headers={"accept": "application/json"}, timeout=30)
                
                if response.status_code == 200:
                    results.append(response.json())
                    failed_ids.remove(deal_id)
                    safe_print(f"  ✅ Sucesso na última tentativa!")
                else:
                    safe_print(f"  ❌ Falha definitiva: {response.status_code}")
            except Exception as e:
                safe_print(f"  ❌ Exceção final: {e}")
            
            time.sleep(5)
    
    safe_print(f"\n📊 Resumo: {len(results)} sucessos, {len(failed_ids)} falhas definitivas")
    return results, failed_ids

def main():
    print("🚀 Iniciando busca otimizada de negócios...")
    start_time = time.time()
    
    # Buscar todos os negócios
    all_deals = get_all_deals()
    print(f"\n📊 Total de negócios encontrados: {len(all_deals)}")

    # IDs dos estágios do Funil GS
    gs_stage_ids = [
        "SEU_TOKEN_AQUI",  # Contactar
        "SEU_TOKEN_AQUI",  # Agendamento
        "SEU_TOKEN_AQUI",  # No show / Reagendar
        "SEU_TOKEN_AQUI",  # Reunião apresentação
        "SEU_TOKEN_AQUI",  # Proposta
        "SEU_TOKEN_AQUI",  # Em Negociação
        "SEU_TOKEN_AQUI",  # Em Assinatura de Contrato
        "SEU_TOKEN_AQUI",  # Finalizado
        "SEU_TOKEN_AQUI",  # POC
        "SEU_TOKEN_AQUI"   # Pausado
    ]
    
    # Filtrar negócios do Funil GS
    gs_deals = [deal for deal in all_deals if deal.get("deal_stage", {}).get("id") in gs_stage_ids]
    print(f"🎯 Negócios no Funil GS: {len(gs_deals)}")

    # PLANILHA 1: Versão simples (rápida)
    print("\n📝 Criando planilha simples...")
    rows_simple = []
    for deal in gs_deals:
        rows_simple.append({
            "id": deal.get("id"),
            "name": deal.get("name"),
            "created_at": deal.get("created_at"),
            "updated_at": deal.get("updated_at"),
            "user_name": deal.get("user", {}).get("name"),
            "deal_stage_id": deal.get("deal_stage", {}).get("id"),
            "deal_stage_name": deal.get("deal_stage", {}).get("name"),
            "amount_total": deal.get("amount_total", deal.get("value", 0)),
            "contact_name": deal.get("contact", {}).get("name"),
            "contact_email": deal.get("contact", {}).get("email"),
            "status": deal.get("status")
        })
    
    df_simple = pd.DataFrame(rows_simple)
    
    # Converter datas
    for col in ["created_at", "updated_at"]:
        if col in df_simple:
            df_simple[col] = pd.to_datetime(df_simple[col], errors="coerce").dt.tz_localize(None)

    # Exportar Planilha 1
    excel_file_simple = 'funil_gs_simples.xlsx'
    df_simple.to_excel(excel_file_simple, index=False)
    print(f"✅ Planilha simples gerada: {excel_file_simple}")
    
    # PLANILHA 2: Versão detalhada com busca paralela e retry
    print(f"\n🔍 Buscando detalhes de {len(gs_deals)} negócios em paralelo...")
    
    deal_ids = [deal["id"] for deal in gs_deals]
    detailed_deals, failed_ids = get_deal_details_batch(deal_ids, max_workers=8)  # Reduzido para 8 workers
    
    print(f"\n📊 Dados detalhados obtidos: {len(detailed_deals)}/{len(deal_ids)}")
    
    if failed_ids:
        print(f"⚠️  Negócios com falha definitiva: {len(failed_ids)}")
        # Salvar lista de falhas para referência
        with open('falhas.txt', 'w') as f:
            for deal_id in failed_ids:
                f.write(f"{deal_id}\n")
        print("📝 Lista de falhas salva em 'falhas.txt'")
    
    if detailed_deals:
        detailed_rows = []
        for deal_data in detailed_deals:
            # Obter o ID da razão de perda e converter para nome
            lost_reason_id = deal_data.get("deal_lost_reason_id")
            lost_reason_value = LOST_REASONS_MAP.get(lost_reason_id, "sem perca" if not lost_reason_id else f"ID não mapeado: {lost_reason_id}")
            
            detailed_row = {
                # Informações básicas
                "id": deal_data.get("id"),
                "name": deal_data.get("name"),
                "created_at": deal_data.get("created_at"),
                "updated_at": deal_data.get("updated_at"),
                "closed_at": deal_data.get("closed_at"),
                
                # Valores
                "amount_total": deal_data.get("amount_total", deal_data.get("value", 0)),
                "amount_montly": deal_data.get("amount_montly", 0),
                "amount_unique": deal_data.get("amount_unique", 0),
                "currency": deal_data.get("currency", "BRL"),
                
                # Pipeline e estágio
                "deal_pipeline_id": deal_data.get("deal_pipeline", {}).get("id"),
                "deal_pipeline_name": deal_data.get("deal_pipeline", {}).get("name"),
                "deal_stage_id": deal_data.get("deal_stage", {}).get("id"),
                "deal_stage_name": deal_data.get("deal_stage", {}).get("name"),
                
                # Usuário
                "user_id": deal_data.get("user", {}).get("id"),
                "user_name": deal_data.get("user", {}).get("name"),
                "user_email": deal_data.get("user", {}).get("email"),
                
                # Contato
                "contact_id": deal_data.get("contact", {}).get("id"),
                "contact_name": deal_data.get("contact", {}).get("name"),
                "contact_email": deal_data.get("contact", {}).get("email"),
                "contact_company": deal_data.get("contact", {}).get("company"),
                "contact_phone": deal_data.get("contact", {}).get("phone"),
                
                # Status
                "status": deal_data.get("status"),
                "won": deal_data.get("won"),
                "lost": deal_data.get("lost"),
                "probability": deal_data.get("probability"),
                "rating": deal_data.get("rating", 1),
                
                # Datas
                "expected_close_date": deal_data.get("expected_close_date"),
                "prediction_date": deal_data.get("prediction_date"),
                
                # Origem e campanha
                "campaign_name": deal_data.get("campaign", {}).get("name"),
                "deal_source_name": deal_data.get("deal_source", {}).get("name"),
                
                # Razão de perda (MESMO NOME DO CAMPO, mas valor é o nome)
                "deal_lost_reason_id": lost_reason_value,
                "interactions": deal_data.get("interactions", 0),
                "last_note_content": deal_data.get("last_note_content"),
                
                # Listas
                "tags": ", ".join([tag.get("name", "") for tag in deal_data.get("tags", [])]) if deal_data.get("tags") else "",
                "custom_fields": str(deal_data.get("custom_fields", {}))[:500] + "..." if len(str(deal_data.get("custom_fields", {}))) > 500 else str(deal_data.get("custom_fields", {}))
            }
            detailed_rows.append(detailed_row)
        
        df_detailed = pd.DataFrame(detailed_rows)
        
        # Converter datas
        date_columns = ["created_at", "updated_at", "closed_at", "expected_close_date", "prediction_date"]
        for col in date_columns:
            if col in df_detailed:
                df_detailed[col] = pd.to_datetime(df_detailed[col], errors="coerce").dt.tz_localize(None)
        
        # Exportar Planilha 2
        excel_file_detailed = 'funil_gs_detalhado.xlsx'
        df_detailed.to_excel(excel_file_detailed, index=False)
        print(f"✅ Planilha detalhada gerada: {excel_file_detailed}")
        
        # Mostrar resumo
        elapsed_time = time.time() - start_time
        print("\n" + "="*50)
        print("📈 RESUMO FINAL")
        print("="*50)
        print(f"⏱️  Tempo total: {elapsed_time:.2f} segundos")
        print(f"📊 Negócios no Funil GS: {len(gs_deals)}")
        print(f"✅ Dados detalhados obtidos: {len(detailed_rows)}")
        print(f"⚠️  Falhas definitivas: {len(failed_ids)}")
        
        valor_total = df_detailed['amount_total'].sum()
        print(f"💰 Valor total: R$ {valor_total:,.2f}")
        
        # Mostrar exemplo de razões de perda encontradas
        lost_reasons = df_detailed['deal_lost_reason_id'].value_counts().head()
        if not lost_reasons.empty:
            print("\n🎯 Principais razões de perda:")
            for reason, count in lost_reasons.items():
                print(f"   - {reason}: {count} negócios")

if __name__ == "__main__":
    main()