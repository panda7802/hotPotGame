import {COOKING_UNLOCK, Recipe, RECIPES, recipeKey} from '../data/CookingData';
import {
  CookingProgress, cookingCooldown, distinctCookingClears,
} from '../data/CookingProgress';
import type {IngredientType} from '../data/GameConfig';

/** Client-only practice uses temporary ingredients and the existing ring model. */
export const COOKING_TRIAL: Recipe = {
  ...RECIPES[0], id: 'trial-tomato-tofu', practice: true,
};

export function canCookRecipe(
  dish: Recipe, discovered: readonly IngredientType[], progress: CookingProgress,
): boolean {
  if (dish.id === COOKING_TRIAL.id && dish.practice) return true;
  return discovered.length >= COOKING_UNLOCK
    && (!dish.advanced || distinctCookingClears(progress) >= 2)
    && dish.ingredients.every(([id]) => discovered.includes(id));
}

export function orderedCookingRecipes(
  difficulty: Recipe['difficulty'], discovered: readonly IngredientType[],
  progress: CookingProgress, now = Date.now(),
): Recipe[] {
  const priority = (dish: Recipe): number => {
    if (!canCookRecipe(dish, discovered, progress)) return 3;
    const key = recipeKey(dish);
    if (cookingCooldown(progress, key, now)) return 2;
    return progress.dishes[key]?.firstClear ? 1 : 0;
  };
  return RECIPES.filter(dish => dish.difficulty === difficulty)
    .sort((left, right) => priority(left) - priority(right));
}
