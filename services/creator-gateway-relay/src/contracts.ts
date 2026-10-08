export type RelayMessage =
  | {
      type: "SIGNED_TICKET";
      messageId: string;
      creatorId: string;
      deviceId: string;
      expiresAtEpochMs: number;
      signedTicket: Record<string, unknown>;
    }
  | {
      type: "REVOKE_ALL_MODS";
      messageId: string;
      creatorId: string;
      deviceId: string;
      stopVersion: number;
      signedControl: Record<string, unknown>;
    };

export type DaemonMessage =
  | { type: "READY"; deviceId: string; clientVersion: number }
  | { type: "ACK"; messageId: string; accepted: boolean; code?: string }
  | { type: "PONG"; sentAtEpochMs: number };

export interface IntrospectionResult {
  active: boolean;
  creatorId: string;
  deviceId: string;
  expiresAtEpochMs: number;
}

export function isRelayMessage(value: unknown): value is RelayMessage {
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  if (item.type !== "SIGNED_TICKET" && item.type !== "REVOKE_ALL_MODS") return false;
  if (typeof item.messageId !== "string" || typeof item.creatorId !== "string") return false;
  if (typeof item.deviceId !== "string") return false;
  if (item.type === "SIGNED_TICKET") {
    return typeof item.expiresAtEpochMs === "number" && !!item.signedTicket;
  }
  return typeof item.stopVersion === "number" && !!item.signedControl;
}

export function isDaemonMessage(value: unknown): value is DaemonMessage {
  if (!value || typeof value !== "object") return false;
  const type = (value as Record<string, unknown>).type;
  return type === "READY" || type === "ACK" || type === "PONG";
}
