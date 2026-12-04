#!/usr/bin/env node
// ============================================================
// TUNNEL MANAGER - Node.js + localtunnel (GRÁTIS, SEM CONTA)
// Uso: node index.js
// ============================================================

const localtunnel = require("localtunnel");
const axios = require("axios");
const fs = require("fs");
const path = require("path");
const readline = require("readline");

const CONFIG_FILE = path.join(__dirname, "tunnel_config.json");
const TOKEN_CACHE = { token: null, expiry: 0 };

// ─────────────────────────────────────────────
// CONFIG PADRÃO
// ─────────────────────────────────────────────
function loadConfig() {
  if (fs.existsSync(CONFIG_FILE)) {
    return JSON.parse(fs.readFileSync(CONFIG_FILE, "utf8"));
  }
  return {
    api: {
      login_url: "https://faceum-api.dtfaceum.com/api/user/login",
      device_url: "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice",
      username: "",
      password: "",
    },
    devices: [],
  };
}

function saveConfig(config) {
  fs.writeFileSync(CONFIG_FILE, JSON.stringify(config, null, 2));
}

// ─────────────────────────────────────────────
// TOKEN COM CACHE
// ─────────────────────────────────────────────
async function getToken(api) {
  const now = Date.now() / 1000;
  if (TOKEN_CACHE.token && now < TOKEN_CACHE.expiry) {
    log("🔑 Token em cache");
    return TOKEN_CACHE.token;
  }
  log("🔑 Obtendo token...");
  const res = await axios.post(
    api.login_url,
    { username: api.username, password: api.password },
    { timeout: 10000 }
  );
  const token = res.headers["authorization"];
  if (!token) throw new Error("Header Authorization não encontrado");
  TOKEN_CACHE.token = token;
  TOKEN_CACHE.expiry = now + 2940; // 49 minutos
  log("✅ Token obtido");
  return token;
}

// ─────────────────────────────────────────────
// TESTAR URL
// ─────────────────────────────────────────────
async function testUrl(url, timeout = 10000) {
  try {
    await axios.head(url, { timeout });
    return true;
  } catch {
    try {
      await axios.get(url, { timeout });
      return true;
    } catch {
      return false;
    }
  }
}

// ─────────────────────────────────────────────
// ATUALIZAR DISPOSITIVO NA API
// ─────────────────────────────────────────────
async function updateDevice(api, device, tunnelUrl) {
  if (device.last_sent_url === tunnelUrl && device.tunnel_url === tunnelUrl) {
    log(`ℹ️  ${device.identification} URL não mudou, pulando`);
    return true;
  }
  const ok = await testUrl(tunnelUrl);
  if (!ok) {
    log(`⚠️  URL ${tunnelUrl} não acessível para ${device.identification}`);
    return false;
  }

  let token;
  try {
    token = await getToken(api);
  } catch (e) {
    log(`❌ Falha no token: ${e.message}`);
    return false;
  }

  const dtype = device.device_id.toLowerCase().includes("intelbras") ? 1 : device.device_type ?? 0;
  const payload = {
    iud: device.device_id,
    facialRecognitionDeviceType: dtype,
    afdSerialNumber: device.afd_serial_number ?? 0,
    ip: tunnelUrl,
    identification: device.identification,
    userDevice: device.user_device ?? "admin",
    passwordDevice: device.password_device ?? "admin",
    fixedGeolocation: {
      latitude: device.latitude ?? -11.150352,
      longitude: device.longitude ?? -50.170807,
    },
    timezone: device.timezone ?? "America/Sao_Paulo",
  };
  const headers = { Authorization: token, "Content-Type": "application/json" };

  try {
    let res = await axios.put(api.device_url, payload, { headers, timeout: 10000 });
    if (res.status === 404) {
      log(`⚠️  Não encontrado, criando...`);
      res = await axios.post(api.device_url, payload, { headers, timeout: 10000 });
    }
    device.tunnel_url = tunnelUrl;
    device.last_sent_url = tunnelUrl;
    log(`✅ ${device.identification} atualizado → ${tunnelUrl}`);
    saveConfig(globalConfig);
    return true;
  } catch (e) {
    log(`❌ Erro HTTP ${e.response?.status}: ${e.response?.data ? JSON.stringify(e.response.data).slice(0, 200) : e.message}`);
    return false;
  }
}

// ─────────────────────────────────────────────
// ABRIR TÚNEL LOCALTUNNEL
// ─────────────────────────────────────────────
const activeTunnels = {};

async function openTunnel(api, device) {
  // Fecha túnel anterior se houver
  if (activeTunnels[device.device_id]) {
    try { activeTunnels[device.device_id].tunnel.close(); } catch {}
  }

  // Subdomain fixo baseado no device_id (slug seguro)
  const subdomain = device.device_id
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, "-")
    .replace(/-+/g, "-")
    .slice(0, 40);

  log(`🚀 Abrindo túnel para ${device.identification} (subdomain: ${subdomain})...`);

  let retries = 0;
  const MAX_RETRIES = 5;

  async function tryOpen() {
    try {
      const tunnel = await localtunnel({
        port: parseInt(device.local_port),
        host: "https://localtunnel.me",
        subdomain,
      });

      const url = tunnel.url;
      log(`🌐 ${device.identification} → ${url}`);

      device.tunnel_url = url;
      activeTunnels[device.device_id] = { tunnel, device, url };

      // Aguarda estabilizar
      await sleep(8000);
      await updateDevice(api, device, url);

      tunnel.on("close", async () => {
        log(`⚠️  Túnel ${device.identification} fechou. Reabrindo...`);
        await sleep(3000);
        openTunnel(api, device);
      });

      tunnel.on("error", async (err) => {
        log(`❌ Erro no túnel ${device.identification}: ${err.message}`);
        await sleep(3000);
        openTunnel(api, device);
      });

      // Heartbeat periódico a cada 60s
      const heartbeat = setInterval(async () => {
        if (!activeTunnels[device.device_id]) { clearInterval(heartbeat); return; }
        const alive = await testUrl(url);
        if (alive) {
          await updateDevice(api, device, url);
        } else {
          log(`⚠️  Heartbeat falhou para ${device.identification}, reabrindo...`);
          clearInterval(heartbeat);
          openTunnel(api, device);
        }
      }, 60000);

      activeTunnels[device.device_id].heartbeat = heartbeat;
      return tunnel;

    } catch (e) {
      retries++;
      log(`❌ Falha ao abrir túnel para ${device.identification} (tentativa ${retries}/${MAX_RETRIES}): ${e.message}`);
      if (retries < MAX_RETRIES) {
        await sleep(5000 * retries);
        return tryOpen();
      } else {
        log(`💀 Desistindo de ${device.identification} após ${MAX_RETRIES} tentativas`);
      }
    }
  }

  return tryOpen();
}

function closeTunnel(deviceId) {
  if (activeTunnels[deviceId]) {
    const info = activeTunnels[deviceId];
    try { info.tunnel.close(); } catch {}
    if (info.heartbeat) clearInterval(info.heartbeat);
    delete activeTunnels[deviceId];
    log(`🛑 Túnel ${deviceId} fechado`);
  }
}

function closeAll() {
  for (const id of Object.keys(activeTunnels)) {
    closeTunnel(id);
  }
}

// ─────────────────────────────────────────────
// UTILS
// ─────────────────────────────────────────────
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

function log(msg) {
  const ts = new Date().toLocaleTimeString("pt-BR");
  console.log(`[${ts}] ${msg}`);
}

// ─────────────────────────────────────────────
// CLI INTERATIVO (modo config)
// ─────────────────────────────────────────────
function prompt(rl, question) {
  return new Promise(resolve => rl.question(question, resolve));
}

async function cliConfig() {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  const config = loadConfig();

  console.log("\n=== CONFIGURAÇÃO DA API ===");
  config.api.username = await prompt(rl, `Usuário [${config.api.username}]: `) || config.api.username;
  config.api.password = await prompt(rl, `Senha [${config.api.password ? "****" : ""}]: `) || config.api.password;

  console.log("\n=== DISPOSITIVOS ===");
  console.log("Dispositivos atuais:");
  config.devices.forEach((d, i) => console.log(`  [${i}] ${d.identification} (${d.device_id}) → ${d.local_ip}:${d.local_port}`));

  const action = await prompt(rl, "\n(a)dicionar, (r)emover, (s)air: ");
  if (action === "a") {
    const d = {};
    d.device_id   = await prompt(rl, "ID do dispositivo (ex: controlid-porta1): ");
    d.identification = await prompt(rl, "Nome/Identificação: ");
    d.local_ip    = await prompt(rl, "IP local (ex: 127.0.0.1): ");
    d.local_port  = await prompt(rl, "Porta local (ex: 80): ");
    d.user_device = await prompt(rl, "Usuário do dispositivo [admin]: ") || "admin";
    d.password_device = await prompt(rl, "Senha do dispositivo [admin]: ") || "admin";
    d.afd_serial_number = parseInt(await prompt(rl, "Nº Série AFD [0]: ")) || 0;
    d.device_type = parseInt(await prompt(rl, "Tipo (0=Controladora, 1=Intelbras) [0]: ")) || 0;
    d.latitude    = parseFloat(await prompt(rl, "Latitude [-11.150352]: ")) || -11.150352;
    d.longitude   = parseFloat(await prompt(rl, "Longitude [-50.170807]: ")) || -50.170807;
    d.timezone    = await prompt(rl, "Fuso [America/Sao_Paulo]: ") || "America/Sao_Paulo";
    config.devices.push(d);
    console.log(`✅ Dispositivo ${d.identification} adicionado`);
  } else if (action === "r") {
    const idx = parseInt(await prompt(rl, "Índice para remover: "));
    if (!isNaN(idx) && config.devices[idx]) {
      console.log(`🗑️  Removido: ${config.devices[idx].identification}`);
      config.devices.splice(idx, 1);
    }
  }

  saveConfig(config);
  console.log("💾 Configuração salva\n");
  rl.close();
  return config;
}

// ─────────────────────────────────────────────
// MAIN
// ─────────────────────────────────────────────
let globalConfig;

async function main() {
  const args = process.argv.slice(2);

  if (args.includes("--config")) {
    await cliConfig();
    process.exit(0);
  }

  globalConfig = loadConfig();

  if (!globalConfig.api.username || !globalConfig.api.password) {
    console.log("⚠️  Nenhuma credencial. Rode: node index.js --config");
    process.exit(1);
  }

  if (globalConfig.devices.length === 0) {
    console.log("⚠️  Nenhum dispositivo. Rode: node index.js --config");
    process.exit(1);
  }

  log(`🚀 Iniciando ${globalConfig.devices.length} túnel(s)...`);

  for (const device of globalConfig.devices) {
    await openTunnel(globalConfig.api, device);
    await sleep(1500);
  }

  log("✅ Todos os túneis iniciados. Ctrl+C para parar.");

  // Status a cada 5 minutos
  setInterval(() => {
    log("📊 STATUS:");
    for (const [id, info] of Object.entries(activeTunnels)) {
      log(`   ${info.device.identification} → ${info.url}`);
    }
  }, 300000);

  process.on("SIGINT", () => {
    log("\n🛑 Encerrando...");
    closeAll();
    process.exit(0);
  });
  process.on("SIGTERM", () => {
    closeAll();
    process.exit(0);
  });
}

main().catch(e => {
  console.error("❌ Erro fatal:", e);
  process.exit(1);
});
