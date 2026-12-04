# Tunnel Manager - Node.js

Túneis gratuitos e fixos via localtunnel. Sem SSH key, sem conta, sem gastar nada.

## Instalação

```bash
npm install
```

## Configurar dispositivos

```bash
npm run config
# ou
node index.js --config
```

Preenche usuário/senha da API e adiciona os dispositivos.

## Rodar

```bash
node index.js
```

## URL fixa

A URL é baseada no `device_id` que você cadastrar. Exemplo:

- device_id: `controlid-porta1`
- URL gerada: `https://seu-tunel.lhr.life`

**Sempre a mesma URL enquanto o subdomain não for usado por outro processo.**

## Múltiplos dispositivos

Cada dispositivo vira um túnel paralelo com URL própria.  
Tudo roda no mesmo processo Node, sem abrir janela.

## PM2 (rodar em background / iniciar com sistema)

```bash
npm install -g pm2
pm2 start index.js --name tunnel-manager
pm2 save
pm2 startup   # gera o comando para iniciar com o sistema
```

## Como funciona

1. Abre túnel localtunnel com subdomain = device_id
2. Aguarda 8s para estabilizar
3. Testa se URL responde
4. Atualiza na API com PUT (cria com POST se 404)
5. Heartbeat a cada 60s reenviando URL se mudar
6. Se túnel cair, reabre automaticamente e reatualiza API
