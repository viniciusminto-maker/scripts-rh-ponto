// facil.js - TUDO AUTOMÁTICO, SEM TERMINAL COMPLICADO
const fs = require('fs');
const crypto = require('crypto');

console.log("=".repeat(60));
console.log("🚀 CONFIGURAÇÃO AUTOMÁTICA RD + DOCUSIGN");
console.log("=".repeat(60));

// 1. CRIAR PASTAS AUTOMATICAMENTE
console.log("\n📁 CRIANDO PASTAS...");
['documentos', 'logs', 'config'].forEach(pasta => {
  if (!fs.existsSync(pasta)) {
    fs.mkdirSync(pasta, { recursive: true });
    console.log("✅ " + pasta + "/");
  }
});

// 2. GERAR CHAVES AUTOMATICAMENTE (SEM OPENSSL)
console.log("\n🔑 GERANDO CHAVES RSA...");
try {
  const { privateKey, publicKey } = crypto.generateKeyPairSync('rsa', {
    modulusLength: 2048,
    publicKeyEncoding: { type: 'spki', format: 'pem' },
    privateKeyEncoding: { type: 'pkcs8', format: 'pem' }
  });
  
  fs.writeFileSync('private.key', privateKey);
  fs.writeFileSync('public.key', publicKey);
  
  console.log("✅ private.key criado!");
  console.log("✅ public.key criado!");
  
  // 3. SALVAR CHAVE PÚBLICA PARA COPIAR
  fs.writeFileSync('MINHA_CHAVE_PUBLICA.txt', 
    "COLE ESTA CHAVE NO DOCUSIGN:\n" +
    "=".repeat(50) + "\n" +
    publicKey + "\n" +
    "=".repeat(50) + "\n\n" +
    "INSTRUÇÕES:\n" +
    "1. Acesse: https://admindemo.docusign.com\n" +
    "2. Apps and Keys\n" +
    "3. Clique na aplicação: 24947e01-2c1b-422c-9e84-ec114cdd2e82\n" +
    "4. RSA Keypair → Add RSA Key\n" +
    "5. Cole a chave acima\n" +
    "6. Clique ADD"
  );
  
  console.log("📄 Chave salva em: MINHA_CHAVE_PUBLICA.txt");
  
} catch (error) {
  console.log("❌ Erro: " + error.message);
}

// 4. CRIAR ARQUIVO DE CONFIGURAÇÃO
console.log("\n⚙️  CRIANDO CONFIGURAÇÃO...");
const config = {
  data: new Date().toLocaleString('pt-BR'),
  docusign: {
    integration_key: "24947e01-2c1b-422c-9e84-ec114cdd2e82",
    user_id: "3ad7490b-2026-4b35-8499-167c41e5d737",
    account_id: "0d4efc3b-d575-4a4a-9e47-93aa1cda5855",
    base_uri: "https://demo.docusign.net"
  },
  rd_station: {
    token: "SEU_TOKEN_AQUI",
    estagio_finalizado: "SEU_TOKEN_AQUI"
  }
};

fs.writeFileSync('config/minhas_credenciais.json', JSON.stringify(config, null, 2));
console.log("✅ Configuração salva em: config/minhas_credenciais.json");

// 5. CRIAR URL DE CONSENTIMENTO
console.log("\n🔐 URL PARA CONSENTIMENTO DOCUSIGN:");
const url = "https://account-d.docusign.com/oauth/auth?response_type=code&scope=signature+impersonation&client_id=24947e01-2c1b-422c-9e84-ec114cdd2e82&redirect_uri=https://developers.docusign.com/platform/auth/consent";

fs.writeFileSync('URL_CONSENTIMENTO.txt', 
  "COLE ESTA URL NO SEU NAVEGADOR:\n" +
  "=".repeat(60) + "\n" +
  url + "\n" +
  "=".repeat(60) + "\n\n" +
  "PASSO A PASSO:\n" +
  "1. Copie a URL acima\n" +
  "2. Cole no Chrome ou Firefox\n" +
  "3. Faça login no DocuSign SANDBOX\n" +
  "   • Email: sua conta sandbox\n" +
  "   • Senha: senha do sandbox\n" +
  "4. Clique em 'ACCEPT'\n" +
  "5. Aguarde 'Consent Granted'\n" +
  "6. Pode fechar a janela"
);

console.log("🌐 URL salva em: URL_CONSENTIMENTO.txt");
console.log("\n💡 DICA: Abra o arquivo URL_CONSENTIMENTO.txt para ver a URL!");

// 6. CRIAR SCRIPT DE EXECUÇÃO PARA WINDOWS
console.log("\n🪟 CRIANDO EXECUTÁVEL PARA WINDOWS...");
const batContent = `@echo off
chcp 65001 > nul
cls
echo ========================================
echo 🤖 INTEGRAÇÃO RD STATION + DOCUSIGN
echo ========================================
echo.
echo ✅ Chaves RSA geradas automaticamente
echo ✅ Configuração salva
echo ✅ URL de consentimento criada
echo.
echo 📋 ARQUIVOS CRIADOS:
echo   1. MINHA_CHAVE_PUBLICA.txt
echo   2. URL_CONSENTIMENTO.txt
echo   3. config/minhas_credenciais.json
echo.
echo 🎯 PRÓXIMOS PASSOS:
echo   1. Abra MINHA_CHAVE_PUBLICA.txt
echo   2. Copie a chave para o DocuSign
echo   3. Abra URL_CONSENTIMENTO.txt
echo   4. Cole a URL no navegador
echo.
echo ========================================
pause
`;

fs.writeFileSync('ABRIR_AQUI.bat', batContent);
console.log("✅ Arquivo criado: ABRIR_AQUI.bat");

// 7. RESUMO FINAL
console.log("\n" + "=".repeat(60));
console.log("🎯 CONFIGURAÇÃO CONCLUÍDA!");
console.log("=".repeat(60));
console.log("\n📁 PASTA CRIADA COM:");
console.log("├── 📄 ABRIR_AQUI.bat (Clique duas vezes)");
console.log("├── 📄 MINHA_CHAVE_PUBLICA.txt (Cole no DocuSign)");
console.log("├── 📄 URL_CONSENTIMENTO.txt (Cole no navegador)");
console.log("├── 🔑 private.key (Sua chave privada)");
console.log("├── 🔑 public.key (Sua chave pública)");
console.log("├── 📂 documentos/ (Coloque seus PDFs aqui)");
console.log("├── 📂 logs/ (Logs automáticos)");
console.log("└── 📂 config/ (Configurações salvas)");
console.log("\n🚀 AGORA FAÇA:");
console.log("1. Clique duas vezes em ABRIR_AQUI.bat");
console.log("2. Siga as instruções na tela");
console.log("=".repeat(60));

// Manter aberto
console.log("\nPressione Ctrl+C para fechar...");
setTimeout(() => {}, 1000000);