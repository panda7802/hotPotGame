import type {PageStyle} from '../data/PageTheme';

interface ShareMessage {
  title: string;
  query: string;
  imageUrl?: string;
}

const SHARE_CARD_IMAGE = 'share-card.jpg';

export type SharePage = 'match' | 'cooking' | 'collection' | 'recipe' | 'achievements' | 'general';
type ShareView = {page: SharePage; style: PageStyle};

export interface ShareEntry {
  page: SharePage;
  recipe?: string;
  ingredient?: string;
  query: Record<string, string>;
  scene?: number;
}

type EntryOptions = {query?: Record<string, string>; scene?: number};
const SHARE_PAGES: readonly string[] = [
  'match', 'cooking', 'collection', 'recipe', 'achievements', 'general',
];

interface WechatShareHost {
  shareAppMessage?: (message: ShareMessage) => void;
  onShareAppMessage?: (listener: () => ShareMessage) => void;
  offShareAppMessage?: (listener: () => ShareMessage) => void;
  onShareTimeline?: (listener: () => ShareMessage) => void;
  offShareTimeline?: (listener: () => ShareMessage) => void;
  getLaunchOptionsSync?: () => EntryOptions;
  getEnterOptionsSync?: () => EntryOptions;
  onShow?: (listener: (options: EntryOptions) => void) => void;
  offShow?: (listener: (options: EntryOptions) => void) => void;
  showShareMenu?: (options: {
    menus: string[];
    fail: () => void;
  }) => void;
}

export type ShareResult = 'opened' | 'unsupported' | 'failed';

/** WeChat owns the picker; opening it does not confirm a completed share. */
export class WechatShareService {
  private listening = false;
  private timelineListening = false;
  private entryListener?: (options: EntryOptions) => void;
  private readonly menuMessage = (): ShareMessage => this.shareFromMenu('menu');
  private readonly timelineMessage = (): ShareMessage => this.shareFromMenu('timeline');

  constructor(
    private readonly host: WechatShareHost | undefined =
      (globalThis as {wx?: WechatShareHost}).wx,
    private readonly currentView?: () => ShareView,
    private readonly onShare?: (entry: 'menu' | 'button' | 'timeline') => void,
  ) {}

  private shareFromMenu(entry: 'menu' | 'timeline'): ShareMessage {
    const message = this.message(entry);
    this.onShare?.(entry);
    return message;
  }

  private message(
    source: 'menu' | 'button' | 'timeline',
    title = '锅里捞啥｜一起来捞一锅，看看谁能通关！',
    recipe?: string,
    ingredient?: string,
  ): ShareMessage {
    const view = this.currentView?.();
    const imageUrl = view && view.page !== 'general' ? `share-covers/${view.page}-${view.style}.jpg` : SHARE_CARD_IMAGE;
    return {
      title,
      query: 'source=share&entry=' + source
        + (view ? '&page=' + view.page : '')
        + (recipe ? '&recipe=' + encodeURIComponent(recipe) : '')
        + (ingredient ? '&ingredient=' + encodeURIComponent(ingredient) : ''),
      imageUrl,
    };
  }

  start(): void {
    if (!this.host || this.listening || this.timelineListening) {
      return;
    }
    try {
      if (this.host.onShareAppMessage) {
        this.host.onShareAppMessage(this.menuMessage);
        this.listening = true;
      }
      if (this.host.onShareTimeline) {
        this.host.onShareTimeline(this.timelineMessage);
        this.timelineListening = true;
      }
      this.host.showShareMenu?.({
        menus: this.timelineListening ? ['shareAppMessage', 'shareTimeline'] : ['shareAppMessage'],
        fail: () => this.host?.showShareMenu?.({menus: ['shareAppMessage'],
          fail: () => console.warn('[HotPot share] Menu unavailable')}),
      });
    } catch {
      console.warn('[HotPot share] Menu unavailable');
    }
  }

  share(title?: string, recipe?: string, ingredient?: string): ShareResult {
    if (!this.host?.shareAppMessage) {
      return 'unsupported';
    }
    try {
      this.host.shareAppMessage(this.message('button', title, recipe, ingredient));
      this.onShare?.('button');
      return 'opened';
    } catch {
      return 'failed';
    }
  }

  listenForRecipes(receive: (key: string) => void): void {
    this.listenForEntries(entry => {
      if (entry.recipe) receive(entry.recipe);
    });
  }

  listenForEntries(receive: (entry: ShareEntry) => void): void {
    if (this.entryListener) return;
    let previous = '', receivedAt = -Infinity;
    this.entryListener = (options = {}) => {
      const query: Record<string, string> = {};
      for (const key of ['source', 'entry', 'campaign', 'creative', 'page', 'recipe', 'ingredient']) {
        const value = options.query?.[key];
        if (typeof value === 'string' && value.length <= 100) query[key] = value;
      }
      const signature = JSON.stringify([query, options.scene]);
      const now = Date.now();
      // Cold launch and its initial onShow can describe the same entrance.
      if (signature === previous && now - receivedAt < 1000) return;
      previous = signature;
      receivedAt = now;
      const recipe = /^[a-z-]{1,40}(@|%40)[1-9][0-9]{0,7}$/.test(query.recipe ?? '')
        ? query.recipe.replace('%40', '@') : undefined;
      const ingredient = /^[a-z]{1,40}$/.test(query.ingredient ?? '')
        ? query.ingredient : undefined;
      const page = recipe ? 'recipe' : ingredient ? 'collection'
        : SHARE_PAGES.includes(query.page) ? query.page as SharePage : 'general';
      receive({page, recipe, ingredient, query, scene: options.scene});
    };
    try {
      this.host?.onShow?.(this.entryListener);
    } catch {
      console.warn('[HotPot share] Entry listener unavailable');
    }
    let launch: EntryOptions | undefined;
    try {
      launch = this.host?.getEnterOptionsSync?.();
    } catch {
      console.warn('[HotPot share] Current entry unavailable');
    }
    try {
      launch ??= this.host?.getLaunchOptionsSync?.();
    } catch {
      console.warn('[HotPot share] Launch options unavailable');
    }
    this.entryListener(launch);
  }

  dispose(): void {
    try {
      if (this.entryListener) this.host?.offShow?.(this.entryListener);
    } catch {
      console.warn('[HotPot share] Recipe link cleanup unavailable');
    }
    this.entryListener = undefined;
    if (!this.listening && !this.timelineListening) {
      return;
    }
    try {
      if (this.listening) this.host?.offShareAppMessage?.(this.menuMessage);
    } catch {
      console.warn('[HotPot share] Listener cleanup unavailable');
    }
    this.listening = false;
    try {
      if (this.timelineListening) this.host?.offShareTimeline?.(this.timelineMessage);
    } catch {
      console.warn('[HotPot share] Timeline listener cleanup unavailable');
    }
    this.timelineListening = false;
  }
}
