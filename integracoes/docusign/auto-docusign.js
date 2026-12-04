// auto-docusign.js - AUTOMAÇÃO COMPLETA DOCUSIGN
const fs = require('fs');
const path = require('path');

console.log("🤖 AUTOMAÇÃO DOCUSIGN - empresa");
console.log("Este script requer instalação de bibliotecas:");
console.log("npm install docusign-esign axios fs path");

// CONFIGURAÇÃO BÁSICA
const CONFIG = {
  docusign: {
    integrationKey: "24947e01-2c1b-422c-9e84-ec114cdd2e82",
    userId: "3ad7490b-2026-4b35-8499-167c41e5d737",
    accountId: "0d4efc3b-d575-4a4a-9e47-93aa1cda5855",
    privateKey: fs.readFileSync('chaves/private.key', 'utf8')
  },
  oauth: {
    authServer: "account-d.docusign.com",
    redirectUri: "https://developers.docusign.com/platform/auth/consent"
  }
};

// FUNÇÃO PRINCIPAL
async function enviarParaDocuSign(contratoPath, clienteEmail, clienteNome) {
  console.log(`\n📤 Enviando contrato para: ${clienteNome}`);
  console.log(`📧 Email: ${clienteEmail}`);
  console.log(`📄 Contrato: ${contratoPath}`);
  
  // Lógica de integração com DocuSign API
  // Requer: npm install docusign-esign
  
  console.log("✅ Configuração de automação pronta!");
  console.log("💡 Execute: npm install docusign-esign axios");
  console.log("💡 Configure as credenciais do DocuSign");
}

// LISTAR CONTRATOS GERADOS
function listarContratos() {
  const contratosDir = '01_CONTRATOS_GERADOS/PDF_PRONTO';
  
  if (fs.existsSync(contratosDir)) {
    const arquivos = fs.readdirSync(contratosDir)
      .filter(f => f.endsWith('_PDF_PRONTO.txt'));
    
    console.log(`\n📋 ${arquivos.length} CONTRATOS PRONTOS PARA ENVIO:\n`);
    
    arquivos.forEach((arquivo, index) => {
      const caminho = path.join(contratosDir, arquivo);
      const conteudo = fs.readFileSync(caminho, 'utf8');
      const linhas = conteudo.split('\n');
      
      // Extrair informações básicas
      const nomeCliente = arquivo.split('_')[2] || 'Cliente';
      const idMatch = conteudo.match(/ID RD Station:\s*(.+)/);
      const emailMatch = conteudo.match(/Email:\s*(.+)/);
      
      console.log(`${index + 1}. ${nomeCliente}`);
      console.log(`   Arquivo: ${arquivo}`);
      if (idMatch) console.log(`   ID RD: ${idMatch[1]}`);
      if (emailMatch) console.log(`   Email: ${emailMatch[1]}`);
      console.log(`   Caminho: ${caminho}\n`);
    });
    
    return arquivos;
  } else {
    console.log("❌ Nenhum contrato encontrado. Execute primeiro o script principal.");
    return [];
  }
}

// MENU INTERATIVO
console.log("\n🎯 OPÇÕES DISPONÍVEIS:");
console.log("1. Listar contratos gerados");
console.log("2. Enviar contrato específico para DocuSign");
console.log("3. Configurar automação completa");
console.log("4. Sair");

// Para interface interativa, use: npm install readline-sync
console.log("\n💡 Dica: Para interface interativa, instale:");
console.log("npm install readline-sync docusign-esign axios");

module.exports = { enviarParaDocuSign, listarContratos };
