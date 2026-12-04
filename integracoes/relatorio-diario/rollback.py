import requests
import pandas as pd
import time
from datetime import datetime
import os

# Configurações
API_TOKEN = "SEU_TOKEN_AQUI"

# Mapeamento de vendedores (para referência)
SELLERS = [
    {"name": "Francielle Lima", "id": "SEU_TOKEN_AQUI"},
    {"name": "Ederson Piriziario", "id": "SEU_TOKEN_AQUI"},
    {"name": "Daniela Martins", "id": "SEU_TOKEN_AQUI"}
]

def update_deal_owner(deal_id, new_user_id):
    """Atualiza o responsável pelo negócio"""
    try:
        r = requests.put(
            f"https://crm.rdstation.com/api/v1/deals/{deal_id}?token={API_TOKEN}",
            headers={"accept": "application/json", "Content-Type": "application/json"},
            json={"user_id": new_user_id},
            timeout=15
        )
        return r.status_code == 200
    except Exception as e:
        print(f"❌ Erro na requisição: {e}")
        return False

def get_seller_id_by_name(nome):
    """Retorna o ID do vendedor baseado no nome"""
    for seller in SELLERS:
        if seller['name'].lower() in nome.lower() or nome.lower() in seller['name'].lower():
            return seller['id']
    return None

def perform_rollback_from_file(filename):
    """Executa rollback baseado no arquivo Excel"""
    print(f"\n🔄 Iniciando rollback do arquivo: {filename}")
    
    # Verificar se arquivo existe
    if not os.path.exists(filename):
        print(f"❌ Arquivo não encontrado: {filename}")
        return False
    
    try:
        # Carregar planilha
        df = pd.read_excel(filename, sheet_name='Cards')
        print(f"📊 Planilha carregada: {len(df)} registros")
        
        # Verificar colunas necessárias
        required_cols = ['Vendedor Antigo', 'ID do Card']
        for col in required_cols:
            if col not in df.columns:
                print(f"❌ Coluna '{col}' não encontrada na planilha")
                return False
        
        total = len(df)
        success = 0
        fail = 0
        skipped = 0
        
        print("\n" + "="*80)
        print("📋 RESUMO DOS CARDS PARA ROLLBACK")
        print("="*80)
        
        # Mostrar resumo dos cards
        for idx, row in df.iterrows():
            deal_id = row['ID do Card']
            vendedor_antigo = row['Vendedor Antigo']
            nome_card = row.get('Nome do Card', 'N/A')[:40]
            print(f"{idx+1:3}. {nome_card:40} - {vendedor_antigo:20} - ID: {deal_id}")
        
        print("\n" + "="*80)
        print("⚠️  ATENÇÃO: Isso reverterá TODOS os cards para os vendedores originais!")
        print("="*80)
        
        confirm = input("\nDigite 'ROLLBACK AGORA' para confirmar: ").strip()
        
        if confirm != "ROLLBACK AGORA":
            print("❌ Rollback cancelado")
            return False
        
        print("\n🔄 Executando rollback...")
        
        for idx, row in df.iterrows():
            deal_id = row['ID do Card']
            vendedor_antigo = row['Vendedor Antigo']
            nome_card = row.get('Nome do Card', 'N/A')[:30]
            
            # Encontrar ID do vendedor antigo
            antigo_id = get_seller_id_by_name(vendedor_antigo)
            
            if not antigo_id:
                print(f"❌ {idx+1:3}/{total} - ID não encontrado para: {vendedor_antigo} - Card: {nome_card}")
                fail += 1
                continue
            
            # Verificar se o vendedor atual já é o original (pular)
            vendedor_novo = row.get('Vendedor Novo', '')
            if vendedor_antigo == vendedor_novo:
                print(f"⏭️  {idx+1:3}/{total} - Card já está com vendedor original: {nome_card}")
                skipped += 1
                continue
            
            print(f"🔄 {idx+1:3}/{total} - Revertendo: {nome_card}...", end=" ")
            
            if update_deal_owner(deal_id, antigo_id):
                success += 1
                print(f"✅ → {vendedor_antigo}")
                time.sleep(0.5)  # Rate limit
            else:
                fail += 1
                print(f"❌ Falha")
        
        # Resultado final
        print("\n" + "="*80)
        print("📊 RESULTADO DO ROLLBACK")
        print("="*80)
        print(f"✅ Sucessos: {success}")
        print(f"❌ Falhas: {fail}")
        print(f"⏭️  Pulados (já originais): {skipped}")
        print(f"📊 Total processado: {total}")
        
        # Salvar log
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_file = f"rollback_executado_{timestamp}.txt"
        
        with open(log_file, 'w', encoding='utf-8') as f:
            f.write(f"ROLLBACK EXECUTADO EM: {datetime.now()}\n")
            f.write(f"Arquivo fonte: {filename}\n")
            f.write("="*50 + "\n")
            f.write(f"Sucessos: {success}\n")
            f.write(f"Falhas: {fail}\n")
            f.write(f"Pulados: {skipped}\n")
            f.write(f"Total: {total}\n")
            
            if fail > 0:
                f.write("\nCARDS COM FALHA:\n")
                for idx, row in df.iterrows():
                    deal_id = row['ID do Card']
                    vendedor_antigo = row['Vendedor Antigo']
                    nome_card = row.get('Nome do Card', 'N/A')
                    antigo_id = get_seller_id_by_name(vendedor_antigo)
                    if not antigo_id:
                        f.write(f"  - {deal_id}: {nome_card} - Vendedor: {vendedor_antigo} (ID não encontrado)\n")
        
        print(f"\n✅ Log salvo em: {log_file}")
        
        return True
        
    except Exception as e:
        print(f"❌ Erro durante rollback: {e}")
        import traceback
        traceback.print_exc()
        return False

def main():
    print("🚀 Iniciando rollback manual...")
    start = time.time()
    
    # Arquivo específico para rollback
    filename = "simulacao_cards_20260226_082627.xlsx"
    
    # Executar rollback
    perform_rollback_from_file(filename)
    
    print(f"\n⏱️ Tempo total: {time.time()-start:.2f} segundos")

if __name__ == "__main__":
    main()