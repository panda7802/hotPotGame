'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const {loadTypeScript} = require('./prepare-cloud.cjs');
const ts = loadTypeScript();
const source = path.join(__dirname,
  '../assets/scripts/core/WechatShareService.ts');
const compiled = ts.transpileModule(fs.readFileSync(source, 'utf8'), {
  compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019,
  },
}).outputText;
const exportsObject = {};
vm.runInNewContext(compiled, {exports: exportsObject, console});
const {WechatShareService} = exportsObject;
const browser = new WechatShareService();
browser.start();
assert.equal(browser.share(), 'unsupported');
browser.dispose();
const callbacks = new Set(), messages = [], menus = [];
const host = {
  onShareAppMessage: listener => callbacks.add(listener),
  offShareAppMessage: listener => assert(callbacks.delete(listener)),
  showShareMenu: options => menus.push(options),
  shareAppMessage: message => messages.push(message),
};
const service = new WechatShareService(host);
service.start();
service.start();
assert.equal(callbacks.size, 1);
assert.equal(menus.length, 1);
assert.equal(menus[0].menus.join(','), 'shareAppMessage');
const menu = [...callbacks][0]();
assert(menu.title.includes('锅里捞啥'));
assert.equal(menu.query, 'source=share&entry=menu');
assert.equal(menu.imageUrl, 'share-card.jpg');
const shareCard = fs.readFileSync(path.join(__dirname,
  '../build-templates/wechatgame', menu.imageUrl));
assert.equal(shareCard.readUInt16BE(0), 0xffd8);
assert.equal(service.share(), 'opened');
assert.equal(messages.length, 1);
assert.equal(messages[0].title, menu.title);
assert.equal(messages[0].query, 'source=share&entry=button');
assert.equal(messages[0].imageUrl, menu.imageUrl);
assert.deepEqual(Object.keys(messages[0]).sort(), ['imageUrl', 'query', 'title']);
assert.equal(service.share('试做番茄豆腐汤', 'tomato-tofu@1'), 'opened');
assert.equal(messages[1].query, 'source=share&entry=button&recipe=tomato-tofu%401');
assert.equal(messages[1].imageUrl, menu.imageUrl);
host.shareAppMessage = () => { throw Error('unavailable'); };
assert.equal(service.share(), 'failed');
service.dispose();
service.dispose();
assert.equal(callbacks.size, 0);
service.start();
assert.equal(callbacks.size, 1);
service.dispose();
const oldClient = new WechatShareService({
  shareAppMessage: () => {},
});
oldClient.start();
assert.equal(oldClient.share(), 'opened');
oldClient.dispose();
const brokenMenu = new WechatShareService({
  onShareAppMessage: () => { throw Error('unavailable'); },
  shareAppMessage: () => {},
});
brokenMenu.start();
assert.equal(brokenMenu.share(), 'opened');

let view = {page: 'match', style: 4}, friendMenu, timelineMenu;
const themed = new WechatShareService({
  onShareAppMessage: callback => { friendMenu = callback; },
  onShareTimeline: callback => { timelineMenu = callback; },
  shareAppMessage: message => messages.push(message),
}, () => view);
themed.start();
for (const style of [1, 4, 8, 9]) {
  for (const page of ['match', 'cooking', 'collection', 'recipe', 'achievements', 'general']) {
    view = {page, style};
    const expected = page === 'general' ? 'share-card.jpg' : `share-covers/${page}-${style}.jpg`;
    assert.equal(friendMenu().imageUrl, expected);
    assert.equal(timelineMenu().imageUrl, expected);
    assert.equal(timelineMenu().query, 'source=share&entry=timeline&page=' + page);
    assert.equal(themed.share(), 'opened');
    assert.equal(messages.at(-1).imageUrl, expected);
    const cover = fs.readFileSync(path.join(__dirname, '../build-templates/wechatgame', expected));
    assert.equal(cover.readUInt16BE(0), 0xffd8);
  }
}
view = {page: 'recipe', style: 8};
assert.equal(themed.share('试做番茄豆腐汤', 'tomato-tofu@1'), 'opened');
assert.equal(messages.at(-1).imageUrl, 'share-covers/recipe-8.jpg');
assert.equal(messages.at(-1).query, 'source=share&entry=button&page=recipe&recipe=tomato-tofu%401');

assert.equal(themed.share('我发现了蓝龙虾', undefined, 'bluelobster'), 'opened');
assert.equal(new URLSearchParams(messages.at(-1).query).get('ingredient'), 'bluelobster');

let showEntry, removedEntry;
const entries = [];
const links = new WechatShareService({
  getLaunchOptionsSync: () => ({query: {recipe: 'tomato-tofu@1'}}),
  getEnterOptionsSync: () => ({
    query: {source: 'share', page: 'recipe', recipe: 'shrimp-corn%401'}, scene: 1007,
  }),
  onShow: callback => { showEntry = callback; },
  offShow: callback => { removedEntry = callback; },
});
links.listenForEntries(entry => entries.push(entry));
assert.equal(entries[0].recipe, 'shrimp-corn@1', 'use the current entrance when reattaching');
showEntry({query: {source: 'share', page: 'recipe', recipe: 'shrimp-corn%401'}, scene: 1007});
assert.equal(entries.length, 1, 'duplicate launch/onShow is delivered once');
showEntry({query: {page: 'collection', ingredient: 'matsutake'}});
assert.equal(entries.at(-1).ingredient, 'matsutake');
showEntry({query: {page: 'recipe', recipe: '../bad@1', creative: 'x'.repeat(101)}});
assert.equal(entries.at(-1).recipe, undefined);
assert.equal(entries.at(-1).query.creative, undefined);
showEntry({query: {page: '__proto__', ingredient: '<script>'}});
assert.equal(entries.at(-1).page, 'general');
links.dispose();
assert.equal(removedEntry, showEntry);

const receivedRecipes = [];
const legacyLinks = new WechatShareService({
  getLaunchOptionsSync: () => ({query: {recipe: 'tomato-tofu@1'}}),
});
legacyLinks.listenForRecipes(key => receivedRecipes.push(key));
assert.deepEqual(receivedRecipes, ['tomato-tofu@1']);
legacyLinks.dispose();
const fallbackRecipes = [];
const fallbackLinks = new WechatShareService({
  getEnterOptionsSync: () => { throw Error('unsupported'); },
  getLaunchOptionsSync: () => ({query: {recipe: 'tomato-tofu@1'}}),
});
fallbackLinks.listenForRecipes(key => fallbackRecipes.push(key));
assert.deepEqual(fallbackRecipes, ['tomato-tofu@1']);
fallbackLinks.dispose();
console.log('WeChat share: five themed page covers, a common cover, friend/menu/timeline and recipe links OK');
