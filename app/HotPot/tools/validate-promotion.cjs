'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {loadTypeScript} = require('./prepare-cloud.cjs');
const ts = loadTypeScript();
const modules = new Map();

function load(file) {
  const absolute = path.resolve(__dirname, file);
  if (modules.has(absolute)) return modules.get(absolute).exports;
  const module = {exports: {}};
  modules.set(absolute, module);
  const source = ts.transpileModule(fs.readFileSync(absolute, 'utf8'), {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019,
    },
  }).outputText;
  new Function('require', 'module', 'exports', source)(name => {
    assert(name.startsWith('.'));
    return load(path.join(path.dirname(absolute), name + '.ts'));
  }, module, module.exports);
  return module.exports;
}

const {PromotionService} = load('../assets/scripts/core/PromotionService.ts');
const records = new Map();
const storage = {
  getItem: key => records.get(key) ?? null,
  setItem: (key, value) => records.set(key, value),
};
let now = 1_800_000_000_000;
const events = [];
const host = {reportEvent: (name, data) => events.push({name, ...data})};
const promotion = new PromotionService(storage, 'test-build', host, () => now);
promotion.enter({source: 'channels', campaign: 'winter', creative: 'ring-c1'}, 1007);
promotion.ready();
promotion.ready();
promotion.action('cooking');
promotion.action('match');
assert.equal(events.filter(event => event.name === 'playable_ready').length, 1);
assert.equal(events.filter(event => event.name === 'first_action').length, 1);
assert(events.every(event => event.first_source === 'channels'));
assert(events.every(event => event.creative === 'ring-c1'));
assert.equal(new Set(events.map(event => event.event_id)).size, events.length);

const visit = events[0].session_id;
now += 5000;
promotion.enter({}, 1001);
promotion.enter({source: 'channels', campaign: 'winter', creative: 'ring-c1'}, 1007);
promotion.report('recipe_result', {recipe: 'tomato-tofu@1', stars: 5});
assert.equal(events.at(-1).session_id, visit, 'ad and picker returns keep the visit');
assert.equal(events.at(-1).creative, 'ring-c1');
assert.equal(events.filter(event => event.name === 'entry_open').length, 1);

now += 2000;
promotion.enter({source: 'share'}, 1007);
assert.equal(events.at(-1).name, 'share_entry_open');
assert.equal(events.at(-1).source, 'share');
assert.equal(events.at(-1).creative, '', 'a share visit does not inherit paid attribution');
assert.equal(events.at(-1).first_creative, 'ring-c1');

const reopened = new PromotionService(storage, 'test-build', host, () => now);
reopened.enter({source: 'search'});
assert.equal(events.at(-1).first_source, 'channels', 'first touch survives a restart');
now += 31 * 60_000;
reopened.enter({});
assert.equal(events.at(-1).source, 'direct');

promotion.enter({source: '<script>', campaign: 'x'.repeat(49), creative: 'bad?query'});
assert.equal(events.at(-1).source, 'unknown');
assert.equal(events.at(-1).campaign, '');
assert.equal(events.at(-1).creative, '');
const unavailable = new PromotionService({
  getItem: () => { throw Error('storage unavailable'); },
  setItem: () => { throw Error('storage full'); },
}, 'test-build', {
  reportEvent: () => { throw Error('event not registered'); },
});
assert.doesNotThrow(() => {
  unavailable.enter({source: 'share'});
  unavailable.ready();
  unavailable.action('match');
});
const corrupt = new PromotionService({
  getItem: () => '{bad json', setItem: () => {},
}, 'test-build', host);
corrupt.enter({source: 'gameclub'});
assert.equal(events.at(-1).first_source, 'gameclub');

const {COOKING_TRIAL, canCookRecipe, orderedCookingRecipes} =
  load('../assets/scripts/core/CookingAccess.ts');
const {RECIPES, recipeKey, findRecipe} =
  load('../assets/scripts/data/CookingData.ts');
const {emptyCooking, settleCooking, cookingCooldown} =
  load('../assets/scripts/data/CookingProgress.ts');
const {CookingRingRound, COOKING_SERVE_ANGLE} =
  load('../assets/scripts/data/CookingRingRound.ts');
const {INGREDIENTS} = load('../assets/scripts/data/GameConfig.ts');
const progress = emptyCooking();
assert(canCookRecipe(COOKING_TRIAL, [], progress));
assert.equal(canCookRecipe(RECIPES[0], [], progress), false);
assert.equal(findRecipe(recipeKey(COOKING_TRIAL)), undefined);
assert.equal(settleCooking(progress, COOKING_TRIAL,
  {tomato: 3, toufu: 3}, 'devicecooking1', 1, now), progress);
assert.equal(cookingCooldown(progress, recipeKey(COOKING_TRIAL), now), 0);

// Complete the actual ring model with no discovered ingredients.
const round = new CookingRingRound(COOKING_TRIAL, [], () => 0);
for (const clip of round.clips) {
  const ring = round.rings[clip.holder];
  const delta = ((clip.angle - ring.angle + 360) % 360) || 1;
  round.rotate(clip.holder, delta);
}
assert(round.clips.every(clip => !clip.attached));
for (let index = 0; index < round.rings.length; index++) {
  const ring = round.rings[index];
  if (!ring.food || ring.released) continue;
  round.rotate(index, ((COOKING_SERVE_ANGLE - ring.angle + 360) % 360) || 1);
}
assert.equal(round.result.stars, 5);
assert.equal(round.batchReady, true);
round.tick(10000);
assert(round.resumeAfterVideo());
assert.equal(round.resumeAfterVideo(), false);

const discovered = INGREDIENTS.map(food => food.id);
const [soup, shrimp] = RECIPES;
const completed = settleCooking(progress, soup,
  {tomato: 3, toufu: 3}, 'devicecooking1', 1, now);
const ordered = orderedCookingRecipes(1, discovered, completed, now);
assert.equal(ordered[0].id, shrimp.id, 'playable new dishes precede cooldown dishes');
assert.equal(ordered.at(-1).id, soup.id);
assert.equal(canCookRecipe(RECIPES[6], discovered, completed), false);
const advanced = settleCooking(completed, shrimp,
  {shrimp: 4, corn: 3}, 'devicecooking1', 2, now);
assert(canCookRecipe(RECIPES[6], discovered, advanced));
assert.deepEqual(orderedCookingRecipes(1, discovered, emptyCooking()).map(dish => dish.id),
  RECIPES.filter(dish => dish.difficulty === 1).map(dish => dish.id));
console.log('Promotion attribution, lifecycle, reporting failures, trial isolation and recipe ordering: OK');
