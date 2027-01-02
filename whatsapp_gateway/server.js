import crypto from "node:crypto";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

import makeWASocket, {
  Browsers,
  DisconnectReason,
  fetchLatestWaWebVersion,
  useMultiFileAuthState,
} from "@whiskeysockets/baileys";
import pino from "pino";
import QRCode from "qrcode";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
let rootEnv = "";
if (!process.env.BAILEYS_GATEWAY_TOKEN) {
  try {
    rootEnv = await fs.readFile(path.join(__dirname, "..", ".env"), "utf8");
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
}
const tokenFromFile = rootEnv
  .match(/^\s*BAILEYS_GATEWAY_TOKEN\s*=\s*(.*?)\s*$/m)?.[1]
  ?.trim()
  .replace(/^["']|["']$/g, "");
const GATEWAY_TOKEN = process.env.BAILEYS_GATEWAY_TOKEN || tokenFromFile || "";
if (GATEWAY_TOKEN && Buffer.byteLength(GATEWAY_TOKEN) < 32) {
  throw new Error("BAILEYS_GATEWAY_TOKEN must be at least 32 characters.");
}
const AUTH_DIR = path.join(__dirname, "auth_info_baileys");
const HOST = process.env.BAILEYS_HOST || "127.0.0.1";
if (!["127.0.0.1", "::1", "localhost"].includes(HOST)) {
  throw new Error("The WhatsApp gateway must listen on loopback only.");
}
const PORT = Number(process.env.BAILEYS_PORT || 3100);
const logger = pino({ level: process.env.BAILEYS_LOG_LEVEL || "silent" });

const state = {
  status: "connecting", // connecting | qr_ready | connected | disconnected
  qrText: null,
  qrDataUrl: null,
  connectedPhone: null,
  connectedName: null,
  lastError: null,
  updatedAt: new Date().toISOString(),
};

let activeSocket = null;
let reconnectTimer = null;
let isStarting = false;
let sessionSeq = 0;

function updateState(patch) {
  Object.assign(state, patch, { updatedAt: new Date().toISOString() });
}

function normalizePhoneDigits(phone) {
  let digits = String(phone || "").replace(/\D/g, "");
  if (digits.length === 11 && digits.startsWith("0")) {
    digits = digits.slice(1);
  }
  if (digits.length === 10) {
    digits = `91${digits}`;
  }
  return digits;
}

async function clearAuthState() {
  await fs.rm(AUTH_DIR, { recursive: true, force: true });
}

async function closeActiveSocket() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  const sock = activeSocket;
  activeSocket = null;
  if (sock) {
    try {
      sock.ev.removeAllListeners("connection.update");
      sock.ev.removeAllListeners("creds.update");
      sock.end?.(new Error("Restarting Baileys socket"));
    } catch {
      // Best-effort cleanup during socket reset
    }
  }
}

async function startBaileys() {
  if (isStarting) return;
  isStarting = true;
  const seq = ++sessionSeq;

  try {
    await closeActiveSocket();
    await fs.mkdir(AUTH_DIR, { recursive: true });
    updateState({
      status: "connecting",
      qrText: null,
      qrDataUrl: null,
      connectedPhone: null,
      connectedName: null,
      lastError: null,
    });

    const { state: authState, saveCreds } =
      await useMultiFileAuthState(AUTH_DIR);
    let version;
    try {
      const latest = await fetchLatestWaWebVersion({});
      if (latest?.version) version = latest.version;
    } catch {
      version = undefined;
    }

    const sock = makeWASocket({
      auth: authState,
      ...(version ? { version } : {}),
      logger,
      browser: Browsers.macOS("RideSync"),
      markOnlineOnConnect: false,
      syncFullHistory: false,
    });
    activeSocket = sock;

    sock.ev.on("creds.update", saveCreds);

    sock.ev.on("connection.update", async (update) => {
      if (seq !== sessionSeq) return;
      const { connection, lastDisconnect, qr } = update;

      if (qr) {
        try {
          const qrDataUrl = await QRCode.toDataURL(qr, {
            width: 280,
            margin: 2,
          });
          updateState({
            status: "qr_ready",
            qrText: qr,
            qrDataUrl,
            lastError: null,
          });
          const terminalQr = await QRCode.toString(qr, {
            type: "terminal",
            small: true,
          });
          console.log(
            "\n[RideSync Baileys] Scan this QR code in WhatsApp -> Linked Devices:\n",
          );
          console.log(terminalQr);
        } catch (err) {
          updateState({
            status: "qr_ready",
            qrText: qr,
            lastError: err.message,
          });
        }
      }

      if (connection === "open") {
        const rawId = sock.user?.id || "";
        const phone = rawId.split(":")[0].split("@")[0] || null;
        updateState({
          status: "connected",
          qrText: null,
          qrDataUrl: null,
          connectedPhone: phone,
          connectedName: sock.user?.name || "RideSync WhatsApp",
          lastError: null,
        });
        console.log(
          `[RideSync Baileys] Connected as ${phone || "WhatsApp device"}`,
        );
      }

      if (connection === "close") {
        const statusCode = lastDisconnect?.error?.output?.statusCode;
        const message = lastDisconnect?.error?.message || "Connection closed";
        const isLoggedOut = statusCode === DisconnectReason.loggedOut;

        updateState({
          status: "disconnected",
          connectedPhone: null,
          connectedName: null,
          qrText: null,
          qrDataUrl: null,
          lastError: isLoggedOut
            ? "WhatsApp device unlinked. Scan a new QR code."
            : message,
        });

        if (isLoggedOut) {
          await clearAuthState();
        }
        reconnectTimer = setTimeout(
          () => {
            startBaileys().catch((err) =>
              updateState({ lastError: err.message }),
            );
          },
          isLoggedOut ? 800 : 2000,
        );
      }
    });
  } catch (err) {
    updateState({
      status: "disconnected",
      lastError: err?.message || "Failed to initialize Baileys client",
    });
  } finally {
    isStarting = false;
  }
}

function sendJson(res, statusCode, payload) {
  res.writeHead(statusCode, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  res.end(JSON.stringify(payload));
}

function isAuthorized(req) {
  const authorization = req.headers.authorization || "";
  const match = /^Bearer ([^\s]+)$/.exec(authorization);
  if (!match) return false;
  const provided = Buffer.from(match[1]);
  const expected = Buffer.from(GATEWAY_TOKEN);
  return (
    provided.length === expected.length &&
    crypto.timingSafeEqual(provided, expected)
  );
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let received = 0;
    let tooLarge = false;
    req.on("data", (chunk) => {
      received += chunk.length;
      if (received > 32 * 1024) {
        tooLarge = true;
        chunks.length = 0;
        reject(new Error("Request body too large"));
        return;
      }
      if (!tooLarge) chunks.push(chunk);
    });
    req.on("end", () => {
      if (tooLarge) return;
      const raw = Buffer.concat(chunks).toString("utf8");
      if (!raw) return resolve({});
      try {
        resolve(JSON.parse(raw));
      } catch {
        reject(new Error("Invalid JSON body"));
      }
    });
    req.on("error", reject);
  });
}

const server = http.createServer(async (req, res) => {
  if (!GATEWAY_TOKEN) {
    return sendJson(res, 503, {
      ok: false,
      error: "BAILEYS_GATEWAY_TOKEN is not configured.",
    });
  }
  if (!isAuthorized(req)) {
    return sendJson(res, 401, { ok: false, error: "Unauthorized." });
  }

  let url;
  try {
    url = new URL(req.url || "/", `http://${HOST}:${PORT}`);
  } catch {
    return sendJson(res, 400, { ok: false, error: "Invalid request URL." });
  }

  if (
    req.method === "GET" &&
    (url.pathname === "/health" || url.pathname === "/status")
  ) {
    return sendJson(res, 200, { ok: true, ...state });
  }

  if (req.method === "POST" && url.pathname === "/reconnect") {
    startBaileys().catch((err) => updateState({ lastError: err.message }));
    return sendJson(res, 200, {
      ok: true,
      message: "Reconnecting Baileys gateway...",
    });
  }

  if (req.method === "POST" && url.pathname === "/logout") {
    try {
      if (activeSocket && state.status === "connected") {
        await activeSocket.logout().catch(() => {});
      }
      await closeActiveSocket();
      await clearAuthState();
      startBaileys().catch((err) => updateState({ lastError: err.message }));
      return sendJson(res, 200, {
        ok: true,
        message: "WhatsApp session cleared. Generating fresh QR...",
      });
    } catch (err) {
      return sendJson(res, 500, { ok: false, error: err.message });
    }
  }

  if (req.method === "POST" && url.pathname === "/send-otp") {
    if (state.status !== "connected" || !activeSocket) {
      return sendJson(res, 503, {
        ok: false,
        code: "not_connected",
        error:
          "WhatsApp Baileys session is not linked yet. Scan the QR code first.",
      });
    }

    if (
      !/^application\/json(?:\s*;|$)/i.test(req.headers["content-type"] || "")
    ) {
      return sendJson(res, 415, {
        ok: false,
        error: "Content-Type must be application/json.",
      });
    }

    let body;
    try {
      body = await readJsonBody(req);
    } catch (err) {
      return sendJson(res, 400, { ok: false, error: err.message });
    }

    if (!body || typeof body !== "object" || Array.isArray(body)) {
      return sendJson(res, 400, {
        ok: false,
        error: "A JSON object is required.",
      });
    }

    const digits = normalizePhoneDigits(body.phone);
    const otp = String(body.otp || "").trim();
    const purpose = body.purpose || "login";
    if (digits.length < 10 || digits.length > 15 || !/^[0-9]{6}$/.test(otp)) {
      return sendJson(res, 400, {
        ok: false,
        error: "A valid phone number and 6-digit OTP are required.",
      });
    }
    if (!["login", "register", "password_reset"].includes(purpose)) {
      return sendJson(res, 400, { ok: false, error: "Invalid OTP purpose." });
    }

    try {
      let targetJid = `${digits}@s.whatsapp.net`;
      if (typeof activeSocket.onWhatsApp === "function") {
        const lookup = await activeSocket.onWhatsApp(digits);
        const match = Array.isArray(lookup) ? lookup[0] : null;
        if (match && match.exists === false) {
          return sendJson(res, 400, {
            ok: false,
            code: "not_on_whatsapp",
            error: "This mobile number is not registered on WhatsApp.",
          });
        }
        if (match?.jid) targetJid = match.jid;
      }

      const purposeText =
        purpose === "register"
          ? "student registration"
          : purpose === "password_reset"
            ? "password reset"
            : "account sign-in";
      const text = `*RideSync Verification*\nYour 6-digit OTP for ${purposeText} is: *${otp}*\nValid for 10 minutes. Do not share this code with anyone.`;

      const sent = await activeSocket.sendMessage(targetJid, { text });
      return sendJson(res, 200, {
        ok: true,
        jid: targetJid,
        messageId: sent?.key?.id || null,
      });
    } catch (err) {
      return sendJson(res, 502, {
        ok: false,
        code: "send_failed",
        error: err?.message || "Failed to send WhatsApp OTP message.",
      });
    }
  }

  if (req.method === "POST" && url.pathname === "/send-message") {
    if (state.status !== "connected" || !activeSocket) {
      return sendJson(res, 503, {
        ok: false,
        code: "not_connected",
        error: "WhatsApp Baileys session is not linked yet.",
      });
    }

    if (
      !/^application\/json(?:\s*;|$)/i.test(req.headers["content-type"] || "")
    ) {
      return sendJson(res, 415, {
        ok: false,
        error: "Content-Type must be application/json.",
      });
    }

    let body;
    try {
      body = await readJsonBody(req);
    } catch (err) {
      return sendJson(res, 400, { ok: false, error: err.message });
    }

    if (!body || typeof body !== "object" || Array.isArray(body)) {
      return sendJson(res, 400, {
        ok: false,
        error: "A JSON object is required.",
      });
    }

    const digits = normalizePhoneDigits(body.phone);
    const text = typeof body.message === "string" ? body.message.trim() : "";
    if (
      digits.length < 10 ||
      digits.length > 15 ||
      !text ||
      text.length > 1000
    ) {
      return sendJson(res, 400, {
        ok: false,
        error:
          "A valid phone number and message (up to 1000 characters) are required.",
      });
    }

    try {
      let targetJid = `${digits}@s.whatsapp.net`;
      if (typeof activeSocket.onWhatsApp === "function") {
        const lookup = await activeSocket.onWhatsApp(digits);
        const match = Array.isArray(lookup) ? lookup[0] : null;
        if (match && match.exists === false) {
          return sendJson(res, 400, {
            ok: false,
            code: "not_on_whatsapp",
            error: "This mobile number is not registered on WhatsApp.",
          });
        }
        if (match?.jid) targetJid = match.jid;
      }

      const sent = await activeSocket.sendMessage(targetJid, { text });
      return sendJson(res, 200, {
        ok: true,
        jid: targetJid,
        messageId: sent?.key?.id || null,
      });
    } catch (err) {
      return sendJson(res, 502, {
        ok: false,
        code: "send_failed",
        error: err?.message || "Failed to send WhatsApp message.",
      });
    }
  }

  return sendJson(res, 404, { ok: false, error: "Not found" });
});

server.headersTimeout = 10_000;
server.requestTimeout = 15_000;
server.listen(PORT, HOST, () => {
  console.log(`[RideSync Baileys] Gateway listening on http://${HOST}:${PORT}`);
  startBaileys().catch((err) => updateState({ lastError: err.message }));
});
