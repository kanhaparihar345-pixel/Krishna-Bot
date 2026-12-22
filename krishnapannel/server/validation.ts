function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : null;
}

function firebasePath(rootUrl: string, section: 'clients' | 'messages', key: string): URL {
  const url = new URL(rootUrl);
  const basePath = url.pathname.replace(/\/+$/, '');
  url.pathname = `${basePath}/${section}/${encodeURIComponent(key)}.json`;
  url.hash = '';
  return url;
}

function isDefinitelyOffline(value: unknown, nowMs: number): boolean {
  const device = asRecord(value);
  if (!device) return false;

  let status: unknown;
  for (const field of ['status', 'online', 'isOnline', 'connected', 'active', 'state']) {
    if (device[field] !== undefined && device[field] !== null && device[field] !== '') {
      status = device[field];
      break;
    }
  }
  const statusText = status === undefined ? '' : String(status).trim().toLowerCase();
  if (status === false || status === 0
    || ['false', '0', 'inactive', 'offline', 'disconnected', 'stopped', 'down'].includes(statusText)) {
    return true;
  }

  let ping: unknown;
  for (const field of ['pingTime', 'ping_time', 'lastPing', 'last_ping', 'timestamp', 'lastSeen', 'last_seen']) {
    if (device[field] !== undefined && device[field] !== null && device[field] !== '') {
      ping = device[field];
      break;
    }
  }
  if (ping === undefined || ping === 0 || ping === '0') return false;
  const raw = typeof ping === 'number' ? ping : Number(ping);
  const parsed = Number.isFinite(raw) && raw > 0
    ? (raw < 1e12 ? raw * 1000 : raw)
    : Date.parse(String(ping));
  if (!Number.isFinite(parsed)) return false;
  return nowMs - parsed >= 5 * 60_000;
}

async function readJson(url: URL, timeoutMs: number): Promise<{ ok: boolean; data?: unknown; status?: number }> {
  try {
    const response = await fetch(url, {
      signal: AbortSignal.timeout(timeoutMs),
      headers: { accept: 'application/json' },
    });
    if (!response.ok) return { ok: false, status: response.status };
    return { ok: true, data: await response.json() as unknown, status: response.status };
  } catch {
    return { ok: false };
  }
}

/** Match the bot's selection check: reject confirmed offline devices and require a live client and messages node. */
export async function validateDeviceForSelection(
  firebaseRoot: string,
  deviceKey: string,
  nowMs = Date.now(),
): Promise<boolean> {
  let clientUrl: URL;
  let messagesUrl: URL;
  try {
    clientUrl = firebasePath(firebaseRoot, 'clients', deviceKey);
    messagesUrl = firebasePath(firebaseRoot, 'messages', deviceKey);
  } catch {
    return false;
  }

  const ping = await readJson(clientUrl, 1_500);
  if (ping.status === 404 || ping.status === 410) return false;
  if (ping.ok && isDefinitelyOffline(ping.data, nowMs)) return false;

  const client = ping.ok ? ping : await readJson(clientUrl, 3_500);
  const clientData = client.data;
  const clientIsPresent = Array.isArray(clientData)
    ? clientData.length > 0
    : Boolean(asRecord(clientData) && Object.keys(asRecord(clientData)!).length > 0);
  if (!client.ok || !clientIsPresent) return false;

  const messages = await readJson(messagesUrl, 3_500);
  return messages.ok && (Array.isArray(messages.data) || asRecord(messages.data) !== null);
}
