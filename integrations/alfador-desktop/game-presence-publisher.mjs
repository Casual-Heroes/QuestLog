// Receives existing detector observations. It never scans processes or stores tokens.
export const MANIFEST = '/api/v1/alfador-tracker/presence/manifest/';
export const PRESENCE = '/api/v1/alfador-tracker/me/presence/';
const aliases = new Map([
  ['wow_retail', 'wow_retail'], ['wow-retail', 'wow_retail'],
  ['wow_classic', 'wow_classic'], ['wow-classic', 'wow_classic'],
  ['wow_forever', 'wow_forever'], ['wow-forever', 'wow_forever'], ['wowf', 'wow_forever'],
]);
export class GamePresencePublisher {
  constructor({ request, now = () => performance.now() }) {
    this.request = request;
    this.now = now;
    this.active = false;
    this.next = 1;
    this.pending = null;
    this.last = null;
    this.lastSent = -Infinity;
    this.chain = Promise.resolve();
  }
  async connect() {
    this.active = false;
    const manifest = await this.request('GET', MANIFEST);
    if (manifest.schema !== 'questlog.desktop-presence.v1' || manifest.enabled !== true) return { enabled: false };
    const state = await this.request('GET', PRESENCE);
    if (state.schema !== manifest.schema || !Number.isSafeInteger(state.next_sequence) || state.next_sequence < 1) throw new Error('invalid_presence_contract');
    this.next = state.next_sequence;
    this.pending = null;
    this.last = null;
    this.active = state.sharing_enabled === true && state.enabled === true;
    return { enabled: this.active, consentUrl: state.consent_url };
  }
  observe(observation) {
    // Caller supplies the existing detector's stable game ID and process instance.
    const game = aliases.get(observation?.gameKey);
    if (!game || !/^[a-f0-9]{32}$/.test(observation.processInstance ?? '') || typeof observation.running !== 'boolean') return Promise.resolve(false);
    const event = { schema: 'questlog.desktop-presence.v1', game_key: game,
      process_instance: observation.processInstance, running: observation.running };
    const task = this.chain.then(() => this.send(event));
    this.chain = task.catch(() => {});
    return task;
  }
  async send(event) {
    if (!this.active) return false;
    if (this.pending) await this.deliver();
    const same = this.last && ['game_key','process_instance','running'].every(key => this.last[key] === event[key]);
    if (same && (!event.running || this.now() - this.lastSent < 30_000)) return false;
    if (!event.running && !this.last) return false;
    this.pending = { ...event, sequence: this.next };
    return this.deliver();
  }
  async deliver() {
    const event = this.pending;
    try {
      const result = await this.request('POST', PRESENCE, { ...event });
      if (result.schema !== event.schema || result.accepted !== true) throw new Error('invalid_presence_ack');
      this.last = event;
      this.next = event.sequence + 1;
      this.lastSent = this.now();
      this.pending = null;
      return true;
    } catch (error) {
      if ([401,403].includes(error?.status)) {
        this.active = false;
        this.pending = null;
      }
      throw error;
    }
  }
  async pause() {
    const last = this.last;
    try {
      if (this.active && last?.running) await this.observe({gameKey:last.game_key,processInstance:last.process_instance,running:false});
    } finally {
      this.active = false;
      this.pending = null;
    }
  }
}
