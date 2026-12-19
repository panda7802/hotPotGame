interface PromotionStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

interface PromotionHost {
  reportEvent?: (name: string, data: Record<string, unknown>) => void;
}

interface Attribution {
  source: string;
  campaign: string;
  creative: string;
}

const FIRST_SOURCE_KEY = 'hotpot.promotion.first.v1';
const SOURCES = new Set([
  'direct', 'share', 'channels', 'xiaohongshu', 'gameclub',
  'search', 'ad', 'unknown',
]);

function token(value: unknown): string {
  return typeof value === 'string' && /^[a-z0-9_-]{1,48}$/.test(value)
    ? value : '';
}

function attribution(value: Record<string, unknown>): Attribution {
  const source = token(value.source);
  return {
    source: SOURCES.has(source) ? source
      : value.source == null || value.source === '' ? 'direct' : 'unknown',
    campaign: token(value.campaign),
    creative: token(value.creative),
  };
}

/** Records bounded channel fields without depending on player cloud saves. */
export class PromotionService {
  private first?: Attribution;
  private current: Attribution = attribution({});
  private session = '';
  private sequence = 0;
  private enteredAt = 0;
  private scene = 0;
  private readyReported = false;
  private actionReported = false;
  private lastActiveAt = 0;

  constructor(
    private readonly storage: PromotionStorage | undefined,
    private readonly build: string,
    private readonly host: PromotionHost | undefined =
      (globalThis as {wx?: PromotionHost}).wx,
    private readonly now = Date.now,
  ) {
    try {
      const saved = JSON.parse(storage?.getItem(FIRST_SOURCE_KEY) || 'null');
      if (saved?.version === 1 && SOURCES.has(saved.source)) {
        this.first = attribution(saved);
      }
    } catch {
      // A corrupt or unavailable local record must not block gameplay.
    }
  }

  enter(query: Record<string, unknown> = {}, scene = 0): void {
    const next = attribution(query);
    const now = this.now();
    const sameSource = next.source === this.current.source
      && next.campaign === this.current.campaign
      && next.creative === this.current.creative;
    const resume = !query.source && !query.campaign && !query.creative;
    // Returning from an ad or the share picker continues the active visit.
    if (this.session && (resume || sameSource)
      && now - this.lastActiveAt < 30 * 60_000) {
      this.lastActiveAt = now;
      return;
    }
    this.current = next;
    this.scene = Number.isSafeInteger(scene) && scene >= 0 ? scene : 0;
    this.enteredAt = this.now();
    this.lastActiveAt = this.enteredAt;
    this.session = this.enteredAt.toString(36) + '-'
      + Math.random().toString(36).slice(2, 10);
    this.sequence = 0;
    this.readyReported = false;
    this.actionReported = false;
    if (!this.first) {
      this.first = {...this.current};
      try {
        this.storage?.setItem(FIRST_SOURCE_KEY,
          JSON.stringify({version: 1, ...this.first}));
      } catch {
        // Retain first-touch attribution for this process when storage fails.
      }
    }
    this.report('entry_open');
    if (this.current.source === 'share') this.report('share_entry_open');
  }

  ready(): void {
    if (!this.session || this.readyReported) return;
    this.readyReported = true;
    this.report('playable_ready', {
      elapsed_ms: Math.max(0, this.now() - this.enteredAt),
    });
  }

  action(mode: 'match' | 'cooking'): void {
    this.lastActiveAt = this.now();
    if (!this.session || this.actionReported) return;
    this.actionReported = true;
    this.report('first_action', {mode});
  }

  report(name: string, details: Record<string, string | number | boolean> = {}): void {
    if (!this.session) return;
    try {
      this.host?.reportEvent?.(name, {
        ...details,
        build: this.build,
        session_id: this.session,
        event_id: this.session + '-' + ++this.sequence,
        event_time: this.now(),
        scene: this.scene,
        ...this.current,
        first_source: this.first?.source ?? 'unknown',
        first_campaign: this.first?.campaign ?? '',
        first_creative: this.first?.creative ?? '',
      });
    } catch {
      // Event registration, connectivity and platform errors are non-fatal.
    }
  }
}
