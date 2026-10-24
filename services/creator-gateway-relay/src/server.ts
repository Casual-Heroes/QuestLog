import { createServer, IncomingMessage, ServerResponse } from "node:http";
import { timingSafeEqual } from "node:crypto";
import { WebSocket, WebSocketServer } from "ws";
import {
  IntrospectionResult,
  isDaemonMessage,
  isRelayMessage,
  RelayMessage,
} from "./contracts.js";

const PORT = boundedInteger(process.env.PORT, 8787, 1, 65535);
const MAX_BODY_BYTES = boundedInteger(process.env.MAX_BODY_BYTES, 1_048_576, 1024, 4_194_304);
const HEARTBEAT_MS = boundedInteger(process.env.HEARTBEAT_MS, 15_000, 5_000, 60_000);
const AUTHORITY_URL = requiredUrl("AUTHORITY_URL");
const INTERNAL_RELAY_SECRET = requiredSecret("INTERNAL_RELAY_SECRET");

interface LiveDaemon {
  socket: WebSocket;
  creatorId: string;
  deviceId: string;
  tokenExpiresAt: number;
  alive: boolean;
}

const daemons = new Map<string, LiveDaemon>();
const deviceKey = (creatorId: string, deviceId: string) => `${creatorId}:${deviceId}`;

function boundedInteger(raw: string | undefined, fallback: number, min: number, max: number): number {
  const value = raw === undefined ? fallback : Number(raw);
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new Error(`Invalid bounded integer configuration: ${raw ?? ""}`);
  }
  return value;
}

function requiredSecret(name: string): string {
  const value = process.env[name] ?? "";
  if (value.length < 32) throw new Error(`${name} must contain at least 32 characters`);
  return value;
}

function requiredUrl(name: string): URL {
  const value = new URL(process.env[name] ?? "");
  if (value.protocol !== "https:") throw new Error(`${name} must be HTTPS`);
  return value;
}

function constantTimeEqual(left: string, right: string): boolean {
  const a = Buffer.from(left);
  const b = Buffer.from(right);
  return a.length === b.length && timingSafeEqual(a, b);
}

function bearer(request: IncomingMessage): string {
  const value = request.headers.authorization ?? "";
  return value.startsWith("Bearer ") ? value.slice(7).trim() : "";
}

async function introspect(token: string): Promise<IntrospectionResult | null> {
  if (!token || token.length > 4096) return null;
  const target = new URL("/internal/creator-gateway/introspect-daemon/", AUTHORITY_URL);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 3_000);
  try {
    const response = await fetch(target, {
      method: "POST",
      headers: {
        authorization: `Bearer ${token}`,
        "x-relay-secret": INTERNAL_RELAY_SECRET,
        "content-type": "application/json",
      },
      body: "{}",
      signal: controller.signal,
    });
    if (!response.ok) return null;
    const value = (await response.json()) as Partial<IntrospectionResult>;
    if (!value.active || !value.creatorId || !value.deviceId || !value.expiresAtEpochMs) return null;
    if (value.expiresAtEpochMs <= Date.now()) return null;
    return value as IntrospectionResult;
  } catch {
    return null;
  } finally {
    clearTimeout(timeout);
  }
}

async function readJson(request: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of request) {
    const value = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    size += value.length;
    if (size > MAX_BODY_BYTES) throw new Error("payload_too_large");
    chunks.push(value);
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function json(response: ServerResponse, status: number, value: unknown): void {
  const body = JSON.stringify(value);
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(body),
    "cache-control": "no-store",
  });
  response.end(body);
}

async function dispatch(request: IncomingMessage, response: ServerResponse): Promise<void> {
  const supplied = request.headers["x-relay-secret"];
  if (typeof supplied !== "string" || !constantTimeEqual(supplied, INTERNAL_RELAY_SECRET)) {
    json(response, 401, { error: "unauthorized" });
    return;
  }
  let message: unknown;
  try {
    message = await readJson(request);
  } catch (error) {
    json(response, error instanceof Error && error.message === "payload_too_large" ? 413 : 400, {
      error: "invalid_payload",
    });
    return;
  }
  if (!isRelayMessage(message)) {
    json(response, 422, { error: "invalid_relay_message" });
    return;
  }
  if (message.type === "SIGNED_TICKET" && message.expiresAtEpochMs <= Date.now()) {
    json(response, 409, { error: "ticket_expired" });
    return;
  }
  const daemon = daemons.get(deviceKey(message.creatorId, message.deviceId));
  if (!daemon || daemon.socket.readyState !== WebSocket.OPEN) {
    json(response, 409, { error: "daemon_offline" });
    return;
  }
  if (daemon.socket.bufferedAmount > MAX_BODY_BYTES) {
    json(response, 503, { error: "daemon_backpressure" });
    return;
  }
  daemon.socket.send(JSON.stringify(message));
  json(response, 202, { accepted: true, messageId: message.messageId });
}

const server = createServer((request, response) => {
  const url = new URL(request.url ?? "/", "http://relay.invalid");
  if (request.method === "GET" && url.pathname === "/healthz") {
    json(response, 200, { ok: true, connectedDaemons: daemons.size });
    return;
  }
  if (request.method === "POST" && url.pathname === "/internal/dispatch") {
    void dispatch(request, response);
    return;
  }
  json(response, 404, { error: "not_found" });
});

const websocketServer = new WebSocketServer({ noServer: true, maxPayload: MAX_BODY_BYTES });

function attachDaemon(socket: WebSocket, identity: IntrospectionResult): void {
  const key = deviceKey(identity.creatorId, identity.deviceId);
  const previous = daemons.get(key);
  if (previous) previous.socket.close(4001, "replaced_by_new_connection");
  const daemon: LiveDaemon = {
    socket,
    creatorId: identity.creatorId,
    deviceId: identity.deviceId,
    tokenExpiresAt: identity.expiresAtEpochMs,
    alive: true,
  };
  daemons.set(key, daemon);
  socket.on("pong", () => { daemon.alive = true; });
  socket.on("message", (raw) => {
    try {
      const value: unknown = JSON.parse(raw.toString());
      if (!isDaemonMessage(value)) socket.close(1008, "invalid_message");
      // ACKs are telemetry only. Signed execution receipts continue to go
      // directly to the QuestLog authority and never settle in this relay.
    } catch {
      socket.close(1008, "invalid_json");
    }
  });
  socket.on("close", () => {
    if (daemons.get(key)?.socket === socket) daemons.delete(key);
  });
}

server.on("upgrade", async (request, socket, head) => {
  const url = new URL(request.url ?? "/", "http://relay.invalid");
  if (url.pathname !== "/ws/daemon") {
    socket.destroy();
    return;
  }
  const identity = await introspect(bearer(request));
  if (!identity) {
    socket.write("HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n");
    socket.destroy();
    return;
  }
  websocketServer.handleUpgrade(request, socket, head, (websocket) => {
    attachDaemon(websocket, identity);
  });
});

setInterval(() => {
  const now = Date.now();
  for (const [key, daemon] of daemons) {
    if (daemon.tokenExpiresAt <= now || !daemon.alive) {
      daemon.socket.terminate();
      daemons.delete(key);
      continue;
    }
    daemon.alive = false;
    daemon.socket.ping();
  }
}, HEARTBEAT_MS).unref();

server.listen(PORT, "0.0.0.0");
